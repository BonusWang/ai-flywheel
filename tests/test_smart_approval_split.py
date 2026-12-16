"""Smart approval stratification, routine/sensitive same-batch split, P03 pre-write gate & automations policy API."""
from __future__ import annotations

import json
import shutil
import textwrap
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from ai_flywheel.adapters.channels.webhook import build_webhook_payload
from ai_flywheel.adapters.runners import OpenAICompatibleRunner
from ai_flywheel.app import create_app
from ai_flywheel.config import FlywheelConfig, WorkflowConfig
from ai_flywheel.core.orchestrator import WorkflowOrchestrator
from ai_flywheel.models import (
    INCIDENT_APPROVAL_REASON,
    NodeStatus,
    PlannedWrite,
    RegisterSessionRequest,
    RunStatus,
    SessionStatus,
    is_sensitive_write,
)
from ai_flywheel.plugins.feishu.card import is_sensitive, render_ask_card
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parent.parent

PRIVATE_SENSITIVE_DRAFT = (
    "---\n"
    "title: database\n"
    "description: 私有数据库配置\n"
    "type: project-config\n"
    "sensitivity: private_sensitive\n"
    "load_policy: explicit_or_task_required\n"
    "default_load: false\n"
    "access_scope: local-only\n"
    "---\n\n"
    "# database\n\n## 连接信息\n\n- 仅本地维护。\n"
)

CREDENTIALS_DRAFT = (
    "---\n"
    "title: vault\n"
    "description: 凭据索引页\n"
    "type: project-config\n"
    "contains_credentials: true\n"
    "load_policy: explicit_or_task_required\n"
    "default_load: false\n"
    "access_scope: local-only\n"
    "---\n\n"
    "# vault\n\n## 连接信息\n\n- 仅本地维护。\n"
)

PUBLIC_CONFIG_DRAFT = (
    "---\n"
    "title: service-endpoints\n"
    "description: 服务公开端口配置\n"
    "type: project-config\n"
    "load_policy: explicit_or_task_required\n"
    "default_load: false\n"
    "---\n\n"
    "# service-endpoints\n\n## 端口说明\n\n- API 默认端口 8080。\n"
)

INCIDENT_DRAFT = (
    "---\n"
    "title: 缓存误清复盘\n"
    "description: 清理构建缓存时误删共享目录。\n"
    "type: incident\n"
    "created: 2026-11-28\n"
    "updated: 2026-11-28\n"
    "status: active\n"
    "load_policy: on_demand\n"
    "---\n\n"
    "# 缓存误清复盘\n\n"
    "## 定性\n\n操作范围越界。\n\n"
    "## 事实核验\n\n- 执行清理命令前未确认目标路径。\n\n"
    "## 根因\n\n未先列目录预览。\n\n"
    "## 治本规则\n\n- 删除前先 dry-run。\n\n"
    "## 证据指针\n\n- codex:s1\n"
)

PRIVATE_INCIDENT_DRAFT = (
    "---\n"
    "title: 凭据误提交复盘\n"
    "description: 私密事故卡。\n"
    "type: incident\n"
    "sensitivity: private_sensitive\n"
    "created: 2026-11-28\n"
    "updated: 2026-11-28\n"
    "status: active\n"
    "load_policy: on_demand\n"
    "---\n\n"
    "# 凭据误提交复盘\n\n## 定性\n\n私密记录。\n"
)

WIKI_SCHEMA = textwrap.dedent(
    """\
    ---
    title: Test Wiki Schema
    description: Minimal schema for smart approval & precheck tests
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
        incidents:
          root: wiki-知识库/incidents-事故
          allowed_subdirectories:
            - ai-incidents
    content_contract:
      schema_id: test-content-contract
      version: "1.4.1"
      legacy_type_aliases: {}
      scope_profiles:
        formal_active:
          partition_ids: [projects, incidents]
      page_types:
        project-practice-index:
          partition: projects
          required_fields: [title, description, type, project_id, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/笔记索引\\\\.md$"
          allowed_status: [active, deprecated, archived]
        project-practice-note:
          partition: projects
          required_fields: [title, description, type, project_id, record_id, event_date, load_policy, default_load, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/[^/]+\\\\.md$"
          allowed_status: [active, deprecated, archived]
        project-practice-lite:
          partition: projects
          required_fields: [title, description, type, project_id, record_id, load_policy, default_load, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/[^/]+\\\\.md$"
          allowed_status: [active, deprecated, archived]
        project-config:
          partition: projects
          required_fields: [title, description, type, project_id, knowledge_kind, load_policy, default_load, created, updated, status]
          path_pattern: "^[^/]+/项目配置/[^/]+\\\\.md$"
          allowed_status: [active, deprecated, archived]
          load_policy: explicit_or_task_required
          knowledge_kind_values: [config]
        incident:
          partition: incidents
          required_fields: [title, description, type, created, updated, status]
          path_pattern: "^ai-incidents/[^/]+\\\\.md$"
          allowed_status: [active, resolved, archived]
          load_policy: on_demand
      project_template_contract:
        version: "1.0"
        templates:
          - id: T6
            name: 项目配置
            page_type: project-config
            knowledge_kind: config
            load_policy: explicit_or_task_required
            body_sections: ["用途一行", "环境与配置表", "坑与边界"]
      deposit_routing:
        version: "1.1"
        rule: "项目配置页落到 项目配置 目录"
        domains:
          - domain: 项目配置
            trigger: "会话查证了项目环境、端口或连库配置"
            target: "{project}/项目配置/"
            template: T6
    ---

    # Test Wiki Schema
    """
)


