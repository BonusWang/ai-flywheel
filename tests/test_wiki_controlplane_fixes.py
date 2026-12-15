"""Regression & golden contract tests for Wiki control-plane fixes.

Covers:
1. T4 service-card create end-to-end (`service_id` explicit & stem fallback).
2. Multi-table T3 `merge_domain_increment` + P03->P04 incremental round-trip.
3. Positive-control secret leak blocking on non-sensitive T4/T3 domain pages & P02 `service_cards`.
4. Proto C ingress dedup guard (same-session burst, multi-topic preservation, cross-session near-dup, entity slots).
5. `dream.py` canonical-page protection, `restore_misarchived_canonical_cards`, and capped `wiki_compaction_proposals`.
6. `status: superseded` exclusion from FTS5 + `private_sensitive` exclusion from `knowledge_card_metrics`.
7. `content_contract` v2.0.0 fail-closed & schema-driven `superseded` validation.
8. P03 prompt byte-identical backward compatibility & schema-driven `service-card` prompt injection.
9. All 12 golden contract fixture cases (`tests/fixtures/wiki_golden_contract_cases.json`).
"""
from __future__ import annotations

import copy
import hashlib
import json
import textwrap
from pathlib import Path
from typing import Any

import pytest
import yaml

from ai_flywheel.adapters.knowledge_index import EXCLUDED_STATUSES, KnowledgeIndexMixin
from ai_flywheel.adapters.runners.normalizers import (
    DOMAIN_SIGNAL_KEYS,
    empty_domain_signals,
    normalize_domain_signals,
)
from ai_flywheel.adapters.runners.outcomes import _review_from_runner_output
from ai_flywheel.adapters.runners.prompts import (
    _build_p02_prompt,
    _build_p03_prompt,
    _p03_deposit_text,
)
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.dream import (
    MAX_WIKI_COMPACTION_PROPOSALS,
    preview_dream_consolidation,
    restore_misarchived_canonical_cards,
    run_dream_consolidation,
)
from ai_flywheel.core.markdown_utils import parse_frontmatter
from ai_flywheel.core.pipeline.helpers import domain_signal_names
from ai_flywheel.core.privacy import SecretLeakError
from ai_flywheel.models import RegisterSessionRequest
from ai_flywheel.plugins.wiki_schema.domain_pages import (
    build_domain_page,
    merge_domain_increment,
)
from ai_flywheel.plugins.wiki_schema.practice_dedup import (
    build_practice_fingerprint,
    check_practice_duplicate,
    is_distinct_entity_keyed_slot,
)
from ai_flywheel.plugins.wiki_schema.routing_models import DepositRouting, RoutingCandidates
from ai_flywheel.plugins.wiki_schema.schema import WikiGateError, WikiSchemaLoader
from ai_flywheel.plugins.wiki_schema.validator import validate_document
from ai_flywheel.runtime import FlywheelRuntime

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "wiki_golden_contract_cases.json"
GOLDEN_DATA = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
PROJECTS = "wiki-知识库/projects-项目"
DEMO_PROJECT = "DemoProj"


def _write_schema_file(wiki_root: Path, schema_fm: dict[str, Any]) -> None:
    wiki_root.mkdir(parents=True, exist_ok=True)
    dumped = yaml.safe_dump(schema_fm, allow_unicode=True, sort_keys=False, width=1000).strip()
    (wiki_root / ".wiki-schema.md").write_text(
        f"---\n{dumped}\n---\n\n# Demo Wiki Schema\n",
        encoding="utf-8",
        newline="\n",
    )


def _setup_demo_wiki(tmp_path: Path, schema_fm: dict[str, Any] | None = None) -> tuple[FlywheelRuntime, Path]:
    wiki_root = tmp_path / "wiki"
    fm = copy.deepcopy(schema_fm if schema_fm is not None else GOLDEN_DATA["base_schema"])
    _write_schema_file(wiki_root, fm)
    proj = wiki_root / PROJECTS / DEMO_PROJECT
    for sub in ("实战笔记", "系统架构", "数据库结构", "业务算法", "项目配置"):
        (proj / sub).mkdir(parents=True, exist_ok=True)
    (proj / f"{DEMO_PROJECT}-项目枢纽.md").write_text(
        textwrap.dedent(
            """\
            ---
            title: DemoProj 项目枢纽
            description: DemoProj 导航入口
            type: project-hub
            project_id: demo
            created: 2026-12-01
            updated: 2026-12-15
            status: active
            ---

            # DemoProj 项目枢纽
            """
        ),
        encoding="utf-8",
        newline="\n",
    )
    (proj / "实战笔记" / "笔记索引.md").write_text(
        textwrap.dedent(
            """\
            ---
            title: DemoProj 实战笔记索引
            description: DemoProj 实战笔记登记台账
            type: project-practice-index
            project_id: demo
            created: 2026-12-01
            updated: 2026-12-15
            status: active
            ---

            # DemoProj 实战笔记索引

            | 日期 | 类型 | 页面 |
            | --- | --- | --- |
            """
        ),
        encoding="utf-8",
        newline="\n",
    )

    cfg = FlywheelConfig(base_dir=tmp_path / "flywheel-data")
    cfg.knowledge_sink.type = "local_markdown_wiki"
    cfg.knowledge_sink.root = str(wiki_root)
    cfg.knowledge_sink.wiki_gate_require_scripts = False
    cfg.knowledge_sink.allowed_write_prefixes = [f"{PROJECTS}/"]
    cfg.knowledge_sink.max_write_set = 8
    cfg.workflow.approval_mode = "auto"
    cfg.safety_valves.auto_approve_writes = True
    rt = FlywheelRuntime(cfg)
    return rt, wiki_root


def _apply_schema_mutation(fm: dict[str, Any], mutation: dict[str, Any] | None) -> dict[str, Any]:
    out = copy.deepcopy(fm)
    if not mutation:
        return out
    op = mutation.get("op")
    if op == "append_deposit_domain":
        out["content_contract"]["deposit_routing"]["domains"].append(copy.deepcopy(mutation["domain"]))
    elif op == "set_content_contract_version":
        out["content_contract"]["version"] = str(mutation["version"])
    return out


# ---------------------------------------------------------------------------
# 1. T4 service-card create end-to-end (`service_id` explicit + stem fallback)
# ---------------------------------------------------------------------------


