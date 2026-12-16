"""Shared leaf primitives, rule_audit split, _TTLCache, and composed DistillQueueService tests."""
from __future__ import annotations

import inspect
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from ai_flywheel.adapters.sessions import SessionAdapter
from ai_flywheel.adapters.transcripts import resolve_project_from_workspace
from ai_flywheel.config import ScanSourceConfig
from ai_flywheel.core import dream, hooks, markdown_utils, privacy, queue_service, rule_audit, triage
from ai_flywheel.core.queue_archive_ingress import ArchiveIngressHandler
from ai_flywheel.core.queue_compaction import QueueContext
from ai_flywheel.core.queue_explicit import ExplicitIngressHandler
from ai_flywheel.core.queue_hand_distilled import HandDistilledPolicy
from ai_flywheel.core.queue_lifecycle import QueueLifecycleHandler
from ai_flywheel.core.queue_reconcile import QueueReconciler
from ai_flywheel.core.queue_service import DistillQueueService
from ai_flywheel.models import CreateRuleRequest, IngressChannel, QueueStatus, SessionRecord, declares_private_page
from ai_flywheel.plugins.wiki_schema import practice_dedup
from ai_flywheel.storage.db.rule_repo import row_to_rule


# ---------------------------------------------------------------- 1. Unified sensitivity primitive


@pytest.mark.parametrize(
    ("fm", "expected"),
    [
        (None, False),
        ({}, False),
        ({"sensitivity": "public"}, False),
        ({"sensitivity": "private_sensitive"}, True),
        ({"sensitivity": "  PRIVATE_SENSITIVE  "}, True),
        ({"contains_credentials": True}, True),
        ({"contains_credentials": False}, False),
        ({"contains_credentials": None}, False),
        ({"contains_credentials": 1}, True),
        ({"contains_credentials": 0}, False),
        ({"contains_credentials": "true"}, True),
        ({"contains_credentials": "YES"}, True),
        ({"contains_credentials": "On"}, True),
        ({"contains_credentials": "1"}, True),
        ({"contains_credentials": "false"}, False),
        ({"contains_credentials": "no"}, False),
    ],
)
def test_is_sensitive_frontmatter_handles_all_shapes(fm: dict[str, Any] | None, expected: bool) -> None:
    assert privacy.is_sensitive_frontmatter(fm) is expected


def test_declares_private_page_uses_canonical_frontmatter_parser() -> None:
    assert declares_private_page("---\ntitle: db\nsensitivity: private_sensitive\n---\n\nbody\n") is True
    assert declares_private_page("\ufeff---\ncontains_credentials: yes\n---\n\nbody\n") is True
    assert declares_private_page("---\ncontains_credentials: '1'\n---\n\nbody\n") is True
    assert declares_private_page("---\ncontains_credentials: false\n---\n\nbody\n") is False
    assert declares_private_page("## body\n\nsensitivity: private_sensitive\n") is False
    assert declares_private_page("") is False
    assert declares_private_page(None) is False


# ---------------------------------------------------------------- 2. Shared markdown/shingle leaf primitives


def test_shared_markdown_shingle_primitives_and_frontmatter_only_reader(tmp_path: Path) -> None:
    card = tmp_path / "secret-card.md"
    card.write_text(
        "\ufeff---\ntitle: 凭据页\nsensitivity: private_sensitive\n---\n\nTOP_SECRET_BODY_TOKEN\n",
        encoding="utf-8",
    )
    fm, has_fm = markdown_utils.read_frontmatter_only(card)
    assert has_fm is True
    assert fm["title"] == "凭据页"
    assert privacy.is_sensitive_frontmatter(fm) is True

    plain = tmp_path / "plain.md"
    plain.write_text("# No frontmatter here\n", encoding="utf-8")
    assert markdown_utils.read_frontmatter_only(plain) == ({}, False)

    # Practice dedup and dream share exact same shingle functions from core.markdown_utils.
    assert practice_dedup.char_shingles is markdown_utils.char_shingles
    assert practice_dedup.jaccard_similarity is markdown_utils.jaccard_similarity
    assert practice_dedup.containment_overlap is markdown_utils.containment_overlap

    s1 = markdown_utils.char_4grams("## 可执行做法\n> 一句话结论：连接池上限过小导致超时 codex:abcde12345")
    s2 = markdown_utils.char_4grams("连接池上限过小导致超时与重试放大")
    j, c = markdown_utils.shingle_jaccard_and_containment(s1, s2)
    assert j == pytest.approx(markdown_utils.jaccard_similarity(s1, s2))
    assert c == pytest.approx(markdown_utils.containment_overlap(s1, s2))
    assert j > 0.0 and c > 0.5