def _make_runtime(
    tmp_path: Path,
    *,
    approval_mode: str = "smart",
    smart_auto_approve_incidents: bool = False,
    smart_auto_approve_project_config: bool = False,
    split_routine_and_sensitive: bool = False,
    high_write_count_threshold: int = 6,
    with_wiki: bool = False,
) -> FlywheelRuntime:
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir(exist_ok=True)
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.capabilities.skills_dirs = [str(skills_dir)]
    cfg.sessions.scan_sources = []
    cfg.workflow.approval_mode = approval_mode
    cfg.workflow.high_write_count_threshold = high_write_count_threshold
    cfg.workflow.smart_auto_approve_incidents = smart_auto_approve_incidents
    cfg.workflow.smart_auto_approve_project_config = smart_auto_approve_project_config
    cfg.workflow.split_routine_and_sensitive = split_routine_and_sensitive
    cfg.runner.mode = "api"
    cfg.runner.api.base_url = "http://127.0.0.1:9999/v1"
    cfg.runner.api.model = "mock-model"
    if with_wiki:
        wiki_root = tmp_path / "wiki"
        (wiki_root / "wiki-知识库" / "projects-项目" / "alpha-app" / "实战笔记").mkdir(parents=True)
        (wiki_root / "wiki-知识库" / "projects-项目" / "alpha-app" / "项目配置").mkdir(parents=True)
        (wiki_root / "wiki-知识库" / "incidents-事故" / "ai-incidents").mkdir(parents=True)
        (wiki_root / ".wiki-schema.md").write_text(WIKI_SCHEMA, encoding="utf-8")
        index_fm = {
            "title": "alpha-app 索引",
            "description": "alpha-app 实战经验卡索引",
            "type": "project-practice-index",
            "project_id": "alpha-app",
            "created": "2026-11-23",
            "updated": "2026-11-23",
            "status": "active",
        }
        (
            wiki_root / "wiki-知识库" / "projects-项目" / "alpha-app" / "实战笔记" / "笔记索引.md"
        ).write_text(
            f"---\n{yaml.safe_dump(index_fm, allow_unicode=True, sort_keys=False)}---\n\n# alpha-app 索引\n",
            encoding="utf-8",
        )
        cfg.knowledge_sink.type = "local_markdown_wiki"
        cfg.knowledge_sink.root = str(wiki_root)
        cfg.knowledge_sink.allowed_write_prefixes = ["wiki-知识库/"]
        cfg.knowledge_sink.wiki_gate_require_scripts = False
    return FlywheelRuntime(cfg, skip_fts_sync=True)


def _register_session(rt: FlywheelRuntime, session_id: str = "s1", project: str = "alpha-app") -> str:
    rt.register_session(
        RegisterSessionRequest(
            client="codex",
            session_id=session_id,
            title="连接池排查与自动化部署",
            project=project,
            workspace=f"/work/{project}",
            summary="排查连接池超时并整理复用步骤",
            content="用户：连接池报错怎么排查？助手：检查上限并补充验证脚本，测试全部通过。",
        )
    )
    return f"codex:{session_id}"


def _review_payload(session_key: str, *, with_mistake: bool = False) -> dict[str, Any]:
    mistakes = (
        [
            {
                "root_cause_key": "missing-timeout-guard",
                "severity_grade": "yellow_caught",
                "title": "缺少超时保护",
                "phenomenon": "请求长时间阻塞",
                "truth": "显式设置连接与读超时",
                "thinking_root_cause": "默认库配置未核验",
                "caught_by": "self",
                "session_key": session_key,
            }
        ]
        if with_mistake
        else []
    )
    return {
        "findings": [
            {
                "session_key": session_key,
                "client": "codex",
                "project": "alpha-app",
                "title": "连接池排查与自动化部署",
                "worthy": True,
                "category": "project",
                "skip_reason": "",
                "facts": ["连接池默认上限偏小", "已整理成可复用排查步骤"],
                "anomalies": [],
                "tags": ["alpha-app"],
                "suggest_rule": False,
                "skill_route": {
                    "hit": False,
                    "action": "create",
                    "target_skill": "pool-triage",
                    "reason": "重复出现的排查步骤",
                },
            }
        ],
        "mistakes": mistakes,
        "dissents": [],
        "repeated_workflows": [],
    }


def _mock_model(review: dict[str, Any], planned_writes: list[dict[str, Any]]):
    def _call(self, prompt: str, system_prompt: str) -> str:
        if prompt.startswith("You are the P02 Review Worker"):
            return json.dumps(review, ensure_ascii=False)
        return json.dumps({"planned_writes": planned_writes}, ensure_ascii=False)

    return _call