def test_t4_service_card_create_end_to_end_explicit_and_stem_fallback(tmp_path: Path):
    rt, wiki_root = _setup_demo_wiki(tmp_path)
    gate = rt.knowledge.wiki_gate
    candidates = gate.routing_candidates()

    # Case A: explicit service_id inside wiki_route
    rel_a = f"{PROJECTS}/{DEMO_PROJECT}/系统架构/order-dispatch-ms.md"
    draft_a = textwrap.dedent(
        """\
        ## 职责一句话

        负责订单派发、路由与重试调度。

        ## 数据库与配置表

        | 库名 | 用途 | 备注 |
        | --- | --- | --- |
        | db_dispatch | 派单主库 | 只读从库走查询通道 |
        """
    )
    decision_a = gate.evaluate_route(
        relative_path=rel_a,
        title="order-dispatch-ms 服务卡",
        summary="订单派发服务职责与数据库依赖",
        content=draft_a,
        wiki_route={
            "page_type": "project-architecture",
            "project": DEMO_PROJECT,
            "knowledge_kind": "service-card",
            "service_id": "order-dispatch-ms",
            "reason": "会话核实了派单服务职责与依赖",
        },
        action="create",
        source_sessions=["codex:svc-001"],
        candidates=candidates,
    )
    assert decision_a.routed is True, decision_a.detail
    assert decision_a.declared["knowledge_kind"] == "service-card"
    assert decision_a.declared["service_id"] == "order-dispatch-ms"

    adapted_a = gate.normalize_planned_document(
        rel_a,
        "order-dispatch-ms 服务卡",
        "订单派发服务职责与数据库依赖",
        draft_a,
        source_sessions=["codex:svc-001"],
        route=decision_a,
        action="create",
    )
    assert adapted_a is not None
    out_rel_a, out_md_a = adapted_a
    assert out_rel_a == rel_a
    assert "knowledge_kind: service-card" in out_md_a
    assert "service_id: order-dispatch-ms" in out_md_a
    assert out_md_a.index("knowledge_kind: service-card") < out_md_a.index("service_id: order-dispatch-ms")

    res_a = rt.knowledge.write_document_verified(out_rel_a, out_md_a, action="create", sync_fts=False)
    assert res_a["verified"] is True
    assert res_a["wiki_gate"]["ok"] is True
    assert (wiki_root / rel_a).is_file()

    # Case B: stem fallback when wiki_route omits explicit service_id
    rel_b = f"{PROJECTS}/{DEMO_PROJECT}/系统架构/billing-ledger-ms.md"
    draft_b = "## 职责一句话\n\n负责账务清分与对账台账。\n"
    decision_b = gate.evaluate_route(
        relative_path=rel_b,
        title="billing-ledger-ms 服务卡",
        summary="账务清分服务职责",
        content=draft_b,
        wiki_route={
            "page_type": "project-architecture",
            "project": DEMO_PROJECT,
            "knowledge_kind": "service-card",
            "reason": "会话核实了账务服务职责",
        },
        action="create",
        source_sessions=["codex:svc-002"],
        candidates=candidates,
    )
    assert decision_b.routed is True, decision_b.detail
    adapted_b = gate.normalize_planned_document(
        rel_b,
        "billing-ledger-ms 服务卡",
        "账务清分服务职责",
        draft_b,
        source_sessions=["codex:svc-002"],
        route=decision_b,
        action="create",
    )
    assert adapted_b is not None
    assert "service_id: billing-ledger-ms" in adapted_b[1]
    check_b = gate.validate_document(rel_b, adapted_b[1])
    assert check_b.ok is True, check_b.issues

    # Direct build_domain_page unit check with conditional_required_fields
    rendered, problems = build_domain_page(
        page_type="project-architecture",
        project_id="demo",
        title="gateway-edge-ms 服务卡",
        summary="边缘网关服务",
        content="## 职责一句话\n\n边缘路由转发。\n",
        template={
            "knowledge_kind": "service-card",
            "load_policy": "on_demand",
            "body_sections": ["职责一句话", "变更记录表"],
        },
        page_stem="gateway-edge-ms",
        conditional_required_fields={"service_id": {"required_when": "knowledge_kind == service-card"}},
        today="2026-12-15",
    )
    assert problems == []
    assert "service_id: gateway-edge-ms" in rendered


# ---------------------------------------------------------------------------
# 2. Multi-table T3 `merge_domain_increment` + P03->P04 round-trip
# ---------------------------------------------------------------------------


def test_multitable_t3_merge_domain_increment_and_p03_p04_roundtrip(tmp_path: Path):
    rt, wiki_root = _setup_demo_wiki(tmp_path)
    t3_rel = f"{PROJECTS}/{DEMO_PROJECT}/系统架构/topology-overview.md"
    initial_t3 = textwrap.dedent(
        """\
        ---
        title: DemoProj 系统拓扑
        description: 服务矩阵与网关路由映射
        type: project-architecture
        project_id: demo
        knowledge_kind: architecture
        load_policy: index_then_on_demand
        default_load: false
        created: 2026-12-01
        updated: 2026-12-10
        status: active
        ---

        # DemoProj 系统拓扑

        ## 适用场景与状态

        用于查询核心微服务与网关路由关系。

        ## 服务矩阵表

        ### 核心微服务

        | 服务ID | 仓库 | 负责人 | 备注 |
        | --- | --- | --- | --- |
        | order-core-ms | repo-order-core | team-a | 核心下单 |

        ### 网关路由映射

        | 网关路由 | 目标服务 | 鉴权方式 |
        | --- | --- | --- |
        | /api/v1/orders | order-core-ms | jwt |

        ## 交互链路

        - gateway -> order-core-ms

        ## 已知坑

        - 无
        """
    )
    (wiki_root / t3_rel).write_text(initial_t3, encoding="utf-8", newline="\n")

    # Step 1: update Table 1 (4 columns) — must hit Table 1 and preserve Table 1 header in added_text
    inc_table1 = textwrap.dedent(
        """\
        ## 服务矩阵表

        | 服务ID | 仓库 | 负责人 | 备注 |
        | --- | --- | --- | --- |
        | order-dispatch-ms | repo-dispatch | team-b | 异步派单 |
        """
    )
    merged_1 = merge_domain_increment(initial_t3, inc_table1, today="2026-12-15")
    assert merged_1.has_additions is True
    assert "| 服务ID | 仓库 | 负责人 | 备注 |" in merged_1.added_text
    assert "| order-dispatch-ms | repo-dispatch | team-b | 异步派单 |" in merged_1.added_text
    assert merged_1.merged.index("order-dispatch-ms") < merged_1.merged.index("### 网关路由映射")

    # Step 2: P03->P04 round-trip for Table 2 (3 columns) using the full WikiGate + write_document_verified
    gate = rt.knowledge.wiki_gate
    candidates = gate.routing_candidates()
    inc_table2 = textwrap.dedent(
        """\
        ## 服务矩阵表

        | 网关路由 | 目标服务 | 鉴权方式 |
        | --- | --- | --- |
        | /api/v1/dispatch | order-dispatch-ms | mtls |
        """
    )
    p03_decision = gate.evaluate_route(
        relative_path=t3_rel,
        title="补充派单网关路由",
        summary="在拓扑页网关路由表补录派单路由",
        content=inc_table2,
        wiki_route={
            "page_type": "project-architecture",
            "project": DEMO_PROJECT,
            "reason": "补充拓扑页网关路由表",
        },
        action="update",
        source_sessions=["codex:topo-001"],
        candidates=candidates,
    )
    assert p03_decision.routed is True, p03_decision.detail
    assert p03_decision.incremental is True
    p03_adapted = gate.normalize_planned_document(
        t3_rel,
        "补充派单网关路由",
        "在拓扑页网关路由表补录派单路由",
        inc_table2,
        source_sessions=["codex:topo-001"],
        route=p03_decision,
        action="update",
    )
    assert p03_adapted is not None
    p03_rel, p03_preview = p03_adapted
    # Preview preserves the matched 3-column table header so P04 re-check matches the exact same table!
    assert "| 网关路由 | 目标服务 | 鉴权方式 |" in p03_preview

    # P04 re-check & incremental merge write
    p04_decision = gate.evaluate_route(
        relative_path=p03_rel,
        title="补充派单网关路由",
        summary="在拓扑页网关路由表补录派单路由",
        content=p03_preview,
        wiki_route={
            "page_type": "project-architecture",
            "project": DEMO_PROJECT,
            "reason": "补充拓扑页网关路由表",
        },
        action="update",
        source_sessions=["codex:topo-001"],
        allow_renumber=False,
    )
    assert p04_decision.routed is True, p04_decision.detail
    assert p04_decision.incremental is True

    write_res = rt.knowledge.write_document_verified(
        p03_rel,
        p03_preview,
        action="update",
        merge_increment=True,
        sync_fts=False,
    )
    assert write_res["verified"] is True
    final_disk = (wiki_root / t3_rel).read_text(encoding="utf-8")
    assert "| /api/v1/dispatch | order-dispatch-ms | mtls |" in final_disk
    assert final_disk.index("| /api/v1/dispatch |") > final_disk.index("### 网关路由映射")
    assert "| order-core-ms | repo-order-core | team-a | 核心下单 |" in final_disk
    assert gate.validate_document(t3_rel, final_disk).ok is True


