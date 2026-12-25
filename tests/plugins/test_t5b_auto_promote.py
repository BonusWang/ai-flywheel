"""Tests for automatic T5b -> T5 v5 promotion when a lite card exceeds 20 body lines.

Reproduces the production P04 failure ``BODY_TOO_LONG: T5b body has 26 lines; hard limit is 20``
(the compact T5b rendering of this draft is 24 body lines) and verifies that ``t5_adapter.normalize_planned_document`` counts body lines identically to
``validator.validate_document`` and promotes overflowing T5b drafts to ``project-practice-note``.
"""
from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Any

import yaml

from ai_flywheel.config import FlywheelConfig
from ai_flywheel.plugins.wiki_schema import split_frontmatter
from ai_flywheel.plugins.wiki_schema.router import RouteDecision
from ai_flywheel.plugins.wiki_schema.t5_adapter import (
    _card_description,
    _practice_lite_body,
    _split_draft_body,
    normalize_planned_document,
)
from ai_flywheel.plugins.wiki_schema.validator import (
    T5_V5_SECTIONS,
    T5B_MAX_BODY_LINES,
    T5B_SECTIONS,
    _body_lines,
)
from ai_flywheel.runtime import FlywheelRuntime

PROJECTS_ROOT = "wiki-知识库/projects-项目"
ALPHA_DIR = "alpha-crm-Alpha客户平台"
ALPHA_ID = "alpha-crm"
DRAFT_REL = f"{PROJECTS_ROOT}/draft.md"
SESSION_KEY = "codex:session-t5b-001"

SCHEMA = textwrap.dedent(
    """\
    ---
    title: Test Wiki Schema
    description: Minimal schema for T5b auto-promote tests
    type: protocol
    created: 2026-01-01
    updated: 2026-01-01
    status: active
    authority: test
    load_policy: always
    core_contract:
      version: "2.1"
      core_files:
        - .wiki-schema.md
        - index-索引.md
      required_fields: [title, description, type, created, updated]
    partition_contract:
      version: "1.0"
      partitions:
        projects:
          root: wiki-知识库/projects-项目
    content_contract:
      schema_id: test-content-contract
      version: "1.4.1"
      legacy_type_aliases: {}
      scope_profiles:
        formal_active:
          partition_ids: [projects]
      page_types:
        project-practice-index:
          partition: projects
          required_fields: [title, description, type, project_id, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/笔记索引\\\\.md$"
          allowed_status: [active, deprecated, archived]
        project-practice-note:
          partition: projects
          required_fields: [title, description, type, project_id, record_id, event_date, load_policy, default_load, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/([^/]+|(原文|提炼)/.+)\\\\.md$"
          allowed_status: [active, deprecated, archived]
        project-practice-lite:
          partition: projects
          required_fields: [title, description, type, project_id, record_id, load_policy, default_load, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/[^/]+\\\\.md$"
          allowed_status: [active, deprecated, archived]
    ---

    # Test Wiki Schema
    """
)


def _make_runtime(tmp_path: Path) -> FlywheelRuntime:
    wiki_root = tmp_path / "wiki"
    practice_dir = wiki_root / PROJECTS_ROOT / ALPHA_DIR / "实战笔记"
    practice_dir.mkdir(parents=True)
    (wiki_root / ".wiki-schema.md").write_text(SCHEMA, encoding="utf-8")
    (practice_dir / "笔记索引.md").write_text(
        textwrap.dedent(
            f"""\
            ---
            title: {ALPHA_ID} 索引
            description: {ALPHA_ID} 实战经验卡索引
            type: project-practice-index
            project_id: {ALPHA_ID}
            created: 2026-11-23
            updated: 2026-11-23
            status: active
            ---

            # {ALPHA_ID} 索引
            """
        ),
        encoding="utf-8",
    )
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.knowledge_sink.type = "local_markdown_wiki"
    cfg.knowledge_sink.root = str(wiki_root)
    cfg.knowledge_sink.allowed_write_prefixes = ["wiki-知识库/"]
    cfg.knowledge_sink.wiki_gate_enabled = True
    cfg.knowledge_sink.wiki_gate_require_scripts = False
    return FlywheelRuntime(cfg)


def _lite_route() -> dict[str, Any]:
    return {
        "page_type": "project-practice-lite",
        "project": ALPHA_ID,
        "reason": "单点排查经验速查",
    }


