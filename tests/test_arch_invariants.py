"""Wave 4 架构不变量与一次性验收闸门（W4.2）。

六类不变量，每一类都写成一条会失败的测试，而不是一条注释：

1. **公开仓卫生**：非忽略文件里没有个人路径 / 身份 / 凭据，`.py` 没有 UTF-8 BOM，
   没有 `_unused_` 方法、没有 `if False:` 死分支、`backend/` 没有生产用 hold/park 钩子，
   CHANGELOG 在一个发布小节内没有重复标题。
2. **提示词骨架**：P03 的两个修复骨架必须是合法 JSON，且带齐每个必填键
   （带路由的变体还要带 `wiki_route`）。
3. **跨层契约**：版本号四处一致、示例配置与运行器默认值一致、前端状态联合与后端枚举一致、
   前端标签覆盖全部节点与信号种类、飞书卡片与后端对"敏感情项"的判定一致、事故卡在三处
   同为敏感且计划 / 路由 / 审批门给出同一条理由。
4. **真实 serve 角色**：以 `process_role="serve"` 起服务，`/health`、核心索引卡、
   `flywheel-recovery` 线程都要真的活着，退出时不报错。
5. **Windows 契约**：反斜杠工作区路径要切干净，写出的文档必须是 LF。
6. **流水线副作用与缓存**：被拒绝的批次不留下错题与分歧，不可解析的模型回复不写缓存。

第 8、9 节是结构与依赖不变量：分层方向、零循环依赖，以及 `plugins/` 的三条隔离硬门禁
（storage 禁引 plugins、core 禁引 plugins.feishu、具体插件仅装配点可引）。

所有样例数据都是虚构的。
"""
from __future__ import annotations

import importlib.util
import json
import logging
import re
import shutil
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_flywheel import __version__
from ai_flywheel.adapters.runners import (
    P03_ITEM_REQUIRED_KEYS,
    P03_REPAIR_SCHEMA_HINT,
    P03_REPAIR_SCHEMA_HINT_WITH_ROUTE,
    PLAN_SOURCE_MODEL,
    OpenAICompatibleRunner,
    _plan_from_items,
)
from ai_flywheel.plugins.wiki_schema import _workspace_segments
from ai_flywheel.plugins.wiki_schema.router import RouteDecision
from ai_flywheel.app import create_app
from ai_flywheel.config import ApiRunnerConfig, FlywheelConfig
from ai_flywheel.plugins.feishu.card import is_sensitive
from ai_flywheel.core.orchestrator import NODE_TEMPLATES, WorkflowOrchestrator
from ai_flywheel.core.pipeline.helpers import apply_route_decision
from ai_flywheel.models import (
    CheckResult,
    INCIDENT_APPROVAL_REASON,
    IngressChannel,
    OutcomeStatus,
    PlannedWrite,
    QueueStatus,
    RuleStatus,
    RunStatus,
    SignalKind,
    VerificationKind,
    is_incident_write,
    is_sensitive_write,
)
from ai_flywheel.plugins.contracts import PLUGIN_NAMES
from ai_flywheel.runtime import FlywheelRuntime
from ai_flywheel.storage.db import FlywheelDB

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"


# ---------------------------------------------------------------- helpers