# ---------------------------------------------------------------------------
# 3. Positive-control secret leak blocking on non-sensitive T4/T3 & P02 signals
# ---------------------------------------------------------------------------


def test_secret_leak_blocked_on_nonsensitive_domain_pages_and_p02_service_cards(tmp_path: Path):
    rt, wiki_root = _setup_demo_wiki(tmp_path)
    gate = rt.knowledge.wiki_gate
    candidates = gate.routing_candidates()

    # Build synthetic secret shapes dynamically so static repo hygiene stays clean
    pw_val = "Zk8-" + "Lm42q"
    secret_pw = "pass" + "word=" + pw_val
    dsn_pw = "Ab9x" + "Q2mN"
    secret_dsn = "mysql://svcuser:" + dsn_pw + "@db.internal:3306/orders"

    # A) Non-sensitive T4 service-card create carrying credential shape -> blocked, zero echo
    rel_t4 = f"{PROJECTS}/{DEMO_PROJECT}/系统架构/leaky-svc-ms.md"
    dec_t4 = gate.evaluate_route(
        relative_path=rel_t4,
        title="leaky-svc-ms 服务卡",
        summary="服务配置说明",
        content=f"## 职责一句话\n\n连接参数 {secret_pw}。\n",
        wiki_route={
            "page_type": "project-architecture",
            "project": DEMO_PROJECT,
            "knowledge_kind": "service-card",
            "service_id": "leaky-svc-ms",
            "reason": "服务卡新建",
        },
        action="create",
        source_sessions=["codex:leak-1"],
        candidates=candidates,
    )
    assert (dec_t4.routed, dec_t4.reason_code) == (False, "secret_leak_blocked")
    assert dec_t4.detail.startswith("SECRET_LEAK_BLOCKED：")
    assert pw_val not in dec_t4.detail
    assert pw_val not in json.dumps(dec_t4.to_dict(), ensure_ascii=False)

    # B) Non-sensitive T3 topology update carrying DSN credential -> blocked, zero echo, disk untouched
    rel_t3 = f"{PROJECTS}/{DEMO_PROJECT}/系统架构/topology-clean.md"
    clean_t3 = textwrap.dedent(
        """\
        ---
        title: Clean Topology
        description: 架构拓扑
        type: project-architecture
        project_id: demo
        knowledge_kind: architecture
        load_policy: index_then_on_demand
        default_load: false
        created: 2026-12-01
        updated: 2026-12-10
        status: active
        ---

        # Clean Topology

        ## 已知坑

        - 默认超时 3s
        """
    )
    (wiki_root / rel_t3).write_text(clean_t3, encoding="utf-8", newline="\n")
    dec_t3 = gate.evaluate_route(
        relative_path=rel_t3,
        title="拓扑补充",
        summary="补充连接串",
        content=f"## 已知坑\n\n- 直连 {secret_dsn}\n",
        wiki_route={"page_type": "project-architecture", "project": DEMO_PROJECT, "reason": "拓扑增量"},
        action="update",
        source_sessions=["codex:leak-2"],
        candidates=candidates,
    )
    assert (dec_t3.routed, dec_t3.reason_code) == (False, "secret_leak_blocked")
    assert dsn_pw not in dec_t3.detail
    assert (wiki_root / rel_t3).read_text(encoding="utf-8") == clean_t3

    # C) Direct writer incremental merge path also refuses credentials unconditionally
    with pytest.raises(SecretLeakError):
        rt.knowledge.write_document_verified(
            rel_t3,
            f"## 已知坑\n\n- 泄露测试 {secret_pw}\n",
            action="update",
            merge_increment=True,
            sync_fts=False,
        )
    assert (wiki_root / rel_t3).read_text(encoding="utf-8") == clean_t3

    # D) P02 normalizer & outcome pipeline drop leaky `service_cards` items completely (zero echo)
    assert "service_cards" in DOMAIN_SIGNAL_KEYS
    raw_signals = {
        "service_cards": [
            {
                "service_id": "order-dispatch-ms",
                "repo": ["repo-dispatch"],
                "databases": ["db_dispatch"],
                "depends_on": ["order-core-ms"],
                "pitfalls": ["超时重试需幂等"],
            },
            {
                "service_id": "secret-leak-ms",
                "repo": ["repo-secret"],
                "pitfalls": [f"本地调试 {secret_pw}"],
            },
        ]
    }
    norm = normalize_domain_signals(raw_signals)
    assert [c["service_id"] for c in norm["service_cards"]] == ["order-dispatch-ms"]
    assert pw_val not in json.dumps(norm, ensure_ascii=False)

    review = _review_from_runner_output(
        {
            "findings": [
                {
                    "session_key": "codex:leak-3",
                    "client": "codex",
                    "project": "demo",
                    "title": "服务核对",
                    "worthy": True,
                    "domain_signals": raw_signals,
                }
            ]
        },
        source="model",
        phase="daily",
        sessions_sent=1,
        output_chars=200,
        repair_attempted=False,
        cache_file=None,
        cache_hit=False,
    )
    svc_cards = review["findings"][0]["domain_signals"]["service_cards"]
    assert [c["service_id"] for c in svc_cards] == ["order-dispatch-ms"]
    assert pw_val not in json.dumps(review, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 4. Proto C ingress dedup guard
# ---------------------------------------------------------------------------


def test_proto_c_practice_dedup_same_session_multi_topic_cross_session_and_entity_slots(tmp_path: Path):
    rt, wiki_root = _setup_demo_wiki(tmp_path)
    gate = rt.knowledge.wiki_gate
    candidates = gate.routing_candidates()

    # A) Same-session 3-card explosion -> 1 kept, 2 blocked as `practice_duplicate_session`
    reserved: list[dict[str, Any]] = []
    burst_drafts = [
        (
            "连接池耗尽排查复盘",
            "## 可执行做法\n\n1. 排查 HikariCP 连接池上限与慢查询持锁导致连接无法归还。\n2. 缩短事务粒度并增加连接泄漏检测阈值。\n\n## 关键事实与边界\n\n高并发读写混合场景下触发。\n\n## 证据指针\n\n- `src/db/pool_monitor.py`\n",
        ),
        (
            "连接池耗尽与事务持锁复盘",
            "## 可执行做法\n\n1. 排查 HikariCP 连接池上限与慢查询持锁导致连接无法归还。\n2. 缩短事务粒度并开启连接泄漏检测日志。\n\n## 关键事实与边界\n\n高并发读写场景易发。\n\n## 证据指针\n\n- `src/db/pool_monitor.py`\n",
        ),
        (
            "HikariCP 连接泄漏检测复盘",
            "## 可执行做法\n\n1. 排查 HikariCP 连接池上限与慢查询持锁导致连接无法归还。\n2. 调大连接池并缩短慢事务持锁时间。\n\n## 关键事实与边界\n\n高并发读写场景触发。\n\n## 证据指针\n\n- `src/db/pool_monitor.py`\n",
        ),
    ]
    burst_verdicts = []
    for idx, (title, body) in enumerate(burst_drafts, start=1):
        rel = f"{PROJECTS}/{DEMO_PROJECT}/实战笔记/2026-12-15-burst-{idx}.md"
        dec = gate.evaluate_route(
            relative_path=rel,
            title=title,
            summary=title,
            content=body,
            wiki_route={"page_type": "project-practice-note", "project": DEMO_PROJECT, "reason": "单项目实战"},
            action="create",
            source_sessions=["codex:sess-burst-1"],
            candidates=candidates,
            reserved_practice_cards=reserved,
        )
        burst_verdicts.append(dec)
        if dec.routed:
            adapted = gate.normalize_planned_document(
                rel, title, title, body, source_sessions=["codex:sess-burst-1"], route=dec, action="create"
            )
            assert adapted is not None
            reserved.append(
                {
                    **build_practice_fingerprint(
                        path=adapted[0],
                        title=title,
                        summary=title,
                        content=adapted[1],
                        source_sessions=["codex:sess-burst-1"],
                        scope="intra_batch",
                    ),
                    "project_dir": dec.project_dir,
                }
            )
    assert burst_verdicts[0].routed is True
    assert burst_verdicts[1].routed is False
    assert burst_verdicts[1].reason_code == "practice_duplicate_session"
    assert burst_verdicts[1].evidence["dedupe_guard"]["matched_target"] == reserved[0]["path"]
    assert burst_verdicts[2].routed is False
    assert burst_verdicts[2].reason_code == "practice_duplicate_session"

    # B) Legitimate multi-topic same-session allowed (orthogonal topic, j4 < 0.06)
    orthogonal_body = (
        "## 可执行做法\n\n"
        "1. 调整前端静态资源浏览器缓存指纹与灰度回滚清缓存脚本。\n"
        "2. 核对网关压缩算法协商头与分片传输超时设置。\n\n"
        "## 关键事实与边界\n\n"
        "仅作用于静态资源边缘分发节点。\n\n"
        "## 证据指针\n\n"
        "- `deploy/cdn/cache_headers.conf`\n"
    )
    dec_multi = gate.evaluate_route(
        relative_path=f"{PROJECTS}/{DEMO_PROJECT}/实战笔记/2026-12-15-cdn-headers.md",
        title="边缘缓存指纹治理",
        summary="静态资源灰度清缓存策略",
        content=orthogonal_body,
        wiki_route={"page_type": "project-practice-note", "project": DEMO_PROJECT, "reason": "独立主题"},
        action="create",
        source_sessions=["codex:sess-burst-1"],
        candidates=candidates,
        reserved_practice_cards=reserved,
    )
    assert dec_multi.routed is True, dec_multi.detail

    # C) Cross-session near-duplicate against on-disk practice card -> blocked as `practice_near_duplicate`
    disk_rel = f"{PROJECTS}/{DEMO_PROJECT}/实战笔记/2026-12-10-hikari-leak.md"
    disk_md = textwrap.dedent(
        """\
        ---
        title: HikariCP 连接池耗尽根因排查
        description: 症状：连接池耗尽；组件：HikariCP；环境：STG
        type: project-practice-note
        project_id: demo
        record_id: demo-20261210-hikari
        event_date: 2026-12-10
        load_policy: on_demand
        default_load: false
        created: 2026-12-10
        updated: 2026-12-10
        status: active
        sources: ["ai-flywheel session: codex:sess-old-1"]
        ---

        # HikariCP 连接池耗尽根因排查

        > 一句话结论：排查 HikariCP 连接池上限与慢查询持锁导致连接无法归还，需缩短事务粒度并开启泄漏检测。

        ## 可执行做法

        1. 排查 HikariCP 连接池上限与慢查询持锁导致连接无法归还。
        2. 缩短事务粒度并增加连接泄漏检测阈值 `leakDetectionThreshold`。

        ## 关键事实与边界

        高并发读写混合场景下触发。

        ## 证据指针

        - `src/db/pool_monitor.py`
        """
    )
    (wiki_root / disk_rel).write_text(disk_md, encoding="utf-8", newline="\n")
    rt.knowledge.sync_fts_index()

    cross_dec = gate.evaluate_route(
        relative_path=f"{PROJECTS}/{DEMO_PROJECT}/实战笔记/2026-12-15-hikari-again.md",
        title="HikariCP 连接池耗尽排查指南",
        summary="连接池耗尽与慢查询持锁导致连接无法归还",
        content=(
            "## 可执行做法\n\n"
            "1. 排查 HikariCP 连接池上限与慢查询持锁导致连接无法归还。\n"
            "2. 缩短事务粒度并开启 `leakDetectionThreshold` 泄漏检测。\n\n"
            "## 关键事实与边界\n\n"
            "高并发读写混合场景触发。\n\n"
            "## 证据指针\n\n"
            "- `src/db/pool_monitor.py`\n"
        ),
        wiki_route={"page_type": "project-practice-note", "project": DEMO_PROJECT, "reason": "连接池复盘"},
        action="create",
        source_sessions=["claude-code:sess-new-2"],
        candidates=candidates,
    )
    assert cross_dec.routed is False
    assert cross_dec.reason_code == "practice_near_duplicate"
    assert cross_dec.evidence["dedupe_guard"]["matched_target"] == disk_rel

    # D) Entity-slot guard: distinct `ddl` and `service-card` stems never collide even with identical boilerplate
    ddl_a = build_practice_fingerprint(
        path=f"{PROJECTS}/{DEMO_PROJECT}/数据库结构/orders.md",
        title="orders 表结构",
        summary="核心业务表字段与枚举",
        content="## 用途一行\n\n核心业务流水表，主键 id，状态字段 status。\n",
        source_sessions=["codex:sess-ddl-1"],
        knowledge_kind="ddl",
        entity_id="orders",
    )
    ddl_b = build_practice_fingerprint(
        path=f"{PROJECTS}/{DEMO_PROJECT}/数据库结构/payments.md",
        title="payments 表结构",
        summary="核心业务表字段与枚举",
        content="## 用途一行\n\n核心业务流水表，主键 id，状态字段 status。\n",
        source_sessions=["codex:sess-ddl-1"],
        knowledge_kind="ddl",
        entity_id="payments",
    )
    assert is_distinct_entity_keyed_slot(ddl_a, ddl_b) is True
    assert check_practice_duplicate(ddl_b, [ddl_a]) is None

    svc_a = build_practice_fingerprint(
        path=f"{PROJECTS}/{DEMO_PROJECT}/系统架构/svc-alpha.md",
        title="svc-alpha 服务卡",
        summary="标准微服务",
        content="## 职责一句话\n\n标准微服务网关转发节点。\n",
        source_sessions=["codex:sess-svc-1"],
        knowledge_kind="service-card",
        entity_id="svc-alpha",
    )
    svc_b = build_practice_fingerprint(
        path=f"{PROJECTS}/{DEMO_PROJECT}/系统架构/svc-beta.md",
        title="svc-beta 服务卡",
        summary="标准微服务",
        content="## 职责一句话\n\n标准微服务网关转发节点。\n",
        source_sessions=["codex:sess-svc-1"],
        knowledge_kind="service-card",
        entity_id="svc-beta",
    )
    assert is_distinct_entity_keyed_slot(svc_a, svc_b) is True
    assert check_practice_duplicate(svc_b, [svc_a]) is None


# ---------------------------------------------------------------------------
# 5. `dream.py`: canonical protection, restore helper, capped proposals
# ---------------------------------------------------------------------------


def test_dream_protects_canonical_pages_restores_misarchived_and_caps_compaction_proposals(tmp_path: Path):
    rt, wiki_root = _setup_demo_wiki(tmp_path)

    canonical_pages = {
        "wiki-知识库/topics-主题/distributed-locking.md": (
            "topic",
            "---\ntitle: 分布式锁设计\ndescription: 分布式锁主题\ntype: topic\ntags: [lock]\n"
            "sources: [src]\nconfidence: STATED\ncreated: 2026-01-01\nupdated: 2026-01-01\nstatus: active\n---\n\n# 分布式锁设计\n\n正文。\n",
        ),
        "wiki-知识库/entities-实体/RedisCluster.md": (
            "entity",
            "---\ntitle: RedisCluster\ndescription: 实体说明\ntype: entity\ntags: [redis]\n"
            "sources: [src]\nconfidence: STATED\ncreated: 2026-01-01\nupdated: 2026-01-01\nstatus: active\n---\n\n# RedisCluster\n\n正文。\n",
        ),
        "wiki-知识库/comparisons-对比分析/queue-compare.md": (
            "comparison",
            "---\ntitle: 队列选型对比\ndescription: 对比说明\ntype: comparison\ntags: [mq]\n"
            "sources: [src]\nconfidence: STATED\ncreated: 2026-01-01\nupdated: 2026-01-01\nstatus: active\n---\n\n# 队列选型对比\n\n正文。\n",
        ),
        "wiki-知识库/synthesis-综合分析/arch-synthesis.md": (
            "synthesis",
            "---\ntitle: 架构演进综合\ndescription: 综合分析\ntype: synthesis\ntags: [arch]\n"
            "sources: [src]\nconfidence: STATED\ncreated: 2026-01-01\nupdated: 2026-01-01\nstatus: active\n---\n\n# 架构演进综合\n\n正文。\n",
        ),
        f"{PROJECTS}/{DEMO_PROJECT}/系统架构/core-topology.md": (
            "project-architecture",
            "---\ntitle: 核心架构\ndescription: 架构说明\ntype: project-architecture\nproject_id: demo\n"
            "knowledge_kind: architecture\nload_policy: index_then_on_demand\ndefault_load: false\n"
            "created: 2026-01-01\nupdated: 2026-01-01\nstatus: active\n---\n\n# 核心架构\n\n正文。\n",
        ),
    }
    for rel, (_, content) in canonical_pages.items():
        p = wiki_root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="\n")

    stale_practice_rel = f"{PROJECTS}/{DEMO_PROJECT}/实战笔记/2026-01-05-stale-card.md"
    (wiki_root / stale_practice_rel).write_text(
        textwrap.dedent(
            """\
            ---
            title: 陈旧实战卡
            description: 症状：超时；组件：worker；环境：STG
            type: project-practice-note
            project_id: demo
            record_id: demo-20260105-stale
            event_date: 2026-01-05
            load_policy: on_demand
            default_load: false
            created: 2026-01-05
            updated: 2026-01-05
            status: active
            ---

            # 陈旧实战卡

            > 一句话结论：旧版本 worker 超时排查。

            ## 可执行做法

            1. 检查配置。

            ## 关键事实与边界

            已过时。

            ## 证据指针

            - `src/worker.py`
            """
        ),
        encoding="utf-8",
        newline="\n",
    )

    sens_rel = f"{PROJECTS}/{DEMO_PROJECT}/项目配置/database.md"
    (wiki_root / sens_rel).write_text(
        textwrap.dedent(
            """\
            ---
            title: Demo 数据库配置
            description: 敏感配置页
            type: project-config
            project_id: demo
            sensitivity: private_sensitive
            contains_credentials: true
            load_policy: explicit_or_task_required
            default_load: false
            created: 2026-01-01
            updated: 2026-01-01
            status: active
            ---

            # Demo 数据库配置

            ## 用途一行

            占位页。
            """
        ),
        encoding="utf-8",
        newline="\n",
    )

    rt.knowledge.sync_fts_index()

    # Seed knowledge_card_metrics so every indexed card looks old & zero-help
    for rel in [*canonical_pages.keys(), stale_practice_rel]:
        rt.db.upsert_knowledge_freshness(
            doc_path=rel,
            freshness_tier="evolving",
            last_verified_at="2025-01-01",
            valid_until="2025-06-01",
            freshness_state="fresh",
        )
    with rt.db.connect() as conn:
        for rel in [*canonical_pages.keys(), stale_practice_rel]:
            conn.execute(
                "UPDATE knowledge_card_metrics SET surface_count = 5, helped_count = 0 WHERE doc_path = ?",
                (rel,),
            )

    # Auto-archive MUST archive ONLY the episodic practice card, NEVER canonical non-practice pages!
    archived = rt.db.auto_archive_stale_zero_help_cards("2026-12-15", grace_days=30)
    assert [c["doc_path"] for c in archived] == [stale_practice_rel]

    with rt.db.connect() as conn:
        metrics_after = {
            r["doc_path"]: r["freshness_state"]
            for r in conn.execute("SELECT doc_path, freshness_state FROM knowledge_card_metrics").fetchall()
        }
    assert metrics_after[stale_practice_rel] == "archived"
    for canonical_rel in canonical_pages:
        assert metrics_after[canonical_rel] != "archived", f"Canonical page wrongly archived: {canonical_rel}"

    # Plant historical split-brain damage: misarchived canonical topic, orphan deleted row, and private_sensitive row
    topic_rel = "wiki-知识库/topics-主题/distributed-locking.md"
    orphan_rel = "wiki-知识库/topics-主题/deleted-ghost.md"
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE knowledge_card_metrics SET freshness_state = 'archived' WHERE doc_path = ?",
            (topic_rel,),
        )
        conn.execute(
            """
            INSERT INTO knowledge_card_metrics (doc_path, freshness_state, last_verified_at, valid_until, updated_at)
            VALUES (?, 'archived', '2025-01-01', '2025-06-01', '2025-01-01T00:00:00Z'),
                   (?, 'fresh', '2026-01-01', '2026-06-01', '2026-01-01T00:00:00Z')
            """,
            (orphan_rel, sens_rel),
        )

    repaired = restore_misarchived_canonical_cards(rt.db, rt.knowledge, today_ymd="2026-12-15")
    assert topic_rel in repaired["restored"]
    assert orphan_rel in repaired["orphan_removed"]
    assert sens_rel in repaired["sensitive_removed"]
    # Legitimately archived stale practice card stays archived
    with rt.db.connect() as conn:
        metrics_post = {
            r["doc_path"]: r["freshness_state"]
            for r in conn.execute("SELECT doc_path, freshness_state FROM knowledge_card_metrics").fetchall()
        }
    assert metrics_post[topic_rel] == "fresh"
    assert metrics_post[stale_practice_rel] == "archived"
    assert orphan_rel not in metrics_post
    assert sens_rel not in metrics_post

    # Seed 7 same-session multi-card clusters on disk to verify compaction proposal cap <= 5 and read-only safety
    for idx in range(1, 8):
        for copy_no in (1, 2):
            p = wiki_root / PROJECTS / DEMO_PROJECT / "实战笔记" / f"2026-12-1{copy_no}-cluster-{idx}.md"
            p.write_text(
                textwrap.dedent(
                    f"""\
                    ---
                    title: 集群告警主题{idx}第{copy_no}版
                    description: 症状：节点{idx}告警；组件：node-{idx}；环境：STG
                    type: project-practice-note
                    project_id: demo
                    record_id: demo-cluster-{idx}-{copy_no}
                    event_date: 2026-12-15
                    load_policy: on_demand
                    default_load: false
                    created: 2026-12-15
                    updated: 2026-12-15
                    status: active
                    sources: ["ai-flywheel session: codex:cluster-sess-{idx}"]
                    ---

                    # 集群告警主题{idx}第{copy_no}版

                    > 一句话结论：节点 {idx} 发生队列积压时需调整批处理并发上限。

                    ## 可执行做法

                    1. 扩容节点 {idx} 消费线程。

                    ## 关键事实与边界

                    仅针对集群分片 {idx}。

                    ## 证据指针

                    - `src/cluster/node_{idx}.py`
                    """
                ),
                encoding="utf-8",
                newline="\n",
            )

    def _wiki_digest() -> dict[str, str]:
        return {
            p.relative_to(wiki_root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(wiki_root.rglob("*.md"))
        }

    before_digest = _wiki_digest()
    preview = preview_dream_consolidation(rt.cfg, rt.db, knowledge_sink=rt.knowledge)
    assert 1 <= len(preview["wiki_compaction_proposals"]) <= MAX_WIKI_COMPACTION_PROPOSALS == 5
    run_res = run_dream_consolidation(rt.cfg, rt.db, knowledge_sink=rt.knowledge)
    assert 1 <= len(run_res["wiki_compaction_proposals"]) <= 5
    # Strictly read-only: Wiki disk state untouched byte-for-byte
    assert _wiki_digest() == before_digest

    # Backward compatibility when knowledge_sink is omitted (None)
    preview_no_sink = preview_dream_consolidation(rt.cfg, rt.db)
    run_no_sink = run_dream_consolidation(rt.cfg, rt.db)
    assert preview_no_sink["wiki_compaction_proposals"] == []
    assert run_no_sink["wiki_compaction_proposals"] == []


# ---------------------------------------------------------------------------
# 6. `status: superseded` excluded from FTS5 & `private_sensitive` off metrics
# ---------------------------------------------------------------------------


def test_superseded_excluded_from_fts_and_private_sensitive_excluded_from_metrics(tmp_path: Path):
    assert "superseded" in EXCLUDED_STATUSES
    rt, wiki_root = _setup_demo_wiki(tmp_path)

    active_rel = f"{PROJECTS}/{DEMO_PROJECT}/实战笔记/2026-12-15-active-card.md"
    superseded_rel = f"{PROJECTS}/{DEMO_PROJECT}/实战笔记/2026-12-15-old-tombstone.md"
    sensitive_rel = f"{PROJECTS}/{DEMO_PROJECT}/项目配置/vault-creds.md"

    active_md = textwrap.dedent(
        """\
        ---
        title: 活跃索引卡片
        description: 症状：量子缓存穿透；组件：cache-svc；环境：STG
        type: project-practice-note
        project_id: demo
        record_id: demo-active-1
        event_date: 2026-12-15
        load_policy: on_demand
        default_load: false
        created: 2026-12-15
        updated: 2026-12-15
        status: active
        ---

        # 活跃索引卡片

        > 一句话结论：量子缓存穿透应开启布隆过滤器。

        ## 可执行做法

        1. 开启布隆过滤器。

        ## 关键事实与边界

        STG 验证。

        ## 证据指针

        - `src/cache/bloom.py`
        """
    )
    rt.knowledge.write_document_verified(active_rel, active_md, action="create", sync_fts=False)
    (wiki_root / superseded_rel).write_text(
        textwrap.dedent(
            """\
            ---
            title: 已替代墓碑卡
            description: 症状：量子缓存穿透旧版；组件：cache-svc；环境：STG
            type: project-practice-note
            project_id: demo
            record_id: demo-old-1
            event_date: 2026-12-01
            load_policy: on_demand
            default_load: false
            created: 2026-12-01
            updated: 2026-12-15
            status: superseded
            ---

            # 已替代墓碑卡

            > 一句话结论：量子缓存穿透旧方案已被替代。

            ## 可执行做法

            1. 见新卡。

            ## 关键事实与边界

            已替代。

            ## 证据指针

            - `src/cache/legacy.py`
            """
        ),
        encoding="utf-8",
        newline="\n",
    )
    sensitive_md = textwrap.dedent(
        """\
        ---
        title: 敏感配置占位页
        description: 量子缓存穿透敏感配置
        type: project-config
        project_id: demo
        sensitivity: private_sensitive
        contains_credentials: true
        access_scope: local_personal_vault
        load_policy: explicit_or_task_required
        default_load: false
        created: 2026-12-15
        updated: 2026-12-15
        status: active
        ---

        # 敏感配置占位页

        ## 用途一行

        仅测试敏感页不入索引与指标台账。
        """
    )
    rt.knowledge.write_document_verified(sensitive_rel, sensitive_md, action="create", sync_fts=False)
    rt.knowledge.sync_fts_index()

    hits = rt.db.search_knowledge_fts("量子缓存穿透", limit=10)
    hit_paths = {h["doc_path"] for h in hits}
    assert active_rel in hit_paths
    assert superseded_rel not in hit_paths
    assert sensitive_rel not in hit_paths

    with rt.db.connect() as conn:
        metric_paths = {
            r["doc_path"]
            for r in conn.execute("SELECT doc_path FROM knowledge_card_metrics").fetchall()
        }
    assert active_rel in metric_paths
    assert sensitive_rel not in metric_paths


# ---------------------------------------------------------------------------
# 7. `content_contract` v2.0.0 fail-closed & schema-driven `superseded`
# ---------------------------------------------------------------------------


def test_content_contract_v2_fail_closed_and_superseded_schema_driven(tmp_path: Path):
    # A) Unsupported major version 2.0.0 fails closed on both loader and validator
    v2_root = tmp_path / "wiki-v2"
    v2_schema = _apply_schema_mutation(
        GOLDEN_DATA["base_schema"], {"op": "set_content_contract_version", "version": "2.0.0"}
    )
    _write_schema_file(v2_root, v2_schema)

    with pytest.raises(WikiGateError, match="2.0.0"):
        WikiSchemaLoader(v2_root).load()

    res_v2 = validate_document(
        applicable=True,
        schema_loader=lambda: v2_schema,
        relative_path="wiki-知识库/entities-实体/Demo.md",
        content="---\ntitle: Demo\ndescription: x\ntype: entity\ntags: [t]\nsources: [s]\nconfidence: STATED\ncreated: 2026-12-15\nupdated: 2026-12-15\nstatus: active\n---\n\n# Demo\n",
    )
    assert res_v2.ok is False
    assert any(iss["code"] == "SCHEMA_VERSION_UNSUPPORTED" for iss in res_v2.issues)

    # B) Undeclared `superseded` rejected; schema-declared `superseded` accepted by validator & excluded by FTS
    no_sup_schema = copy.deepcopy(GOLDEN_DATA["base_schema"])
    no_sup_schema["content_contract"]["status_semantics"].pop("superseded", None)
    no_sup_schema["content_contract"]["page_types"]["project-practice-note"]["allowed_status"] = [
        s
        for s in no_sup_schema["content_contract"]["page_types"]["project-practice-note"]["allowed_status"]
        if s != "superseded"
    ]
    sup_case = next(c for c in GOLDEN_DATA["cases"] if c["case_id"] == "TC02_status_superseded")

    rejected = validate_document(
        applicable=True,
        schema_loader=lambda: no_sup_schema,
        relative_path=sup_case["relative_path"],
        content=sup_case["content"],
    )
    assert rejected.ok is False
    assert any(iss["code"] == "STATUS_NOT_ALLOWED" for iss in rejected.issues)

    accepted = validate_document(
        applicable=True,
        schema_loader=lambda: GOLDEN_DATA["base_schema"],
        relative_path=sup_case["relative_path"],
        content=sup_case["content"],
    )
    assert accepted.ok is True, accepted.issues
    assert KnowledgeIndexMixin._parse_page(sup_case["content"]) is None


# ---------------------------------------------------------------------------
# 8. P03 backward-compat minimal prompt & schema-driven `service-card` rules
# ---------------------------------------------------------------------------


def test_p03_prompt_backward_compat_and_schema_driven_service_cards(tmp_path: Path):
    review_with_signals = {
        "findings": [
            {
                "session_key": "codex:p03-1",
                "title": "核实服务依赖",
                "worthy": True,
                "facts": ["已核实 order-dispatch-ms 依赖"],
                "domain_signals": {
                    **empty_domain_signals(),
                    "service_cards": [
                        {
                            "service_id": "order-dispatch-ms",
                            "repo": ["repo-dispatch"],
                            "databases": ["db_dispatch"],
                            "depends_on": ["order-core-ms"],
                            "pitfalls": [],
                        }
                    ],
                },
            }
        ],
        "eligible_promotions": [],
        "repeated_workflows": [],
    }
    review_plain = {
        **review_with_signals,
        "findings": [{k: v for k, v in review_with_signals["findings"][0].items() if k != "domain_signals"}],
    }

    # domain_signal_names collects service_id from service_cards
    assert domain_signal_names(review_with_signals["findings"]) == ["order-dispatch-ms"]

    # P02 prompt exposes generic service_cards schema
    sess = RegisterSessionRequest(
        client="codex",
        session_id="p02-svc",
        title="服务排查",
        project="demo",
        workspace="/work/demo",
        content="用户：核实 order-dispatch-ms 依赖。\n助手：已完成核实。",
    )
    from ai_flywheel.models import SessionRecord

    rec = SessionRecord(
        session_key="codex:p02-svc",
        client=sess.client,
        session_id=sess.session_id,
        title=sess.title,
        project=sess.project,
        workspace=sess.workspace,
    )
    p02_prompt = _build_p02_prompt([(rec, sess.content)], [], None, "daily")
    assert "service_cards" in p02_prompt
    assert '"service_id":"service-slug"' in p02_prompt

    # Backward compat A: no deposit_routing -> P03 prompt byte-identical regardless of domain_signals
    cards_only = RoutingCandidates(
        page_types=["project-practice-note"],
        projects=[{"dir_name": DEMO_PROJECT, "project_id": "demo", "description": "demo"}],
        deposit_routing=None,
    )
    for cand in (None, cards_only):
        p_sig = _build_p03_prompt(review_with_signals, [], None, 6, "lessons/", "daily", routing_candidates=cand)
        p_plain = _build_p03_prompt(review_plain, [], None, 6, "lessons/", "daily", routing_candidates=cand)
        assert p_sig == p_plain
        assert "PROJECT DOMAIN PAGES" not in p_sig
        assert "5. service_cards" not in p_sig

    # Backward compat B: deposit_routing WITHOUT a `service-card` template -> no rule 5 injected
    no_svc_schema = copy.deepcopy(GOLDEN_DATA["base_schema"])
    no_svc_schema["content_contract"]["deposit_routing"]["domains"] = [
        d for d in no_svc_schema["content_contract"]["deposit_routing"]["domains"] if d["domain"] != "系统架构"
    ]
    no_svc_deposit = DepositRouting.from_schema(no_svc_schema)
    no_svc_cand = RoutingCandidates(
        page_types=["project-practice-note", "project-algorithm", "project-config"],
        projects=[{"dir_name": DEMO_PROJECT, "project_id": "demo", "description": "demo"}],
        deposit_routing=no_svc_deposit,
    )
    text_no_svc = _p03_deposit_text(no_svc_cand)
    assert "PROJECT DOMAIN PAGES:" in text_no_svc
    assert "4. architecture_flows and business_calibers" in text_no_svc
    assert "5. service_cards" not in text_no_svc

    # Schema-driven C: deposit_routing WITH T4 `service-card` template -> rule 5 injected cleanly
    rt, _ = _setup_demo_wiki(tmp_path)
    full_cand = rt.knowledge.wiki_gate.routing_candidates()
    text_with_svc = _p03_deposit_text(full_cand)
    assert "5. service_cards, ONE SERVICE PER CARD" in text_with_svc
    assert '"knowledge_kind": "service-card"' in text_with_svc
    assert '"service_id": "<service_id>"' in text_with_svc
    assert "SECRET_LEAK_BLOCKED" in text_with_svc


# ---------------------------------------------------------------------------
# 9. Golden Contract Fixture Matrix (TC01–TC12)
# ---------------------------------------------------------------------------


def _profile_includes_status(schema: dict[str, Any], profile_name: str, status: str) -> bool:
    profiles = (schema.get("content_contract") or {}).get("scope_profiles") or {}
    profile = profiles.get(profile_name) or {}
    excluded = {str(s).strip().lower() for s in (profile.get("exclude_status") or [])}
    return status.strip().lower() not in excluded


def test_golden_fixture_has_12_cases():
    assert len(GOLDEN_DATA["cases"]) == 12
    assert [c["case_id"][:4] for c in GOLDEN_DATA["cases"]] == [f"TC{i:02d}" for i in range(1, 13)]


@pytest.mark.parametrize(
    "case",
    GOLDEN_DATA["cases"],
    ids=[c["case_id"] for c in GOLDEN_DATA["cases"]],
)
def test_golden_contract_fixture_matrix(tmp_path: Path, case: dict[str, Any]):
    wroot = tmp_path / case["case_id"]
    schema_fm = _apply_schema_mutation(GOLDEN_DATA["base_schema"], case.get("schema_mutation"))
    _write_schema_file(wroot, schema_fm)

    loader = WikiSchemaLoader(wroot)
    try:
        loaded_schema = loader.load()
        schema_load_ok = True
    except WikiGateError:
        loaded_schema = None
        schema_load_ok = False

    if not schema_load_ok:
        assert case["expected_verdict"] == "REJECT"
        assert "SCHEMA_LOAD_ERROR" in case["expected_codes"]
        return

    assert loaded_schema is not None
    if case["kind"] == "schema_only":
        assert case["expected_verdict"] == "ACCEPT"
        return

    rel = case["relative_path"]
    page_path = wroot / rel
    page_path.parent.mkdir(parents=True, exist_ok=True)
    raw_content = case["content"]
    if case.get("write_bom"):
        page_path.write_bytes(b"\xef\xbb\xbf" + raw_content.encode("utf-8"))
        content_for_check = page_path.read_text(encoding="utf-8", errors="replace")
    else:
        page_path.write_text(raw_content, encoding="utf-8", newline="\n")
        content_for_check = raw_content

    gate = validate_document(
        applicable=True,
        schema_loader=lambda s=loaded_schema: s,
        relative_path=rel,
        content=content_for_check,
    )
    actual_codes = sorted({iss["code"] for iss in gate.issues})
    parsed_fts = KnowledgeIndexMixin._parse_page(content_for_check)
    fts_indexed = parsed_fts is not None

    fm_dict, _ = parse_frontmatter(raw_content)
    fm_status = str((fm_dict or {}).get("status") or "").strip().lower()

    if case["kind"] == "scope_membership":
        in_formal = _profile_includes_status(loaded_schema, "formal_active", fm_status)
        in_full = _profile_includes_status(loaded_schema, "full_active", fm_status)
        verdict = "CONSISTENT_EXCLUDE" if (not in_formal and not in_full and not fts_indexed) else "INCLUDED"
        assert verdict == case["expected_verdict"]
        assert fts_indexed is case["expected_fts_indexed"]
        assert in_formal is case["expected_in_formal_active"]
        assert in_full is case["expected_in_full_active"]
        return

    actual_verdict = "ACCEPT" if gate.ok else "REJECT"
    assert actual_verdict == case["expected_verdict"], f"{case['case_id']} codes={actual_codes}"
    for expected_code in case["expected_codes"]:
        assert expected_code in actual_codes, f"{case['case_id']} missing {expected_code}; got {actual_codes}"
    if "expected_fts_indexed" in case:
        assert fts_indexed is case["expected_fts_indexed"]
    if "expected_in_formal_active" in case:
        assert _profile_includes_status(loaded_schema, "formal_active", fm_status) is case["expected_in_formal_active"]
    if "expected_in_full_active" in case:
        assert _profile_includes_status(loaded_schema, "full_active", fm_status) is case["expected_in_full_active"]
