"""Wiki 门禁在挂载 Wiki 根目录或 schema 契约缺失 / 不可读时失败关闭（fix-wiki-gate-missing-schema-fail-closed）。

`wiki_gate_enabled=true` 且 `knowledge_sink.type == local_markdown_wiki` 时，配置者的意图是每个
知识文档都经过 Wiki 门禁；根目录不存在、`.wiki-schema.md` 缺失或加载失败都不得静默降级为
「门禁不适用」。样例数据（会话、项目、文档）全部是虚构的。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from ai_flywheel.adapters.runners import OpenAICompatibleRunner
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.doctor import run_doctor
from ai_flywheel.models import NodeExecution, RegisterSessionRequest, RunStatus, SessionStatus, WorkflowRunRecord
from ai_flywheel.plugins.contracts import SCHEMA_FILE_NAME
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parents[2]

SCHEMA = """---
title: Test Wiki Schema
description: Minimal schema for Wiki gate fail-closed coverage
type: protocol
created: 2026-11-23
updated: 2026-11-23
status: active
core_contract:
  version: "2.1"
  core_files: [.wiki-schema.md]
  required_fields: [title, description, type, created, updated]
partition_contract:
  version: "1.0"
  partitions:
    projects:
      root: wiki-知识库/projects-项目
content_contract:
  version: "1.4.1"
  page_types:
    project-practice-index:
      partition: projects
      required_fields: [title, description, type, project_id, created, updated, status]
      path_pattern: "^[^/]+/实战笔记/笔记索引\\\\.md$"
      allowed_status: [active]
    project-practice-note:
      partition: projects
      required_fields: [title, description, type, project_id, record_id, event_date, load_policy, default_load, created, updated, status]
      path_pattern: "^[^/]+/实战笔记/[^/]+\\\\.md$"
      allowed_status: [active]
---
"""

INDEX_PAGE = """---
title: alpha 索引
description: alpha 实战经验卡索引
type: project-practice-index
project_id: alpha
created: 2026-11-23
updated: 2026-11-23
status: active
---

# alpha 索引
"""

PROJECT_DIR = Path("wiki-知识库") / "projects-项目" / "alpha" / "实战笔记"
DOWNSTREAM_NODES = ("P01_BEGIN", "P02_REVIEW", "P03_ROUTE_PLAN", "P04_WRITE_VERIFY", "P05_SETTLE", "P06_REPORT", "P07_DELIVER")


def _wiki_tree(root: Path, *, schema: str | None = SCHEMA) -> None:
    """Create the mounted Wiki's project tree and, unless told otherwise, its schema contract."""
    project = root / PROJECT_DIR
    project.mkdir(parents=True)
    (project / "笔记索引.md").write_text(INDEX_PAGE, encoding="utf-8")
    if schema is not None:
        (root / SCHEMA_FILE_NAME).write_text(schema, encoding="utf-8")


def _runtime(base: Path, *, root: Path, gate_enabled: bool = True) -> FlywheelRuntime:
    shutil.copytree(REPO_ROOT / "profile", base / "profile")
    skills = base / "skills"
    skills.mkdir(exist_ok=True)
    cfg = FlywheelConfig(base_dir=base)
    cfg.capabilities.skills_dirs = [str(skills)]
    cfg.workflow.approval_mode = "auto"
    cfg.safety_valves.auto_approve_writes = True
    cfg.knowledge_sink.type = "local_markdown_wiki"
    cfg.knowledge_sink.root = str(root)
    cfg.knowledge_sink.allowed_write_prefixes = ["lessons/", "wiki-知识库/"]
    cfg.knowledge_sink.wiki_gate_enabled = gate_enabled
    cfg.knowledge_sink.wiki_gate_require_scripts = False
    cfg.delivery.feishu_cli.enabled = False
    cfg.delivery.webhook.enabled = False
    cfg.sessions.scan_sources = []
    cfg.runner.mode = "api"
    cfg.runner.api.base_url = "http://127.0.0.1:9999/v1"
    cfg.runner.api.model = "mock-model"
    return FlywheelRuntime(cfg, skip_fts_sync=True)


def _register(rt: FlywheelRuntime, workspace: Path) -> str:
    rt.register_session(
        RegisterSessionRequest(
            client="codex",
            session_id="alpha-1",
            title="索引提交边界",
            project="alpha",
            workspace=str(workspace),
            summary="项目索引必须随主卡一起进入回执",
            content="用户：提交卡片。助手：同时登记项目索引。",
        )
    )
    return "codex:alpha-1"