def _routine_note_item(session_key: str, *, slug: str = "pool-note", title: str = "连接池排查复盘") -> dict[str, Any]:
    return {
        "target_kind": "knowledge_doc",
        "action": "create",
        "title": title,
        "summary": "记录连接池超时排查过程与修复方式。",
        "relative_path": f"lessons/2026-11-28-{slug}.md",
        "source_session_keys": [session_key],
        "content_preview": f"# {title}\n\n## 事实回顾\n- 连接池上限从 5 调至 32，验证通过。\n",
    }


def _skill_create_item(session_key: str, *, slug: str = "pool-triage", title: str = "连接池排障助手") -> dict[str, Any]:
    return {
        "target_kind": "skill_improvement",
        "action": "create",
        "title": title,
        "summary": "标准化连接池排障检查流程。",
        "relative_path": f"{slug}/SKILL.md",
        "source_session_keys": [session_key],
        "content_preview": (
            f"---\nname: {slug}\ndescription: 标准化连接池排障检查流程\n---\n\n"
            "# 连接池排障\n\n1. 检查活跃连接数。\n2. 核对超时参数。\n"
        ),
    }


def _skill_update_item(session_key: str, *, slug: str = "pool-triage", title: str = "连接池排障补充") -> dict[str, Any]:
    return {
        "target_kind": "skill_improvement",
        "action": "update",
        "title": title,
        "summary": "补充连接泄漏定位步骤。",
        "relative_path": f"{slug}/SKILL.md",
        "source_session_keys": [session_key],
        "content_preview": "## 连接泄漏核查\n\n- 对比连接创建与释放栈。\n",
    }


# ---------------------------------------------------------------- 1. Defaults & Predicate SSOT


def test_defaults_preserve_backward_compatible_safety_policy():
    wf = WorkflowConfig()
    assert wf.smart_auto_approve_incidents is False
    assert wf.smart_auto_approve_project_config is False
    assert wf.split_routine_and_sensitive is False

    incident = PlannedWrite(
        target_kind="knowledge_doc",
        action="create",
        title="缓存误清复盘",
        summary="事故卡",
        relative_path="lessons/ai-incidents/2026-11-28-cache.md",
        wiki_route={"page_type": "incident", "project": None},
        content_preview=INCIDENT_DRAFT,
    )
    pub_cfg = PlannedWrite(
        target_kind="knowledge_doc",
        action="update",
        title="service-endpoints",
        summary="公开端口配置",
        relative_path="projects/alpha/项目配置/service-endpoints.md",
        wiki_route={"page_type": "project-config", "project": "alpha"},
        content_preview=PUBLIC_CONFIG_DRAFT,
    )
    priv_cfg = PlannedWrite(
        target_kind="knowledge_doc",
        action="update",
        title="database",
        summary="含凭据配置",
        relative_path="projects/alpha/项目配置/database.md",
        wiki_route={"page_type": "project-config", "project": "alpha"},
        content_preview=PRIVATE_SENSITIVE_DRAFT,
    )
    cred_cfg = PlannedWrite(
        target_kind="knowledge_doc",
        action="create",
        title="vault",
        summary="凭据页",
        relative_path="projects/alpha/项目配置/vault.md",
        wiki_route={"page_type": "project-config", "project": "alpha"},
        content_preview=CREDENTIALS_DRAFT,
    )
    skill_create = PlannedWrite(
        target_kind="skill_improvement",
        action="create",
        title="新建 Skill",
        summary="s",
        requires_approval=False,
    )
    skill_update = PlannedWrite(
        target_kind="skill_improvement",
        action="update",
        title="更新 Skill",
        summary="s",
        requires_approval=False,
    )

    # Default flags = False: both incident and project-config remain sensitive.
    assert is_sensitive_write(incident) is True
    assert is_sensitive_write(pub_cfg) is True
    assert is_sensitive_write(priv_cfg) is True
    assert is_sensitive_write(cred_cfg) is True
    assert is_sensitive_write(skill_create) is True
    assert is_sensitive_write(skill_update) is True

    # Opt-in incident exemption: non-private incident becomes routine; private incident & Skills stay sensitive.
    assert is_sensitive_write(incident, allow_auto_incidents=True) is False
    priv_incident = incident.model_copy(update={"content_preview": PRIVATE_INCIDENT_DRAFT})
    assert is_sensitive_write(priv_incident, allow_auto_incidents=True) is True
    assert is_sensitive_write(skill_create, allow_auto_incidents=True, allow_auto_project_config=True) is True
    assert is_sensitive_write(skill_update, allow_auto_incidents=True, allow_auto_project_config=True) is True

    # Opt-in project-config exemption: non-private project-config becomes routine; private/credential ALWAYS sensitive!
    assert is_sensitive_write(pub_cfg, allow_auto_project_config=True) is False
    assert is_sensitive_write(priv_cfg, allow_auto_project_config=True) is True
    assert is_sensitive_write(cred_cfg, allow_auto_project_config=True) is True

    # Feishu card & Webhook agree with the canonical predicate.
    pub_dict = pub_cfg.model_dump(mode="json")
    priv_dict = priv_cfg.model_dump(mode="json")
    inc_dict = incident.model_dump(mode="json")
    assert is_sensitive(inc_dict, allow_auto_incidents=True) is False
    assert is_sensitive(pub_dict, allow_auto_project_config=True) is False
    assert is_sensitive(priv_dict, allow_auto_project_config=True) is True
    wh = build_webhook_payload(
        event_type="awaiting_approval",
        run_id="run-1",
        planned_writes=[inc_dict, pub_dict, priv_dict, skill_create],
        allow_auto_incidents=True,
        allow_auto_project_config=True,
    )
    assert [w["sensitive"] for w in wh["planned_writes"]] == [False, False, True, True]

    # Under `auto`, allow_auto_incidents releases non-private incidents but STILL holds private pages.
    assert WorkflowOrchestrator._needs_manual_approval([incident], "auto") == (True, [INCIDENT_APPROVAL_REASON])
    assert WorkflowOrchestrator._needs_manual_approval([incident], "auto", allow_auto_incidents=True) == (False, [])
    paused_priv, reasons_priv = WorkflowOrchestrator._needs_manual_approval(
        [priv_incident], "auto", allow_auto_incidents=True
    )
    assert paused_priv is True and reasons_priv


