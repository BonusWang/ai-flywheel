"""Read-only high-order rule governance audit & overlap/demotion/graduation classifiers.

Split out of :mod:`ai_flywheel.core.dream` so pure rule-audit logic (zero DB writes,
zero Wiki coupling) stays cleanly separated from Friday Dream Consolidation while
preserving all existing re-exports on ``ai_flywheel.core.dream``.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ai_flywheel.adapters.runners.contracts import is_single_project_rule_projects
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.models import RuleRecord, RuleStatus
from ai_flywheel.storage.db.rule_repo import (
    is_parked_rule_retire_candidate,
    is_rule_park_candidate,
    row_to_rule,
)

__all__ = [
    "AUDIT_ACTION_LABELS",
    "_ACTIVE_AUDIT_STATUSES",
    "_GRADUATE_SIGNAL_PATTERNS",
    "_RULE_TRIPLE_FIELDS",
    "_jaccard",
    "audit_rules_readonly",
    "audit_rules_report",
    "find_demote_to_card_candidates",
    "find_graduate_to_code_candidates",
    "find_overlapping_rule_pairs",
    "load_rules_readonly",
]

_ACTIVE_AUDIT_STATUSES = frozenset(
    {RuleStatus.VERIFIED_ACTIVE, RuleStatus.UNVERIFIED_ACTIVE, RuleStatus.NEEDS_REVISION}
)

#: The high-order rule contract: why it exists, when it applies, when it may retire.
_RULE_TRIPLE_FIELDS: tuple[str, ...] = ("why", "apply_when", "sunset_condition")

# Patterns identifying rules whose checks can be enforced deterministically by code/tooling.
_GRADUATE_SIGNAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "lint",
        re.compile(
            r"\b(?:eslint|ruff|flake8|pylint|mypy|tsc|prettier|lint(?:er)?|crlf|utf-?8\s*bom)\b"
            r"|换行符|编码格式|静态检查|类型检查|命名规范|格式化检查",
            re.IGNORECASE,
        ),
    ),
    (
        "ast",
        re.compile(
            r"\b(?:ast|regex|regexp)\b|语法树|正则表达式|模块依赖方向|循环导入",
            re.IGNORECASE,
        ),
    ),
    (
        "hook",
        re.compile(
            r"\b(?:pre-?commit|git\s*hook|ci/cd)\b|提交前钩子|门禁脚本|密钥扫描|硬编码密钥|泄露密钥",
            re.IGNORECASE,
        ),
    ),
    (
        "test",
        re.compile(
            r"\b(?:pytest|unittest|schema\s*drift)\b|单元测试|自动化测试|契约测试|回归测试|脚本校验",
            re.IGNORECASE,
        ),
    ),
)

AUDIT_ACTION_LABELS: dict[str, str] = {
    "keep": "保留",
    "merge": "合并",
    "demote_to_card": "降级为项目卡",
    "suggest_park": "建议停放",
    "graduate_to_code": "建议毕业进代码",
}


def _jaccard(a: list[str], b: list[str]) -> float:
    sa = {x.strip().lower() for x in a if x.strip()}
    sb = {x.strip().lower() for x in b if x.strip()}
    if not sa or not sb:
        return 0.0
    union = sa | sb
    return len(sa & sb) / len(union) if union else 0.0


def find_overlapping_rule_pairs(rules: list[RuleRecord], threshold: float = 0.7) -> list[dict[str, Any]]:
    active = [r for r in rules if r.status in {RuleStatus.VERIFIED_ACTIVE, RuleStatus.UNVERIFIED_ACTIVE}]
    pairs: list[dict[str, Any]] = []
    for i in range(len(active)):
        for j in range(i + 1, len(active)):
            sim = _jaccard(active[i].triggers, active[j].triggers)
            if sim >= threshold:
                pairs.append(
                    {
                        "rule_a": active[i].rule_id,
                        "title_a": active[i].title,
                        "rule_b": active[j].rule_id,
                        "title_b": active[j].title,
                        "trigger_overlap": round(sim, 2),
                    }
                )
    return pairs


def find_demote_to_card_candidates(rules: list[RuleRecord]) -> list[dict[str, Any]]:
    """Tier 2 candidates: active rules scoped to a single concrete project (belong in a project card)."""
    candidates: list[dict[str, Any]] = []
    for r in rules:
        if r.status not in _ACTIVE_AUDIT_STATUSES:
            continue
        single_proj = is_single_project_rule_projects(r.projects)
        if single_proj:
            candidates.append(
                {
                    "rule_id": r.rule_id,
                    "title": r.title,
                    "project": single_proj,
                    "status": r.status.value,
                    "reason": f"仅适用于单项目 `{single_proj}`，建议降级为项目经验卡/事故卡",
                }
            )
    return candidates


def find_graduate_to_code_candidates(rules: list[RuleRecord]) -> list[dict[str, Any]]:
    """Tier 2 candidates: active rules enforceable deterministically by lint/AST/hook/test."""
    candidates: list[dict[str, Any]] = []
    for r in rules:
        if r.status not in _ACTIVE_AUDIT_STATUSES:
            continue
        haystack = " ".join(
            [
                r.title,
                r.why,
                r.apply_when,
                *r.triggers,
                *r.checklist,
                *r.forbidden_routes,
            ]
        )
        matched_mechanisms: list[str] = []
        matched_signals: list[str] = []
        for mechanism, pattern in _GRADUATE_SIGNAL_PATTERNS:
            hits = [m.group(0) for m in pattern.finditer(haystack)]
            if hits:
                matched_mechanisms.append(mechanism)
                for h in hits:
                    if h not in matched_signals:
                        matched_signals.append(h)
        if matched_mechanisms:
            mech_text = "/".join(matched_mechanisms)
            candidates.append(
                {
                    "rule_id": r.rule_id,
                    "title": r.title,
                    "status": r.status.value,
                    "suggested_mechanism": matched_mechanisms[0],
                    "mechanisms": matched_mechanisms,
                    "matched_signals": matched_signals[:6],
                    "reason": f"可由确定性工程护栏（{mech_text}）拦截，建议毕业进代码并精简文字规则",
                }
            )
    return candidates


def load_rules_readonly(db_path: Path) -> list[RuleRecord]:
    """Read rules from SQLite strictly read-only (URI ``mode=ro``), writing zero bytes to disk."""
    if not db_path.is_file():
        return []
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        conn.row_factory = sqlite3.Row
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'rules'"
        ).fetchone()
        if not has_table:
            return []
        rows = conn.execute("SELECT * FROM rules ORDER BY updated_at DESC").fetchall()
        return [row_to_rule(r) for r in rows]
    finally:
        conn.close()


def audit_rules_report(
    rules: list[RuleRecord],
    cfg: FlywheelConfig,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Pure read-only evaluation of rules into 5 buckets: keep / merge / demote_to_card / suggest_park / graduate_to_code."""
    now = now_utc or datetime.now(timezone.utc)
    park_days = int(cfg.governance.park_after_days)
    retire_days = int(cfg.governance.park_retire_days)
    cutoff_park = (now - timedelta(days=park_days)).isoformat()
    cutoff_retire = (now - timedelta(days=retire_days)).isoformat()
    cutoff_dormant = (now - timedelta(days=14)).isoformat()
    cutoff_trial_hint = (now - timedelta(days=7)).isoformat()

    merge_candidates = find_overlapping_rule_pairs(rules, threshold=0.7)
    demote_candidates = find_demote_to_card_candidates(rules)
    graduate_candidates = find_graduate_to_code_candidates(rules)

    merge_reasons: dict[str, list[str]] = {}
    for pair in merge_candidates:
        pct = int(pair["trigger_overlap"] * 100)
        merge_reasons.setdefault(pair["rule_a"], []).append(
            f"与 `{pair['rule_b']}` 触发词重合度 {pct}%，建议合并"
        )
        merge_reasons.setdefault(pair["rule_b"], []).append(
            f"与 `{pair['rule_a']}` 触发词重合度 {pct}%，建议合并"
        )
    demote_by_id = {c["rule_id"]: c for c in demote_candidates}
    graduate_by_id = {c["rule_id"]: c for c in graduate_candidates}

    counts = {key: 0 for key in AUDIT_ACTION_LABELS}
    items: list[dict[str, Any]] = []
    incomplete_active_count = 0
    for r in rules:
        actions: list[str] = []
        reasons: list[str] = []
        # The high-order contract only applies to rules that are (or aim to be) in force.
        missing_fields: list[str] = []
        if r.status in _ACTIVE_AUDIT_STATUSES:
            missing_fields = [
                field for field in _RULE_TRIPLE_FIELDS if not str(getattr(r, field) or "").strip()
            ]
            if missing_fields:
                incomplete_active_count += 1
        if r.rule_id in demote_by_id:
            actions.append("demote_to_card")
            reasons.append(demote_by_id[r.rule_id]["reason"])
        if r.rule_id in merge_reasons:
            actions.append("merge")
            reasons.extend(merge_reasons[r.rule_id])
        if r.rule_id in graduate_by_id:
            actions.append("graduate_to_code")
            reasons.append(graduate_by_id[r.rule_id]["reason"])
        if is_rule_park_candidate(r, cutoff_park):
            actions.append("suggest_park")
            reasons.append(f"已生效超过 {park_days} 天无复发且无近期命中，建议停放观察")
        elif (
            r.status == RuleStatus.UNVERIFIED_ACTIVE
            and int(r.hit_count or 0) == 0
            and r.created_at
            and r.created_at < cutoff_dormant
        ):
            actions.append("suggest_park")
            reasons.append("试运行超过 14 天零命中，建议休眠/停放")
        elif is_parked_rule_retire_candidate(r, cutoff_retire):
            actions.append("suggest_park")
            reasons.append(f"停放观察已满 {retire_days} 天无复发，可自动停用")
        if (
            r.status == RuleStatus.UNVERIFIED_ACTIVE
            and int(r.hit_count or 0) == 0
            and r.created_at
            and cutoff_dormant <= r.created_at < cutoff_trial_hint
        ):
            # A hint only: the action stays whatever the five-bucket contract decided.
            reasons.append("试运行超过 7 天仍零命中，建议核查触发词或考虑降级/停放")

        primary = actions[0] if actions else "keep"
        if not reasons:
            reasons.append("规则健康且跨项目有效，建议保留")
        counts[primary] += 1
        items.append(
            {
                "rule_id": r.rule_id,
                "title": r.title,
                "status": r.status.value,
                "projects": list(r.projects),
                "hit_count": int(r.hit_count or 0),
                "recurrence_count": int(r.recurrence_count or 0),
                "action": primary,
                "action_label": AUDIT_ACTION_LABELS[primary],
                "all_actions": actions or ["keep"],
                "reasons": reasons,
                "why": r.why,
                "apply_when": r.apply_when,
                "sunset_condition": r.sunset_condition,
                "missing_fields": missing_fields,
                "parked_at": r.parked_at,
            }
        )

    active_count = sum(
        1 for r in rules if r.status in {RuleStatus.VERIFIED_ACTIVE, RuleStatus.UNVERIFIED_ACTIVE}
    )
    max_active = int(cfg.governance.max_active_rules)
    return {
        "readonly": True,
        "generated_at": now.isoformat(),
        "total_rules": len(rules),
        "active_rules": active_count,
        "max_active_rules": max_active,
        "over_cap": active_count > max_active,
        "incomplete_active_count": incomplete_active_count,
        "counts": counts,
        "items": items,
        "merge_candidates": merge_candidates,
        "demote_to_card_candidates": demote_candidates,
        "graduate_to_code_candidates": graduate_candidates,
    }


def audit_rules_readonly(
    cfg: FlywheelConfig,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Read-only rule governance audit directly against ``cfg.db_path`` (zero DB writes)."""
    rules = load_rules_readonly(cfg.db_path)
    report = audit_rules_report(rules, cfg, now_utc=now_utc)
    report["db_path"] = str(cfg.db_path)
    report["db_exists"] = cfg.db_path.is_file()
    return report