class _FakeModel:
    """P02 reviews the session, P03 plans one routable knowledge document."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def __call__(self, prompt: str, system_prompt: str) -> str:
        self.prompts.append(prompt)
        if prompt.startswith("You are the P02 Review Worker"):
            return json.dumps(
                {
                    "findings": [
                        {
                            "session_key": "codex:alpha-1",
                            "client": "codex",
                            "project": "alpha",
                            "title": "索引提交边界",
                            "worthy": True,
                            "category": "project",
                            "skip_reason": "",
                            "facts": ["项目索引必须随主卡一起登记"],
                            "anomalies": [],
                            "tags": ["alpha"],
                            "suggest_rule": False,
                            "skill_route": {"hit": False, "action": "none", "target_skill": "", "reason": "单次任务"},
                        }
                    ],
                    "mistakes": [],
                    "dissents": [],
                    "repeated_workflows": [],
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "planned_writes": [
                    {
                        "target_kind": "knowledge_doc",
                        "title": "接口超时排查复盘",
                        "relative_path": "lessons/2026-11-25-api-timeout.md",
                        "action": "create",
                        "summary": "记录接口超时的根因与修复方式",
                        "wiki_route": {
                            "page_type": "project-practice-note",
                            "project": "alpha",
                            "reason": "会话工作区属于 alpha",
                        },
                        "content_preview": (
                            "---\ntitle: 接口超时排查复盘\n---\n\n"
                            "# 接口超时排查复盘\n\n## 事实回顾\n- **接口**在高峰期出现超时，根因是连接池上限过小。\n"
                        ),
                    }
                ]
            },
            ensure_ascii=False,
        )


def _node(run: WorkflowRunRecord, node_id: str) -> NodeExecution:
    return next(n for n in run.nodes if n.node_id == node_id)


def _files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def _run_failed_payload(rt: FlywheelRuntime, run: WorkflowRunRecord) -> dict[str, Any]:
    return next(
        row["payload"]
        for row in rt.db.list_audit_events(entity_type="workflow_run", entity_id=run.run_id, limit=100)
        if row["event_type"] == "run_failed"
    )


# ---------------------------------------------------------------- positive control


def test_a_complete_schema_wiki_still_plans_and_writes_the_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """The fixture's canned plan does write a document when the gate is ready."""
    root = tmp_path / "wiki"
    _wiki_tree(root)
    rt = _runtime(tmp_path, root=root)
    key = _register(rt, tmp_path / "alpha")
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", _FakeModel())

    run = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=[key], auto_approve_override=True
    )

    assert run.status == RunStatus.PASS, run.error
    assert len(run.planned_writes) == 1
    written = root / run.planned_writes[0].relative_path
    assert written.is_file()
    assert rt.db.get_session(key).status == SessionStatus.PROCESSED


# ---------------------------------------------------------------- fail closed


def test_enabled_gate_with_missing_schema_fails_before_any_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = tmp_path / "wiki"
    _wiki_tree(root, schema=None)
    before = _files(root)
    rt = _runtime(tmp_path, root=root)
    key = _register(rt, tmp_path / "alpha")
    model = _FakeModel()
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", model)

    run = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=[key], auto_approve_override=True
    )

    assert run.status == RunStatus.FAILED
    p00 = _node(run, "P00_PREPARE")
    assert p00.status.value == "FAILED"
    assert "WIKI_GATE_SCHEMA_MISSING" in (p00.error or "")
    assert SCHEMA_FILE_NAME in (p00.error or "")
    assert str(root) in (p00.error or "")
    assert "节点执行失败" in p00.summary
    assert [_node(run, node_id).status.value for node_id in DOWNSTREAM_NODES] == ["SKIPPED"] * len(DOWNSTREAM_NODES)
    assert _files(root) == before
    assert rt.db.get_session(key).status == SessionStatus.PENDING
    assert _run_failed_payload(rt, run)["reason_code"] == "WIKI_GATE_SCHEMA_MISSING"
    assert model.prompts == []