# ---------------------------------------------------------------- 2. End-to-End Smart Stratification


def test_smart_auto_approve_incidents_passes_non_private_but_holds_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _make_runtime(
        tmp_path,
        approval_mode="smart",
        smart_auto_approve_incidents=True,
    )
    skey = _register_session(rt, "inc-1")
    incident_item = {
        "target_kind": "knowledge_doc",
        "action": "create",
        "title": "缓存误清复盘",
        "summary": "清理缓存范围越界复盘",
        "relative_path": "lessons/ai-incidents/2026-11-28-cache.md",
        "source_session_keys": [skey],
        "wiki_route": {"page_type": "incident", "project": None, "reason": "协作事故"},
        "content_preview": INCIDENT_DRAFT,
    }
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(_review_payload(skey), [incident_item]),
    )
    run = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey])
    assert run.status == RunStatus.PASS, run.error
    assert len(run.planned_writes) == 1
    assert run.planned_writes[0].requires_approval is False
    assert run.planned_writes[0].approval_reason == ""
    assert (rt.knowledge.root / "lessons/ai-incidents/2026-11-28-cache.md").is_file()

    # Private incident STILL pauses even with smart_auto_approve_incidents=True.
    skey2 = _register_session(rt, "inc-2")
    private_incident_item = {
        **incident_item,
        "title": "凭据误提交复盘",
        "relative_path": "lessons/ai-incidents/2026-11-28-private-inc.md",
        "source_session_keys": [skey2],
        "content_preview": PRIVATE_INCIDENT_DRAFT,
    }
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(_review_payload(skey2), [private_incident_item]),
    )
    run2 = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey2])
    assert run2.status == RunStatus.AWAITING_APPROVAL
    assert run2.planned_writes[0].requires_approval is True


