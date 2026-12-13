from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ai_flywheel.adapters.runners.contracts import is_single_project_rule_projects
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.time_utils import shanghai_iso_week_key, shanghai_today_ymd
from ai_flywheel.models import RuleRecord, RuleStatus
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.db.rule_repo import (
    is_parked_rule_retire_candidate,
    is_rule_park_candidate,
)

_ACTIVE_AUDIT_STATUSES = frozenset(
    {RuleStatus.VERIFIED_ACTIVE, RuleStatus.UNVERIFIED_ACTIVE, RuleStatus.NEEDS_REVISION}
)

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


def _shanghai_iso_week_key(now_utc: datetime | None = None) -> str:
    """The ISO week of the Shanghai date; the weekly distillation key."""
    return shanghai_iso_week_key(now_utc)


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


def _collect_skill_alerts(
    db: FlywheelDB,
    now: datetime,
    stale_skill_days: int = 21,
) -> list[dict[str, Any]]:
    cutoff_skill = (now - timedelta(days=stale_skill_days)).isoformat()
    skill_alerts: list[dict[str, Any]] = []
    for sk in db.list_skill_assets():
        inv = int(sk.get("invoke_count") or 0)
        fails = int(sk.get("fail_count") or 0)
        origin = str(sk.get("origin") or "manual")
        created_at = str(sk.get("created_at") or "")
        if fails >= 3:
            skill_alerts.append(
                {
                    "skill_name": sk["skill_name"],
                    "reason": f"实测失败 {fails} 次（调用 {inv} 次），建议检修或下线",
                    "kind": "failing",
                }
            )
        elif origin.startswith("flywheel") and inv == 0 and created_at and created_at < cutoff_skill:
            skill_alerts.append(
                {
                    "skill_name": sk["skill_name"],
                    "reason": f"飞轮创建超过 {stale_skill_days} 天且调用 0 次，疑似闲置 Skill，建议精简归档",
                    "kind": "stale_unused",
                }
            )
    return skill_alerts


def _build_proposals(
    merge_candidates: list[dict[str, Any]],
    skill_alerts: list[dict[str, Any]],
    expired_cards: list[dict[str, Any]],
    open_dissents: list[dict[str, Any]],
    auto_archived_cards: list[dict[str, Any]] | None = None,
    *,
    auto_parked_rules: list[dict[str, Any]] | None = None,
    auto_retired_parked_rules: list[dict[str, Any]] | None = None,
    demote_to_card_candidates: list[dict[str, Any]] | None = None,
    graduate_to_code_candidates: list[dict[str, Any]] | None = None,
) -> list[str]:
    proposals: list[str] = []
    if auto_parked_rules:
        proposals.append(f"规则自动停放观察：已停放 {len(auto_parked_rules)} 条长期无复发且无近期命中的已生效规则")
    if auto_retired_parked_rules:
        proposals.append(f"规则盲测通过自动停用：已停用 {len(auto_retired_parked_rules)} 条停放期满无复发的规则")
    for pair in merge_candidates[:5]:
        proposals.append(
            f"规则合并建议：`{pair['rule_a']}`（{pair['title_a']}）与 `{pair['rule_b']}`（{pair['title_b']}）触发词重合度 {int(pair['trigger_overlap'] * 100)}%"
        )
    for item in (demote_to_card_candidates or [])[:5]:
        proposals.append(
            f"单项目规则降级建议：`{item['rule_id']}`（{item['title']}）— {item['reason']}"
        )
    for item in (graduate_to_code_candidates or [])[:5]:
        proposals.append(
            f"规则毕业进代码建议：`{item['rule_id']}`（{item['title']}）— {item['reason']}"
        )
    for sk_alert in skill_alerts[:5]:
        proposals.append(f"Skill 清理/检修建议：`{sk_alert['skill_name']}` — {sk_alert['reason']}")
    if auto_archived_cards:
        proposals.append(f"经验卡自动退场：已归档 {len(auto_archived_cards)} 篇超期零助益经验卡")
    if expired_cards:
        proposals.append(f"经验卡复核提醒：共 {len(expired_cards)} 篇经验卡已超过有效复核期，建议核实或归档")
    if open_dissents:
        proposals.append(f"分歧收敛提醒：当前有 {len(open_dissents)} 条未处理分歧/反例，建议吸收为带条件的规则")
    return proposals


