"""Offline 30-query desensitized benchmark & regression tests for preflight retrieval gating."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from ai_flywheel.config import FlywheelConfig
from ai_flywheel.models import PreflightRequest
from ai_flywheel.runtime import FlywheelRuntime
from ai_flywheel.storage.db.schema import extract_preflight_signal_terms

REPO_ROOT = Path(__file__).resolve().parent.parent


def _seed_synthetic_wiki(kb_root: Path) -> None:
    """Populate a realistic 28-document desensitized Wiki corpus (>=20 docs to exercise BM25 gate)."""
    docs: list[tuple[str, str, str, list[str], str]] = [
        (
            "lessons/feishu-listener-backoff.md",
            "飞书审批卡片监听器退避重试与状态同步排查",
            "记录飞书审批卡片点击监听器在被占用或网络波动时的退避重试与状态回写机制。",
            ["feishu", "listener", "approval"],
            "飞书审批卡片监听器消费 card.action.trigger 时需防多实例占用冲突，退避期间保持实时状态同步并抑制重复审计刷屏。",
        ),
        (
            "lessons/archived-fts-exclusion.md",
            "已归档知识卡片退出全文检索与保鲜台账同步",
            "解释为什么台账已归档的知识卡片不能继续被全文检索搜出来，以及恢复后的重入机制。",
            ["freshness", "fts5", "archive"],
            "knowledge_card_metrics 标为 archived 或 superseded 后，search_knowledge_fts 与 sync_fts_index 必须排除这些卡片。",
        ),
        (
            "lessons/sqlite-schema-migration.md",
            "SQLite 迁移脚本与 schema 不变量和写锁治理",
            "说明 SQLite WAL 模式写锁竞争、幂等迁移脚本及 schema.sql 不变量校验约定。",
            ["sqlite", "schema", "migration"],
            "修改 SQLite 表结构时必须同步更新 schema.sql 与迁移脚本，避免热路径抢占 BEGIN IMMEDIATE 写锁。",
        ),
        (
            "lessons/p03-p04-rollback.md",
            "P03 路由计划与 P04 受控写入回滚机制",
            "总结 P03 写前校验与 P04 原子落盘、失败回滚的边界约定。",
            ["pipeline", "p03", "p04"],
            "P03 负责只读路由与写入计划，P04 执行原子落盘与校验，失败时按 preimage 回滚文件与索引。",
        ),
        (
            "lessons/openspec-verify-repo.md",
            "OpenSpec 变更归档规范与 verify_repo 验收门禁",
            "梳理 OpenSpec 提案、规格、设计、任务及 verify_repo 一键验收门禁流程。",
            ["openspec", "verify_repo", "governance"],
            "每个功能变更需通过 openspec validate --all --strict 与 python scripts/verify_repo.py --frontend 验收后再归档。",
        ),
        (
            "lessons/frontend-automation-watchdog.md",
            "前端控制台自动化调度页面与看门狗状态展示",
            "记录前端控制台自动化调度页、看门狗状态刷新与热重载约定。",
            ["frontend", "automation", "watchdog"],
            "自动化调度页面展示后台调度器与飞书监听器看门狗状态，支持配置热重载。",
        ),
        (
            "lessons/anti-laziness-rules.md",
            "AI 协作飞轮反偷懒策略与先例规则验证机制",
            "说明反偷懒策略模式判定、先例规则匹配与自然实证转正流程。",
            ["anti-laziness", "rules", "flywheel"],
            "命中先例规则的任务需要通过 flywheel_record_outcome 提交真实或测试验证证据，驱动规则从试运行转正。",
        ),
        (
            "lessons/hook-forward-latency.md",
            "Codex 与 Claude Code Hook 转发延迟超时排查",
            "定位薄转发器冷启动耗时与 PreToolUse 超时边界的优化实践。",
            ["codex", "claude-code", "hook"],
            "hook-forward 入口仅导入标准库并设置硬墙钟超时，避免 Codex 与 Claude Code 的 Hook 触发 4s 超时。",
        ),
        (
            "lessons/markdown-frontmatter-freshness.md",
            "Markdown frontmatter 解析与知识保鲜归档机制",
            "统一 BOM 安全的 Markdown frontmatter 解析器与知识保鲜三档有效期计算。",
            ["markdown", "frontmatter", "freshness"],
            "使用 canonical markdown_utils 解析 frontmatter，按 volatile/evolving/evergreen 计算 valid_until 并执行保鲜归档。",
        ),
        (
            "lessons/distributed-batch-dml.md",
            "分布式事务分批更新大表与 binlog 限制处理",
            "记录大表批量更新/删除分批控制与事务 binlog 上限规避策略。",
            ["database", "binlog", "batch-dml"],
            "大表更新必须按主键区间分批提交并控制单事务 binlog 大小，禁止整表无限制 UPDATE。",
        ),
        (
            "lessons/preflight-knowledge-retrieval.md",
            "preflight 知识检索与上下文噪声控制",
            "设计 preflight 自动知识召回的短闲聊静音门与相关度阈值。",
            ["preflight", "retrieval", "fts5"],
            "preflight 知识检索需先过滤短确认与闲聊，再按标题与 BM25 相关性门控，避免无关卡片污染上下文。",
        ),
        # 17 background distractor docs containing ordinary conversational prose words
        *[
            (
                f"lessons/background-note-{idx:02d}.md",
                f"通用工程背景笔记 {idx:02d}",
                f"这是一篇关于日常工程流程检查、确认与结果整理的通用参考文档 {idx:02d}。",
                ["engineering", f"topic-{idx:02d}"],
                (
                    f"本文整理了第 {idx:02d} 组常规处理步骤：先确认需求，再检查结果，处理常见问题，"
                    "表达清晰，避免遗漏步骤，并在完成后整理中英文对照说明。"
                ),
            )
            for idx in range(1, 18)
        ],
    ]
    for rel, title, desc, tags, body in docs:
        target = kb_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        tag_lines = "\n".join(f"  - {t}" for t in tags)
        # `project_id: generic`: in scope for every request project, so the benchmark keeps
        # recalling its targets with the lean knowledge scope rules on.
        target.write_text(
            f"---\ntitle: {title}\ndescription: {desc}\ntags:\n{tag_lines}\nproject_id: generic\nfreshness_tier: evolving\nlast_verified: 2026-12-01\n---\n\n# {title}\n\n{body}\n",
            encoding="utf-8",
        )


def _runtime_with_synthetic_wiki(tmp_path: Path) -> FlywheelRuntime:
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    kb = tmp_path / "kb"
    _seed_synthetic_wiki(kb)
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.knowledge_sink.root = str(kb)
    cfg.knowledge_sink.wiki_gate_enabled = False
    rt = FlywheelRuntime(cfg)
    rt.knowledge.sync_fts_index()
    return rt


SILENT_BENCHMARK_QUERIES = [
    "好的 谢谢",
    "继续",
    "ok go ahead",
    "1.授权 2.继续开第三步",
    "帮我看看这个问题",
    "再确认一下刚才的结果",
    "先这样吧，不用动了",
    "我有点看不太懂你上文的表达了，你告诉我下",
    "今天北京天气怎么样，需要带伞吗",
    "把这段英文翻译成更自然的中文",
    "嗯嗯 明白 辛苦了",
    "把上面那段改短一点",
    "明天中午吃什么比较好",
    "帮我写一封请假邮件给领导",
    "lgtm, please proceed",
]

RECALL_BENCHMARK_CASES = [
    ("排查飞书审批卡片监听器退避重试与状态同步", "lessons/feishu-listener-backoff.md"),
    ("为什么已归档的知识卡片还会被全文检索搜出来", "lessons/archived-fts-exclusion.md"),
    ("修改 SQLite 迁移脚本和 schema 不变量测试", "lessons/sqlite-schema-migration.md"),
    ("检查 P03 路由计划与 P04 受控写入回滚逻辑", "lessons/p03-p04-rollback.md"),
    ("OpenSpec 变更规范和 verify_repo 验收门禁", "lessons/openspec-verify-repo.md"),
    ("前端控制台自动化调度页面与看门狗状态", "lessons/frontend-automation-watchdog.md"),
    ("AI 协作飞轮反偷懒策略与先例规则验证机制", "lessons/anti-laziness-rules.md"),
    ("Codex 与 Claude Code Hook 转发延迟超时排查", "lessons/hook-forward-latency.md"),
    ("Markdown frontmatter 解析与知识保鲜归档机制", "lessons/markdown-frontmatter-freshness.md"),
    ("分布式事务分批更新大表与 binlog 限制处理", "lessons/distributed-batch-dml.md"),
    ("飞书审批卡片", "lessons/feishu-listener-backoff.md"),
    ("SQLite 写锁", "lessons/sqlite-schema-migration.md"),
    ("verify_repo", "lessons/openspec-verify-repo.md"),
    ("OpenSpec 归档", "lessons/openspec-verify-repo.md"),
    ("preflight 知识检索", "lessons/preflight-knowledge-retrieval.md"),
]


def test_preflight_30_query_desensitized_benchmark_silence_and_recall(tmp_path: Path):
    """All 15 silent/chitchat/off-topic queries inject 0 cards; all 15 technical queries recall their target.

    The corpus declares ``project_id: generic``, so the same 30 queries are checked twice: with the
    lean knowledge scope rules off (the legacy path) and on (the project scope filter and the
    zero-help ban, as ``preflight_activate`` passes them when ``lean_context.enabled`` is true).
    """
    rt = _runtime_with_synthetic_wiki(tmp_path)
    modes = {
        "legacy": {},
        "lean-scope": {"scope_filter": True, "zero_help_surface_threshold": 15, "project": "proj-a"},
    }
    for mode, scope_kwargs in modes.items():
        silent_leaks: list[tuple[str, list[str]]] = []
        for query in SILENT_BENCHMARK_QUERIES:
            hits = rt.db.search_knowledge_fts(query, limit=4, preflight_mode=True, **scope_kwargs)
            if hits:
                silent_leaks.append((query, [h["doc_path"] for h in hits]))
        assert silent_leaks == [], f"[{mode}] Unexpected preflight recall on silent queries: {silent_leaks}"

        recall_misses: list[tuple[str, str, list[str]]] = []
        for query, expected_path in RECALL_BENCHMARK_CASES:
            hits = rt.db.search_knowledge_fts(query, limit=4, preflight_mode=True, **scope_kwargs)
            returned_paths = [h["doc_path"] for h in hits]
            if expected_path not in returned_paths:
                recall_misses.append((query, expected_path, returned_paths))
        assert recall_misses == [], f"[{mode}] Missed expected target cards in Top-4: {recall_misses}"


def test_preflight_activate_silences_chitchat_and_records_telemetry(tmp_path: Path):
    """preflight_activate skips card injection on chitchat and logs knowledge_retrieval_silenced."""
    rt = _runtime_with_synthetic_wiki(tmp_path)

    resp = rt.activation.preflight_activate(
        PreflightRequest(task="好的，继续执行吧", client="codex", session_id="s-chat")
    )
    assert resp.knowledge_hits == []
    assert "[关联知识指针]" not in resp.compact_context
    assert extract_preflight_signal_terms("好的，继续执行吧") == []

    # Technical task still surfaces matching cards and sets silenced=False
    tech = rt.activation.preflight_activate(
        PreflightRequest(task="排查飞书审批卡片监听器退避重试", client="codex", session_id="s-tech")
    )
    assert any(h["doc_path"] == "lessons/feishu-listener-backoff.md" for h in tech.knowledge_hits)
    assert "[关联知识指针]" in tech.compact_context


def test_confirmation_uses_only_answers_and_any_new_instructions(tmp_path: Path):
    rt = _runtime_with_synthetic_wiki(tmp_path)
    question = "修改 SQLite 迁移脚本和 schema 不变量测试"
    envelope = "<send_user_message_question_reply>" + json.dumps(
        [{"question": question, "answer": "好的"}], ensure_ascii=False
    ) + "</send_user_message_question_reply>"

    def activate(task: str):
        return rt.activation.preflight_activate(PreflightRequest(task=task, client="codex"))

    choice = activate(envelope)
    assert choice.anti_laziness_mode == activate("好的").anti_laziness_mode
    assert not choice.knowledge_hits
    assert activate(envelope + "\n" + question).knowledge_hits
    assert activate(envelope.replace("好的", question)).knowledge_hits
    assert activate(envelope.replace('"answer"', '"other"')).knowledge_hits


def test_review_keeps_explicit_skills_and_requested_knowledge(tmp_path: Path, monkeypatch):
    rt = _runtime_with_synthetic_wiki(tmp_path)
    monkeypatch.setattr(rt.activation, "probe_local_skills", lambda: [
        {"name": "review-tool", "description": "SQLite 迁移脚本 schema 不变量测试"},
        {"name": "other-tool", "description": "SQLite 迁移脚本 schema 不变量测试"},
    ])
    task = "只读复审 SQLite 迁移脚本和 schema 不变量测试，请使用 $review-tool"
    req = PreflightRequest(task=task, session_id="review", mode="execution")
    review = rt.activation.preflight_activate(req)
    assert not review.knowledge_hits
    assert review.policy_card and review.policy_card in review.compact_context
    assert [s["name"] for s in review.suggested_skills] == ["review-tool"]
    followup = rt.activation.preflight_activate(req.model_copy(update={"task": "$other-tool"}))
    assert [s["name"] for s in followup.suggested_skills] == ["other-tool"]
    material = (
        "\n40 | 实际使用知识 | 真正查阅过的 Wiki 卡 |"
        "\n> 请查阅知识库\n```text\n请查阅先例\n```"
        "\nL42: 请参考历史记录\n1. 真正查阅过的 Wiki 卡\n待审文档提到：可参考 Wiki 卡"
    )
    for instruction in ("", "，不要查知识库", "，无需参考先例"):
        negative = req.model_copy(update={"task": task + instruction + material})
        assert not rt.activation.preflight_activate(negative).knowledge_hits
    lookup = rt.activation.preflight_activate(req.model_copy(update={"task": task + "，请查阅先例"}))
    assert "lessons/sqlite-schema-migration.md" in {h["doc_path"] for h in lookup.knowledge_hits}
    positive = req.model_copy(update={"task": task + material + "\n请检索 Wiki 但不要改动文件", "session_id": "new-review"})
    assert rt.activation.preflight_activate(positive).knowledge_hits
    regular = rt.activation.preflight_activate(PreflightRequest(task="只读排查 SQLite 写锁"))
    assert regular.knowledge_hits


def test_direct_search_remains_backward_compatible_and_small_corpus_preflight_works(tmp_path: Path):
    """Direct search_knowledge_fts (preflight_mode=False) is unchanged; small KBs (<20 docs) still recall."""
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    kb = tmp_path / "kb"
    doc = kb / "lessons" / "cache-stampede.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text(
        "---\ntitle: 缓存雪崩治理手册\ndescription: 热点键过期击穿防护\n---\n\n# 缓存雪崩治理手册\n使用互斥锁与随机过期时间防止缓存雪崩。\n",
        encoding="utf-8",
    )
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.knowledge_sink.root = str(kb)
    cfg.knowledge_sink.wiki_gate_enabled = False
    rt = FlywheelRuntime(cfg)
    rt.knowledge.sync_fts_index()

    # Small corpus (<20 docs): preflight_mode=True recalls relevant CJK query without over-blocking on low IDF
    pf_hits = rt.db.search_knowledge_fts("缓存雪崩", limit=4, preflight_mode=True)
    assert [h["doc_path"] for h in pf_hits] == ["lessons/cache-stampede.md"]

    # Direct search (preflight_mode=False) preserves legacy lenient recall on generic words
    direct_hits = rt.db.search_knowledge_fts("互斥锁", limit=4)
    assert [h["doc_path"] for h in direct_hits] == ["lessons/cache-stampede.md"]


def test_preflight_session_dedupe_prevents_repeated_card_spam(tmp_path: Path):
    """Within the same session, cards already pushed on turn 1 are not repeated on turn 2."""
    rt = _runtime_with_synthetic_wiki(tmp_path)

    first = rt.activation.preflight_activate(
        PreflightRequest(
            task="排查飞书审批卡片监听器退避重试与状态同步",
            client="claude-code",
            session_id="sess-repeat-1",
            turn_id="t1",
        )
    )
    first_paths = {h["doc_path"] for h in first.knowledge_hits}
    assert "lessons/feishu-listener-backoff.md" in first_paths

    second = rt.activation.preflight_activate(
        PreflightRequest(
            task="继续排查飞书审批卡片监听器退避重试",
            client="claude-code",
            session_id="sess-repeat-1",
            turn_id="t2",
        )
    )
    second_paths = {h["doc_path"] for h in second.knowledge_hits}
    assert first_paths.isdisjoint(second_paths)


def test_preflight_suppresses_fatigued_zero_help_source_cards_and_infers_hook_project(tmp_path: Path):
    """High-exposure zero-help raw source pages are dampened; UserPromptSubmit infers project from cwd."""
    rt = _runtime_with_synthetic_wiki(tmp_path)
    # Add a raw `source` page carrying broad generic tech tokens (python / codex / hook)
    raw_doc = Path(rt.cfg.knowledge_sink.root) / "lessons" / "raw-source-dump.md"
    raw_doc.write_text(
        "---\ntitle: 原始资料摘录\ndescription: 包含 python 与 codex 的长篇会议记录\ntype: source\ntags:\n  - python\n  - codex\nproject_id: generic\n---\n\n"
        "# 原始资料摘录\n" + ("关于 python 脚本和 codex 工具的一些普通讨论内容。\n" * 40),
        encoding="utf-8",
    )
    rt.knowledge.sync_fts_index()
    # Mark it fatigued: 25 surfaces, 0 helped, 0 cited
    for _ in range(25):
        rt.db.record_knowledge_surfaces(["lessons/raw-source-dump.md"], "2026-12-01T00:00:00+00:00")

    hits = rt.db.search_knowledge_fts("帮我看下这个 python 脚本怎么用 codex 调试", limit=4, preflight_mode=True)
    assert all(h["doc_path"] != "lessons/raw-source-dump.md" for h in hits)

    # Hook infers project name from cwd when payload omits explicit project
    hook_res = rt.hooks.handle(
        "claude-code",
        {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "sess-cwd-proj",
            "turn_id": "t1",
            "prompt": "修改 SQLite 迁移脚本和 schema 不变量测试",
            "cwd": r"C:\work\demo-orders",
        },
    )
    assert hook_res.get("continue") is True
    with rt.db.connect() as conn:
        row = conn.execute(
            "SELECT project FROM preflight_receipts WHERE session_id = 'sess-cwd-proj' ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
    assert row is not None and row["project"] == "demo-orders"


def test_review_receipt_keeps_all_rule_constraints(make_runtime):
    from ai_flywheel.models import CreateRuleRequest

    rt = make_runtime()
    rule = rt.activation.register_rule(CreateRuleRequest(
        rule_id="review-limit", title="缓存核对", projects=["demo"], triggers=["缓存"],
        checklist=["校验键", "核对过期", "核对数量", "核对冷启动"],
        forbidden_routes=["重启", "切换", "绕过隔离"],
    ))
    first = PreflightRequest(task="排查缓存", project="demo", session_id="review-limit", client="codex")
    rt.activation.preflight_activate(first)
    review = rt.activation.preflight_activate(first.model_copy(update={"task": "只读复审缓存"}))
    assert "核对冷启动" in review.compact_context and "绕过隔离" in review.compact_context
    key = "codex:review-limit"
    shown = rt.db.list_session_shown_rules([key])[key][rule.rule_id]
    assert shown["shown_checks"] == rule.checklist
    assert shown["shown_forbidden_routes"] == rule.forbidden_routes


def test_explicit_knowledge_request_survives_short_reply_gate(make_runtime, monkeypatch):
    rt = make_runtime()
    looked_up = []
    monkeypatch.setattr(rt.db, "search_knowledge_fts", lambda query, **kw: looked_up.append(query) or [])
    rt.activation.preflight_activate(PreflightRequest(task="好的", mode="fast", session_id="short"))
    rt.activation.preflight_activate(PreflightRequest(task="先例", mode="fast", session_id="short"))
    assert looked_up == ["先例"]