def _load_verify_repo() -> Any:
    """The verification script is the single implementation of the public-repo rules."""
    spec = importlib.util.spec_from_file_location(
        "flywheel_verify_repo", REPO_ROOT / "scripts" / "verify_repo.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # The module has to be in `sys.modules` before it runs: `@dataclass` looks its own
    # module up by name while it is being created.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


verify_repo = _load_verify_repo()


def _join(*parts: str) -> str:
    """Join path fragments, so this file does not contain the path it is testing for."""
    return "".join(parts)


def _runtime(tmp_path: Path, *, approval_mode: str = "always") -> FlywheelRuntime:
    """A runtime with the real profile copied in, so the publication layer has a site."""
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    skills = tmp_path / "skills"
    skills.mkdir(exist_ok=True)
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.capabilities.skills_dirs = [str(skills)]
    cfg.workflow.approval_mode = approval_mode
    cfg.safety_valves.auto_approve_writes = approval_mode == "auto"
    cfg.runner.mode = "api"
    cfg.runner.api.base_url = "http://127.0.0.1:9999/v1"
    cfg.runner.api.model = "mock-model"
    return FlywheelRuntime(cfg)


def _register(rt: FlywheelRuntime, session_id: str = "s1") -> None:
    from ai_flywheel.models import RegisterSessionRequest

    rt.register_session(
        RegisterSessionRequest(
            client="codex",
            session_id=session_id,
            title="接口超时排查",
            project="demo",
            summary="记录接口超时的根因",
            content="用户：接口联调报错了怎么办。助手：先看日志，再核对连接池上限。",
        )
    )


def _review() -> dict[str, Any]:
    return {
        "findings": [
            {
                "session_key": "codex:s1",
                "client": "codex",
                "project": "demo",
                "title": "接口超时排查",
                "worthy": True,
                "category": "project",
                "skip_reason": "",
                "facts": ["连接池上限过小导致超时"],
                "anomalies": [],
                "tags": ["demo"],
                "suggest_rule": False,
                "skill_route": {"hit": False, "action": "none", "target_skill": "", "reason": "单次任务"},
            }
        ],
        "mistakes": [
            {
                "root_cause_key": "missing-null-guard",
                "severity_grade": "yellow_caught",
                "title": "参数校验缺失",
                "phenomenon": "入参为空时报错",
                "truth": "先校验入参再调用",
                "thinking_root_cause": "沿用了未经验证的假设",
                "caught_by": "self",
                "session_key": "codex:s1",
            }
        ],
        "dissents": [
            {
                "target_type": "rule",
                "target_id": "rule-cache-check",
                "counter_claim": "只读本地内存缓存不适用该失效键检查",
                "condition_scope": "project=demo",
                "evidence_pointer": "codex:s1",
                "session_key": "codex:s1",
            }
        ],
        "repeated_workflows": [],
    }


def _doc(title: str = "接口超时排查复盘", *, slug: str = "api-timeout") -> dict[str, Any]:
    return {
        "target_kind": "knowledge_doc",
        "title": title,
        "relative_path": f"lessons/2026-11-25-{slug}.md",
        "action": "create",
        "summary": "记录接口超时的根因与修复方式",
        "content_preview": (
            "---\ntitle: 接口超时排查复盘\n---\n\n"
            f"# {title}\n\n## 事实回顾\n- **接口**在高峰期出现超时，根因是连接池上限过小。\n"
        ),
    }


class _FakeModel:
    """Stands in for the model gateway: a canned review for P02, a canned plan for P03."""

    def __init__(
        self,
        review: dict[str, Any] | None = None,
        planned_writes: list[Any] | None = None,
        *,
        p03_raw: str | None = None,
    ) -> None:
        self.review = review if review is not None else _review()
        self.plan_json = "" if planned_writes is None else json.dumps(
            {"planned_writes": planned_writes}, ensure_ascii=False
        )
        self.p03_raw = p03_raw
        self.prompts: list[str] = []

    def __call__(self, prompt: str, system_prompt: str) -> str:
        self.prompts.append(prompt)
        if prompt.startswith("You are the P02 Review Worker"):
            return json.dumps(self.review, ensure_ascii=False)
        if self.p03_raw is not None:
            return self.p03_raw
        return self.plan_json


class _GarbageModel:
    """Every reply is unusable: not a JSON object at all."""

    def __call__(self, prompt: str, system_prompt: str) -> str:
        return "这次没有返回结构化内容，只有一段散文。"


# ---------------------------------------------------------------- 1. 公开仓卫生


def test_the_public_tree_carries_no_personal_identifier_path_or_credential():
    """非忽略文件里不得出现个人路径、个人身份或凭据。"""
    violations = verify_repo.hygiene_violations()
    assert violations == [], "\n".join(v.render() for v in violations)


def test_the_hygiene_guard_actually_catches_a_leak():
    """卫生闸门必须真的会响：一个人 home 目录要被抓到，占位符要被放过。"""
    real_home = _join("C:", "\\", "Users", "\\", "realperson", "\\notes")
    placeholder_home = _join("C:", "\\", "Users", "\\", "example", "\\notes")
    mac_home = _join("/Users/", "realperson")

    def _matches(text: str) -> bool:
        return any(pattern.search(text) for pattern, _ in verify_repo.PERSONAL_PATH_PATTERNS)

    assert _matches(real_home)
    assert _matches(mac_home)
    assert not _matches(placeholder_home)
    assert not _matches("lessons/2026-11-25-card.md")


def test_the_changelog_has_no_duplicate_heading_inside_a_release_section():
    """一个发布小节里每个 `###` 标题只能出现一次。"""
    violations = verify_repo.changelog_violations()
    assert violations == [], "\n".join(v.render() for v in violations)


def test_the_changelog_release_sections_use_the_keep_a_changelog_headings():
    text = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    headings = {line[4:].strip() for line in text.splitlines() if line.startswith("### ")}
    assert headings <= set(verify_repo.CHANGELOG_SECTION_HEADINGS)


def test_no_python_source_carries_a_utf8_bom():
    """UTF-8 BOM 会让 Python 把第一行当���名字，Windows 上的编辑器还爱偷偷加。"""
    offenders: list[str] = []
    for path in sorted((REPO_ROOT / "backend").rglob("*.py")) + sorted((REPO_ROOT / "tests").rglob("*.py")):
        if path.read_bytes().startswith(b"\xef\xbb\xbf"):
            offenders.append(path.relative_to(REPO_ROOT).as_posix())
    assert offenders == []


def test_no_unused_method_marker_and_no_dead_branch_survive():
    """`_unused_` 方法与 `if False:` 分支都是死代码的形状。"""
    offenders: list[str] = []
    for path in sorted((REPO_ROOT / "backend").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if verify_repo.UNUSED_METHOD_RE.search(text):
            offenders.append(f"{path.relative_to(REPO_ROOT).as_posix()}: unused method")
        if verify_repo.DEAD_BRANCH_RE.search(text):
            offenders.append(f"{path.relative_to(REPO_ROOT).as_posix()}: dead branch")
    assert offenders == []


def test_no_production_hold_or_park_hook_survives_in_the_backend():
    """这两个环境变量能把真实批次冻在半路，绝不能进生产代码。"""
    offenders: list[str] = []
    for path in sorted((REPO_ROOT / "backend").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for token in verify_repo.HOLD_HOOK_TOKENS:
            if token in text:
                offenders.append(f"{path.relative_to(REPO_ROOT).as_posix()}: {token}")
    assert offenders == []


# ---------------------------------------------------------------- 2. 提示词骨架


def test_the_repair_skeletons_are_valid_json():
    """修复骨架要能被 `json.loads` 直接读懂，模型才可能照着改对。"""
    for hint in (P03_REPAIR_SCHEMA_HINT, P03_REPAIR_SCHEMA_HINT_WITH_ROUTE):
        parsed = json.loads(hint)
        assert isinstance(parsed, dict)
        assert isinstance(parsed["planned_writes"], list)
        assert len(parsed["planned_writes"]) == 1


def test_the_repair_skeletons_carry_every_required_item_key():
    """骨架里必须带齐 `P03_ITEM_REQUIRED_KEYS` 的每一个键。"""
    for hint in (P03_REPAIR_SCHEMA_HINT, P03_REPAIR_SCHEMA_HINT_WITH_ROUTE):
        item = json.loads(hint)["planned_writes"][0]
        for key in P03_ITEM_REQUIRED_KEYS:
            assert key in item, f"{key} missing from the repair skeleton"


def test_the_routed_skeleton_adds_the_wiki_route_to_the_item():
    """带路由的变体必须把 `wiki_route` 放在条目里，而不是条目旁边。"""
    plain = json.loads(P03_REPAIR_SCHEMA_HINT)["planned_writes"][0]
    routed = json.loads(P03_REPAIR_SCHEMA_HINT_WITH_ROUTE)["planned_writes"][0]
    assert "wiki_route" not in plain
    assert "wiki_route" in routed
    assert set(routed["wiki_route"]) == {"page_type", "project", "reason"}
    # The routed variant only adds the route: every other key is unchanged.
    assert {k: v for k, v in routed.items() if k != "wiki_route"} == plain


# ---------------------------------------------------------------- 3. 跨层契约


def test_the_version_is_the_same_in_every_layer():
    import tomllib

    import yaml

    assert (REPO_ROOT / "backend" / "ai_flywheel" / "__init__.py").read_text(encoding="utf-8").count(
        f'__version__ = "{__version__}"'
    ) == 1

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == __version__

    site = yaml.safe_load((REPO_ROOT / "profile" / "site.yaml").read_text(encoding="utf-8"))
    assert site["brand"]["version"] == __version__

    package = json.loads((REPO_ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert package["version"] == __version__


def test_the_example_config_matches_the_api_runner_default_timeout():
    """示例配置里的超时必须与代码默认值一致，否则文档会教出错误的心智模型。"""
    import yaml

    example = yaml.safe_load((REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8"))
    assert example["runner"]["api"]["timeout_seconds"] == ApiRunnerConfig().timeout_seconds


def test_the_example_config_matches_the_workflow_schedule_defaults():
    """示例配置里的调度宽限期与漏跑补跑开关必须与代码默认值一致。"""
    import yaml

    from ai_flywheel.config import WorkflowConfig

    example = FlywheelConfig.model_validate(
        yaml.safe_load((REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8"))
    )
    defaults = WorkflowConfig()
    assert defaults.misfire_grace_seconds == 14400
    assert example.workflow.misfire_grace_seconds == defaults.misfire_grace_seconds
    assert defaults.catchup_missed_schedule is True
    assert example.workflow.catchup_missed_schedule is defaults.catchup_missed_schedule
    # A wording only one installation uses is private configuration: the public
    # template documents the key and ships an empty list.
    assert example.sessions.triage.controlled_write_markers == []
    with pytest.raises(ValueError):
        WorkflowConfig(misfire_grace_seconds=59)


def test_config_example_covers_every_config_leaf():
    """`FlywheelConfig` 全部非排除叶键与 `flywheel.yaml.example` 必须双向精确对齐，零缺失、零未知多余键。"""
    import yaml

    from ai_flywheel.config import _leaf_paths

    example_raw = yaml.safe_load((REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8"))
    assert isinstance(example_raw, dict)
    # Example template must validate cleanly against the live Pydantic schema.
    FlywheelConfig.model_validate(example_raw)

    config_leaves = _leaf_paths(FlywheelConfig().model_dump())
    example_leaves = _leaf_paths(example_raw)
    missing_from_example = sorted(config_leaves - example_leaves)
    unknown_in_example = sorted(example_leaves - config_leaves)
    assert missing_from_example == [], (
        f"FlywheelConfig leaf keys missing from flywheel.yaml.example: {missing_from_example}"
    )
    assert unknown_in_example == [], (
        f"Unknown extra keys in flywheel.yaml.example: {unknown_in_example}"
    )


async def test_the_mcp_server_keeps_exactly_seven_tools_and_four_resources(tmp_path: Path):
    """新能力只扩展现有工具的可选参数：工具与资源的总数都不变。"""
    from ai_flywheel.mcp_server import build_mcp_server

    rt = _runtime(tmp_path)
    mcp = build_mcp_server(rt)
    tools = sorted(tool.name for tool in await mcp.list_tools())
    assert tools == [
        "flywheel_ingest_session",
        "flywheel_preflight_activate",
        "flywheel_record_outcome",
        "flywheel_register_session",
        "flywheel_report_signal",
        "flywheel_session_intent",
        "flywheel_status",
    ]
    assert len(await mcp.list_resources()) == 4
    schemas = {tool.name: tool.input_schema for tool in await mcp.list_tools()}
    for name, key in (
        ("flywheel_session_intent", "wiki_paths"),
        ("flywheel_session_intent", "governance_only"),
        ("flywheel_ingest_session", "structured_brief"),
    ):
        assert key in schemas[name]["properties"], (name, key)
        assert key not in schemas[name].get("required", []), (name, key)


def test_the_frontend_run_status_union_matches_the_backend_enum():
    """前端的 `RunStatus` 联合必须与后端枚举逐值对应。"""
    types = (FRONTEND_SRC / "types.ts").read_text(encoding="utf-8")
    block = re.search(r"export interface WorkflowRunRecord \{(.*?)\n\}", types, re.S)
    assert block is not None
    line = re.search(r"^\s*status:\s*(.+)$", block.group(1), re.M)
    assert line is not None
    frontend = set(re.findall(r"'([^']+)'", line.group(1)))
    assert frontend == {status.value for status in RunStatus}


def test_the_frontend_labels_cover_every_node_id_and_signal_kind():
    """每个后端节点与信号种类都必须有前端标签，否则门户只能显示原始枚举。"""
    labels = (FRONTEND_SRC / "lib" / "labels.ts").read_text(encoding="utf-8")

    def _keys(name: str) -> set[str]:
        match = re.search(rf"export const {name}: Record<string, string> = \{{(.*?)\n\}}", labels, re.S)
        assert match is not None, f"{name} is missing from labels.ts"
        return set(re.findall(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:", match.group(1), re.M))

    node_ids = {node_id for node_id, _name, _actor in NODE_TEMPLATES}
    assert node_ids <= _keys("STAGE_PLAIN_NAMES")
    assert {kind.value for kind in SignalKind} <= _keys("RETRO_KIND_LABELS")


def _extract_ts_record_keys(source: str, const_name: str) -> set[str]:
    match = re.search(
        rf"(?:export\s+)?const\s+{const_name}:\s*Record<string,\s*string>\s*=\s*\{{(.*?)\n\}}",
        source,
        re.S,
    )
    assert match is not None, f"{const_name} is missing"
    keys: set[str] = set()
    for quoted, bare in re.findall(
        r"^\s*(?:['\"]([^'\"]+)['\"]|([A-Za-z_][A-Za-z0-9_]*))\s*:",
        match.group(1),
        re.M,
    ):
        keys.add(quoted or bare)
    return keys


def test_frontend_labels_cover_all_backend_enums():
    """前端标签映射必须完整覆盖后端 OutcomeStatus / CheckResult / VerificationKind / RuleStatus 与 antigravity 客户端。"""
    labels_src = (FRONTEND_SRC / "lib" / "labels.ts").read_text(encoding="utf-8")
    outcomes_tab_src = (
        FRONTEND_SRC / "components" / "rules" / "OutcomesLedgerTab.tsx"
    ).read_text(encoding="utf-8")

    outcome_keys = _extract_ts_record_keys(labels_src, "OUTCOME_STATUS_LABELS")
    assert {status.value for status in OutcomeStatus} <= outcome_keys
    assert "unverified" in outcome_keys

    client_keys = _extract_ts_record_keys(labels_src, "CLIENT_LABELS")
    assert "antigravity" in client_keys
    assert {"codex", "claude-code", "claude", "antigravity", "generic"} <= client_keys

    rule_status_keys = _extract_ts_record_keys(labels_src, "RULE_STATUS_LABELS")
    assert {status.value for status in RuleStatus} <= rule_status_keys

    check_result_keys = _extract_ts_record_keys(outcomes_tab_src, "CHECK_RESULT_LABELS")
    assert {res.value for res in CheckResult} <= check_result_keys

    check_kind_keys = _extract_ts_record_keys(outcomes_tab_src, "CHECK_KIND_LABELS")
    assert {kind.value for kind in VerificationKind} <= check_kind_keys


PRIVATE_DRAFT = "---\ntitle: database\nsensitivity: private_sensitive\n---\n\n# database\n"
CREDENTIAL_DRAFT = "---\ntitle: database\ncontains_credentials: true\n---\n\n# database\n"


def test_the_feishu_card_and_the_backend_agree_on_what_is_sensitive():
    """卡片、审批门与门户必须对"敏感情项"给出同一个答案。"""
    target_kinds = ("knowledge_doc", "flywheel_rule", "skill_improvement")
    actions = ("create", "update", "register_rule", "delete", "overwrite_core")
    for target_kind in target_kinds:
        for action in actions:
            for requires_approval in (False, True):
                write = {
                    "target_kind": target_kind,
                    "action": action,
                    "requires_approval": requires_approval,
                    "title": "t",
                    "summary": "s",
                }
                assert is_sensitive(write) == is_sensitive_write(write), write
    # A Skill change and a destructive action are always sensitive; a routine note is not.
    assert is_sensitive({"target_kind": "skill_improvement", "action": "create", "requires_approval": False})
    assert is_sensitive({"target_kind": "knowledge_doc", "action": "delete", "requires_approval": False})
    assert not is_sensitive({"target_kind": "knowledge_doc", "action": "create", "requires_approval": False})
    # A project configuration page, and a draft whose frontmatter declares it a private page,
    # are sensitive on their own: a card must offer no way to pass them as routine items.
    for action in ("create", "update"):
        for declared in (
            {"wiki_route": {"page_type": "project-config", "project": "alpha"}},
            {"wiki_route": {"page_type": "project-practice-note", "project": "alpha"}, "content_preview": PRIVATE_DRAFT},
            {"wiki_route": {"page_type": "project-practice-note", "project": "alpha"}, "content_preview": CREDENTIAL_DRAFT},
        ):
            write = {"target_kind": "knowledge_doc", "action": action, "requires_approval": False, "title": "t", "summary": "s", **declared}
            assert is_sensitive(write) is True, write
            assert is_sensitive_write(write) is True, write
    # Any other page of a project is a routine write, and a mention of privacy in the body is not a declaration.
    for preview in ("## 用途一行\n\n- 补充一行。\n", "## 关键事项\n\n- 该页标了 sensitivity: private_sensitive，不要外传。"):
        routine = {
            "target_kind": "knowledge_doc",
            "action": "update",
            "requires_approval": False,
            "title": "t",
            "summary": "s",
            "wiki_route": {"page_type": "project-algorithm", "project": "alpha"},
            "content_preview": preview,
        }
        assert is_sensitive(routine) is False, routine
        assert is_sensitive_write(routine) is False, routine


# ---------------------------------------------------------------- 4. 真实 serve 角色


def test_the_serve_role_runs_the_recovery_loop_and_shuts_down_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """以 `serve` 角色真的起一次服务：核心索引卡在、恢复线程活着、退出不报错。"""
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    cfg = FlywheelConfig(base_dir=tmp_path)
    rt = FlywheelRuntime(cfg, process_role="serve")

    first_pass = threading.Event()
    original = rt.orchestrator.recover_interrupted_runs

    def _spy(*args: Any, **kwargs: Any) -> Any:
        first_pass.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(rt.orchestrator, "recover_interrupted_runs", _spy)

    with caplog.at_level(logging.ERROR, logger="ai_flywheel.recovery"):
        with TestClient(create_app(runtime=rt)) as client:
            response = client.get("/health")
            assert response.status_code == 200
            assert response.json()["version"] == __version__

            # The derived core card is written at startup, not only on demand.
            assert (tmp_path / "data" / "FLYWHEEL-CORE.md").is_file()

            recovery = [t for t in threading.enumerate() if t.name == "flywheel-recovery"]
            assert recovery, "the serve role must start the recovery thread"
            assert recovery[0].is_alive()

            # The loop body really ran: a missing import would raise here and be logged.
            assert first_pass.wait(timeout=10), "the recovery loop never ran"

        for thread in recovery:
            thread.join(timeout=10)

    assert not any(t.is_alive() for t in recovery), "the recovery thread must stop with the app"
    failures = [record for record in caplog.records if record.name == "ai_flywheel.recovery"]
    assert failures == [], [record.getMessage() for record in failures]


def test_only_the_serve_role_checks_for_a_missed_schedule_and_health_says_when_it_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """`/health.started_at` 是「调度时刻服务在不在」的外部证据；漏跑检查只挂在 serve 的巡检循环上。"""
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    serve = FlywheelRuntime(FlywheelConfig(base_dir=tmp_path), process_role="serve")

    checked = threading.Event()
    original = serve.automation.check_missed_schedule_catchup

    def _catchup_spy(*args: Any, **kwargs: Any) -> Any:
        checked.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(serve.automation, "check_missed_schedule_catchup", _catchup_spy)

    with caplog.at_level(logging.ERROR, logger="ai_flywheel.recovery"):
        with TestClient(create_app(runtime=serve)) as client:
            health = client.get("/health")
            assert health.status_code == 200
            # A Shanghai instant, the same one the automation snapshot reports.
            assert health.json()["started_at"] == serve.automation.started_at
            started = datetime.fromisoformat(health.json()["started_at"])
            assert started.utcoffset() == timedelta(hours=8)
            assert serve.automation.get_snapshot()["scheduler"]["started_at"] == (
                health.json()["started_at"]
            )
            assert checked.wait(timeout=10), "the recovery loop never checked for a missed schedule"
        for thread in (t for t in threading.enumerate() if t.name == "flywheel-recovery"):
            thread.join(timeout=10)
    failures = [record for record in caplog.records if record.name == "ai_flywheel.recovery"]
    assert failures == [], [record.getMessage() for record in failures]

    # Any other role starts no daemon and never runs the check, however long it is up.
    calls: list[str] = []
    cli_dir = tmp_path / "cli"
    shutil.copytree(REPO_ROOT / "profile", cli_dir / "profile")
    cli = FlywheelRuntime(FlywheelConfig(base_dir=cli_dir), process_role="cli")
    monkeypatch.setattr(
        cli.automation,
        "check_missed_schedule_catchup",
        lambda *args, **kwargs: calls.append("checked"),
    )
    threads_before = set(threading.enumerate())
    with TestClient(create_app(runtime=cli)) as client:
        assert client.get("/health").json()["started_at"] == cli.automation.started_at
        time.sleep(0.3)
        assert not {
            t.name for t in set(threading.enumerate()) - threads_before
        } & {"flywheel-recovery", "flywheel-catchup"}
    assert calls == []


# ---------------------------------------------------------------- 5. Windows 契约


def test_a_windows_workspace_path_splits_into_clean_segments():
    """反斜杠工作区路径要按段切开，否则项目名只会作为子串命中。"""
    backslash = _join("D:", "\\", "work", "\\", "alpha-team")
    forward = _join("D:", "/", "work", "/", "beta-team")
    assert _workspace_segments([backslash]) == ["d:", "work", "alpha-team"]
    assert _workspace_segments([forward]) == ["d:", "work", "beta-team"]
    # Mixed separators and trailing separators never produce empty segments.
    mixed = _join("D:", "\\", "work/", "\\alpha-team")
    assert _workspace_segments([mixed]) == ["d:", "work", "alpha-team"]
    assert "" not in _workspace_segments([backslash + "\\"])


def test_a_written_document_uses_lf_line_endings(tmp_path: Path):
    """Windows 上的写入必须是 LF：LF 治理的知识库不能被 CRLF 污染。"""
    rt = _runtime(tmp_path)
    content = "---\ntitle: 换行契约\n---\n\n第一行\r\n第二行\r\n"
    rt.knowledge.write_document_verified("lessons/2026-11-25-eol.md", content)
    raw = (tmp_path / "data" / "knowledge" / "lessons" / "2026-11-25-eol.md").read_bytes()
    assert b"\r\n" not in raw
    assert b"\r" not in raw


# ---------------------------------------------------------------- 6. 流水线副作用与缓存


def test_a_rejected_batch_leaves_the_mistake_pool_and_the_dissent_table_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """用户取消放行时，整批零改动：错题池与分歧表都必须是空的。"""
    rt = _runtime(tmp_path, approval_mode="always")
    _register(rt)
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _FakeModel(_review(), planned_writes=[_doc()]),
    )

    run = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=["codex:s1"], auto_approve_override=False
    )
    assert run.status == "AWAITING_APPROVAL"

    rejected = rt.orchestrator.reject_run(run.run_id, reason="用户取消放行", source="test")
    assert rejected.status == "CANCELLED"
    assert rt.db.list_mistake_observations() == []
    assert rt.db.list_dissent_records() == []


def test_an_unparsable_model_reply_creates_no_cache_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """不可解析的回复不写缓存：坏输出不得污染下一次运行。"""
    rt = _runtime(tmp_path)
    _register(rt)
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", _GarbageModel())

    run = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=["codex:s1"], auto_approve_override=True
    )
    assert run.status == "FAILED"

    cache_dir = tmp_path / "data" / "receipts" / "api_cache"
    cached = sorted(p.name for p in cache_dir.glob("*.json")) if cache_dir.is_dir() else []
    assert cached == []


def test_a_usable_model_reply_is_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """闸门不能是空转的：通过校验的回复必须真的被缓存下来。"""
    rt = _runtime(tmp_path, approval_mode="always")
    _register(rt)
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _FakeModel(_review(), planned_writes=[_doc()]),
    )

    run = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=["codex:s1"], auto_approve_override=False
    )
    assert run.status == "AWAITING_APPROVAL"

    cache_dir = tmp_path / "data" / "receipts" / "api_cache"
    cached = sorted(p.name for p in cache_dir.glob("*.json"))
    assert any(name.startswith("p02_review-") for name in cached), cached
    assert any(name.startswith("p03_plan-") for name in cached), cached


# ---------------------------------------------------------------- 7. 数据底座建模


def _schema_snapshot(path: Path) -> dict[str, set[str]]:
    """Every user table and its column set, minus SQLite internals and FTS shadow tables."""
    conn = sqlite3.connect(str(path))
    try:
        tables = [
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        ]
        kept = sorted(
            table
            for table in tables
            if not table.startswith("sqlite_") and not table.startswith("knowledge_fts_")
        )
        return {
            table: {row[1] for row in conn.execute(f"PRAGMA table_info('{table}')")}
            for table in kept
        }
    finally:
        conn.close()


def test_the_authoritative_ddl_matches_the_runtime_schema(tmp_path: Path):
    """`docs/schema.sql` 与运行时 `FlywheelDB` 的表集合、逐表列集合必须完全一致。"""
    ddl = (REPO_ROOT / "docs" / "schema.sql").read_text(encoding="utf-8")
    reference_db = tmp_path / "reference.db"
    conn = sqlite3.connect(str(reference_db))
    try:
        conn.executescript(ddl)
    finally:
        conn.close()

    FlywheelDB(tmp_path / "runtime.db")

    documented = _schema_snapshot(reference_db)
    runtime = _schema_snapshot(tmp_path / "runtime.db")
    assert set(documented) == set(runtime), {
        "documented_only": sorted(set(documented) - set(runtime)),
        "runtime_only": sorted(set(runtime) - set(documented)),
    }
    for table in sorted(documented):
        assert documented[table] == runtime[table], {
            "table": table,
            "documented_only": sorted(documented[table] - runtime[table]),
            "runtime_only": sorted(runtime[table] - documented[table]),
        }


def _index_snapshot(path: Path) -> list[str]:
    conn = sqlite3.connect(str(path))
    try:
        return sorted(
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
            )
        )
    finally:
        conn.close()


def test_fresh_db_matches_schema_sql_directly(tmp_path: Path):
    """直接执行 `SCHEMA_SQL` 建库（不跑 v2/v3/v4 ALTER 迁移）必须与 `docs/schema.sql` 的表、列、索引完全一致。"""
    from ai_flywheel.storage.db.schema import SCHEMA_SQL

    fresh_db = tmp_path / "fresh_direct.db"
    conn = sqlite3.connect(str(fresh_db))
    try:
        conn.executescript(SCHEMA_SQL)
    finally:
        conn.close()

    doc_db = tmp_path / "documented_direct.db"
    conn = sqlite3.connect(str(doc_db))
    try:
        conn.executescript((REPO_ROOT / "docs" / "schema.sql").read_text(encoding="utf-8"))
    finally:
        conn.close()

    fresh = _schema_snapshot(fresh_db)
    documented = _schema_snapshot(doc_db)
    assert set(fresh) == set(documented), {
        "fresh_only": sorted(set(fresh) - set(documented)),
        "documented_only": sorted(set(documented) - set(fresh)),
    }
    for table in sorted(documented):
        assert fresh[table] == documented[table], {
            "table": table,
            "fresh_only": sorted(fresh[table] - documented[table]),
            "documented_only": sorted(documented[table] - fresh[table]),
        }
    assert _index_snapshot(fresh_db) == _index_snapshot(doc_db)


def test_the_builtin_dictionary_covers_every_execution_enum_value(tmp_path: Path):
    """五个执行枚举的每个值都必须在 `sys_dict_items` 里有启用记录。"""
    db = FlywheelDB(tmp_path / "dicts.db")
    coverage = {
        "queue_status": QueueStatus,
        "ingress_channel": IngressChannel,
        "run_status": RunStatus,
        "rule_status": RuleStatus,
        "signal_kind": SignalKind,
    }
    for dict_type, enum_cls in coverage.items():
        enabled = {item.code for item in db.list_dicts(dict_type=dict_type) if item.enabled}
        missing = {member.value for member in enum_cls} - enabled
        assert not missing, f"{dict_type} is missing {sorted(missing)}"


def test_the_frontend_queue_types_and_labels_match_the_backend_enums():
    """前端 `QueueStatus` / `IngressChannel` 联合与标签必须与后端枚举逐值一致。"""
    types = (FRONTEND_SRC / "types.ts").read_text(encoding="utf-8")

    def _union(name: str) -> set[str]:
        line = re.search(rf"export type {name} = ([^\n]+)", types)
        assert line is not None, f"{name} union is missing from types.ts"
        return set(re.findall(r"'([^']+)'", line.group(1)))

    assert _union("QueueStatus") == {status.value for status in QueueStatus}
    assert _union("IngressChannel") == {channel.value for channel in IngressChannel}

    labels = (FRONTEND_SRC / "lib" / "labels.ts").read_text(encoding="utf-8")

    def _label_keys(name: str) -> set[str]:
        match = re.search(
            rf"export const {name}: Record<string, string> = \{{(.*?)\n\}}", labels, re.S
        )
        assert match is not None, f"{name} is missing from labels.ts"
        return set(re.findall(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:", match.group(1), re.M))

    assert {status.value for status in QueueStatus} <= _label_keys("QUEUE_STATUS_LABELS")
    assert {channel.value for channel in IngressChannel} <= _label_keys("INGRESS_CHANNEL_LABELS")


def test_the_hygiene_scan_covers_the_authoritative_ddl():
    """权威 DDL 也是公开仓文本，必须纳入卫生扫描后缀。"""
    assert ".sql" in verify_repo.SCAN_SUFFIXES
    assert (REPO_ROOT / "docs" / "schema.sql").is_file()

# ---------------------------------------------------------------- the incident ledger and the new review and plan settings
# (feat-agy-ingest-and-high-fidelity-distill)


LEDGER_PATH = "wiki/incidents/ai-incidents/2026-11-27-wrong-config.md"
# The three grounds on which a planned write is a page of the incident ledger; any one is enough.
INCIDENT_GROUNDS = {
    "the routing declaration names the page type": {"wiki_route": {"page_type": "Incident", "project": None}},
    "the item's own payload names it": {"page_type": "incident"},
    "the target path lies in a ledger directory": {"relative_path": LEDGER_PATH},
}


def test_an_incident_card_is_sensitive_on_every_surface_by_any_of_its_three_grounds():
    """事故卡在卡片、审批门与门户三处是同一个答案：三条依据任一成立即为敏感。"""
    for ground, fields in INCIDENT_GROUNDS.items():
        for action in ("create", "update"):
            write: dict[str, Any] = {
                "target_kind": "knowledge_doc",
                "action": action,
                "requires_approval": False,
                "title": "改错测试库配置复盘",
                "summary": "s",
                **fields,
            }
            assert (is_incident_write(write), is_sensitive(write), is_sensitive_write(write)) == (True, True, True), (ground, write)
            if "page_type" in fields:
                continue  # the item's own top-level declaration is a shape only the card's dict carries
            # The shape the pipeline carries reads the same answer.
            as_model = PlannedWrite(**write)
            assert (is_incident_write(as_model), is_sensitive(as_model), is_sensitive_write(as_model)) == (True, True, True), (ground, as_model)

    # The path ground holds whatever the spelling of the path, with no declaration anywhere.
    for path in (r"wiki\incidents\AI-Incidents\2026-11-27-x.md", "wiki/incidents/ai-incidents-2026/x.md"):
        assert is_incident_write({"target_kind": "knowledge_doc", "relative_path": path}) is True

    # A note that only talks about the ledger is a routine note; so is a page outside it.
    for routine in (
        {
            "target_kind": "knowledge_doc",
            "action": "create",
            "requires_approval": False,
            "title": "事故复盘",
            "summary": "s",
            "relative_path": "lessons/2026-11-27-incident-note.md",
            "content_preview": "## 事实\n\n- 这次事故记入了 ai-incidents 台账。\n",
        },
        {
            "target_kind": "knowledge_doc",
            "action": "create",
            "requires_approval": False,
            "title": "事故复盘",
            "summary": "s",
            "relative_path": "wiki/incidents/2026-11-27-x.md",
            "wiki_route": {"page_type": "project-practice-note", "project": "alpha"},
        },
    ):
        assert (is_incident_write(routine), is_sensitive(routine), is_sensitive_write(routine)) == (False, False, False), routine


def test_the_plan_the_route_and_the_approval_gate_name_the_same_reason_for_an_incident_card():
    """计划、路由、审批门三处对事故卡给出同一条理由，门户与卡片上不会出现两种说法。"""
    item = {
        "target_kind": "knowledge_doc",
        "action": "create",
        "title": "改错测试库配置复盘",
        "summary": "助手改错了测试库配置且未告知。",
        "relative_path": LEDGER_PATH,
        "source_session_keys": ["codex:s-1"],
        "content_preview": "## 定性\n\n严重：助手改错了测试库配置且未告知。\n",
        "wiki_route": {"page_type": "incident", "project": None, "reason": "一次协作事故"},
    }

    (planned,) = _plan_from_items(
        [item], source=PLAN_SOURCE_MODEL, max_write_set=8, default_doc_prefix="lessons/", skills_root=None
    ).planned_writes
    assert (planned.requires_approval, planned.approval_reason) == (True, INCIDENT_APPROVAL_REASON)

    # A card the plan did not flag gets the same words when the route recognises it.
    unflagged = planned.model_copy(update={"requires_approval": False, "approval_reason": ""})
    assert apply_route_decision(unflagged, RouteDecision(routed=True, page_type="incident", sensitive=True)) == []
    assert (unflagged.requires_approval, unflagged.approval_reason) == (True, INCIDENT_APPROVAL_REASON)

    # The gate repeats that reason to the human, and nothing else.
    assert WorkflowOrchestrator._needs_manual_approval([planned], "smart") == (True, [INCIDENT_APPROVAL_REASON])


def test_the_example_config_matches_the_defaults_of_the_new_review_and_plan_settings():
    """示例配置必须写全新增的键（会话文本预算、分阶段模型、领域页配额），并与代码默认值一致。"""
    import yaml

    from ai_flywheel.config import WorkflowConfig

    example = FlywheelConfig.model_validate(
        yaml.safe_load((REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8"))
    )
    api, workflow = ApiRunnerConfig(), WorkflowConfig()

    assert api.p02_session_char_limit == 16000
    assert example.runner.api.p02_session_char_limit == api.p02_session_char_limit
    # Empty means the stage runs on the configured `model` / `reasoning_effort`: a template must not pick a model.
    for key in ("review_model", "review_reasoning_effort", "plan_model", "plan_reasoning_effort"):
        assert getattr(api, key) == "", key
        assert getattr(example.runner.api, key) == "", key
    assert workflow.max_domain_writes_per_run == 8
    assert example.workflow.max_domain_writes_per_run == workflow.max_domain_writes_per_run
    # The bounds: a budget too small to review with or too large to send, and a quota beyond the write set.
    for rejected in ({"p02_session_char_limit": 1999}, {"p02_session_char_limit": 64001}):
        with pytest.raises(ValueError):
            ApiRunnerConfig(**rejected)
    with pytest.raises(ValueError):
        WorkflowConfig(max_domain_writes_per_run=33)


# ---------------------------------------------------------------- 8. 结构与依赖不变量


def test_no_class_defines_duplicate_methods_and_no_db_mixins_collide():
    """任何类不得重复定义同名方法；FlywheelDB 的仓储 mixin 不得存在同名方法遮蔽。"""
    import ast
    from collections import defaultdict

    backend_root = REPO_ROOT / "backend" / "ai_flywheel"
    dup_methods: list[str] = []
    for path in sorted(backend_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(backend_root).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            seen: dict[str, list[int]] = defaultdict(list)
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    is_setter = any(
                        isinstance(d, ast.Attribute) and d.attr == "setter"
                        for d in item.decorator_list
                    )
                    if not is_setter:
                        seen[item.name].append(item.lineno)
            for name, lines in sorted(seen.items()):
                if len(lines) > 1:
                    dup_methods.append(f"{rel}::{node.name}.{name} at lines {lines}")
    assert dup_methods == [], f"Duplicate method definitions found: {dup_methods}"

    db_dir = backend_root / "storage" / "db"
    mixin_methods: dict[str, list[str]] = defaultdict(list)
    for path in sorted(db_dir.glob("*_repo.py")) + [db_dir / "migrations.py"]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef):
                        mixin_methods[item.name].append(f"{path.name}:{node.name}:{item.lineno}")
    collisions = {name: locs for name, locs in sorted(mixin_methods.items()) if len(locs) > 1}
    assert collisions == {}, f"FlywheelDB mixin method collisions: {collisions}"


_SHARED_LEAF_PRIMITIVES = frozenset(
    {
        "ai_flywheel.models",
        "ai_flywheel.config",
        "ai_flywheel.core.time_utils",
        "ai_flywheel.core.privacy",
        "ai_flywheel.core.markdown_utils",
        "ai_flywheel.core.approval_channel",
        "ai_flywheel.plugins",
        "ai_flywheel.plugins.contracts",
    }
)

_DEPRECATED_SHIM_MODULES = frozenset(
    {
        "ai_flywheel.adapters.wiki_gate",
        "ai_flywheel.adapters.wiki",
        "ai_flywheel.adapters.channels.feishu",
        "ai_flywheel.adapters.lark_cli",
        "ai_flywheel.core.feishu_card",
        "ai_flywheel.core.feishu_channel",
        "ai_flywheel.core.feishu_listen",
        "ai_flywheel.core.feishu_check",
    }
)

# Zero upward layer exceptions across the backend (PD-002 resolved in B10).
_KNOWN_LAYER_EXCEPTIONS: frozenset[tuple[str, str]] = frozenset()


def _backend_runtime_import_graph() -> dict[str, set[str]]:
    """Runtime-only internal import graph of ``ai_flywheel`` (skipping ``if TYPE_CHECKING:``)."""
    import ast
    from collections import defaultdict

    backend_root = REPO_ROOT / "backend" / "ai_flywheel"
    edges: dict[str, set[str]] = defaultdict(set)

    def _module_name(path: Path) -> str:
        rel = path.relative_to(backend_root).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        return "ai_flywheel" + ("." + ".".join(parts) if parts else "")

    for path in sorted(backend_root.rglob("*.py")):
        mod = _module_name(path)
        edges.setdefault(mod, set())
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        class _Visitor(ast.NodeVisitor):
            def visit_If(self, node: ast.If) -> None:
                if isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                    return
                self.generic_visit(node)

            def visit_Import(self, node: ast.Import) -> None:
                for alias in node.names:
                    if alias.name.startswith("ai_flywheel"):
                        edges[mod].add(alias.name)

            def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
                if node.module and node.module.startswith("ai_flywheel"):
                    edges[mod].add(node.module)
                elif node.level > 0:
                    base = mod.split(".")
                    if path.name != "__init__.py":
                        base = base[:-1]
                    up = node.level - 1
                    if up > 0:
                        base = base[:-up]
                    target = ".".join(base + ([node.module] if node.module else []))
                    edges[mod].add(target)

        _Visitor().visit(tree)

    return edges


def _runtime_cycles(edges: dict[str, set[str]]) -> list[list[str]]:
    """Every strongly connected component of more than one module, each sorted."""
    idx = 0
    indices: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    cycles: list[list[str]] = []

    def _strongconnect(v: str) -> None:
        nonlocal idx
        indices[v] = low[v] = idx
        idx += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(edges.get(v, ())):
            if w not in indices:
                _strongconnect(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], indices[w])
        if low[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                cycles.append(sorted(comp))

    for node in sorted(set(edges) | {t for ts in edges.values() for t in ts}):
        if node not in indices:
            _strongconnect(node)

    return cycles


def test_no_runtime_circular_imports_in_backend():
    """后端运行时模块依赖图必须是有向无环图（DAG），禁止引入循环依赖。"""
    cycles = _runtime_cycles(_backend_runtime_import_graph())
    assert cycles == [], f"Runtime circular imports detected: {cycles}"


def test_the_cycle_guard_catches_a_plugin_boundary_cycle():
    """阳性对照：`plugins.contracts` 一旦回引具体插件就成环，环检测必须真的报出来。"""
    cycle = _runtime_cycles(
        {
            "ai_flywheel.plugins.feishu.lark_cli": {"ai_flywheel.plugins.contracts"},
            "ai_flywheel.plugins.contracts": {"ai_flywheel.plugins.feishu.lark_cli"},
            "ai_flywheel.core.doctor": {"ai_flywheel.plugins.contracts"},
        }
    )
    assert cycle == [["ai_flywheel.plugins.contracts", "ai_flywheel.plugins.feishu.lark_cli"]]


def test_no_production_code_imports_legacy_shims():
    """已清理的历史兼容壳与旧插件路径不得回流到代码库，且任何后端或测试代码不得再引用它们。"""
    import ast

    backend_root = REPO_ROOT / "backend" / "ai_flywheel"
    expected_gone = (
        backend_root / "adapters" / "wiki_gate.py",
        backend_root / "adapters" / "wiki",
        backend_root / "adapters" / "channels" / "feishu",
        backend_root / "adapters" / "lark_cli.py",
        backend_root / "core" / "feishu_card.py",
        backend_root / "core" / "feishu_channel.py",
        backend_root / "core" / "feishu_listen.py",
        backend_root / "core" / "feishu_check.py",
    )
    def _is_real_surviving_path(p: Path) -> bool:
        if not p.exists():
            return False
        if p.is_file():
            return True
        # An older checkout switched to v1.0 may retain gitignored __pycache__/ folders;
        # only non-pycache files count as surviving source code.
        return any(
            child.is_file() and "__pycache__" not in child.parts
            for child in p.rglob("*")
        )

    surviving = [p.relative_to(REPO_ROOT).as_posix() for p in expected_gone if _is_real_surviving_path(p)]
    assert surviving == [], f"Deleted legacy shim / migrated plugin path(s) reappeared: {surviving}"

    def _matches_deprecated(mod_name: str) -> bool:
        return any(mod_name == dep or mod_name.startswith(dep + ".") for dep in _DEPRECATED_SHIM_MODULES)

    offenders: list[str] = []
    for root_dir in (backend_root, REPO_ROOT / "tests"):
        for path in sorted(root_dir.rglob("*.py")):
            rel = path.relative_to(REPO_ROOT).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if _matches_deprecated(alias.name):
                            offenders.append(f"{rel} -> {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if _matches_deprecated(node.module):
                        offenders.append(f"{rel} -> {node.module}")
                    for alias in node.names:
                        cand = f"{node.module}.{alias.name}"
                        if _matches_deprecated(cand):
                            offenders.append(f"{rel} -> {cand}")
    assert offenders == [], f"Legacy shim / migrated plugin import(s) found: {offenders}"


def test_shared_leaf_primitives_have_no_upward_dependencies():
    """共享叶子原语（models/config/time_utils/privacy/markdown_utils/approval_channel/plugins.contracts）不得向上依赖。"""
    edges = _backend_runtime_import_graph()
    allowed = _SHARED_LEAF_PRIMITIVES | {"ai_flywheel"}
    offenders: list[str] = []
    for mod in sorted(_SHARED_LEAF_PRIMITIVES):
        for target in sorted(edges.get(mod, ())):
            if target not in allowed:
                offenders.append(f"{mod} -> {target}")
    assert offenders == [], f"Shared leaf primitive has upward dependency: {offenders}"


_LAYER_RANK = {"entry": 6, "runtime": 5, "core": 4, "adapters": 3, "plugins": 2, "storage": 1, "leaf": 0}


def _layer(mod: str) -> str:
    if mod == "ai_flywheel" or mod in _SHARED_LEAF_PRIMITIVES:
        return "leaf"
    parts = mod.split(".")
    top = parts[1] if len(parts) > 1 else ""
    if top in {"app", "cli", "mcp_server", "routes"}:
        return "entry"
    if top in {"runtime", "core", "adapters", "plugins", "storage"}:
        return top
    return "leaf"


def _layer_direction_violations(edges: dict[str, set[str]]) -> list[str]:
    """Every edge that points up the layer order instead of down."""
    violations: list[str] = []
    for src, targets in sorted(edges.items()):
        if src in _DEPRECATED_SHIM_MODULES:
            continue
        sl = _layer(src)
        for target in sorted(targets):
            tl = _layer(target)
            if tl == "leaf" or sl == "leaf":
                continue
            if _LAYER_RANK[sl] < _LAYER_RANK[tl] and (src, target) not in _KNOWN_LAYER_EXCEPTIONS:
                violations.append(f"[{sl}->{tl}] {src} -> {target}")
    return violations


def test_backend_respects_layered_dependency_direction():
    """依赖方向必须服从 entry -> runtime -> core -> adapters -> plugins -> storage -> leaf primitives。

    插件（``plugins/``）与内核适配层并列但更靠下：插件只能向下依赖 storage 与共享叶子原语，
    内核只在显式装配点（见 ``_plugin_isolation_violations``）依赖插件。
    """
    violations = _layer_direction_violations(_backend_runtime_import_graph())
    assert violations == [], f"New layer dependency violations: {violations}"


def test_the_layer_guard_places_plugins_below_the_kernel_adapters():
    """阳性对照：插件回引内核适配层或领域引擎必须被报出；向下依赖与装配边放行。"""
    synthetic = {
        "ai_flywheel.plugins.feishu.channel": {
            "ai_flywheel.adapters.delivery",  # a plugin must not depend on a kernel adapter
            "ai_flywheel.core.governance",  # nor on a domain engine
            "ai_flywheel.storage.db",  # allowed: a plugin persists through the store
            "ai_flywheel.core.privacy",  # allowed: a shared leaf primitive
        },
        "ai_flywheel.plugins.wiki_schema.gate": {"ai_flywheel.storage.fs_store"},
        "ai_flywheel.core.pipeline.helpers": {"ai_flywheel.plugins.wiki_schema"},  # assembly: downward
        "ai_flywheel.adapters.knowledge": {"ai_flywheel.plugins.wiki_schema"},
        "ai_flywheel.storage.db.rule_repo": {"ai_flywheel.plugins.contracts"},  # a leaf here; the plugin guard reports it
    }
    assert _layer_direction_violations(synthetic) == [
        "[plugins->adapters] ai_flywheel.plugins.feishu.channel -> ai_flywheel.adapters.delivery",
        "[plugins->core] ai_flywheel.plugins.feishu.channel -> ai_flywheel.core.governance",
    ]


def _is_module_or_child(mod: str, prefix: str) -> bool:
    return mod == prefix or mod.startswith(prefix + ".")


def _is_plugin_assembly_point(mod: str) -> bool:
    """The only kernel modules that may import a concrete plugin.

    ``runtime.py`` and ``adapters/delivery.py`` assemble the Feishu channel; the
    knowledge adapters, the runners and the pipeline use the Wiki contract. Anything
    else in the kernel takes what it needs from ``plugins.contracts``.
    """
    if mod in {"ai_flywheel.runtime", "ai_flywheel.adapters.delivery"}:
        return True
    if mod == "ai_flywheel.adapters.knowledge" or mod.startswith("ai_flywheel.adapters.knowledge_"):
        return True
    return _is_module_or_child(mod, "ai_flywheel.adapters.runners") or _is_module_or_child(
        mod, "ai_flywheel.core.pipeline"
    )


#: Every concrete plugin, as the dotted package the import graph names.
_CONCRETE_PLUGINS: tuple[str, ...] = tuple(f"ai_flywheel.plugins.{name}" for name in PLUGIN_NAMES)


def _plugin_isolation_violations(edges: dict[str, set[str]]) -> list[str]:
    """Every import that crosses the plugin boundary where it must not.

    1. ``storage/`` never imports ``plugins/`` — not even ``plugins.contracts``.
    2. ``core/`` never imports ``plugins.feishu``: the orchestrator and the runtime
       know the channel only as ``core.approval_channel.ApprovalChannel``.
    3. A concrete plugin (``plugins.wiki_schema`` / ``plugins.feishu``) is imported
       only by its own modules or by an assembly point (``_is_plugin_assembly_point``).
    """
    violations: list[str] = []
    for src, targets in sorted(edges.items()):
        for target in sorted(targets):
            if _is_module_or_child(src, "ai_flywheel.storage") and _is_module_or_child(
                target, "ai_flywheel.plugins"
            ):
                violations.append(f"[storage->plugins] {src} -> {target}")
                continue
            if _is_module_or_child(src, "ai_flywheel.core") and _is_module_or_child(
                target, "ai_flywheel.plugins.feishu"
            ):
                violations.append(f"[core->plugins.feishu] {src} -> {target}")
                continue
            for plugin in _CONCRETE_PLUGINS:
                if not _is_module_or_child(target, plugin):
                    continue
                if _is_module_or_child(src, plugin) or _is_plugin_assembly_point(src):
                    continue
                violations.append(f"[kernel->plugins] {src} -> {target}")
    return violations


def test_the_kernel_reaches_the_plugins_only_through_the_assembly_points():
    """插件隔离硬门禁：storage 禁引 plugins、core 禁引 plugins.feishu、具体插件仅装配点可引。"""
    edges = _backend_runtime_import_graph()
    # The scan must have walked every plugin file: one graph node per plugin module,
    # and a plugin directory that went missing fails here instead of scanning nothing.
    plugins_root = REPO_ROOT / "backend" / "ai_flywheel" / "plugins"
    for plugin in _CONCRETE_PLUGINS:
        name = plugin.rsplit(".", 1)[-1]
        files = sorted((plugins_root / name).glob("*.py"))
        assert files, f"the {name} plugin directory is missing or holds no module"
        scanned = {mod for mod in edges if _is_module_or_child(mod, plugin)}
        assert len(scanned) == len(files), (name, sorted(scanned), [f.name for f in files])
    assert {
        "ai_flywheel.plugins.contracts",
        "ai_flywheel.core.doctor",
        "ai_flywheel.runtime",
        "ai_flywheel.storage.db",
    } <= set(edges)

    violations = _plugin_isolation_violations(edges)
    assert violations == [], f"Plugin isolation violations: {violations}"

    # Scan evidence: the real graph does carry kernel -> plugin edges for the guard to judge,
    # so the empty result above is a verdict and not an empty scan.
    importers = {
        src
        for src, targets in edges.items()
        if not _is_module_or_child(src, "ai_flywheel.plugins")
        and any(_is_module_or_child(t, plugin) for t in targets for plugin in _CONCRETE_PLUGINS)
    }
    assert {"ai_flywheel.runtime", "ai_flywheel.adapters.delivery", "ai_flywheel.core.pipeline.helpers"} <= importers
    # Rule 2 is not vacuous either: the kernel does assemble the Wiki plugin from `core/`.
    assert any(_is_module_or_child(src, "ai_flywheel.core") for src in importers)


def test_the_plugin_guard_catches_each_forbidden_edge():
    """阳性对照：三类违规边逐条必须被报出，装配边、插件内部边与经 contracts 的边放行。"""
    forbidden = {
        "ai_flywheel.storage.db.rule_repo": {"ai_flywheel.plugins.contracts"},
        "ai_flywheel.storage.outbox": {"ai_flywheel.plugins.feishu.lark_cli"},
        "ai_flywheel.core.orchestrator": {"ai_flywheel.plugins.feishu.card"},
        "ai_flywheel.core.pipeline.helpers": {"ai_flywheel.plugins.feishu.lark_cli"},
        "ai_flywheel.core.doctor": {"ai_flywheel.plugins.wiki_schema.schema"},
        "ai_flywheel.adapters.sessions": {"ai_flywheel.plugins.feishu.lark_cli"},
        "ai_flywheel.adapters.knowledgefoo": {"ai_flywheel.plugins.wiki_schema"},
        "ai_flywheel.app": {"ai_flywheel.plugins.feishu.channel"},
        "ai_flywheel.plugins.contracts": {"ai_flywheel.plugins.feishu.lark_cli"},
        "ai_flywheel.plugins": {"ai_flywheel.plugins.wiki_schema"},
    }
    found = set(_plugin_isolation_violations(forbidden))
    assert found == {
        "[storage->plugins] ai_flywheel.storage.db.rule_repo -> ai_flywheel.plugins.contracts",
        "[storage->plugins] ai_flywheel.storage.outbox -> ai_flywheel.plugins.feishu.lark_cli",
        "[core->plugins.feishu] ai_flywheel.core.orchestrator -> ai_flywheel.plugins.feishu.card",
        "[core->plugins.feishu] ai_flywheel.core.pipeline.helpers -> ai_flywheel.plugins.feishu.lark_cli",
        "[kernel->plugins] ai_flywheel.core.doctor -> ai_flywheel.plugins.wiki_schema.schema",
        "[kernel->plugins] ai_flywheel.adapters.sessions -> ai_flywheel.plugins.feishu.lark_cli",
        "[kernel->plugins] ai_flywheel.adapters.knowledgefoo -> ai_flywheel.plugins.wiki_schema",
        "[kernel->plugins] ai_flywheel.app -> ai_flywheel.plugins.feishu.channel",
        "[kernel->plugins] ai_flywheel.plugins.contracts -> ai_flywheel.plugins.feishu.lark_cli",
        "[kernel->plugins] ai_flywheel.plugins -> ai_flywheel.plugins.wiki_schema",
    }

    allowed = {
        "ai_flywheel.runtime": {"ai_flywheel.plugins.feishu.channel"},
        "ai_flywheel.adapters.delivery": {"ai_flywheel.plugins.feishu.lark_cli"},
        "ai_flywheel.adapters.knowledge": {"ai_flywheel.plugins.wiki_schema"},
        "ai_flywheel.adapters.knowledge_write": {"ai_flywheel.plugins.wiki_schema.gate"},
        "ai_flywheel.adapters.runners.prompts": {"ai_flywheel.plugins.wiki_schema.router"},
        "ai_flywheel.core.pipeline.helpers": {"ai_flywheel.plugins.wiki_schema"},
        "ai_flywheel.core.doctor": {"ai_flywheel.plugins.contracts", "ai_flywheel.adapters.delivery"},
        "ai_flywheel.plugins.feishu.channel": {"ai_flywheel.plugins.feishu.card", "ai_flywheel.storage.outbox"},
        "ai_flywheel.plugins.wiki_schema.gate": {"ai_flywheel.plugins.contracts"},
    }
    assert _plugin_isolation_violations(allowed) == []


def test_the_gate_runs_the_plugin_suites_unless_core_only_is_asked_for():
    """默认门禁含 `tests/plugins`；`--core-only` 只排除这一个目录，而该目录必须真实存在。"""
    plugin_suites = sorted(path.name for path in (REPO_ROOT / verify_repo.PLUGIN_TEST_DIR).glob("test_*.py"))
    assert plugin_suites == [
        "test_feishu_card_and_outbox.py",
        "test_feishu_cli_and_listener.py",
        "test_t5b_auto_promote.py",
        "test_wiki_gate_and_metrics.py",
        "test_wiki_route_declaration.py",
    ]
    # The default is the whole suite: nothing is left out.
    assert verify_repo.pytest_command() == [sys.executable, "-m", "pytest", "tests", "-q"]
    assert verify_repo.pytest_command(core_only=True) == [
        sys.executable,
        "-m",
        "pytest",
        "tests",
        "--ignore=tests/plugins",
        "-q",
    ]


def test_a_plugin_reports_an_unresolvable_cli_through_the_contract_error():
    """内核只捕获契约级异常：插件自己的异常类型必须是它的子类，零配置时不加载具体插件。"""
    from ai_flywheel.adapters.delivery import resolve_feishu_cli
    from ai_flywheel.plugins.contracts import SCHEMA_FILE_NAME, PluginCliUnavailableError
    from ai_flywheel.plugins.feishu.lark_cli import LarkCliUnavailableError
    from ai_flywheel.plugins.wiki_schema import schema as wiki_schema

    assert issubclass(LarkCliUnavailableError, PluginCliUnavailableError)
    # One definition: the plugin re-exports the contract's constant, it does not repeat it.
    assert wiki_schema.SCHEMA_FILE_NAME is SCHEMA_FILE_NAME
    assert SCHEMA_FILE_NAME == ".wiki-schema.md"
    assert tuple(PLUGIN_NAMES) == ("wiki_schema", "feishu")

    # A command that resolves to nothing is refused with the contract error, so a kernel
    # module can report it without importing the plugin's own class.
    with pytest.raises(PluginCliUnavailableError):
        resolve_feishu_cli("no-such-lark-cli-on-path")


def test_the_contracts_module_and_the_plugin_package_load_no_plugin():
    """`plugins/__init__.py` 与 `plugins.contracts` 必须是叶子：导入它们不得加载任何具体插件。"""
    import subprocess

    code = (
        "import sys\n"
        "import ai_flywheel.plugins.contracts\n"
        "loaded = sorted(m for m in sys.modules if m.startswith('ai_flywheel.plugins'))\n"
        "assert loaded == ['ai_flywheel.plugins', 'ai_flywheel.plugins.contracts'], loaded\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT / "backend"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr


def test_no_ad_hoc_frontmatter_splitting_outside_markdown_utils():
    """Markdown frontmatter 解析必须走 core.markdown_utils，禁止再散落 .split('---', 2)。"""
    backend_root = REPO_ROOT / "backend" / "ai_flywheel"
    offenders: list[str] = []
    pattern = re.compile(r'\.split\(\s*["\']---["\']\s*,\s*2\s*\)')
    for path in sorted(backend_root.rglob("*.py")):
        rel = path.relative_to(backend_root).as_posix()
        if rel == "core/markdown_utils.py":
            continue
        text = path.read_text(encoding="utf-8")
        if pattern.search(text):
            offenders.append(rel)
    assert offenders == [], f"Ad-hoc frontmatter split('---', 2) found in: {offenders}"


_FORBIDDEN_SENSITIVITY_SYMBOLS = frozenset(
    {
        "_is_private_sensitive_fm",
        "_fm_is_sensitive",
        "_CONTAINS_CREDENTIALS_LINE_RE",
        "_SENSITIVITY_LINE_RE",
    }
)
_FORBIDDEN_FRONTMATTER_SYMBOLS = frozenset(
    {
        "_read_frontmatter_only",
        "_DRAFT_FRONTMATTER_RE",
    }
)
_TRUTHY_CRED_LITERALS = frozenset({"true", "yes", "on"})


def _find_duplicate_sensitivity_or_frontmatter_parsers(
    source: str, rel: str
) -> list[str]:
    """Detect ad-hoc sensitivity or frontmatter parsers outside their leaf SSOT modules."""
    import ast

    tree = ast.parse(source, filename=rel)
    findings: list[str] = []

    def _is_triple_dash_cmp(node: ast.AST) -> bool:
        if not isinstance(node, ast.Compare):
            return False
        if not any(isinstance(op, (ast.Eq, ast.NotEq)) for op in node.ops):
            return False
        return any(
            isinstance(comp, ast.Constant) and comp.value == "---"
            for comp in node.comparators
        )

    def _calls_yaml_safe_load(node: ast.AST) -> bool:
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call):
                continue
            func = sub.func
            if isinstance(func, ast.Attribute) and func.attr == "safe_load":
                return True
            if isinstance(func, ast.Name) and func.id == "safe_load":
                return True
        return False

    def _has_ad_hoc_contains_credentials_parse(node: ast.AST) -> bool:
        mentions_key = any(
            isinstance(sub, ast.Constant) and sub.value == "contains_credentials"
            for sub in ast.walk(node)
        )
        if not mentions_key:
            return False
        for sub in ast.walk(node):
            if isinstance(sub, ast.Compare):
                # `raw_creds is True` / `fm.get("contains_credentials") == True`
                if any(isinstance(op, (ast.Is, ast.Eq)) for op in sub.ops) and any(
                    isinstance(comp, ast.Constant) and comp.value is True
                    for comp in sub.comparators
                ):
                    return True
                # `str(...).lower() in {"1", "true", "yes", "on"}`
                if any(isinstance(op, (ast.In, ast.NotIn)) for op in sub.ops):
                    for comp in sub.comparators:
                        if isinstance(comp, (ast.Set, ast.Tuple, ast.List)):
                            str_elts = {
                                el.value.lower()
                                for el in comp.elts
                                if isinstance(el, ast.Constant) and isinstance(el.value, str)
                            }
                            if len(str_elts & _TRUTHY_CRED_LITERALS) >= 2:
                                return True
        return False

    # 1. Forbidden duplicate symbol definitions or regex literals.
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if rel != "core/privacy.py" and node.name in _FORBIDDEN_SENSITIVITY_SYMBOLS:
                findings.append(f"{rel}:{node.lineno}: duplicate sensitivity helper `{node.name}`")
            if rel != "core/markdown_utils.py" and node.name in _FORBIDDEN_FRONTMATTER_SYMBOLS:
                findings.append(f"{rel}:{node.lineno}: duplicate frontmatter helper `{node.name}`")
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    if rel != "core/privacy.py" and target.id in _FORBIDDEN_SENSITIVITY_SYMBOLS:
                        findings.append(f"{rel}:{node.lineno}: duplicate sensitivity symbol `{target.id}`")
                    if rel != "core/markdown_utils.py" and target.id in _FORBIDDEN_FRONTMATTER_SYMBOLS:
                        findings.append(f"{rel}:{node.lineno}: duplicate frontmatter symbol `{target.id}`")
        elif isinstance(node, ast.Call):
            func = node.func
            is_re_compile = (
                isinstance(func, ast.Attribute)
                and func.attr == "compile"
                and isinstance(func.value, ast.Name)
                and func.value.id == "re"
            )
            if is_re_compile and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                pat = node.args[0].value
                if rel != "core/privacy.py" and re.search(r"contains_credentials\s*:", pat):
                    findings.append(f"{rel}:{node.lineno}: ad-hoc contains_credentials regex parser")
                if rel != "core/markdown_utils.py" and re.search(r"(?:\\A|\^)[^\n]*---[^\n]*---", pat):
                    findings.append(f"{rel}:{node.lineno}: ad-hoc frontmatter regex parser")

    # 2. Function-level structural checks (ad-hoc contains_credentials parsing & line-loop YAML frontmatter parsers).
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if rel != "core/privacy.py" and _has_ad_hoc_contains_credentials_parse(node):
            findings.append(
                f"{rel}:{node.lineno}::{node.name}: ad-hoc contains_credentials boolean/string parsing"
            )
        if rel != "core/markdown_utils.py":
            has_dash_loop = any(
                any(_is_triple_dash_cmp(sub) for sub in ast.walk(loop))
                for loop in ast.walk(node)
                if isinstance(loop, (ast.For, ast.While))
            )
            if has_dash_loop and _calls_yaml_safe_load(node):
                findings.append(
                    f"{rel}:{node.lineno}::{node.name}: ad-hoc '---' line-loop frontmatter YAML parser"
                )

    if rel != "core/markdown_utils.py" and re.search(r'\.split\(\s*["\']---["\']\s*,\s*2\s*\)', source):
        findings.append(f"{rel}: ad-hoc .split('---', 2)")

    return findings


def test_no_duplicate_sensitivity_or_frontmatter_parsers():
    """敏感度判定必须统一走 `core.privacy.is_sensitive_frontmatter`，frontmatter 解析必须统一走 `core.markdown_utils`。"""
    from ai_flywheel.core.privacy import is_sensitive_frontmatter

    # Verify the SSOT itself enforces every expected truthy/falsy shape.
    for sensitive_fm in (
        {"sensitivity": "private_sensitive"},
        {"contains_credentials": True},
        {"contains_credentials": "true"},
        {"contains_credentials": "yes"},
        {"contains_credentials": "1"},
        {"contains_credentials": "on"},
    ):
        assert is_sensitive_frontmatter(sensitive_fm) is True, sensitive_fm
    for routine_fm in (None, {}, {"sensitivity": "public"}, {"contains_credentials": False}, {"contains_credentials": "false"}):
        assert is_sensitive_frontmatter(routine_fm) is False, routine_fm

    backend_root = REPO_ROOT / "backend" / "ai_flywheel"
    offenders: list[str] = []
    for path in sorted(backend_root.rglob("*.py")):
        rel = path.relative_to(backend_root).as_posix()
        offenders.extend(
            _find_duplicate_sensitivity_or_frontmatter_parsers(path.read_text(encoding="utf-8"), rel)
        )
    assert offenders == [], f"Duplicate sensitivity/frontmatter parsers found: {offenders}"

    # Positive controls: the guard must catch the exact legacy patterns retired in Wave 3.
    bad_sensitivity = (
        "def check(fm):\n"
        "    raw = fm.get('contains_credentials')\n"
        "    return raw is True or str(raw).lower() in {'1', 'true', 'yes', 'on'}\n"
    )
    bad_frontmatter_loop = (
        "import yaml\n"
        "def parse_head(lines):\n"
        "    buf = []\n"
        "    for line in lines[1:]:\n"
        "        if line.strip() == '---':\n"
        "            break\n"
        "        buf.append(line)\n"
        "    return yaml.safe_load(''.join(buf))\n"
    )
    bad_frontmatter_re = (
        "import re\n"
        "_DRAFT_FRONTMATTER_RE = re.compile(r'\\A---\\n(.*?)\\n---', re.DOTALL)\n"
    )
    assert _find_duplicate_sensitivity_or_frontmatter_parsers(bad_sensitivity, "core/sample.py")
    assert _find_duplicate_sensitivity_or_frontmatter_parsers(bad_frontmatter_loop, "core/sample.py")
    assert _find_duplicate_sensitivity_or_frontmatter_parsers(bad_frontmatter_re, "core/sample.py")


def test_frontend_http_transport_is_centralized():
    """前端 HTTP 请求必须统一收口在 api.ts，SSE 连接统一收口在 App.tsx。"""
    fetch_offenders: list[str] = []
    sse_offenders: list[str] = []
    for path in sorted(FRONTEND_SRC.rglob("*.ts*")):
        rel = path.relative_to(FRONTEND_SRC).as_posix()
        text = path.read_text(encoding="utf-8")
        if rel != "api.ts" and re.search(r"\bfetch\s*\(", text):
            fetch_offenders.append(rel)
        if rel != "App.tsx" and re.search(r"\bnew\s+EventSource\s*\(", text):
            sse_offenders.append(rel)
    assert fetch_offenders == [], f"Direct fetch() outside api.ts: {fetch_offenders}"
    assert sse_offenders == [], f"Direct EventSource() outside App.tsx: {sse_offenders}"


def test_frontend_has_no_catch_any_or_as_any():
    """前端捕获异常必须使用 unknown + lib/errors.ts:errorMessage，且禁止使用 as any 强转。"""
    catch_any_re = re.compile(r"(?:\bcatch\s*\([^)]*:\s*any\b|\.catch\s*\(\s*\([^)]*:\s*any\b)")
    as_any_re = re.compile(r"\bas\s+any\b")
    catch_offenders: list[str] = []
    cast_offenders: list[str] = []
    for path in sorted(FRONTEND_SRC.rglob("*.ts*")):
        rel = path.relative_to(FRONTEND_SRC).as_posix()
        text = path.read_text(encoding="utf-8")
        if catch_any_re.search(text):
            catch_offenders.append(rel)
        if as_any_re.search(text):
            cast_offenders.append(rel)
    assert catch_offenders == [], f"catch (...: any) found in frontend/src: {catch_offenders}"
    assert cast_offenders == [], f"`as any` cast found in frontend/src: {cast_offenders}"


def test_client_yaml_clones_stay_deleted_and_server_preview_agrees_with_policy_engine(tmp_path: Path):
    """前端不再维护客户端 YAML 解析/预览克隆，策略预览统一由后端 PolicyEngine 裁决。"""
    from ai_flywheel.core.policies import ALERT_ATTEMPT_RANGE

    deleted_clones = (
        FRONTEND_SRC / "lib" / "yamlLite.ts",
        FRONTEND_SRC / "lib" / "policyPreview.ts",
        FRONTEND_SRC / "components" / "rules" / "policyYamlModel.ts",
    )
    surviving = [p.relative_to(REPO_ROOT).as_posix() for p in deleted_clones if p.exists()]
    assert surviving == [], f"Deleted client-side YAML/preview clone reappeared: {surviving}"

    clone_import_re = re.compile(r"\b(?:yamlLite|policyPreview|policyYamlModel)\b")
    importers: list[str] = []
    for path in sorted(FRONTEND_SRC.rglob("*.ts*")):
        if clone_import_re.search(path.read_text(encoding="utf-8")):
            importers.append(path.relative_to(FRONTEND_SRC).as_posix())
    assert importers == [], f"Frontend still references retired YAML/preview clones: {importers}"

    assert ALERT_ATTEMPT_RANGE == (2, 10)
    rt = _runtime(tmp_path)
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        for policy_id, sample_yaml in (
            ("anti_laziness", "baseline:\n  rules:\n    - 先核对权威源\n"),
            ("user_preferences", "address_as: PreviewUser\n"),
            ("hard_gates", "retry_breaker:\n  alert_at_attempt: 10\n"),
        ):
            expected = rt.policies.preview_policy_yaml(policy_id, sample_yaml)
            resp = client.post(f"/api/site/policies/{policy_id}/preview", json={"raw_yaml": sample_yaml})
            assert resp.status_code == 200
            assert resp.json() == expected
            assert resp.json()["ok"] is True

        # Boundary guard: alert_at_attempt outside [2, 10] is rejected identically by engine and route.
        for bad_val in (1, 11):
            bad_yaml = f"retry_breaker:\n  alert_at_attempt: {bad_val}\n"
            expected = rt.policies.preview_policy_yaml("hard_gates", bad_yaml)
            resp = client.post("/api/site/policies/hard_gates/preview", json={"raw_yaml": bad_yaml})
            assert resp.status_code == 200
            assert resp.json() == expected
            assert resp.json()["ok"] is False
            assert any("2 到 10 之间的整数" in issue for issue in resp.json()["issues"])