# ---------------------------------------------------------------- 3. Split rule_audit + row_to_rule + dream plan


def test_rule_audit_split_reexports_and_row_to_rule_reuse(make_runtime) -> None:
    rt = make_runtime(copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True)
    created = rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-shared-row",
            title="使用 ruff 与 pre-commit 校验编码",
            projects=["generic"],
            triggers=["ruff", "pre-commit"],
            checklist=["提交前运行 ruff"],
            why="避免编码与格式问题进入主分支",
            apply_when="所有 Python 改动",
            sunset_condition="CI 强制拦截后退场",
        )
    )
    # Re-exports on dream match rule_audit identities
    assert dream.audit_rules_readonly is rule_audit.audit_rules_readonly
    assert dream.audit_rules_report is rule_audit.audit_rules_report
    assert dream.AUDIT_ACTION_LABELS is rule_audit.AUDIT_ACTION_LABELS
    assert dream.load_rules_readonly is rule_audit.load_rules_readonly

    with rt.db.connect() as conn:
        raw_row = conn.execute("SELECT * FROM rules WHERE rule_id = ?", (created.rule_id,)).fetchone()
    assert raw_row is not None
    parsed = row_to_rule(raw_row)
    assert parsed.rule_id == created.rule_id
    assert parsed.why == created.why

    loaded = rule_audit.load_rules_readonly(rt.cfg.db_path)
    assert [r.rule_id for r in loaded] == [created.rule_id]
    report = rule_audit.audit_rules_readonly(rt.cfg, now_utc=datetime.now(timezone.utc))
    assert report["total_rules"] == 1
    assert report["items"][0]["action"] == "graduate_to_code"


# ---------------------------------------------------------------- 4. Unified workspace -> project resolver + _TTLCache


def test_resolve_project_from_workspace_unified_across_layers(tmp_path: Path, make_runtime) -> None:
    rules = [{"project": "alpha-app", "patterns": ["demo-service", "alpha-sdk"]}]
    assert triage.resolve_project_from_workspace is resolve_project_from_workspace
    assert resolve_project_from_workspace(r"D:\work\demo-service\api", rules) == "alpha-app"
    assert resolve_project_from_workspace(r"D:\work\other-repo", rules) == "generic"
    assert resolve_project_from_workspace(r"D:\work\other-repo", rules, fallback="") == ""
    assert (
        resolve_project_from_workspace(
            r"D:\work\other-repo", rules, fallback="generic", use_basename_fallback=True
        )
        == "other-repo"
    )
    assert triage.resolve_workspace_project(r"D:\work\other-repo", rules) == ""

    # SessionAdapter.reconcile_scan_sources uses configured mapping and keeps unknown workspaces as generic
    rt = make_runtime(copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True)
    rt.cfg.sessions.triage.workspace_project_rules = rules
    scan_dir = tmp_path / "scan"
    scan_dir.mkdir()
    matched_jsonl = scan_dir / "rollout-11111111-2222-3333-4444-555555555555.jsonl"
    matched_jsonl.write_text(
        '{"type":"session_meta","payload":{"id":"11111111-2222-3333-4444-555555555555","cwd":"D:/work/demo-service/api"}}\n'
        '{"role":"user","content":"排查接口超时"}\n',
        encoding="utf-8",
    )
    unmatched_jsonl = scan_dir / "rollout-22222222-2222-3333-4444-555555555555.jsonl"
    unmatched_jsonl.write_text(
        '{"type":"session_meta","payload":{"id":"22222222-2222-3333-4444-555555555555","cwd":"D:/TempChat"}}\n'
        '{"role":"user","content":"随便聊聊"}\n',
        encoding="utf-8",
    )
    rt.cfg.sessions.scan_sources = [ScanSourceConfig(client="codex", path=str(scan_dir), glob="*.jsonl")]
    adapter = SessionAdapter(rt.cfg, rt.db)
    adapter.reconcile_scan_sources()

    s_matched = rt.db.get_session("codex:11111111-2222-3333-4444-555555555555")
    s_unmatched = rt.db.get_session("codex:22222222-2222-3333-4444-555555555555")
    assert s_matched is not None and s_matched.project == "alpha-app"
    assert s_unmatched is not None and s_unmatched.project == "generic"