def test_smart_auto_approve_project_config_passes_public_but_holds_draft_and_disk_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _make_runtime(
        tmp_path,
        approval_mode="smart",
        smart_auto_approve_project_config=True,
        with_wiki=True,
    )
    wiki_root = rt.knowledge.root

    # Seed two project-config pages on disk: one public, one with contains_credentials: true
    public_rel = "wiki-知识库/projects-项目/alpha-app/项目配置/service-ports.md"
    private_disk_rel = "wiki-知识库/projects-项目/alpha-app/项目配置/db-credentials.md"
    (wiki_root / public_rel).write_text(
        textwrap.dedent(
            """\
            ---
            title: service-ports
            description: 服务公开端口配置
            type: project-config
            project_id: alpha-app
            knowledge_kind: config
            load_policy: explicit_or_task_required
            default_load: false
            created: 2026-11-20
            updated: 2026-11-20
            status: active
            ---

            # service-ports

            ## 用途一行

            - 记录服务端口。

            ## 环境与配置表

            | 服务 | 端口 |
            | --- | --- |
            | gateway | 8080 |

            ## 坑与边界

            - 仅开放内网。
            """
        ),
        encoding="utf-8",
    )
    (wiki_root / private_disk_rel).write_text(
        textwrap.dedent(
            """\
            ---
            title: db-credentials
            description: 数据库连接配置（含凭据标记）
            type: project-config
            project_id: alpha-app
            knowledge_kind: config
            load_policy: explicit_or_task_required
            default_load: false
            contains_credentials: true
            access_scope: local-only
            created: 2026-11-20
            updated: 2026-11-20
            status: active
            ---

            # db-credentials

            ## 用途一行

            - 记录受控数据库入口。

            ## 环境与配置表

            | 环境 | 说明 |
            | --- | --- |
            | sit | 本地凭据库 |

            ## 坑与边界

            - 严禁明文外发。
            """
        ),
        encoding="utf-8",
    )

    # Case A: Non-private project-config update auto-passes under smart_auto_approve_project_config=True.
    skey1 = _register_session(rt, "cfg-pub")
    pub_update = {
        "target_kind": "knowledge_doc",
        "action": "update",
        "title": "service-ports",
        "summary": "补充 worker 端口",
        "relative_path": public_rel,
        "source_session_keys": [skey1],
        "wiki_route": {"page_type": "project-config", "project": "alpha-app", "reason": "服务端口更新"},
        "content_preview": "## 环境与配置表\n\n| 服务 | 端口 |\n| --- | --- |\n| worker | 8090 |\n",
    }
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(_review_payload(skey1), [pub_update]),
    )
    run_pub = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey1])
    assert run_pub.status == RunStatus.PASS, run_pub.error
    assert run_pub.planned_writes[0].requires_approval is False
    assert "| worker | 8090 |" in (wiki_root / public_rel).read_text(encoding="utf-8")

    # Case B: Increment (no frontmatter!) targeting existing private page on disk MUST STILL pause!
    skey2 = _register_session(rt, "cfg-disk-priv")
    disk_priv_update = {
        "target_kind": "knowledge_doc",
        "action": "update",
        "title": "db-credentials",
        "summary": "补充只读节点说明",
        "relative_path": private_disk_rel,
        "source_session_keys": [skey2],
        "wiki_route": {"page_type": "project-config", "project": "alpha-app", "reason": "库配置更新"},
        "content_preview": "## 环境与配置表\n\n| 环境 | 说明 |\n| --- | --- |\n| uat | 只读实例 |\n",
    }
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(_review_payload(skey2), [disk_priv_update]),
    )
    run_disk_priv = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey2])
    assert run_disk_priv.status == RunStatus.AWAITING_APPROVAL
    assert run_disk_priv.planned_writes[0].requires_approval is True
    assert "| uat | 只读实例 |" not in (wiki_root / private_disk_rel).read_text(encoding="utf-8")
    rt.orchestrator.reject_run(run_disk_priv.run_id, reason="测试释放锁")

    # Case C: Draft declaring sensitivity: private_sensitive MUST STILL pause!
    skey3 = _register_session(rt, "cfg-draft-priv")
    draft_priv_create = {
        "target_kind": "knowledge_doc",
        "action": "create",
        "title": "redis-secret",
        "summary": "新建私密缓存配置页",
        "relative_path": "wiki-知识库/projects-项目/alpha-app/项目配置/redis-secret.md",
        "source_session_keys": [skey3],
        "wiki_route": {"page_type": "project-config", "project": "alpha-app", "reason": "私密配置"},
        "content_preview": (
            "---\n"
            "title: redis-secret\n"
            "description: 私密缓存配置\n"
            "type: project-config\n"
            "project_id: alpha-app\n"
            "knowledge_kind: config\n"
            "load_policy: explicit_or_task_required\n"
            "default_load: false\n"
            "sensitivity: private_sensitive\n"
            "access_scope: local-only\n"
            "created: 2026-11-28\n"
            "updated: 2026-11-28\n"
            "status: active\n"
            "---\n\n"
            "# redis-secret\n\n"
            "## 用途一行\n\n- 缓存配置。\n\n"
            "## 环境与配置表\n\n| 环境 | 说明 |\n| --- | --- |\n| sit | 缓存实例 |\n\n"
            "## 坑与边界\n\n- 仅本地查阅。\n"
        ),
    }
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(_review_payload(skey3), [draft_priv_create]),
    )
    run_draft_priv = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey3])
    assert run_draft_priv.status == RunStatus.AWAITING_APPROVAL
    assert run_draft_priv.planned_writes[0].requires_approval is True


def test_skill_create_and_update_always_require_approval_even_when_all_exemptions_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _make_runtime(
        tmp_path,
        approval_mode="smart",
        smart_auto_approve_incidents=True,
        smart_auto_approve_project_config=True,
    )
    skey1 = _register_session(rt, "sk-create")
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(_review_payload(skey1), [_skill_create_item(skey1)]),
    )
    r1 = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey1])
    assert r1.status == RunStatus.AWAITING_APPROVAL
    assert r1.planned_writes[0].requires_approval is True
    approved = rt.orchestrator.approve_and_resume(r1.run_id)
    assert approved.status == RunStatus.PASS

    # Skill update on existing Skill MUST ALSO require approval.
    skey2 = _register_session(rt, "sk-update")
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(_review_payload(skey2), [_skill_update_item(skey2)]),
    )
    r2 = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey2])
    assert r2.status == RunStatus.AWAITING_APPROVAL
    assert r2.planned_writes[0].requires_approval is True


# ---------------------------------------------------------------- 3. Same-Batch Routine/Sensitive Split