def test_enabled_gate_with_missing_root_fails_before_any_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = tmp_path / "wiki"  # never created
    rt = _runtime(tmp_path, root=root)
    key = _register(rt, tmp_path / "alpha")
    model = _FakeModel()
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", model)

    run = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=[key], auto_approve_override=True
    )

    assert run.status == RunStatus.FAILED
    p00 = _node(run, "P00_PREPARE")
    assert p00.status.value == "FAILED"
    assert "WIKI_GATE_ROOT_MISSING" in (p00.error or "")
    assert str(root) in (p00.error or "")
    assert not root.exists()
    assert rt.db.get_session(key).status == SessionStatus.PENDING
    assert _run_failed_payload(rt, run)["reason_code"] == "WIKI_GATE_ROOT_MISSING"
    assert model.prompts == []


@pytest.mark.parametrize(
    ("schema_text", "detail"),
    [
        (SCHEMA.replace("\ncontent_contract:\n", "\ncontent_contracts:\n"), "content_contract"),
        ("---\ncore_contract: [unclosed\n---\n", "cannot be loaded"),
    ],
    ids=["missing-machine-block", "invalid-yaml"],
)
def test_enabled_gate_with_unreadable_schema_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, schema_text: str, detail: str
):
    root = tmp_path / "wiki"
    _wiki_tree(root, schema=schema_text)
    before = _files(root)
    rt = _runtime(tmp_path, root=root)
    key = _register(rt, tmp_path / "alpha")
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", _FakeModel())

    run = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=[key], auto_approve_override=True
    )

    assert run.status == RunStatus.FAILED
    p03 = _node(run, "P03_ROUTE_PLAN")
    assert p03.status.value == "FAILED"
    assert "WIKI_GATE_SCHEMA_UNREADABLE" in (p03.error or "")
    assert detail in (p03.error or "")
    assert _files(root) == before
    assert rt.db.get_session(key).status == SessionStatus.PENDING
    assert _run_failed_payload(rt, run)["reason_code"] == "WIKI_GATE_SCHEMA_UNREADABLE"


def test_schema_removed_between_approval_and_p04_fails_before_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = tmp_path / "wiki"
    _wiki_tree(root)
    rt = _runtime(tmp_path, root=root)
    rt.cfg.workflow.approval_mode = "always"
    rt.cfg.safety_valves.auto_approve_writes = False
    key = _register(rt, tmp_path / "alpha")
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", _FakeModel())

    paused = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=[key], auto_approve_override=False
    )
    assert paused.status == RunStatus.AWAITING_APPROVAL
    approved_rel = paused.planned_writes[0].relative_path
    (root / SCHEMA_FILE_NAME).unlink()
    before = _files(root)

    finished = rt.orchestrator.approve_and_resume(paused.run_id)

    assert finished.status == RunStatus.FAILED
    p04 = _node(finished, "P04_WRITE_VERIFY")
    assert p04.status.value == "FAILED"
    assert "WIKI_GATE_SCHEMA_MISSING" in (p04.error or "")
    assert _files(root) == before
    assert not (root / approved_rel).exists()
    assert rt.db.get_session(key).status == SessionStatus.PENDING


def test_disabled_gate_keeps_the_existing_no_schema_behaviour(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """With the gate disabled a missing schema stays "not applicable" and the write proceeds."""
    root = tmp_path / "wiki"
    root.mkdir()
    rt = _runtime(tmp_path, root=root, gate_enabled=False)
    key = _register(rt, tmp_path / "alpha")
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", _FakeModel())

    run = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=[key], auto_approve_override=True
    )

    assert run.status == RunStatus.PASS, run.error
    assert (root / "lessons" / "2026-11-25-api-timeout.md").is_file()
    assert rt.db.get_session(key).status == SessionStatus.PROCESSED


# ---------------------------------------------------------------- doctor


def test_doctor_fails_a_mounted_wiki_without_schema_when_the_gate_is_enabled(tmp_path: Path):
    root = tmp_path / "wiki"
    root.mkdir()
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.knowledge_sink.type = "local_markdown_wiki"
    cfg.knowledge_sink.root = str(root)
    cfg.knowledge_sink.wiki_gate_enabled = True
    cfg.knowledge_sink.wiki_gate_require_scripts = False

    report = run_doctor(cfg)
    sink = next(check for check in report["checks"] if check["name"] == "knowledge_sink")
    assert sink["status"] == "FAIL"
    assert SCHEMA_FILE_NAME in sink["detail"]
    assert report["ok"] is False

    cfg.knowledge_sink.wiki_gate_enabled = False
    report = run_doctor(cfg)
    sink = next(check for check in report["checks"] if check["name"] == "knowledge_sink")
    assert sink["status"] == "PASS"
    assert "not applicable" in sink["detail"]