def test_hooks_ttl_cache_bounds_and_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(hooks.time, "monotonic", lambda: now[0])

    cache: hooks._TTLCache[int] = hooks._TTLCache(ttl_seconds=10.0, max_entries=2)
    cache.set("a", 1)
    now[0] = 101.0
    cache.set("b", 2)
    assert cache.live_size() == 2

    # Touching "a" refreshes its recency so "b" is evicted next when capacity is hit.
    now[0] = 102.0
    assert cache.get("a", touch=True) == 1
    now[0] = 103.0
    cache.set("c", 3)
    assert cache.get("b") is None
    assert cache.get("a") == 1
    assert cache.get("c") == 3

    # Atomic update & expiry
    assert cache.update("c", lambda cur: (cur or 0) + 1) == 4
    now[0] = 120.0
    assert cache.live_size() == 0
    assert cache.get("a") is None
    assert cache.pop("c") is None
    assert cache.update("c", lambda cur: 1 if cur is None else cur + 1) == 1


# ---------------------------------------------------------------- 5. De-mixed composed DistillQueueService


def test_distill_queue_service_uses_composition_not_mixins(make_runtime) -> None:
    assert DistillQueueService.__mro__ == (DistillQueueService, object)

    # Zero `# type: ignore[attr-defined]` left across queue_* modules
    queue_dir = Path(inspect.getfile(queue_service)).parent
    for path in sorted(queue_dir.glob("queue_*.py")):
        text = path.read_text(encoding="utf-8")
        assert "type: ignore[attr-defined]" not in text, path.name

    rt = make_runtime(copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True)
    assert isinstance(rt.queue._ctx, QueueContext)
    assert isinstance(rt.queue._hand_distilled, HandDistilledPolicy)
    assert isinstance(rt.queue._explicit, ExplicitIngressHandler)
    assert isinstance(rt.queue._archive, ArchiveIngressHandler)
    assert isinstance(rt.queue._lifecycle, QueueLifecycleHandler)
    assert isinstance(rt.queue._reconciler, QueueReconciler)

    # Collaborators can be instantiated cleanly standalone with explicit dependencies
    ctx = QueueContext(rt.cfg, rt.db, rt.sessions, rt.broker)
    hd = HandDistilledPolicy(ctx)
    explicit = ExplicitIngressHandler(ctx, hd)
    lifecycle = QueueLifecycleHandler(ctx, explicit, hd)
    items = explicit.on_explicit_enqueue(
        client="codex",
        session_id="standalone-1",
        content="[user] 排查问题\n[assistant] 定位根因",
    )
    assert len(items) == 1
    assert "定位根因" in lifecycle.load_queue_item_text(items[0])


def test_explicit_enqueue_force_false_preserves_opt_out_veto(make_runtime) -> None:
    """Regression for Q1_OptOutDominance: force=False must never clear or enqueue an opted-out session."""
    rt = make_runtime(copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True)
    skey = "codex:optout-soft-1"
    rt.queue.on_opt_out(skey, reason="private", actor="mcp")

    # Path 1: (client, session_id) branch without SessionRecord
    soft_by_id = rt.queue.on_explicit_enqueue(
        client="codex",
        session_id="optout-soft-1",
        content="[user] 敏感对话\n[assistant] 不应入队",
        channel=IngressChannel.MCP_EXPLICIT,
        force=False,
    )
    assert soft_by_id == []
    sess_after_id = rt.db.get_session(skey)
    assert sess_after_id is not None and sess_after_id.opt_out is True
    assert rt.db.list_session_queue_items(skey, statuses=[QueueStatus.QUEUED]) == []

    # Path 2: fresh SessionRecord (default opt_out=False) with force=False must still honor DB opt_out
    fresh_rec = SessionRecord(
        session_key=skey,
        client="codex",
        session_id="optout-soft-1",
        title="Fresh record",
        project="generic",
        content="[user] 敏感对话\n[assistant] 仍不应入队",
    )
    soft_by_rec = rt.queue.on_explicit_enqueue(
        fresh_rec,
        channel=IngressChannel.MCP_EXPLICIT,
        force=False,
    )
    assert soft_by_rec == []
    sess_after_rec = rt.db.get_session(skey)
    assert sess_after_rec is not None and sess_after_rec.opt_out is True
    assert rt.db.list_session_queue_items(skey, statuses=[QueueStatus.QUEUED]) == []

    # Path 3: force=True explicitly lifts opt_out and enqueues
    forced = rt.queue.on_explicit_enqueue(
        client="codex",
        session_id="optout-soft-1",
        content="[user] 显式确认可沉淀\n[assistant] 放行入队",
        channel=IngressChannel.MCP_EXPLICIT,
        force=True,
    )
    assert len(forced) == 1
    assert forced[0].status == QueueStatus.QUEUED
    sess_after_force = rt.db.get_session(skey)
    assert sess_after_force is not None and sess_after_force.opt_out is False
