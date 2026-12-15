"""Friday Dream Consolidation & read-only Wiki compaction scanning.

High-order rule audit helpers live in :mod:`ai_flywheel.core.rule_audit` and are
re-exported here so every existing ``from ai_flywheel.core.dream import ...`` path
continues to work unchanged.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.markdown_utils import (
    char_4grams,
    extract_session_keys_from_markdown,
    parse_frontmatter,
    read_frontmatter_only,
    shingle_jaccard_and_containment,
)
from ai_flywheel.core.privacy import is_sensitive_frontmatter
from ai_flywheel.core.rule_audit import (
    AUDIT_ACTION_LABELS,
    _ACTIVE_AUDIT_STATUSES,
    _GRADUATE_SIGNAL_PATTERNS,
    _RULE_TRIPLE_FIELDS,
    _jaccard,
    audit_rules_readonly,
    audit_rules_report,
    find_demote_to_card_candidates,
    find_graduate_to_code_candidates,
    find_overlapping_rule_pairs,
    load_rules_readonly,
)
from ai_flywheel.core.time_utils import shanghai_iso_week_key, shanghai_today_ymd
from ai_flywheel.models import RuleStatus
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.db.asset_repo import classify_skill_health
from ai_flywheel.storage.db.knowledge_repo import is_episodic_practice_card
from ai_flywheel.storage.db.rule_repo import (
    is_parked_rule_retire_candidate,
    is_rule_park_candidate,
)

__all__ = [
    "AUDIT_ACTION_LABELS",
    "MAX_WIKI_COMPACTION_PROPOSALS",
    "_ACTIVE_AUDIT_STATUSES",
    "_GRADUATE_SIGNAL_PATTERNS",
    "_RULE_TRIPLE_FIELDS",
    "_collect_skill_alerts",
    "_jaccard",
    "_plan_dream_actions",
    "_shanghai_iso_week_key",
    "audit_rules_readonly",
    "audit_rules_report",
    "find_demote_to_card_candidates",
    "find_graduate_to_code_candidates",
    "find_overlapping_rule_pairs",
    "load_rules_readonly",
    "preview_dream_consolidation",
    "restore_misarchived_canonical_cards",
    "run_dream_consolidation",
    "scan_wiki_compaction_proposals",
]

#: Hard cap on read-only wiki compaction proposals emitted per dream consolidation run.
MAX_WIKI_COMPACTION_PROPOSALS = 5

_COMPACTION_EXCLUDED_STATUSES = frozenset(
    {"archived", "deprecated", "retired", "superseded", "placeholder", "snapshot", "redirect"}
)


def _resolve_knowledge_root(knowledge_sink: Any) -> Path | None:
    if knowledge_sink is None:
        return None
    if isinstance(knowledge_sink, Path):
        return knowledge_sink
    if isinstance(knowledge_sink, str):
        return Path(knowledge_sink)
    root = getattr(knowledge_sink, "root", None)
    return Path(root) if root is not None else None


def restore_misarchived_canonical_cards(
    db: FlywheelDB,
    knowledge_sink: Any,
    *,
    today_ymd: str | None = None,
    resync_fts: bool = True,
) -> dict[str, Any]:
    """Repair split-brain rows in ``knowledge_card_metrics`` against the live disk Wiki.

    1. Restores ``freshness_state='archived'`` rows whose live disk page is ``status: active``
       and canonical non-practice (topics, entities, comparisons, synthesis, project
       architecture/algorithm/database/config/hub/index pages) back to ``fresh``.
    2. Deletes orphan rows whose relative path no longer exists on disk.
    3. Deletes any ``private_sensitive`` / ``contains_credentials`` rows from
       ``knowledge_card_metrics`` (reading frontmatter only, zero body echo).
    """
    root = _resolve_knowledge_root(knowledge_sink)
    if root is None or not root.is_dir():
        return {
            "restored": [],
            "orphan_removed": [],
            "sensitive_removed": [],
            "restored_count": 0,
            "orphan_removed_count": 0,
            "sensitive_removed_count": 0,
        }
    root_resolved = root.resolve()
    today = today_ymd or shanghai_today_ymd()
    freshness_map = db.get_knowledge_freshness_map()

    restored: list[str] = []
    orphan_removed: list[str] = []
    sensitive_removed: list[str] = []

    for doc_path, info in sorted(freshness_map.items()):
        norm = str(doc_path or "").replace("\\", "/").lstrip("/")
        if not norm:
            orphan_removed.append(doc_path)
            continue
        try:
            target = (root_resolved / norm).resolve()
        except OSError:
            orphan_removed.append(doc_path)
            continue
        if root_resolved not in target.parents or not target.is_file():
            orphan_removed.append(doc_path)
            continue

        fm, _has_fm = read_frontmatter_only(target)
        if is_sensitive_frontmatter(fm):
            sensitive_removed.append(doc_path)
            continue

        if str(info.get("freshness_state") or "") == "archived":
            disk_status = str(fm.get("status") or "").strip().lower()
            page_type = str(fm.get("type") or "").strip().lower()
            if disk_status == "active" and not is_episodic_practice_card(norm, page_type):
                db.update_knowledge_freshness_action(doc_path, "restore", today_ymd=today)
                restored.append(doc_path)

    to_delete = [*orphan_removed, *sensitive_removed]
    if to_delete:
        db.delete_knowledge_card_metrics(to_delete)

    if resync_fts and (restored or to_delete):
        sync_fn = getattr(knowledge_sink, "sync_fts_index", None)
        if callable(sync_fn):
            sync_fn()

    return {
        "restored": restored,
        "orphan_removed": orphan_removed,
        "sensitive_removed": sensitive_removed,
        "restored_count": len(restored),
        "orphan_removed_count": len(orphan_removed),
        "sensitive_removed_count": len(sensitive_removed),
    }


def scan_wiki_compaction_proposals(
    knowledge_sink: Any,
    *,
    max_proposals: int = MAX_WIKI_COMPACTION_PROPOSALS,
) -> list[dict[str, Any]]:
    """Strictly read-only scan for Wiki compaction proposals (capped at ``<= 5`` per run).

    Detects:
      - same-session multi-card clusters (>= 2 active practice cards in one project sharing a session_key);
      - high-overlap near-duplicate practice card pairs (char 4-gram Jaccard >= 0.35 or dual gate >= 0.22/0.40).

    NEVER modifies any Wiki file and NEVER reads bodies of sensitive or config pages.
    """
    cap = max(0, min(int(max_proposals), MAX_WIKI_COMPACTION_PROPOSALS))
    root = _resolve_knowledge_root(knowledge_sink)
    if cap == 0 or root is None or not root.is_dir():
        return []
    root_resolved = root.resolve()

    cards_by_project: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for md in sorted(root_resolved.rglob("*.md")):
        if not md.is_file():
            continue
        rel = md.relative_to(root_resolved).as_posix()
        parts = rel.split("/")
        if any(
            seg.startswith(".")
            or seg.startswith("archive-")
            or seg in {"raw", "raw-原始素材", "项目配置"}
            for seg in parts
        ):
            continue
        if md.name in {"笔记索引.md", "index.md", "index-索引.md"}:
            continue
        fm, has_fm = read_frontmatter_only(md)
        if is_sensitive_frontmatter(fm):
            continue
        status = str(fm.get("status") or "").strip().lower()
        if status and status in _COMPACTION_EXCLUDED_STATUSES:
            continue
        page_type = str(fm.get("type") or "").strip().lower()
        if not is_episodic_practice_card(rel, page_type):
            continue
        try:
            text = md.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        parsed_fm, body = parse_frontmatter(text)
        if has_fm and is_sensitive_frontmatter(parsed_fm):
            continue
        project_key = str(parsed_fm.get("project_id") or "").strip()
        if not project_key:
            for marker in ("实战笔记", "practice"):
                if marker in parts:
                    idx = parts.index(marker)
                    if idx > 0:
                        project_key = parts[idx - 1]
                        break
            if not project_key:
                project_key = parts[0] if len(parts) > 1 else "_default"
        session_keys = extract_session_keys_from_markdown(parsed_fm, body)
        title = str(parsed_fm.get("title") or md.stem).strip()
        desc = str(parsed_fm.get("description") or "").strip()
        cards_by_project[project_key].append(
            {
                "path": rel,
                "title": title,
                "project": project_key,
                "sessions": session_keys,
                "sh4": char_4grams(f"{title}\n{desc}\n{body}"),
            }
        )

    cluster_proposals: list[tuple[int, dict[str, Any]]] = []
    clustered_pairs: set[tuple[str, str]] = set()
    for project_key, cards in sorted(cards_by_project.items()):
        by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for card in cards:
            for sk in card["sessions"]:
                by_session[sk].append(card)
        for sk, group in sorted(by_session.items()):
            if len(group) < 2:
                continue
            paths = sorted({c["path"] for c in group})
            if len(paths) < 2:
                continue
            for i in range(len(paths)):
                for j in range(i + 1, len(paths)):
                    clustered_pairs.add((paths[i], paths[j]))
            cluster_proposals.append(
                (
                    len(paths),
                    {
                        "kind": "same_session_cluster",
                        "project": project_key,
                        "session_key": sk,
                        "paths": paths,
                        "card_count": len(paths),
                        "summary": (
                            f"项目 `{project_key}` 同会话 `{sk}` 存在 {len(paths)} 篇经验卡，建议人工复核合并为单卡"
                        ),
                    },
                )
            )

    pair_proposals: list[tuple[float, dict[str, Any]]] = []
    for project_key, cards in sorted(cards_by_project.items()):
        n = len(cards)
        for i in range(n):
            ca = cards[i]
            for j in range(i + 1, n):
                cb = cards[j]
                pair_key = tuple(sorted((ca["path"], cb["path"])))
                if pair_key in clustered_pairs:
                    continue
                j4, c4 = shingle_jaccard_and_containment(ca["sh4"], cb["sh4"])
                if j4 >= 0.35 or (j4 >= 0.22 and c4 >= 0.40):
                    pair_proposals.append(
                        (
                            j4,
                            {
                                "kind": "near_duplicate_pair",
                                "project": project_key,
                                "paths": [pair_key[0], pair_key[1]],
                                "jaccard_4gram": round(j4, 4),
                                "containment_4gram": round(c4, 4),
                                "summary": (
                                    f"项目 `{project_key}` 存在高重合经验卡候选"
                                    f"（4-gram Jaccard={j4:.2f}，containment={c4:.2f}），建议人工收敛："
                                    f"`{pair_key[0]}` ↔ `{pair_key[1]}`"
                                ),
                            },
                        )
                    )

    cluster_proposals.sort(key=lambda item: (-item[0], item[1]["project"], item[1]["session_key"]))
    pair_proposals.sort(key=lambda item: (-item[0], item[1]["project"], item[1]["paths"]))
    combined = [item[1] for item in cluster_proposals] + [item[1] for item in pair_proposals]
    return combined[:cap]


def _shanghai_iso_week_key(now_utc: datetime | None = None) -> str:
    """The ISO week of the Shanghai date; the weekly distillation key."""
    return shanghai_iso_week_key(now_utc)


def _preview_skill_health_sync(
    db: FlywheelDB, now: datetime, stale_days: int
) -> dict[str, list[str]]:
    """Read-only twin of ``sync_skill_health_states``: what the pass would move, without writing."""
    cutoff = (now - timedelta(days=stale_days)).isoformat()
    moved: dict[str, list[str]] = {
        "marked_stale": [],
        "marked_external": [],
        "restored_active": [],
    }
    list_key = {"stale": "marked_stale", "external": "marked_external", "active": "restored_active"}
    for sk in db.list_skill_assets():
        name = str(sk.get("skill_name") or "")
        if not name:
            continue
        current = str(sk.get("health_state") or "active")
        target = classify_skill_health(
            origin=str(sk.get("origin") or "manual"),
            source_dir=str(sk.get("source_dir") or ""),
            invoke_count=int(sk.get("invoke_count") or 0),
            fail_count=int(sk.get("fail_count") or 0),
            health_state=current,
            created_at=str(sk.get("created_at") or ""),
            cutoff_iso=cutoff,
        )
        if target != current and target in list_key:
            moved[list_key[target]].append(name)
    return {key: sorted(names) for key, names in moved.items()}


def _preview_dissents_closeable(db: FlywheelDB) -> list[dict[str, Any]]:
    """The open rule dissents the close pass would dismiss, without writing."""
    rules_by_id = {r.rule_id: r for r in db.list_rules()}
    closable: list[dict[str, Any]] = []
    for dissent in db.list_dissent_records(status="open", limit=5000):
        if str(dissent.get("target_type") or "") != "rule":
            continue
        rule = rules_by_id.get(str(dissent.get("target_id") or ""))
        if rule is not None and rule.status == RuleStatus.RETIRED:
            closable.append(dissent)
    return closable


def _collect_skill_alerts(
    db: FlywheelDB,
    now: datetime,
    stale_skill_days: int = 21,
) -> list[dict[str, Any]]:
    cutoff_skill = (now - timedelta(days=stale_skill_days)).isoformat()
    skill_alerts: list[dict[str, Any]] = []
    for sk in db.list_skill_assets():
        if str(sk.get("health_state") or "active") == "retired":
            continue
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
    wiki_compaction_proposals: list[dict[str, Any]] | None = None,
) -> list[str]:
    proposals: list[str] = []
    if auto_parked_rules:
        proposals.append(
            f"规则自动停放观察：已停放 {len(auto_parked_rules)} 条长期无复发且无近期命中的已生效规则"
        )
    if auto_retired_parked_rules:
        proposals.append(
            f"规则盲测通过自动停用：已停用 {len(auto_retired_parked_rules)} 条停放期满无复发的规则"
        )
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
        proposals.append(
            f"经验卡复核提醒：共 {len(expired_cards)} 篇经验卡已超过有效复核期，建议核实或归档"
        )
    for comp in (wiki_compaction_proposals or [])[:MAX_WIKI_COMPACTION_PROPOSALS]:
        proposals.append(f"Wiki 收敛建议：{comp['summary']}")
    if open_dissents:
        proposals.append(
            f"分歧收敛提醒：当前有 {len(open_dissents)} 条未处理分歧/反例，建议吸收为带条件的规则"
        )
    return proposals


def _select_tier1_preview(
    db: FlywheelDB,
    *,
    now: datetime,
    today: str,
    dormant_days: int,
    park_days: int,
    retire_days: int,
    skill_days: int,
    obs_days: int,
    stale_card_grace_days: int,
) -> dict[str, Any]:
    """Read-only Tier 1 prediction (zero DB writes)."""
    cutoff_dormant = (now - timedelta(days=dormant_days)).isoformat()
    cutoff_park = (now - timedelta(days=park_days)).isoformat()
    cutoff_retire = (now - timedelta(days=retire_days)).isoformat()
    cutoff_obs = (now - timedelta(days=obs_days)).isoformat()

    all_rules = db.list_rules()
    dormant_rules = [
        {"rule_id": r.rule_id, "title": r.title, "created_at": r.created_at}
        for r in all_rules
        if r.status == RuleStatus.UNVERIFIED_ACTIVE
        and int(r.hit_count or 0) == 0
        and r.created_at
        and r.created_at < cutoff_dormant
    ]
    auto_parked_rules = [
        {
            "rule_id": r.rule_id,
            "title": r.title,
            "last_hit_at": r.last_hit_at,
            "created_at": r.created_at,
        }
        for r in all_rules
        if is_rule_park_candidate(r, cutoff_park)
    ]
    auto_retired_parked_rules = [
        {"rule_id": r.rule_id, "title": r.title, "parked_at": r.parked_at}
        for r in all_rules
        if is_parked_rule_retire_candidate(r, cutoff_retire)
    ]
    archived_observations = [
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

    skill_health_sync = _preview_skill_health_sync(db, now, skill_days)
    # The run closes these first, so the convergence hints must not count them.
    closed_dissents = _preview_dissents_closeable(db)
    closed_ids = {d["dissent_id"] for d in closed_dissents}
    open_dissents = [
        d
        for d in db.list_dissent_records(status="open", limit=30)
        if d["dissent_id"] not in closed_ids
    ]
    return {
        "all_rules": all_rules,
        "dormant_rules": dormant_rules,
        "auto_parked_rules": auto_parked_rules,
        "auto_retired_parked_rules": auto_retired_parked_rules,
        "archived_observations": archived_observations,
        "auto_archived_cards": auto_archived_cards,
        "expired_cards": expired_cards,
        "skill_health_sync": skill_health_sync,
        "closed_dissents": closed_dissents,
        "open_dissents": open_dissents,
    }


def _execute_tier1(
    db: FlywheelDB,
    *,
    now: datetime,
    today: str,
    period_key: str,
    dormant_days: int,
    park_days: int,
    retire_days: int,
    skill_days: int,
    obs_days: int,
    stale_card_grace_days: int,
) -> dict[str, Any]:
    """Execute reversible, audit-logged Tier 1 consolidation mutations."""
    dormant_rules = db.mark_dormant_stale_rules(days=dormant_days, now_utc=now)
    auto_retired_parked_rules = db.retire_stale_parked_rules(days=retire_days, now_utc=now)
    auto_parked_rules = db.park_stale_verified_rules(days=park_days, now_utc=now)

    auto_archived_cards = db.auto_archive_stale_zero_help_cards(
        today, grace_days=stale_card_grace_days
    )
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

    expired_cards = db.mark_expired_knowledge_cards(today)
    archived_observations = db.archive_stale_low_severity_observations(days=obs_days, now_utc=now)
    skill_health_sync = db.sync_skill_health_states(stale_days=skill_days, now_utc=now)
    closed_dissents = db.close_dissents_for_retired_rules(actor="dream")
    all_rules = db.list_rules()
    open_dissents = db.list_dissent_records(status="open", limit=30)
    return {
        "all_rules": all_rules,
        "dormant_rules": dormant_rules,
        "auto_parked_rules": auto_parked_rules,
        "auto_retired_parked_rules": auto_retired_parked_rules,
        "archived_observations": archived_observations,
        "auto_archived_cards": auto_archived_cards,
        "expired_cards": expired_cards,
        "skill_health_sync": skill_health_sync,
        "closed_dissents": closed_dissents,
        "open_dissents": open_dissents,
    }


def _plan_dream_actions(
    cfg: FlywheelConfig,
    db: FlywheelDB,
    *,
    execute: bool,
    run_id: str = "",
    dormant_days: int = 14,
    park_after_days: int | None = None,
    park_retire_days: int | None = None,
    stale_skill_days: int | None = None,
    stale_observation_days: int | None = None,
    stale_card_grace_days: int = 30,
    now_utc: datetime | None = None,
    knowledge_sink: Any = None,
) -> dict[str, Any]:
    """Single source of truth for Friday Dream Tier 1–3 selection, proposals, and reporting."""
    park_days = int(cfg.governance.park_after_days if park_after_days is None else park_after_days)
    retire_days = int(
        cfg.governance.park_retire_days if park_retire_days is None else park_retire_days
    )
    skill_days = int(
        cfg.governance.stale_skill_days if stale_skill_days is None else stale_skill_days
    )
    obs_days = int(
        cfg.governance.stale_observation_days
        if stale_observation_days is None
        else stale_observation_days
    )
    now = now_utc or db.now_datetime()
    today = shanghai_today_ymd(now)
    period_key = _shanghai_iso_week_key(now)

    # Tier 1: auto-executed reversible mutations (or zero-write preview)
    if execute:
        tier1 = _execute_tier1(
            db,
            now=now,
            today=today,
            period_key=period_key,
            dormant_days=dormant_days,
            park_days=park_days,
            retire_days=retire_days,
            skill_days=skill_days,
            obs_days=obs_days,
            stale_card_grace_days=stale_card_grace_days,
        )
    else:
        tier1 = _select_tier1_preview(
            db,
            now=now,
            today=today,
            dormant_days=dormant_days,
            park_days=park_days,
            retire_days=retire_days,
            skill_days=skill_days,
            obs_days=obs_days,
            stale_card_grace_days=stale_card_grace_days,
        )

    all_rules = tier1["all_rules"]
    dormant_rules = tier1["dormant_rules"]
    auto_parked_rules = tier1["auto_parked_rules"]
    auto_retired_parked_rules = tier1["auto_retired_parked_rules"]
    archived_observations = tier1["archived_observations"]
    auto_archived_cards = tier1["auto_archived_cards"]
    expired_cards = tier1["expired_cards"]
    skill_health_sync = tier1["skill_health_sync"]
    closed_dissents = tier1["closed_dissents"]
    open_dissents = tier1["open_dissents"]

    # Tier 2: overlapping rules, demotion/graduation hints, skill alerts, Wiki compaction proposals
    merge_candidates = find_overlapping_rule_pairs(all_rules, threshold=0.7)
    demote_to_card_candidates = find_demote_to_card_candidates(all_rules)
    graduate_to_code_candidates = find_graduate_to_code_candidates(all_rules)
    skill_alerts = _collect_skill_alerts(db, now, stale_skill_days=skill_days)
    wiki_compaction_proposals = (
        scan_wiki_compaction_proposals(knowledge_sink, max_proposals=MAX_WIKI_COMPACTION_PROPOSALS)
        if knowledge_sink is not None
        else []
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
        wiki_compaction_proposals=wiki_compaction_proposals,
    )

    # Tier 3 / Ledger: weekly snapshot + completion audit (execution only)
    snapshot: dict[str, Any] | None = None
    if execute:
        live = db.compute_live_growth_metrics(today, stale_skill_days=skill_days)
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
        db.append_audit_event(
            entity_type="dream_consolidation",
            entity_id=run_id or period_key,
            event_type="dream_completed",
            actor="dream",
            summary=(
                f"每周蒸馏完成（{period_key}）：自动休眠 {len(dormant_rules)} 条零命中试运行规则，"
                f"自动停放 {len(auto_parked_rules)} 条、盲测停用 {len(auto_retired_parked_rules)} 条，"
                f"归档 {len(archived_observations)} 条超期低危单次错题，"
                f"更新 Skill 健康态 {sum(len(v) for v in skill_health_sync.values())} 个，"
                f"联动结案 {len(closed_dissents)} 条停用规则分歧，"
                f"自动归档 {len(auto_archived_cards)} 篇超期零助益经验卡，"
                f"标记 {len(expired_cards)} 篇过期经验卡，生成 {len(proposals)} 项精简建议"
            ),
            payload={
                "period_key": period_key,
                "dormant_rules": [d["rule_id"] for d in dormant_rules],
                "auto_parked_rules": [r["rule_id"] for r in auto_parked_rules],
                "auto_retired_parked_rules": [r["rule_id"] for r in auto_retired_parked_rules],
                "archived_observations": [o["obs_id"] for o in archived_observations],
                "skill_health_sync": skill_health_sync,
                "closed_dissents": [d["dissent_id"] for d in closed_dissents],
                "auto_archived_cards": [c["doc_path"] for c in auto_archived_cards],
                "expired_cards": [c["doc_path"] for c in expired_cards[:10]],
                "merge_candidates": merge_candidates[:5],
                "demote_to_card_candidates": demote_to_card_candidates[:5],
                "graduate_to_code_candidates": graduate_to_code_candidates[:5],
                "skill_alerts": skill_alerts[:5],
                "open_dissent_count": len(open_dissents),
                "wiki_compaction_proposals": wiki_compaction_proposals,
                "proposals": proposals,
            },
        )

    return {
        "dry_run": not execute,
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
        "skill_health_sync": skill_health_sync,
        "closed_dissents": closed_dissents,
        "open_dissents_count": len(open_dissents),
        "wiki_compaction_proposals": wiki_compaction_proposals,
        "proposals": proposals,
        "snapshot": snapshot,
    }


def preview_dream_consolidation(
    cfg: FlywheelConfig,
    db: FlywheelDB,
    *,
    dormant_days: int = 14,
    park_after_days: int | None = None,
    park_retire_days: int | None = None,
    stale_skill_days: int | None = None,
    stale_observation_days: int | None = None,
    stale_card_grace_days: int = 30,
    now_utc: datetime | None = None,
    knowledge_sink: Any = None,
) -> dict[str, Any]:
    """Read-only preview of Friday Dream Consolidation with zero database writes."""
    return _plan_dream_actions(
        cfg,
        db,
        execute=False,
        dormant_days=dormant_days,
        park_after_days=park_after_days,
        park_retire_days=park_retire_days,
        stale_skill_days=stale_skill_days,
        stale_observation_days=stale_observation_days,
        stale_card_grace_days=stale_card_grace_days,
        now_utc=now_utc,
        knowledge_sink=knowledge_sink,
    )


def run_dream_consolidation(
    cfg: FlywheelConfig,
    db: FlywheelDB,
    *,
    run_id: str = "",
    dormant_days: int = 14,
    park_after_days: int | None = None,
    park_retire_days: int | None = None,
    stale_skill_days: int | None = None,
    stale_observation_days: int | None = None,
    stale_card_grace_days: int = 30,
    now_utc: datetime | None = None,
    knowledge_sink: Any = None,
) -> dict[str, Any]:
    """Friday Dream Consolidation: tiered subtraction, expiry sweep, dissent convergence hints, and weekly ledger.

    Tier 1 (auto-executed, reversible, audit-logged):
      - Auto-dormant `unverified_active` rules older than `dormant_days` with `hit_count == 0`.
      - Auto-retire `parked` rules older than `park_retire_days` (default 14) with no recurrence.
      - Auto-park `verified_active` rules older than `park_after_days` (default 60) with no recurrence
        and no recent hit (enters blind-test isolation).
      - Auto-archive stale zero-help knowledge cards older than `stale_card_grace_days`.
      - Auto-archive low-severity single-occurrence observing mistakes older than `stale_observation_days`.
      - Re-derive Skill health states (`stale` / `external` / `active`) from the usage ledger.
      - Close the open dissents of already-retired rules.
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
    return _plan_dream_actions(
        cfg,
        db,
        execute=True,
        run_id=run_id,
        dormant_days=dormant_days,
        park_after_days=park_after_days,
        park_retire_days=park_retire_days,
        stale_skill_days=stale_skill_days,
        stale_observation_days=stale_observation_days,
        stale_card_grace_days=stale_card_grace_days,
        now_utc=now_utc,
        knowledge_sink=knowledge_sink,
    )