def preview_dream_consolidation(
    cfg: FlywheelConfig,
    db: FlywheelDB,
    *,
    dormant_days: int = 14,
    park_after_days: int | None = None,
    park_retire_days: int | None = None,
    stale_skill_days: int = 21,
    stale_observation_days: int = 30,
    stale_card_grace_days: int = 30,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Read-only preview of Friday Dream Consolidation with zero database writes."""
    park_days = int(cfg.governance.park_after_days if park_after_days is None else park_after_days)
    retire_days = int(cfg.governance.park_retire_days if park_retire_days is None else park_retire_days)
    now = now_utc or db.now_datetime()
    today = shanghai_today_ymd(now)
    period_key = _shanghai_iso_week_key(now)
    cutoff_dormant = (now - timedelta(days=dormant_days)).isoformat()
    cutoff_park = (now - timedelta(days=park_days)).isoformat()
    cutoff_retire = (now - timedelta(days=retire_days)).isoformat()
    cutoff_obs = (now - timedelta(days=stale_observation_days)).isoformat()

    all_rules = db.list_rules()
    dormant_candidates = [
        {"rule_id": r.rule_id, "title": r.title, "created_at": r.created_at}
        for r in all_rules
        if r.status == RuleStatus.UNVERIFIED_ACTIVE
        and int(r.hit_count or 0) == 0
        and r.created_at
        and r.created_at < cutoff_dormant
    ]
    park_candidates = [
        {
            "rule_id": r.rule_id,
            "title": r.title,
            "last_hit_at": r.last_hit_at,
            "created_at": r.created_at,
        }
        for r in all_rules
        if is_rule_park_candidate(r, cutoff_park)
    ]
    retire_parked_candidates = [
        {
            "rule_id": r.rule_id,
            "title": r.title,
            "parked_at": r.parked_at,
        }
        for r in all_rules
        if is_parked_rule_retire_candidate(r, cutoff_retire)
    ]

    stale_obs_candidates = [
        {
            "obs_id": o["obs_id"],
            "root_cause_key": o["root_cause_key"],
            "title": o["title"],
            "severity_grade": o["severity_grade"],
            "updated_at": o["updated_at"],
        }
        for o in db.list_mistake_observations(status="observing", limit=500)
        if o.get("severity_grade") in {"yellow_caught", "green_minor"}
        and int(o.get("occurrence_count") or 0) <= 1
        and str(o.get("updated_at") or "")
        and str(o.get("updated_at") or "") < cutoff_obs
    ]

    auto_archived_cards = db.list_stale_zero_help_cards(today, grace_days=stale_card_grace_days)
    auto_archived_paths = {c["doc_path"] for c in auto_archived_cards}

    freshness_map = db.get_knowledge_freshness_map()
    expired_cards = [
        info
        for info in freshness_map.values()
        if info.get("doc_path") not in auto_archived_paths
        and (
            bool(info.get("is_expired"))
            or (
                bool(info.get("valid_until"))
                and str(info.get("valid_until")) < today
                and info.get("freshness_state") not in {"archived", "superseded"}
            )
        )
    ]
    expired_cards.sort(key=lambda item: str(item.get("valid_until") or ""))

    merge_candidates = find_overlapping_rule_pairs(all_rules, threshold=0.7)
    demote_to_card_candidates = find_demote_to_card_candidates(all_rules)
    graduate_to_code_candidates = find_graduate_to_code_candidates(all_rules)
    skill_alerts = _collect_skill_alerts(db, now, stale_skill_days=stale_skill_days)
    open_dissents = db.list_dissent_records(status="open", limit=30)
    proposals = _build_proposals(
        merge_candidates,
        skill_alerts,
        expired_cards,
        open_dissents,
        auto_archived_cards,
        auto_parked_rules=park_candidates,
        auto_retired_parked_rules=retire_parked_candidates,
        demote_to_card_candidates=demote_to_card_candidates,
        graduate_to_code_candidates=graduate_to_code_candidates,
    )

    return {
        "dry_run": True,
        "period_key": period_key,
        "auto_dormant_rules": dormant_candidates,
        "auto_parked_rules": park_candidates,
        "auto_retired_parked_rules": retire_parked_candidates,
        "auto_archived_observations": stale_obs_candidates,
        "auto_archived_cards": auto_archived_cards,
        "expired_cards": expired_cards,
        "merge_candidates": merge_candidates,
        "demote_to_card_candidates": demote_to_card_candidates,
        "graduate_to_code_candidates": graduate_to_code_candidates,
        "skill_alerts": skill_alerts,
        "open_dissents_count": len(open_dissents),
        "proposals": proposals,
        "snapshot": None,
    }


def run_dream_consolidation(
    cfg: FlywheelConfig,
    db: FlywheelDB,
    *,
    run_id: str = "",
    dormant_days: int = 14,
    park_after_days: int | None = None,
    park_retire_days: int | None = None,
    stale_skill_days: int = 21,
    stale_observation_days: int = 30,
    stale_card_grace_days: int = 30,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Friday Dream Consolidation: tiered subtraction, expiry sweep, dissent convergence hints, and weekly ledger.

    Tier 1 (auto-executed, reversible, audit-logged):
      - Auto-dormant `unverified_active` rules older than `dormant_days` with `hit_count == 0`.
      - Auto-retire `parked` rules older than `park_retire_days` (default 14) with no recurrence.
      - Auto-park `verified_active` rules older than `park_after_days` (default 60) with no recurrence
        and no recent hit (enters blind-test isolation).
      - Auto-archive stale zero-help knowledge cards older than `stale_card_grace_days`.
      - Auto-archive low-severity single-occurrence observing mistakes older than `stale_observation_days`.
      - Mark expired knowledge cards (`valid_until < today`) as `needs_recheck`.
      - Persist weekly `flywheel_metrics_snapshots` row.

    Tier 2 (proposed for maintainer confirmation via Feishu/portal decision card, never auto-deleted):
      - Duplicate/overlapping active rules (trigger Jaccard >= 0.7).
      - Single-project rules that should be demoted into project experience/incident cards.
      - Mechanizable rules that can graduate into lint/AST/hook/test enforcement.
      - Stale flywheel-created Skills (`invoke_count == 0` for >= 21 days) or failing Skills (`fail_count >= 3`).
      - Open dissents waiting to converge into conditional rules.

    ``now_utc`` overrides the current time; without it the store's clock decides,
    so a test with an injected clock sees the same "today" as the store does.
    """
    park_days = int(cfg.governance.park_after_days if park_after_days is None else park_after_days)
    retire_days = int(cfg.governance.park_retire_days if park_retire_days is None else park_retire_days)
    now = now_utc or db.now_datetime()
    today = shanghai_today_ymd(now)
    period_key = _shanghai_iso_week_key(now)

    # Tier 1a: Auto-dormant zero-hit stale trial rules
    dormant_rules = db.mark_dormant_stale_rules(days=dormant_days, now_utc=now)

    # Tier 1a2: Auto-retire parked rules that completed blind-test observation with no recurrence
    auto_retired_parked_rules = db.retire_stale_parked_rules(days=retire_days, now_utc=now)

    # Tier 1a3: Auto-park stale verified rules (no recurrence and no recent hit)
    auto_parked_rules = db.park_stale_verified_rules(days=park_days, now_utc=now)

    # Tier 1b1: Auto-archive stale zero-help cards older than grace period
    auto_archived_cards = db.auto_archive_stale_zero_help_cards(today, grace_days=stale_card_grace_days)
    if auto_archived_cards:
        db.append_audit_event(
            entity_type="knowledge_card",
            entity_id=period_key,
            event_type="knowledge_freshness_auto_archived",
            actor="dream",
            summary=f"每周蒸馏自动归档 {len(auto_archived_cards)} 篇超期零助益知识卡片",
            payload={
                "period_key": period_key,
                "auto_archived_cards": [c["doc_path"] for c in auto_archived_cards],
            },
        )

    # Tier 1b2: Sweep expired knowledge cards into needs_recheck
    expired_cards = db.mark_expired_knowledge_cards(today)

    # Tier 1c: Auto-archive stale low-severity single-occurrence observations
    archived_observations = db.archive_stale_low_severity_observations(days=stale_observation_days)

    # Tier 2a: Detect overlapping active rules, single-project demotions, and mechanizable graduations
    all_rules = db.list_rules()
    merge_candidates = find_overlapping_rule_pairs(all_rules, threshold=0.7)
    demote_to_card_candidates = find_demote_to_card_candidates(all_rules)
    graduate_to_code_candidates = find_graduate_to_code_candidates(all_rules)

    # Tier 2b: Anti-Skill-Theater check (stale unused or repeatedly failing skills)
    skill_alerts = _collect_skill_alerts(db, now, stale_skill_days=stale_skill_days)

    # Tier 2c: Open dissents needing convergence
    open_dissents = db.list_dissent_records(status="open", limit=30)

    # Tier 1d: Persist weekly growth ledger snapshot
    live = db.compute_live_growth_metrics(today)
    snapshot = db.save_metrics_snapshot(
        {
            "period_key": period_key,
            "red_count": live["red_count"],
            "yellow_count": live["yellow_count"],
            "green_count": live["green_count"],
            "repeat_mistake_rate": live["repeat_mistake_rate"],
            "self_catch_rate": live["self_catch_rate"],
            "active_rule_count": live["active_rule_count"],
            "dormant_rule_count": live["dormant_rule_count"],
            "open_dissent_count": live["open_dissent_count"],
            "expired_card_count": live["expired_card_count"],
            "stale_skill_count": live["stale_skill_count"],
            "sample_sufficient": live["sample_sufficient"],
        }
    )

    proposals = _build_proposals(
        merge_candidates,
        skill_alerts,
        expired_cards,
        open_dissents,
        auto_archived_cards,
        auto_parked_rules=auto_parked_rules,
        auto_retired_parked_rules=auto_retired_parked_rules,
        demote_to_card_candidates=demote_to_card_candidates,
        graduate_to_code_candidates=graduate_to_code_candidates,
    )

    db.append_audit_event(
        entity_type="dream_consolidation",
        entity_id=run_id or period_key,
        event_type="dream_completed",
        actor="dream",
        summary=(
            f"每周蒸馏完成（{period_key}）：自动休眠 {len(dormant_rules)} 条零命中试运行规则，"
            f"自动停放 {len(auto_parked_rules)} 条、盲测停用 {len(auto_retired_parked_rules)} 条，"
            f"归档 {len(archived_observations)} 条超期低危单次错题，"
            f"自动归档 {len(auto_archived_cards)} 篇超期零助益经验卡，"
            f"标记 {len(expired_cards)} 篇过期经验卡，生成 {len(proposals)} 项精简建议"
        ),
        payload={
            "period_key": period_key,
            "dormant_rules": [d["rule_id"] for d in dormant_rules],
            "auto_parked_rules": [r["rule_id"] for r in auto_parked_rules],
            "auto_retired_parked_rules": [r["rule_id"] for r in auto_retired_parked_rules],
            "archived_observations": [o["obs_id"] for o in archived_observations],
            "auto_archived_cards": [c["doc_path"] for c in auto_archived_cards],
            "expired_cards": [c["doc_path"] for c in expired_cards[:10]],
            "merge_candidates": merge_candidates[:5],
            "demote_to_card_candidates": demote_to_card_candidates[:5],
            "graduate_to_code_candidates": graduate_to_code_candidates[:5],
            "skill_alerts": skill_alerts[:5],
            "open_dissent_count": len(open_dissents),
            "proposals": proposals,
        },
    )

    return {
        "dry_run": False,
        "period_key": period_key,
        "auto_dormant_rules": dormant_rules,
        "auto_parked_rules": auto_parked_rules,
        "auto_retired_parked_rules": auto_retired_parked_rules,
        "auto_archived_observations": archived_observations,
        "auto_archived_cards": auto_archived_cards,
        "expired_cards": expired_cards,
        "merge_candidates": merge_candidates,
        "demote_to_card_candidates": demote_to_card_candidates,
        "graduate_to_code_candidates": graduate_to_code_candidates,
        "skill_alerts": skill_alerts,
        "open_dissents_count": len(open_dissents),
        "proposals": proposals,
        "snapshot": snapshot,
    }


def _row_to_rule_readonly(row: sqlite3.Row) -> RuleRecord:
    keys = set(row.keys())
    return RuleRecord(
        rule_id=row["rule_id"],
        title=row["title"],
        domain=row["domain"],
        projects=json.loads(row["projects_json"]),
        triggers=json.loads(row["triggers_json"]),
        checklist=json.loads(row["checklist_json"]),
        forbidden_routes=json.loads(row["forbidden_routes_json"]),
        applicable_skills=json.loads(row["applicable_skills_json"]),
        source_pointers=json.loads(row["source_pointers_json"]),
        status=RuleStatus(row["status"]),
        version=row["version"],
        origin_session_key=row["origin_session_key"],
        hit_count=row["hit_count"],
        natural_pass_count=row["natural_pass_count"],
        recurrence_count=row["recurrence_count"],
        revalidation_history=json.loads(row["revalidation_history_json"]),
        last_hit_at=row["last_hit_at"] if "last_hit_at" in keys else None,
        dormant_at=row["dormant_at"] if "dormant_at" in keys else None,
        root_cause_key=row["root_cause_key"] if "root_cause_key" in keys else None,
        supersedes_rule_id=row["supersedes_rule_id"] if "supersedes_rule_id" in keys else None,
        effective_from=row["effective_from"] if "effective_from" in keys else None,
        effective_to=row["effective_to"] if "effective_to" in keys else None,
        why=str(row["why"] or "") if "why" in keys else "",
        sunset_condition=str(row["sunset_condition"] or "") if "sunset_condition" in keys else "",
        apply_when=str(row["apply_when"] or "") if "apply_when" in keys else "",
        parked_at=row["parked_at"] if "parked_at" in keys else None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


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
        return [_row_to_rule_readonly(r) for r in rows]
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
    for r in rules:
        actions: list[str] = []
        reasons: list[str] = []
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
        elif r.status == RuleStatus.UNVERIFIED_ACTIVE and int(r.hit_count or 0) == 0 and r.created_at and r.created_at < cutoff_dormant:
            actions.append("suggest_park")
            reasons.append("试运行超过 14 天零命中，建议休眠/停放")
        elif is_parked_rule_retire_candidate(r, cutoff_retire):
            actions.append("suggest_park")
            reasons.append(f"停放观察已满 {retire_days} 天无复发，可自动停用")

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