def test_split_routine_and_sensitive_completes_routine_and_approves_followup_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _make_runtime(
        tmp_path,
        approval_mode="smart",
        split_routine_and_sensitive=True,
    )
    skey = _register_session(rt, "split-approve")
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(
            _review_payload(skey, with_mistake=True),
            [_routine_note_item(skey), _skill_create_item(skey)],
        ),
    )

    parent = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey])
    assert parent.status == RunStatus.PASS, parent.error
    assert len(parent.planned_writes) == 1
    assert parent.planned_writes[0].target_kind == "knowledge_doc"
    assert (rt.knowledge.root / "lessons/2026-11-28-pool-note.md").is_file()
    assert not (rt.cfg.primary_skills_dir / "pool-triage" / "SKILL.md").exists()
    assert rt.db.get_session(skey).status == SessionStatus.PROCESSED
    assert len(rt.db.list_mistake_observations()) == 1

    parent_events = rt.db.list_audit_events(entity_type="workflow_run", entity_id=parent.run_id, limit=50)
    event_types = {e["event_type"] for e in parent_events}
    assert "approval_split_routine_pass" in event_types
    assert "approval_split_followup_created" in event_types
    created_ev = next(e for e in parent_events if e["event_type"] == "approval_split_followup_created")
    child_run_id = created_ev["payload"]["child_run_id"]

    child = rt.db.get_workflow_run(child_run_id)
    assert child is not None
    assert child.trigger == "approval_split"
    assert child.status == RunStatus.AWAITING_APPROVAL
    assert child.admitted_sessions == []
    assert len(child.planned_writes) == 1
    assert child.planned_writes[0].target_kind == "skill_improvement"
    for nid in ("P00_PREPARE", "P01_BEGIN", "P02_REVIEW", "P03_ROUTE_PLAN"):
        node = next(n for n in child.nodes if n.node_id == nid)
        assert node.status == NodeStatus.PASS
    p03 = next(n for n in child.nodes if n.node_id == "P03_ROUTE_PLAN")
    assert p03.payload["parent_run_id"] == parent.run_id
    card = rt.db.get_decision_card(f"card-{child_run_id}")
    assert card is not None and card["state"] == "open"

    # Feishu card renders cleanly for the follow-up run with routine_count summary.
    card_json = render_ask_card(
        card_id=f"card-{child_run_id}",
        batch_label=f"{child.batch_date} #{child.batch_seq:02d}",
        reasons=["涉及 Skill 变更"],
        writes=[w.model_dump(mode="json") for w in child.planned_writes],
        portal_url="http://127.0.0.1:8765/runs",
        routine_count=1,
    )
    assert "另有 1 项常规笔记已随来源批次自动写入" in card_json

    # Approving child writes ONLY the Skill, ends PASS, and does NOT duplicate mistake observations.
    resumed = rt.orchestrator.approve_and_resume(child_run_id)
    assert resumed.status == RunStatus.PASS, resumed.error
    assert (rt.cfg.primary_skills_dir / "pool-triage" / "SKILL.md").is_file()
    assert rt.db.get_workflow_lock() is None
    obs = rt.db.list_mistake_observations()
    assert len(obs) == 1 and int(obs[0]["occurrence_count"]) == 1


def test_split_followup_rejection_cancels_cleanly_without_reverting_parent_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _make_runtime(
        tmp_path,
        approval_mode="smart",
        split_routine_and_sensitive=True,
    )
    skey = _register_session(rt, "split-reject")
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(
            _review_payload(skey),
            [_routine_note_item(skey, slug="keep-note"), _skill_create_item(skey, slug="skip-skill")],
        ),
    )

    parent = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey])
    assert parent.status == RunStatus.PASS
    assert rt.db.get_session(skey).status == SessionStatus.PROCESSED
    assert (rt.knowledge.root / "lessons/2026-11-28-keep-note.md").is_file()

    created_ev = next(
        e
        for e in rt.db.list_audit_events(entity_type="workflow_run", entity_id=parent.run_id, limit=50)
        if e["event_type"] == "approval_split_followup_created"
    )
    child_run_id = created_ev["payload"]["child_run_id"]

    cancelled = rt.orchestrator.reject_run(child_run_id, reason="暂不新增 Skill")
    assert cancelled.status == RunStatus.CANCELLED
    assert cancelled.lock_released is True
    assert rt.db.get_workflow_lock() is None
    assert not (rt.cfg.primary_skills_dir / "skip-skill" / "SKILL.md").exists()
    # Parent's already-settled session MUST stay PROCESSED!
    assert rt.db.get_session(skey).status == SessionStatus.PROCESSED


def test_split_skipped_when_routine_exceeds_threshold_or_primary_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _make_runtime(
        tmp_path,
        approval_mode="smart",
        split_routine_and_sensitive=True,
        high_write_count_threshold=1,
    )
    skey = _register_session(rt, "split-over")
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(
            _review_payload(skey),
            [
                _routine_note_item(skey, slug="n1", title="常规笔记 1"),
                _routine_note_item(skey, slug="n2", title="常规笔记 2"),
                _skill_create_item(skey, slug="over-skill"),
            ],
        ),
    )
    run_over = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey])
    # 2 routine writes > threshold 1 -> do NOT split; whole batch pauses together.
    assert run_over.status == RunStatus.AWAITING_APPROVAL
    assert len(run_over.planned_writes) == 3
    rt.orchestrator.reject_run(run_over.run_id, reason="清理")

    # Primary failure in P04 must NOT spawn any follow-up run.
    rt.cfg.workflow.high_write_count_threshold = 6
    skey2 = _register_session(rt, "split-fail")
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(
            _review_payload(skey2),
            [_routine_note_item(skey2, slug="f1"), _skill_create_item(skey2, slug="f-skill")],
        ),
    )
    failed = rt.orchestrator.start_run(
        trigger="test",
        phase="daily",
        session_keys=[skey2],
        simulate_fail_node="P04_WRITE_VERIFY",
    )
    assert failed.status == RunStatus.FAILED
    all_runs = rt.db.list_workflow_runs(limit=20)
    assert not any(r.trigger == "approval_split" for r in all_runs)