def _parse_card(md: str) -> tuple[dict[str, Any], str, list[str]]:
    fm_text, body = split_frontmatter(md)
    assert fm_text is not None
    fm = yaml.safe_load(fm_text)
    h2 = [line[3:].strip() for line in _body_lines(body) if line.startswith("## ")]
    return fm, body, h2


def _make_draft_with_conclusion_lines(title: str, bullet_count: int) -> str:
    bullets = "\n".join(f"- 核查要点 {i}：先确认配置值与实际生效路径一致。" for i in range(1, bullet_count + 1))
    return (
        f"---\ntitle: {title}\ntags: [排查, 配置]\n---\n\n"
        f"# {title}\n\n"
        f"## 结论\n\n{bullets}\n\n"
        "## 适用范围\n\n- 仅适用于常规本地与测试环境联调。\n"
    )


def _rendered_lite_line_count(title: str, summary: str, draft: str, sources: list[str]) -> int:
    _fm, raw_body = split_frontmatter(draft)
    layout = _split_draft_body(raw_body)
    description = _card_description(summary, layout, title)
    body = _practice_lite_body(title, description, layout, sources)
    return len(_body_lines(body))


def test_short_t5b_draft_stays_project_practice_lite_and_validates(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    gate = rt.knowledge.wiki_gate
    title = "只读副本延迟速查"
    summary = "只读副本延迟通常在 5 秒内，报表任务需等待同步完成。"
    draft = _make_draft_with_conclusion_lines(title, bullet_count=2)

    assert _rendered_lite_line_count(title, summary, draft, [f"ai-flywheel session: {SESSION_KEY}"]) <= T5B_MAX_BODY_LINES

    normalized = gate.normalize_planned_document(
        DRAFT_REL,
        title,
        summary,
        draft,
        source_sessions=[SESSION_KEY],
        wiki_route=_lite_route(),
    )
    assert normalized is not None
    rel, md = normalized
    fm, body, h2 = _parse_card(md)

    assert fm["type"] == "project-practice-lite"
    assert h2 == T5B_SECTIONS
    assert len(_body_lines(body)) <= T5B_MAX_BODY_LINES
    assert "\r" not in md
    result = gate.validate_document(rel, md)
    assert result.ok, result.issues
    assert result.issues == []


def test_exact_20_line_t5b_boundary_stays_lite_and_21_lines_promotes(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    gate = rt.knowledge.wiki_gate
    title = "边界行数测试卡"
    summary = "验证 T5b 20 行硬上限的精确边界行为。"
    sources = [f"ai-flywheel session: {SESSION_KEY}"]

    # Skeleton lines in _practice_lite_body:
    # H1(1) + blank(1) + H2 结论(1) + blank(1) + N bullets + blank(1)
    # + H2 适用范围(1) + blank(1) + 1 scope line + blank(1)
    # + H2 来源(1) + blank(1) + 1 source line = 12 + N lines.
    # So N=8 yields exactly 20 lines; N=9 yields 21 lines.
    draft_20 = _make_draft_with_conclusion_lines(title, bullet_count=8)
    assert _rendered_lite_line_count(title, summary, draft_20, sources) == T5B_MAX_BODY_LINES

    rel_20, md_20 = gate.normalize_planned_document(
        DRAFT_REL, title, summary, draft_20, source_sessions=[SESSION_KEY], wiki_route=_lite_route()
    )
    fm_20, body_20, h2_20 = _parse_card(md_20)
    assert fm_20["type"] == "project-practice-lite"
    assert h2_20 == T5B_SECTIONS
    assert len(_body_lines(body_20)) == T5B_MAX_BODY_LINES
    res_20 = gate.validate_document(rel_20, md_20)
    assert res_20.ok, res_20.issues
    assert res_20.issues == []

    draft_21 = _make_draft_with_conclusion_lines(title, bullet_count=9)
    assert _rendered_lite_line_count(title, summary, draft_21, sources) == T5B_MAX_BODY_LINES + 1

    rel_21, md_21 = gate.normalize_planned_document(
        DRAFT_REL, title, summary, draft_21, source_sessions=[SESSION_KEY], wiki_route=_lite_route()
    )
    fm_21, body_21, h2_21 = _parse_card(md_21)
    assert fm_21["type"] == "project-practice-note"
    assert h2_21 == T5_V5_SECTIONS
    assert "> 一句话结论：" in body_21
    assert "核查要点 9" in body_21
    res_21 = gate.validate_document(rel_21, md_21)
    assert res_21.ok, res_21.issues
    assert res_21.issues == []


def test_long_26_line_t5b_draft_auto_promotes_to_t5_v5_and_passes_gate(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    gate = rt.knowledge.wiki_gate
    title = "网关超时定位与重试核查"
    summary = "下游超时需先核对连接池队列与重试退避，避免盲目放大超时时间。"
    sources = [f"ai-flywheel session: {SESSION_KEY}"]

    # Build a realistic T5b draft whose rendered lite body is exactly 26 lines,
    # reproducing the production failure: BODY_TOO_LONG: T5b body has 26 lines; hard limit is 20.
    draft_26 = textwrap.dedent(
        """\
        ---
        title: 网关超时定位与重试核查
        tags: [网关, 超时, 连接池]
        ---

        # 网关超时定位与重试核查

        适用触发：接口联调或压测出现间歇性 504 网关超时

        ## 结论

        - 第一步核对上游超时预算是否小于网关读超时，避免客户端提前断连。
        - 第二步检查连接池活跃数与等待队列长度，区分慢 SQL 与线程池耗尽。
        - 第三步确认幂等键后再开启有限次指数退避重试，禁止写接口盲目重试。
        - 第四步记录慢请求 trace_id 与节点实例名，核对是否集中在单个 Pod。

        ```bash
        curl -sS -w "total=%{time_total}\\n" http://127.0.0.1:8080/health
        ```

        ## 避坑红线

        - 禁止直接把网关超时翻倍掩盖连接池排队问题。

        ## 适用范围

        - 适用于 HTTP 同步网关与下游微服务的联调排障。
        """
    )
    assert _rendered_lite_line_count(title, summary, draft_26, sources) == 24

    normalized = gate.normalize_planned_document(
        DRAFT_REL,
        title,
        summary,
        draft_26,
        source_sessions=[SESSION_KEY],
        wiki_route=_lite_route(),
    )
    assert normalized is not None
    rel, md = normalized
    fm, body, h2 = _parse_card(md)

    assert fm["type"] == "project-practice-note"
    assert h2 == T5_V5_SECTIONS
    assert "> 适用触发：接口联调或压测出现间歇性 504 网关超时" in body
    assert f"> 一句话结论：{summary}" in body
    assert "禁止直接把网关超时翻倍掩盖连接池排队问题。" in body
    assert 'curl -sS -w "total=%{time_total}\\n" http://127.0.0.1:8080/health' in body
    assert f"- `ai-flywheel session: {SESSION_KEY}`" in body
    assert "\r" not in md

    validation = gate.validate_document(rel, md)
    assert validation.ok, validation.issues
    assert validation.issues == []
    assert validation.page_type == "project-practice-note"

    # P04 re-check on the already-normalized P03 output must stay idempotent and write cleanly.
    rechecked = gate.normalize_planned_document(
        rel,
        title,
        summary,
        md,
        source_sessions=[SESSION_KEY],
        wiki_route=_lite_route(),
    )
    assert rechecked == (rel, md)

    write_receipt = rt.knowledge.write_document_verified(rel, md, sync_fts=False)
    assert write_receipt["verified"] is True
    assert write_receipt["wiki_gate"]["ok"] is True
    assert write_receipt["wiki_gate"]["page_type"] == "project-practice-note"


def test_direct_adapter_auto_promotes_without_mutating_route_decision():
    route = RouteDecision(
        routed=True,
        source="declared",
        page_type="project-practice-lite",
        project={"dir_name": ALPHA_DIR, "project_id": ALPHA_ID},
    )
    title = "直接调用适配器超长轻记卡"
    summary = "超过 20 行时应自动升级为标准实战卡。"
    draft = _make_draft_with_conclusion_lines(title, bullet_count=15)

    adapted = normalize_planned_document(
        route=route,
        relative_path=DRAFT_REL,
        title=title,
        summary=summary,
        content=draft,
        projects_root_rel=PROJECTS_ROOT,
        source_sessions=[SESSION_KEY],
    )
    assert adapted is not None
    _rel, md = adapted
    fm, _body, h2 = _parse_card(md)

    assert fm["type"] == "project-practice-note"
    assert h2 == T5_V5_SECTIONS
    # Caller's RouteDecision object is not silently mutated.
    assert route.page_type == "project-practice-lite"