# ---------------------------------------------------------------- 4. P03 Pre-Write Validation & Type Sync


def test_p03_pre_write_validation_drops_invalid_doc_before_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _make_runtime(tmp_path, approval_mode="always", with_wiki=True)
    skey = _register_session(rt, "precheck-fail")

    # A T5b (project-practice-lite) draft that stays over 20 body lines (e.g. before T5b promotion
    # or an unfixable gate error) must be dropped into unrouted_docs with pre_write_validation_failed.
    long_lines = "\n".join(f"- 核查要点 {i}：确保连接池配置和超时参数一致。" for i in range(1, 25))
    invalid_lite_doc = {
        "target_kind": "knowledge_doc",
        "action": "create",
        "title": "超长轻卡测试",
        "summary": "超过 20 行硬上限的 T5b 草稿。",
        "relative_path": "wiki-知识库/projects-项目/alpha-app/实战笔记/2026-11-28-too-long.md",
        "source_session_keys": [skey],
        "wiki_route": {"page_type": "project-practice-lite", "project": "alpha-app", "reason": "轻卡测试"},
        "content_preview": f"# 超长轻卡测试\n\n## 结论\n\n{long_lines}\n\n## 适用范围\n\n- alpha-app\n",
    }

    # Force normalize_planned_document to return a gate-invalid markdown (BODY_TOO_LONG on T5b)
    # so this test directly exercises P03's validate_document precheck independently of t5_adapter.
    def _invalid_adapted(*args: Any, **kwargs: Any) -> tuple[str, str]:
        return (
            "wiki-知识库/projects-项目/alpha-app/实战笔记/2026-11-28-too-long.md",
            (
                "---\n"
                "title: 超长轻卡测试\n"
                "description: 超过 20 行硬上限的 T5b 草稿。\n"
                "type: project-practice-lite\n"
                "project_id: alpha-app\n"
                "record_id: 2026-11-28-too-long\n"
                "load_policy: on_demand\n"
                "default_load: false\n"
                "created: 2026-11-28\n"
                "updated: 2026-11-28\n"
                "status: active\n"
                "---\n\n"
                f"# 超长轻卡测试\n\n## 结论\n\n{long_lines}\n\n## 适用范围\n\n- alpha-app\n\n## 来源\n\n- `{skey}`\n"
            ),
        )

    monkeypatch.setattr(rt.knowledge.wiki_gate, "normalize_planned_document", _invalid_adapted)
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(_review_payload(skey), [invalid_lite_doc]),
    )

    run = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey])
    # Invalid doc was dropped in P03 -> nothing left to pause for approval -> completes cleanly without crashing P04!
    assert run.status == RunStatus.PASS, run.error
    assert run.planned_writes == []
    p03 = next(n for n in run.nodes if n.node_id == "P03_ROUTE_PLAN")
    unrouted = p03.payload["unrouted_docs"]
    assert len(unrouted) == 1
    assert unrouted[0]["reason_code"] == "pre_write_validation_failed"
    assert any(issue["code"] == "BODY_TOO_LONG" for issue in unrouted[0]["issues"])
    assert "BODY_TOO_LONG" in unrouted[0]["reason"]


def test_p03_syncs_promoted_frontmatter_type_from_t5_adapter_before_index_and_p04(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _make_runtime(tmp_path, approval_mode="smart", with_wiki=True)
    skey = _register_session(rt, "t5b-promote-sync")
    promoted_rel = "wiki-知识库/projects-项目/alpha-app/实战笔记/2026-11-28-promoted-card.md"
    promoted_md = (
        "---\n"
        "title: 升级实战卡\n"
        "description: 由 T5b 自动升级为 T5 的实战卡。\n"
        "type: project-practice-note\n"
        "project_id: alpha-app\n"
        "record_id: 2026-11-28-promoted-card\n"
        "event_date: 2026-11-28\n"
        "load_policy: on_demand\n"
        "default_load: false\n"
        "created: 2026-11-28\n"
        "updated: 2026-11-28\n"
        "status: active\n"
        "tags: [alpha-app]\n"
        f"sources: ['ai-flywheel session: {skey}']\n"
        "---\n\n"
        "# 升级实战卡\n\n"
        "> 一句话结论：由 T5b 自动升级为 T5 的实战卡。\n\n"
        "## 可执行做法\n\n- 按步骤核对配置。\n\n"
        "## 避坑红线\n\n- 无\n\n"
        "## 关键事实与边界\n\n- 仅适用于 alpha-app。\n\n"
        "## 证据指针\n\n"
        f"- `ai-flywheel session: {skey}`\n"
    )

    orig_norm = rt.knowledge.wiki_gate.normalize_planned_document

    def _promoted_norm(*args: Any, **kwargs: Any) -> tuple[str, str] | None:
        route = kwargs.get("route")
        if route is not None and route.page_type == "project-practice-lite":
            return promoted_rel, promoted_md
        return orig_norm(*args, **kwargs)

    monkeypatch.setattr(rt.knowledge.wiki_gate, "normalize_planned_document", _promoted_norm)
    lite_item = {
        "target_kind": "knowledge_doc",
        "action": "create",
        "title": "升级实战卡",
        "summary": "由 T5b 自动升级为 T5 的实战卡。",
        "relative_path": promoted_rel,
        "source_session_keys": [skey],
        "wiki_route": {"page_type": "project-practice-lite", "project": "alpha-app", "reason": "轻卡升级"},
        "content_preview": "# 升级实战卡\n\n## 结论\n\n- 按步骤核对配置。\n",
    }
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(_review_payload(skey), [lite_item]),
    )

    run = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey])
    assert run.status == RunStatus.PASS, run.error
    p03 = next(n for n in run.nodes if n.node_id == "P03_ROUTE_PLAN")
    assert p03.payload["routed_docs"][0]["route"]["page_type"] == "project-practice-note"
    assert p03.payload["routed_docs"][0]["route"]["declared"]["page_type"] == "project-practice-note"
    assert run.planned_writes[0].wiki_route["page_type"] == "project-practice-note"
    assert (rt.knowledge.root / promoted_rel).is_file()


def test_end_to_end_26_line_t5b_auto_promotes_and_lands_in_p04(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Unmocked w1+w2 seam: a 26-line T5b draft auto-promotes to T5 in P03 and lands cleanly in P04."""
    rt = _make_runtime(tmp_path, approval_mode="smart", with_wiki=True)
    skey = _register_session(rt, "t5b-e2e-26")
    long_bullets = "\n".join(f"- 复测核验要点 {i}：保留原链路与原样本对比。" for i in range(1, 16))
    long_t5b_draft = (
        "# SIT 复测不得换样本掩盖旧链路异常\n\n"
        "## 结论\n\n"
        f"{long_bullets}\n\n"
        "## 适用条件\n\n"
        "- 适用 alpha-app 回归复测场景。\n\n"
        "## 来源\n\n"
        f"- `{skey}`\n"
    )
    lite_item = {
        "target_kind": "knowledge_doc",
        "action": "create",
        "title": "SIT复测不得换样本掩盖旧链路异常",
        "summary": "SIT 复测必须沿原链路与原样本验证，不可用干净样本掩盖旧链路异常。",
        "relative_path": "wiki-知识库/projects-项目/alpha-app/实战笔记/2026-12-16-sit-retest.md",
        "source_session_keys": [skey],
        "wiki_route": {"page_type": "project-practice-lite", "project": "alpha-app", "reason": "轻记卡"},
        "content_preview": long_t5b_draft,
    }
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _mock_model(_review_payload(skey), [lite_item]),
    )

    run = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[skey])
    assert run.status == RunStatus.PASS, run.error
    assert len(run.planned_writes) == 1
    assert run.planned_writes[0].wiki_route["page_type"] == "project-practice-note"
    written_rel = run.planned_writes[0].relative_path
    assert written_rel is not None
    written_text = (rt.knowledge.root / written_rel).read_text(encoding="utf-8")
    assert "type: project-practice-note" in written_text
    assert "## 可执行做法" in written_text
    assert rt.knowledge.wiki_gate.validate_document(written_rel, written_text).ok is True


# ---------------------------------------------------------------- 5. Automations API Exposure


def test_automations_schedule_api_reads_and_updates_smart_policy_fields(tmp_path: Path):
    rt = _make_runtime(tmp_path, approval_mode="smart")
    app = create_app(runtime=rt, process_role="cli")
    with TestClient(app) as client:
        snap = client.get("/api/site/automations").json()
        policy = snap["policy"]
        assert policy["high_write_count_threshold"] == 6
        assert policy["smart_auto_approve_incidents"] is False
        assert policy["smart_auto_approve_project_config"] is False
        assert policy["split_routine_and_sensitive"] is False

        # Reject invalid threshold < 1
        bad = client.put("/api/site/automations/schedule", json={"high_write_count_threshold": 0})
        assert bad.status_code == 400

        # Update all 4 new policy fields live
        res = client.put(
            "/api/site/automations/schedule",
            json={
                "approval_mode": "smart",
                "high_write_count_threshold": 10,
                "smart_auto_approve_incidents": True,
                "smart_auto_approve_project_config": True,
                "split_routine_and_sensitive": True,
            },
        )
        assert res.status_code == 200
        updated_policy = res.json()["automations"]["policy"]
        assert updated_policy["high_write_count_threshold"] == 10
        assert updated_policy["smart_auto_approve_incidents"] is True
        assert updated_policy["smart_auto_approve_project_config"] is True
        assert updated_policy["split_routine_and_sensitive"] is True

        # GET reflects the persisted runtime config
        again = client.get("/api/site/automations").json()["policy"]
        assert again["high_write_count_threshold"] == 10
        assert again["smart_auto_approve_incidents"] is True
        assert again["smart_auto_approve_project_config"] is True
        assert again["split_routine_and_sensitive"] is True
