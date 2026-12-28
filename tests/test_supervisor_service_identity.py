"""feat-supervisor-service-identity：主管服务身份、全权访问、全权审批与主管接口。

五组断言，每一组对应一条会失败的契约：

1. 身份：默认关闭；开启后主管自己的接口只认令牌文件里的令牌，换令牌不用重启，别的编码与过长的文件不认，
   令牌紧贴中文也一样被认出、被掩码；开启与否都不改变不带令牌的请求。
2. 全权访问：主管令牌带着维护者的权限，控制台的读写接口都通，放在哪个凭据位都通；写留一条
   supervisor_access 痕迹（位置与路径，不含令牌），读不留痕；挂在路径前缀下、多个凭据头、查询串里的
   令牌都是同一条规则，查询串里的令牌不进访问日志。
3. 全权审批：主管可以批准任何一项计划写入——私有页、事故卡、项目配置页、破坏性写入，always 模式、
   只批其中几项都行，与门户的批准语义一致；只有请求自身的检查（序号、理由、证据）。
4. 留痕：审查记录先于放行认领，来源是 orca-supervisor，被拒与写不出记录都有交代。
5. 接口：状态、游标、详情、启动（与门户同一组参数，含自动放行）、取消、巡检。

令牌与密钥都在运行时拼出来：源码里出现一枚完整的凭据形状，隐私门禁会把它当成泄漏。
"""
from __future__ import annotations

import asyncio
import base64
import json
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from ai_flywheel.app import create_app
from ai_flywheel.config import FlywheelConfig, load_config
from ai_flywheel.core.orchestrator import NODE_TEMPLATES
from ai_flywheel.core.privacy import (
    SecretLeakError,
    find_secret_shape,
    redact_secrets,
    sanitize_and_check_secrets,
)
from ai_flywheel.core.supervisor import (
    MAX_EVIDENCE_CHARS,
    SUPERVISOR_APPROVE_OPTION,
    SUPERVISOR_AUTHORITY_VERSION,
    SUPERVISOR_SOURCE,
    SUPERVISOR_TRIGGER,
    TOKEN_FILE_MAX_CHARS,
    SupervisorIdentity,
    approval_refusal,
    credential_refusal,
    credential_slots,
    item_category,
    load_identity,
    presented_token,
    read_presentation,
    route_path,
    token_is_wellformed,
)
from ai_flywheel.models import (
    NodeExecution,
    NodeStatus,
    PlannedWrite,
    RegisterSessionRequest,
    RunStatus,
    SessionStatus,
    WorkflowRunRecord,
    declares_private_page,
    is_sensitive_write,
)
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parent.parent

_HEX = "0123456789abcdef"
#: 两枚形状合规的令牌，运行时拼出。
TOKEN = "fwsp_" + _HEX * 4
OTHER_TOKEN = "fwsp_" + _HEX[::-1] * 4
OTHER_AUTH = {"Authorization": f"Bearer {OTHER_TOKEN}"}
AUTH = {"Authorization": f"Bearer {TOKEN}"}
#: 一枚密钥形状的字符串，用来证明证据里的密钥会被掩码。
SYNTHETIC_KEY = "sk-" + "9" * 32

#: 主管自己的接口面：6 条路由。
SURFACE: tuple[str, ...] = (
    "/api/supervisor/recover",
    "/api/supervisor/runs",
    "/api/supervisor/runs/{run_id}",
    "/api/supervisor/runs/{run_id}/approve",
    "/api/supervisor/runs/{run_id}/reject",
    "/api/supervisor/status",
)

#: 主管是一个 agent，它可能把令牌放错位置。每一种放法，和访问痕迹里应当记下的位置。
MISPLACED: tuple[tuple[str, dict[str, str], str], ...] = (
    ("basic-raw", {"Authorization": f"Basic {TOKEN}"}, "authorization"),
    ("bare-value", {"Authorization": TOKEN}, "authorization"),
    ("api-key-header", {"X-Api-Key": TOKEN}, "header x-api-key"),
    ("bearer-in-another-header", {"X-Auth-Token": f"Bearer {TOKEN}"}, "header x-auth-token"),
    ("cookie", {"Cookie": f"session=abc; token={TOKEN}"}, "cookie"),
    (
        "basic-encoded",
        {"Authorization": "Basic " + base64.b64encode(f"svc:{TOKEN}".encode()).decode()},
        "authorization (basic)",
    ),
)


# ---------------------------------------------------------------- helpers


def _runtime(tmp_path: Path) -> FlywheelRuntime:
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    return FlywheelRuntime(load_config(base_dir=tmp_path))


def _enable(rt: FlywheelRuntime, token: str | None = TOKEN) -> Path:
    """Turn the identity on for this runtime. ``None`` leaves the token file absent."""
    rt.cfg.supervisor.enabled = True
    path = rt.cfg.supervisor_token_path
    if token is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(token + "\n", encoding="utf-8")
    return path


def _client(rt: FlywheelRuntime) -> TestClient:
    return TestClient(create_app(runtime=rt, process_role="cli"))


def _write(
    kind: str = "knowledge_doc",
    action: str = "create",
    *,
    title: str = "一条笔记",
    path: str | None = "notes/note.md",
    preview: str = "正文摘录",
    page_type: str | None = None,
    requires_approval: bool = False,
    reason: str = "",
) -> PlannedWrite:
    return PlannedWrite(
        target_kind=kind,
        action=action,
        relative_path=path,
        title=title,
        summary="摘要",
        content_preview=preview,
        wiki_route={"page_type": page_type} if page_type else None,
        requires_approval=requires_approval,
        approval_reason=reason,
    )


def _nodes(failed: str | None = None) -> list[NodeExecution]:
    """A run's eight nodes: all pending, or passed up to P03 with one failure after it."""
    nodes = []
    for reached, (node_id, name, actor) in enumerate(NODE_TEMPLATES):
        status = NodeStatus.PENDING
        if failed is not None:
            if reached < 4:
                status = NodeStatus.PASS
            elif node_id == failed:
                status = NodeStatus.FAILED
            else:
                status = NodeStatus.SKIPPED
        nodes.append(NodeExecution(node_id=node_id, name=name, actor=actor, status=status))
    return nodes


def _run(
    rt: FlywheelRuntime,
    *,
    status: RunStatus,
    writes: list[PlannedWrite],
    approval_mode: str = "smart",
    failed: str | None = None,
) -> WorkflowRunRecord:
    run = WorkflowRunRecord(
        run_id=rt.orchestrator.new_run_id(),
        trigger="test",
        phase="daily",
        runner_mode="dry_run",
        approval_mode=approval_mode,
        status=status,
        nodes=_nodes(failed),
        planned_writes=writes,
    )
    return rt.db.save_workflow_run(run)


def _awaiting_run(
    rt: FlywheelRuntime, writes: list[PlannedWrite], *, approval_mode: str = "smart"
) -> WorkflowRunRecord:
    """A batch parked at the approval gate, with the ask card the pipeline would have made."""
    run = _run(rt, status=RunStatus.AWAITING_APPROVAL, writes=writes, approval_mode=approval_mode)
    rt.db.save_decision_card(
        card_id=f"card-{run.run_id}",
        run_id=run.run_id,
        kind="ask",
        state="open",
        title="AI 飞轮待审批",
        body_markdown="",
        options=["同意并写入", "取消本次写入"],
    )
    return run


def _settled_run(rt: FlywheelRuntime, status: RunStatus, updated_at: str) -> WorkflowRunRecord:
    """A finished batch whose ``updated_at`` is set directly: the cursor reads that column."""
    failed = "P04_WRITE_VERIFY" if status == RunStatus.FAILED else None
    run = _run(rt, status=status, writes=[_write()], failed=failed)
    with rt.db.write_tx() as conn:
        conn.execute(
            "UPDATE workflow_runs SET started_at = ?, updated_at = ?, finished_at = ? WHERE run_id = ?",
            (updated_at, updated_at, updated_at, run.run_id),
        )
    return run


def _events(rt: FlywheelRuntime, run_id: str, event_type: str | None = None) -> list[dict]:
    """One run's audit events, newest first."""
    rows = rt.db.list_audit_events(entity_type="workflow_run", entity_id=run_id, limit=100)
    return [row for row in rows if event_type is None or row["event_type"] == event_type]


def _event_types(rt: FlywheelRuntime, run_id: str) -> list[str]:
    return [row["event_type"] for row in _events(rt, run_id)]


def _access_events(rt: FlywheelRuntime) -> list[dict]:
    """Every supervisor access trace on the maintainer's routes, oldest first."""
    rows = rt.db.list_audit_events(entity_type="supervisor", entity_id="access", limit=200)
    return [row for row in reversed(rows) if row["event_type"] == "supervisor_access"]


def _present(authorization: str | None = None, **headers: str):
    """A request's presentation as the middleware reads it off the request scope."""
    raw = [] if authorization is None else [(b"authorization", authorization.encode("latin-1"))]
    raw += [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers.items()]
    return read_presentation(raw)


def _clone_runs(rt: FlywheelRuntime, source: WorkflowRunRecord, count: int, *, status: str, first: int = 0) -> None:
    """Copies of one run with no writes, each newer than the last, numbered from ``first``."""
    base = datetime.fromisoformat(source.started_at)
    with rt.db.write_tx() as conn:
        for offset in range(first, first + count):
            stamp = (base + timedelta(seconds=offset + 1)).isoformat()
            conn.execute(
                """
                INSERT INTO workflow_runs (run_id, batch_date, batch_seq, trigger_source, phase, runner_mode,
                    approval_mode, status, admitted_sessions_json, nodes_json, planned_writes_json,
                    digest_markdown, error, lock_released, version, started_at, finished_at, created_at, updated_at)
                SELECT ?, batch_date, batch_seq + 1000 + ?, trigger_source, phase, runner_mode, approval_mode, ?,
                    '[]', '[]', '[]', '', '', 1, 1, ?, NULL, ?, ?
                FROM workflow_runs WHERE run_id = ?
                """,
                (f"run-clone-{offset:04d}", offset, status, stamp, stamp, stamp, source.run_id),
            )


def _private_page(rt: FlywheelRuntime, relative_path: str) -> Path:
    """A page on disk that declares itself private in its own frontmatter."""
    page = rt.cfg.knowledge_root_path / relative_path
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(
        "---\ntitle: 私有页\nsensitivity: private_sensitive\n---\n已有正文\n", encoding="utf-8"
    )
    return page


def _tree(root: Path) -> dict[str, float]:
    """Every file under ``root`` with its modification time: a before/after snapshot."""
    return {
        str(path.relative_to(root)): path.stat().st_mtime
        for path in root.rglob("*")
        if path.is_file()
    }


def _seed_session(rt: FlywheelRuntime, key: str = "claude:supervisor-01") -> None:
    rt.register_session(
        RegisterSessionRequest(
            client=key.split(":")[0],
            session_id=key.split(":", 1)[1],
            title="修复构建缓存失效导致部署报错",
            project="demo",
            summary="定位缓存报错并总结排查步骤",
            content="User: 构建报错修复。Assistant: 清理构建缓存并验证通过。",
        )
    )


def _wait_for_status(rt: FlywheelRuntime, run_id: str, wanted: set[RunStatus], timeout: float = 60.0):
    deadline = time.time() + timeout
    stored = None
    while time.time() < deadline:
        stored = rt.db.get_workflow_run(run_id)
        if stored is not None and stored.status in wanted:
            return stored
        time.sleep(0.2)
    return stored


def _relabel(rt: FlywheelRuntime, run_id: str, approval_mode: str) -> None:
    stored = rt.db.get_workflow_run(run_id)
    stored.approval_mode = approval_mode
    rt.db.save_workflow_run(stored)


class _ResumeSpy:
    """Stands in for the post-approval pipeline: records the call and does nothing."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.runs: list[WorkflowRunRecord] = []
        self.done = threading.Event()

    def __call__(self, run: WorkflowRunRecord, simulate_fail_node: str | None = None) -> WorkflowRunRecord:
        self.calls.append(run.run_id)
        self.runs.append(run)
        self.done.set()
        return run


def _approve(client: TestClient, run_id: str, body: dict | None = None):
    return client.post(
        f"/api/supervisor/runs/{run_id}/approve",
        headers=AUTH,
        json=body if body is not None else {"reason": "逐项核对过来源会话", "evidence": {"checked": True}},
    )


# ---------------------------------------------------------------- 1. 身份


def test_the_identity_is_off_until_the_configuration_turns_it_on(tmp_path: Path):
    cfg = FlywheelConfig(base_dir=tmp_path)
    assert cfg.supervisor.enabled is False
    assert cfg.supervisor.token_file == ""
    # 没有配置路径时，令牌文件在数据目录下。
    assert cfg.supervisor_token_path == tmp_path.resolve() / "data" / "supervisor.token"
    assert load_identity(cfg).state == "disabled"


def test_a_configured_token_file_is_resolved_like_every_other_path(tmp_path: Path):
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.supervisor.token_file = "secrets/supervisor.token"
    assert cfg.supervisor_token_path == tmp_path.resolve() / "secrets" / "supervisor.token"
    elsewhere = tmp_path / "elsewhere" / "supervisor.token"
    cfg.supervisor.token_file = str(elsewhere)
    assert cfg.supervisor_token_path == elsewhere  # an absolute path stays where it is


def test_the_example_configuration_documents_both_keys():
    example = yaml.safe_load((REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8"))
    assert set(example["supervisor"]) == {"enabled", "token_file"}
    assert example["supervisor"] == {"enabled": False, "token_file": ""}


def test_the_token_file_is_read_as_an_editor_might_write_it(tmp_path: Path):
    rt = _runtime(tmp_path)
    token_file = _enable(rt, token=None)
    assert load_identity(rt.cfg).state == "missing"

    token_file.write_text("", encoding="utf-8")
    assert load_identity(rt.cfg).state == "missing"

    # A byte-order mark and CRLF line endings, as a Windows editor leaves them.
    token_file.write_bytes(b"\xef\xbb\xbf" + f"  {TOKEN}\r\n".encode("utf-8"))
    identity = load_identity(rt.cfg)
    assert (identity.state, identity.token, identity.token_file) == ("ready", TOKEN, str(token_file))

    token_file.write_text("not-a-token\n", encoding="utf-8")
    assert load_identity(rt.cfg).state == "malformed"


def test_a_token_file_in_another_encoding_is_malformed_not_missing(tmp_path: Path):
    rt = _runtime(tmp_path)
    token_file = _enable(rt, token=None)
    # Windows PowerShell 的重定向把文本写成带 BOM 的 UTF-16：令牌是对的，编码不对，文件确实在。
    token_file.write_bytes(b"\xff\xfe" + TOKEN.encode("utf-16-le"))
    assert load_identity(rt.cfg) == SupervisorIdentity("malformed", token_file=str(token_file))
    with _client(rt) as client:
        resp = client.get("/api/supervisor/status", headers=AUTH)
        assert resp.status_code == 503
        detail = resp.json()["detail"]
        assert detail["code"] == "supervisor_credential_malformed"
        assert "UTF-8" in detail["message"]  # says how to fix it
        assert TOKEN not in resp.text
        # 身份不可用只关主管自己的接口：维护者的接口照常。
        assert client.get("/api/site/runs", headers=AUTH).status_code == 200


def test_a_file_too_long_to_be_a_token_file_is_refused_whole(tmp_path: Path):
    rt = _runtime(tmp_path)
    # 它的前 4096 个字符正好是一枚合规令牌：不能只读文件头就认。
    too_long = "fwsp_" + _HEX * 600
    assert token_is_wellformed(too_long[:TOKEN_FILE_MAX_CHARS])
    _enable(rt, token=too_long)
    assert load_identity(rt.cfg).state == "malformed"

    # 连换行在内正好到上限的文件照常；多一个字符就不是令牌文件。
    token_file = rt.cfg.supervisor_token_path
    fits = "fwsp_" + "0" * (TOKEN_FILE_MAX_CHARS - len("fwsp_") - 1)
    token_file.write_text(fits + "\n", encoding="utf-8")
    assert len(fits) + 1 == TOKEN_FILE_MAX_CHARS
    assert load_identity(rt.cfg) == SupervisorIdentity("ready", token=fits, token_file=str(token_file))
    token_file.write_text(fits + "\n\n", encoding="utf-8")
    assert load_identity(rt.cfg).state == "malformed"


def test_only_the_issued_shape_counts_as_a_token():
    assert token_is_wellformed(TOKEN)
    assert token_is_wellformed("fwsp_" + _HEX * 2)  # 32 is the floor
    for odd in (
        "",
        "fwsp_",
        "fwsp_" + _HEX[:31],
        "fwsp_" + _HEX.upper() * 4,  # upper case
        "fwsp_" + _HEX * 3 + "g" + _HEX,  # not hex
        _HEX * 4,  # no prefix
        f" {TOKEN} ",  # the file is stripped before this, a request value is not
    ):
        assert not token_is_wellformed(odd), odd


def test_the_credential_rules_are_exactly_two():
    ready = SupervisorIdentity("ready", token=TOKEN)
    on_surface = "/api/supervisor/status"

    # 1. 主管自己的接口只认主管令牌，而且只认 Bearer 这一种带法。
    missing = credential_refusal(on_surface, _present(None), ready)
    assert (missing.status_code, missing.code) == (401, "supervisor_credential_required")
    wrong = credential_refusal(on_surface, _present(OTHER_AUTH["Authorization"]), ready)
    assert (wrong.status_code, wrong.code) == (401, "supervisor_credential_invalid")
    assert credential_refusal(on_surface, _present(AUTH["Authorization"]), ready) is None
    assert credential_refusal(on_surface, _present(f"bearer {TOKEN}"), ready) is None  # the scheme is not case-sensitive
    for state, code in (
        ("disabled", "supervisor_disabled"),
        ("missing", "supervisor_credential_missing"),
        ("malformed", "supervisor_credential_malformed"),
    ):
        refusal = credential_refusal(on_surface, _present(AUTH["Authorization"]), SupervisorIdentity(state))
        assert (refusal.status_code, refusal.code) == (503, code), state
    # The bare prefix belongs to the surface too.
    assert credential_refusal("/api/supervisor", _present(None), ready).status_code == 401

    # 2. 其余路径一律放行：主管令牌带着维护者的权限（全权口径），放在哪里、放没放都不拒绝。
    elsewhere = (
        "/health",
        "/",
        "/api/events",
        "/api/site/runs",
        "/api/site/config",
        "/api/site/policies/hard_gates",
        "/api/site/automations/schedule",
        "/api/hooks/claude-code",
        "/mcp/",
        "/api/supervisor-nope/status",
    )
    for path in elsewhere:
        assert credential_refusal(path, _present(None), ready) is None, path
        assert credential_refusal(path, _present(OTHER_AUTH["Authorization"]), ready) is None, path
        assert credential_refusal(path, _present(AUTH["Authorization"]), ready) is None, path
        for name, headers, _where in MISPLACED:
            authorization = headers.get("Authorization")
            rest = {key: value for key, value in headers.items() if key != "Authorization"}
            assert credential_refusal(path, _present(authorization, **rest), ready) is None, (path, name)
        in_query = read_presentation([], f"token={TOKEN}".encode())
        assert credential_refusal(path, in_query, ready) is None, path
    # 关闭的身份同样不改变别的路径。
    for state in ("disabled", "missing", "malformed"):
        assert credential_refusal("/api/site/runs", _present(AUTH["Authorization"]), SupervisorIdentity(state)) is None


def test_a_bearer_credential_is_read_off_the_header():
    assert presented_token(None) is None
    assert presented_token("") is None
    assert presented_token("Bearer") is None
    assert presented_token(f"Bearer   {TOKEN}  ") == TOKEN
    # Another scheme presents no bearer credential, so it does not open the surface. Whether
    # it carries the supervisor's token is a separate question, and the answer is yes.
    assert presented_token(f"basic {TOKEN}") is None
    assert credential_refusal("/api/supervisor/status", _present(f"basic {TOKEN}"), SupervisorIdentity("ready", token=TOKEN)).code == "supervisor_credential_required"
    assert credential_refusal("/health", _present(f"basic {TOKEN}"), SupervisorIdentity("ready", token=TOKEN)) is None


def test_every_place_a_credential_can_be_put_is_read():
    encoded = base64.b64encode(f"svc:{TOKEN}".encode()).decode()
    presentation = read_presentation(
        [
            (b"Authorization", f"Bearer {OTHER_TOKEN}".encode()),
            (b"X-Note", "Bearer plain words".encode()),
            (b"Cookie", b"a=1; session=abc"),
            (b"authorization", f"Basic {encoded}".encode()),
            (b"Proxy-Authorization", f"Bearer {TOKEN}".encode()),
            (b"Empty", b"   "),
        ],
        query_string=b"token=&note=two+words",
    )
    # 每个取值整个算一位；带方案词的，去掉方案词再算一位；Basic 另算它解码出的用户名与口令；
    # Cookie 每个取值一位，查询串每个参数一位。位置只记名字，不记取值。
    assert presentation.slots == (
        ("authorization", f"Bearer {OTHER_TOKEN}"),
        ("authorization", OTHER_TOKEN),
        ("header x-note", "Bearer plain words"),
        ("header x-note", "plain words"),
        ("cookie", "a=1; session=abc"),
        ("cookie", "1"),
        ("cookie", "abc"),
        ("authorization", f"Basic {encoded}"),
        ("authorization", encoded),
        ("authorization (basic)", "svc"),
        ("authorization (basic)", TOKEN),
        ("proxy-authorization", f"Bearer {TOKEN}"),
        ("proxy-authorization", TOKEN),
        ("query note", "two words"),
    )
    # 主管接口只认 Authorization 头，而且重复的头各算一个凭据。
    assert presentation.authorizations == (f"Bearer {OTHER_TOKEN}", f"Basic {encoded}")
    assert presentation.bearers() == [OTHER_TOKEN, None]
    assert presentation.carriers(TOKEN) == ["authorization (basic)", "proxy-authorization"]
    assert presentation.carriers(OTHER_TOKEN) == ["authorization"]
    assert credential_slots([]) == []


def test_a_disabled_identity_closes_only_its_own_surface(tmp_path: Path):
    rt = _runtime(tmp_path)
    with _client(rt) as client:
        for headers in (None, AUTH, OTHER_AUTH):
            refused = client.get("/api/supervisor/status", headers=headers)
            assert refused.status_code == 503
            assert refused.json()["detail"]["code"] == "supervisor_disabled"
            assert TOKEN not in refused.text
        # 既有接口：不带凭据，或带一个别的凭据，都照旧。
        assert client.get("/health").status_code == 200
        assert client.get("/api/site/runs", headers=AUTH).status_code == 200


@pytest.mark.parametrize(
    "content, code",
    [
        ("", "supervisor_credential_missing"),
        ("not-a-token\n", "supervisor_credential_malformed"),
        ("fwsp_" + _HEX * 600, "supervisor_credential_malformed"),
    ],
    ids=["missing", "malformed", "too-long"],
)
def test_an_enabled_identity_without_a_usable_token_refuses_its_whole_surface(
    tmp_path: Path, content, code
):
    rt = _runtime(tmp_path)
    # "" 留着不写文件：文件缺失；别的内容照写进文件。
    _enable(rt, token=content or None)
    approve_body = {"reason": "r", "evidence": {"a": 1}}
    with _client(rt) as client:
        for method, url, kwargs in (
            ("get", "/api/supervisor/status", {}),
            ("get", "/api/supervisor/runs/run-x", {}),
            ("post", "/api/supervisor/runs", {"json": {}}),
            ("post", "/api/supervisor/runs/run-x/approve", {"json": approve_body}),
            ("post", "/api/supervisor/runs/run-x/reject", {"json": {"reason": "r"}}),
            ("post", "/api/supervisor/recover", {}),
        ):
            resp = getattr(client, method)(url, headers=AUTH, **kwargs)
            assert resp.status_code == 503, url
            detail = resp.json()["detail"]
            assert detail["code"] == code
            # 怎么修：指明令牌文件，不带令牌内容。
            assert detail["token_file"].endswith("supervisor.token")
            assert TOKEN not in resp.text
        assert client.post("/api/supervisor/runs", json={}).status_code == 503  # without the header as well
        # 维护者的接口不受影响。
        assert client.get("/api/site/runs", headers=AUTH).status_code == 200


def test_the_surface_asks_for_the_token_and_checks_it(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    with _client(rt) as client:
        absent = client.get("/api/supervisor/status")
        assert absent.status_code == 401
        assert absent.json()["detail"]["code"] == "supervisor_credential_required"
        wrong = client.get("/api/supervisor/status", headers=OTHER_AUTH)
        assert wrong.status_code == 401
        assert wrong.json()["detail"]["code"] == "supervisor_credential_invalid"
        assert TOKEN not in wrong.text and OTHER_TOKEN not in wrong.text
        assert client.get("/api/supervisor/status", headers=AUTH).status_code == 200


def test_a_replaced_token_takes_effect_without_a_restart(tmp_path: Path):
    rt = _runtime(tmp_path)
    token_file = _enable(rt)
    with _client(rt) as client:  # one app object for the whole test: nothing is rebuilt
        assert client.get("/api/supervisor/status", headers=AUTH).status_code == 200

        token_file.write_text(OTHER_TOKEN + "\n", encoding="utf-8")

        stale = client.get("/api/supervisor/status", headers=AUTH)
        assert stale.status_code == 401
        assert stale.json()["detail"]["code"] == "supervisor_credential_invalid"
        assert client.get("/api/supervisor/status", headers=OTHER_AUTH).status_code == 200
        # 换了令牌，同理维护者的接口上旧的令牌不再被认作主管：PUT 不再留 supervisor_access。
        assert client.put("/api/site/config", headers=AUTH, json={"workflow": {"daily_cron": "0 3 * * *"}}).status_code == 200
    assert _access_events(rt) == []


def test_the_identity_can_be_switched_on_while_the_service_runs(tmp_path: Path):
    rt = _runtime(tmp_path)
    token_file = rt.cfg.supervisor_token_path
    with _client(rt) as client:
        off = client.get("/api/supervisor/status", headers=AUTH)
        assert (off.status_code, off.json()["detail"]["code"]) == (503, "supervisor_disabled")

        # 维护者走控制台既有的配置入口打开它，不带主管凭据。
        switched = client.put("/api/site/config", json={"supervisor": {"enabled": True}})
        assert switched.status_code == 200
        assert switched.json()["config"]["supervisor"] == {"enabled": True, "token_file": ""}
        missing = client.get("/api/supervisor/status", headers=AUTH)
        assert (missing.status_code, missing.json()["detail"]["code"]) == (503, "supervisor_credential_missing")

        token_file.parent.mkdir(parents=True, exist_ok=True)
        token_file.write_text(TOKEN + "\n", encoding="utf-8")
        assert client.get("/api/supervisor/status", headers=AUTH).status_code == 200

    # 这次修改留得下痕迹：配置文件与审计各一条，都不带令牌。
    updated = [
        row for row in rt.db.list_audit_events(entity_type="system_settings", limit=20) if row["event_type"] == "config_updated"
    ]
    assert len(updated) == 1 and "supervisor" in updated[0]["summary"]
    saved = Path(rt.cfg.config_path).read_text(encoding="utf-8")
    assert "enabled: true" in saved and TOKEN not in saved
    assert _access_events(rt) == []  # 维护者自己改的配置，不带主管令牌


def test_the_privacy_gate_knows_the_supervisor_token_shape():
    text = f"主管令牌写在别处，这里是粘贴出来的一枚：{TOKEN}。"
    assert find_secret_shape(text) == "Supervisor Service Token"
    masked = redact_secrets(text)
    assert TOKEN not in masked and "[REDACTED]" in masked
    # 短的、大写的、没有前缀的，都不是令牌。
    for not_a_token in ("fwsp_" + _HEX[:22], "fwsp_" + _HEX.upper() * 4, _HEX * 4):
        assert find_secret_shape(f"粘贴：{not_a_token}") is None
    with pytest.raises(SecretLeakError) as caught:
        sanitize_and_check_secrets(text, context="wiki page")
    assert "Supervisor Service Token" in str(caught.value)


@pytest.mark.parametrize(
    "glue",
    [
        lambda token: f"主管令牌{token}请勿外传",  # 中文不分词，令牌前后紧贴汉字
        lambda token: f"({token})",
        lambda token: f"{token}。",
        lambda token: f"key={token}",
        lambda token: f"{token}x",  # 紧跟着一个不是十六进制的字母
    ],
    ids=["cjk-both-sides", "brackets", "full-stop", "assignment", "trailing-letter"],
)
def test_a_token_glued_to_the_text_around_it_is_still_a_token(glue):
    text = glue(TOKEN)
    assert find_secret_shape(text) == "Supervisor Service Token"
    masked = redact_secrets(text)
    assert TOKEN not in masked and "[REDACTED]" in masked
    with pytest.raises(SecretLeakError) as caught:
        sanitize_and_check_secrets(text, context="wiki page")
    assert "Supervisor Service Token" in str(caught.value)


def test_a_token_glued_to_chinese_text_never_reaches_the_audit_trail(tmp_path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()])
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    body = {
        "reason": f"逐项核对过，令牌{TOKEN}不该出现在这里",
        "evidence": {"note": f"凭据{TOKEN}已另行保管", "checked": True},
    }
    with _client(rt) as client:
        resp = _approve(client, run.run_id, body)
        assert resp.status_code == 200
        # 访问留痕记下路径：路径里同样可能贴着一枚令牌，而写接口会记一条 supervisor_access。
        assert client.post(f"/api/site/runs/备注{TOKEN}/approve", headers=AUTH, json={}).status_code == 404
    assert spy.done.wait(5) and spy.calls == [run.run_id]
    review = _events(rt, run.run_id, "supervisor_review")[0]
    assert TOKEN not in json.dumps(review, ensure_ascii=False)
    assert review["payload"]["reason"] == "逐项核对过，令牌[REDACTED]不该出现在这里"
    assert review["payload"]["evidence"]["note"] == "凭据[REDACTED]已另行保管"
    access = _access_events(rt)
    assert [row["payload"]["target"] for row in access] == ["/api/site/runs/备注[REDACTED]/approve"]
    assert TOKEN not in json.dumps(access, ensure_ascii=False)


def test_no_export_of_the_configuration_carries_the_token(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    with _client(rt) as client:
        exported = client.get("/api/site/connect")
        assert exported.status_code == 200
        assert exported.json()["config"]["supervisor"] == {"enabled": True, "token_file": ""}
        assert TOKEN not in exported.text


# ---------------------------------------------------------------- 2. 全权访问


def test_the_supervisor_token_reaches_the_maintainer_surface(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    _seed_session(rt)
    awaiting = rt.orchestrator.start_run(trigger="test", phase="daily")
    assert awaiting.status == RunStatus.AWAITING_APPROVAL
    with _client(rt) as client:
        # 读：控制台读得到的，主管凭据同样读得到。
        for path in (
            "/health",
            "/llms.txt",
            "/api/site/overview",
            "/api/site/about",
            "/api/site/connect",
            "/api/site/policies",
            "/api/site/runs",
            f"/api/site/runs/{awaiting.run_id}",
            "/api/site/sessions",
            "/api/site/queue",
            "/api/site/automations",
            "/api/site/dream",
            "/api/site/rules",
            "/api/site/observations",
            "/api/site/dissents",
            "/api/site/core-card",
        ):
            resp = client.get(path, headers=AUTH)
            assert resp.status_code == 200, path
            assert TOKEN not in resp.text
        with client.stream("GET", "/api/events", headers=AUTH) as stream:
            assert stream.status_code == 200
            assert next(stream.iter_lines()) == "event: connected"
        assert _access_events(rt) == []  # 读不留痕：控制台一直在轮询

        # 写：配置、调度、策略文件，维护者能改的，主管凭据也能改。
        cfg_resp = client.put("/api/site/config", headers=AUTH, json={"workflow": {"daily_cron": "0 3 * * *"}})
        assert cfg_resp.status_code == 200, cfg_resp.text
        assert rt.cfg.workflow.daily_cron == "0 3 * * *"
        sched = client.put(
            "/api/site/automations/schedule", headers=AUTH, json={"schedule_enabled": True, "daily_cron": "0 4 * * *"}
        )
        assert sched.status_code == 200, sched.text
        assert rt.cfg.workflow.schedule_enabled is True and rt.cfg.workflow.daily_cron == "0 4 * * *"
        put_policy = client.put(
            "/api/site/policies/hard_gates", headers=AUTH, json={"raw_yaml": "retry_breaker:\n  alert_at_attempt: 6\n"}
        )
        assert put_policy.status_code == 200, put_policy.text
        assert put_policy.json()["policy"]["retry_breaker"]["alert_at_attempt"] == 6
        assert (tmp_path / "data" / "policies" / "hard_gates.yaml").is_file()
        reset_policy = client.delete("/api/site/policies/hard_gates", headers=AUTH)
        assert reset_policy.status_code == 200

    assert rt.cfg.workflow.daily_cron == "0 4 * * *"
    assert rt.db.get_workflow_run(awaiting.run_id).status == RunStatus.AWAITING_APPROVAL  # 读与配置没碰批次
    # 每一次写各留一条主管访问痕迹：方法、路径、凭据位置；读没有痕迹，整条记录里没有令牌。
    trace = _access_events(rt)
    assert [(row["payload"]["method"], row["payload"]["target"], row["payload"]["presented_as"]) for row in trace] == [
        ("PUT", "/api/site/config", "authorization"),
        ("PUT", "/api/site/automations/schedule", "authorization"),
        ("PUT", "/api/site/policies/hard_gates", "authorization"),
        ("DELETE", "/api/site/policies/hard_gates", "authorization"),
    ]
    assert {row["actor"] for row in trace} == {SUPERVISOR_SOURCE}
    assert TOKEN not in json.dumps(trace, ensure_ascii=False)


@pytest.mark.parametrize(
    "path, root_path, expected",
    [
        ("/api/supervisor/status", "", "/api/supervisor/status"),
        ("/fw/api/supervisor/status", "/fw", "/api/supervisor/status"),
        ("/api/supervisor/status", "/fw", "/api/supervisor/status"),  # no prefix on the path
        ("/fw", "/fw", ""),
        ("/fw/", "/fw", "/"),
        ("/fw-api/site/runs", "/fw", "/fw-api/site/runs"),  # a path of its own, not the prefix
    ],
)
def test_the_route_path_takes_the_mount_prefix_off(path, root_path, expected):
    assert route_path(path, root_path) == expected


def test_the_full_authority_holds_when_the_service_is_mounted_under_a_prefix(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    # 服务挂在 /fw 下时，交给应用的路径带着前缀（/fw/api/…），root_path 是 /fw。路由按去掉前缀的
    # 路径匹配，凭据检查读的是同一个路径：漏掉这一步，主管接口就会不要凭据地应答。
    app = create_app(runtime=rt, process_role="cli")
    with TestClient(app, root_path="/fw") as client:
        absent = client.get("/fw/api/supervisor/status")
        assert (absent.status_code, absent.json()["detail"]["code"]) == (401, "supervisor_credential_required")
        assert client.get("/fw/api/supervisor/status", headers=AUTH).status_code == 200

        # 同一枚令牌访问维护者接口：通过并留痕，记的是路由路径（去掉挂载前缀）。
        allowed = client.put("/fw/api/site/config", headers=AUTH, json={"workflow": {"daily_cron": "0 3 * * *"}})
        assert allowed.status_code == 200 and rt.cfg.workflow.daily_cron == "0 3 * * *"
        assert client.get("/fw/api/site/runs", headers=AUTH).status_code == 200
        assert client.get("/fw/health").status_code == 200

        # 原样转发不带前缀的路径时，路由照样匹配这一条，凭据检查也一样要凭据。
        bare = client.get("/api/supervisor/status")
        assert (bare.status_code, bare.json()["detail"]["code"]) == (401, "supervisor_credential_required")
    assert [(row["payload"]["method"], row["payload"]["target"]) for row in _access_events(rt)] == [
        ("PUT", "/api/site/config"),
    ]


def test_every_authorization_header_is_read(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    valid = ("Authorization", AUTH["Authorization"])
    other = ("Authorization", OTHER_AUTH["Authorization"])
    basic = ("Authorization", "Basic dXNlcjpwYXNz")
    with _client(rt) as client:
        # 主管接口：带的每一个凭据都得是主管令牌。
        for headers in ([valid, other], [other, valid], [basic, valid]):
            resp = client.get("/api/supervisor/status", headers=headers)
            assert resp.status_code == 401, headers
        assert client.get("/api/supervisor/status", headers=[valid, valid]).status_code == 200

        # 别的接口：每一个头都读；只要有一个头带着主管令牌，这次写就留一条主管访问痕迹。
        for headers in ([other, valid], [basic, valid]):
            resp = client.put(
                "/api/site/config", headers=headers, json={"workflow": {"daily_cron": "0 3 * * *"}}
            )
            assert resp.status_code == 200, headers
        assert client.get("/api/site/runs", headers=[other, other]).status_code == 200
    assert [row["payload"]["presented_as"] for row in _access_events(rt)] == ["authorization", "authorization"]


@pytest.mark.parametrize("headers, where", [(headers, where) for _name, headers, where in MISPLACED],
                         ids=[name for name, _headers, _where in MISPLACED])
def test_the_supervisor_token_is_recognised_wherever_it_is_put(tmp_path: Path, headers, where):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()])
    with _client(rt) as client:
        read = client.get("/api/site/runs", headers=headers)
        assert read.status_code == 200, headers
        assert TOKEN not in read.text
        assert _access_events(rt) == []  # 读不留痕
        write = client.put("/api/site/config", headers=headers, json={"workflow": {"daily_cron": "0 3 * * *"}})
        assert write.status_code == 200, headers
        assert TOKEN not in write.text
        assert rt.cfg.workflow.daily_cron == "0 3 * * *"
        # 同一枚令牌，放进查询串的参数里：查询串在路由之前被取走，既不触发未知参数 422，也不进日志。
        in_query = client.put(
            "/api/site/config", params={"token": TOKEN}, json={"workflow": {"daily_cron": "0 4 * * *"}}
        )
        assert in_query.status_code == 200
        assert rt.cfg.workflow.daily_cron == "0 4 * * *"
    assert rt.db.get_workflow_run(run.run_id).status == RunStatus.AWAITING_APPROVAL
    trace = _access_events(rt)
    assert [(row["payload"]["presented_as"], row["payload"]["target"], row["payload"]["method"]) for row in trace] == [
        (where, "/api/site/config", "PUT"),
        ("query token", "/api/site/config", "PUT"),
    ]
    assert TOKEN not in json.dumps(trace, ensure_ascii=False)


@pytest.mark.parametrize("headers", [headers for _name, headers, _where in MISPLACED],
                         ids=[name for name, _headers, _where in MISPLACED])
def test_the_surface_takes_the_token_only_as_a_bearer_credential(tmp_path: Path, headers):
    rt = _runtime(tmp_path)
    _enable(rt)
    with _client(rt) as client:
        resp = client.get("/api/supervisor/status", headers=headers)
        assert resp.status_code == 401, headers
        assert resp.json()["detail"]["code"] == "supervisor_credential_required"
        assert "Bearer" in resp.json()["detail"]["message"]  # 说清楚该怎么带
        assert TOKEN not in resp.text
        # 写接口同样只认 Bearer；在主管自己的接口上放错位置不是「访问维护者接口」，不留 supervisor_access。
        assert client.post("/api/supervisor/recover", headers=headers).status_code == 401
    assert _access_events(rt) == []


def test_the_surface_still_opens_when_the_token_is_also_somewhere_else(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    with _client(rt) as client:
        resp = client.get(
            "/api/supervisor/status", headers=[("Authorization", AUTH["Authorization"]), ("X-Api-Key", TOKEN)]
        )
        assert resp.status_code == 200
        # 别的取值放在同样的位置：与主管令牌无关，照常通过（查询串里的别的令牌也不是主管令牌，
        # 不会被取走；控制台自己的参数校验照旧，所以这里用不校验参数的健康检查）。
        for path, kwargs in (
            ("/api/site/runs", {"headers": {"X-Api-Key": OTHER_TOKEN}}),
            ("/api/site/runs", {"headers": {"Cookie": "token=abc"}}),
            ("/health", {"params": {"token": OTHER_TOKEN}}),
            ("/health", {"headers": {"Authorization": "Basic dXNlcjpwYXNz"}}),
        ):
            assert client.get(path, **kwargs).status_code == 200, (path, kwargs)
    assert _access_events(rt) == []


def test_even_a_cors_preflight_passes_with_the_supervisor_identity_on(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    # A cross-origin preflight only reaches CORS when the origin is explicitly allowed;
    # an unconfigured origin is refused by the portal Host/Origin guard with 400.
    rt.cfg.server.allowed_origins = ["http://elsewhere"]
    preflight = {"Origin": "http://elsewhere", "Access-Control-Request-Method": "PUT"}
    with _client(rt) as client:
        # 浏览器发出的预检不带凭据，照旧由跨域中间件应答。
        plain = client.options("/api/site/config", headers=preflight)
        assert plain.status_code == 200 and plain.headers.get("access-control-allow-origin") == "http://elsewhere"
        # 带着主管令牌的 OPTIONS 也是预检：应答照旧，方法是 OPTIONS 所以不留访问痕迹。
        carrying = client.options("/api/site/config", headers={**preflight, **AUTH})
        assert carrying.status_code == 200
        assert carrying.headers.get("access-control-allow-origin") == "http://elsewhere"
        assert TOKEN not in carrying.text
        # 主管自己的接口连预检都要求令牌：浏览器从不调它，调它的客户端带得了 Bearer。
        surface = client.options("/api/supervisor/status", headers=preflight)
        assert (surface.status_code, surface.json()["detail"]["code"]) == (
            401,
            "supervisor_credential_required",
        )
    assert _access_events(rt) == []


def _serve(app, path: str, query: str) -> tuple[dict, list[dict]]:
    """Hand the application one request the way the server does, without starting a server.

    The scope belongs to the caller, so a test can read what the server will read
    afterwards: its access log is written off the same ``scope`` object.
    """
    scope: dict = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query.encode("ascii"),
        "root_path": "",
        # A real server always hands over a Host header; the portal validates it.
        "headers": [(b"host", b"127.0.0.1:8765")],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }
    messages: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        messages.append(message)

    asyncio.run(app(scope, receive, send))
    return scope, messages


def test_a_query_string_that_holds_the_token_never_reaches_the_access_log(tmp_path: Path):
    # 服务器的访问日志在应答之后写请求行，读的是请求的路径与查询串。查询串里的令牌在应答之前取走。
    rt = _runtime(tmp_path)
    _enable(rt)
    app = create_app(runtime=rt, process_role="cli")
    scope, messages = _serve(app, "/health", f"token={TOKEN}")
    assert messages[0]["status"] == 200 and scope["query_string"] == b""  # 访问日志读的就是这个值
    scope, messages = _serve(app, "/api/supervisor/status", f"token={TOKEN}")
    assert messages[0]["status"] == 401 and scope["query_string"] == b""  # 主管接口只认 Bearer 形式
    scope, messages = _serve(app, "/api/site/runs", f"token={TOKEN}")
    assert messages[0]["status"] == 200 and scope["query_string"] == b""  # 不取走的话，未知参数会 422
    # 查询串里百分之号编码过的令牌同样认得出。
    scope, messages = _serve(app, "/health", f"token=fwsp%5F{TOKEN[5:]}")
    assert messages[0]["status"] == 200 and scope["query_string"] == b""
    # 与令牌无关的查询串原样留着：别的接口靠它传参数，日志也靠它排查。
    scope, messages = _serve(app, "/health", "probe=1")
    assert messages[0]["status"] == 200 and scope["query_string"] == b"probe=1"
    assert _access_events(rt) == []


def test_a_trace_that_cannot_be_written_never_refuses_the_request(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)

    def broken(**_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(rt.db, "append_audit_event", broken)
    with _client(rt) as client:
        # 预览是纯读：路由自己不写审计，只有中间件的访问留痕会写，而它写不出来也不挡请求。
        resp = client.post(
            "/api/site/policies/hard_gates/preview",
            headers=AUTH,
            json={"raw_yaml": "retry_breaker:\n  alert_at_attempt: 10\n"},
        )
        assert resp.status_code == 200 and resp.json()["ok"] is True
    assert _access_events(rt) == []


def test_the_supervisor_token_can_approve_through_the_portal(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    approved_run = _awaiting_run(rt, [_write()], approval_mode="always")
    cancelled_run = _awaiting_run(rt, [_write()], approval_mode="always")
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    with _client(rt) as client:
        resp = client.post(
            f"/api/site/runs/{approved_run.run_id}/approve?background=true",
            headers=AUTH,
            json={"approved_indices": None},
        )
        assert resp.status_code == 200
        rejected = client.post(
            f"/api/site/runs/{cancelled_run.run_id}/reject", headers=AUTH, json={"reason": "门户取消"}
        )
        assert rejected.status_code == 200
    assert spy.done.wait(5) and spy.calls == [approved_run.run_id]
    # 走门户接口与维护者同权：认领原语不变，来源按门户自己的口径记为 portal（主管专用接口才记
    # orca-supervisor）；这次写由中间件留一条 supervisor_access，仍能看出是主管按的。
    assert _events(rt, approved_run.run_id, "approved")[0]["actor"] == "portal"
    assert _events(rt, cancelled_run.run_id, "rejected")[0]["payload"]["source"] == "portal"
    assert [(row["payload"]["method"], row["payload"]["target"]) for row in _access_events(rt)] == [
        ("POST", f"/api/site/runs/{approved_run.run_id}/approve"),
        ("POST", f"/api/site/runs/{cancelled_run.run_id}/reject"),
    ]


def test_requests_without_the_supervisor_token_pass_as_before(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()], approval_mode="always")
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    basic = {"Authorization": "Basic dXNlcjpwYXNz"}
    with _client(rt) as client:
        # 不带头，带别的客户端自己的凭据，都是既有的本地请求。
        for headers in (None, OTHER_AUTH, basic):
            assert client.get("/api/site/runs", headers=headers).status_code == 200
            assert client.get("/health", headers=headers).status_code == 200
        # 不带主管令牌的门户批准照旧：来源记 portal，没有主管访问痕迹。
        resp = client.post(f"/api/site/runs/{run.run_id}/approve?background=true", json={"approved_indices": None})
        assert resp.status_code == 200
    assert spy.done.wait(5) and spy.calls == [run.run_id]
    assert _events(rt, run.run_id, "approved")[0]["actor"] == "portal"
    assert _access_events(rt) == []


def test_the_surface_is_exactly_the_six_supervisor_routes(tmp_path: Path):
    app = create_app(runtime=_runtime(tmp_path), process_role="cli")

    def flatten(routes):
        for route in routes:  # routers included lazily sit behind ``original_router``
            original = getattr(route, "original_router", None)
            if original is not None:
                yield from flatten(original.routes)
            else:
                yield route

    paths = sorted(
        {
            getattr(route, "path", "")
            for route in flatten(app.routes)
            if getattr(route, "path", "").startswith("/api/supervisor")
        }
    )
    assert paths == list(SURFACE)


def test_unknown_query_parameters_are_refused_on_the_supervisor_surface(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()])
    with _client(rt) as client:
        resp = client.get("/api/supervisor/status", headers=AUTH, params={"foo": "bar"})
        assert resp.status_code == 422
        assert resp.json()["detail"]["unknown"] == ["foo"]
        assert client.get("/api/supervisor/status", headers=AUTH, params={"since": "2026-01-01T00:00:00+00:00"}).status_code == 200
        assert client.get(f"/api/supervisor/runs/{run.run_id}", headers=AUTH, params={"x": 1}).status_code == 422
        approve_body = {"reason": "r", "evidence": {"a": 1}}
        assert client.post(f"/api/supervisor/runs/{run.run_id}/approve", headers=AUTH, params={"x": 1}, json=approve_body).status_code == 422
        assert client.post("/api/supervisor/recover", headers=AUTH, params={"x": 1}).status_code == 422
        # 没有令牌时先要令牌：认证在参数校验之前。
        assert client.get("/api/supervisor/status", params={"foo": "bar"}).status_code == 401
    assert rt.db.get_workflow_run(run.run_id).status == RunStatus.AWAITING_APPROVAL
    assert _event_types(rt, run.run_id) == []


# ---------------------------------------------------------------- 3. 全权审批


def test_every_planned_write_kind_is_named_by_its_category():
    assert item_category(_write()) == "routine_note"
    # 事故卡与项目配置页按计划自己的声明认。
    assert item_category(_write(page_type="incident", requires_approval=True, reason="事故卡需要审批")) == "incident_card"
    assert item_category(_write(action="update", page_type="project-config", requires_approval=True)) == "project_config"
    # 事故目录里的页即使路由没说，也按事故卡认。
    assert item_category(_write(path="wiki/ai-incidents/2026-12-15-one.md")) == "incident_card"
    assert item_category(_write(kind="skill_improvement", action="update", path=None, requires_approval=True)) == "skill"
    assert item_category(_write(kind="skill_improvement", action="create", path=None, requires_approval=True)) == "skill"
    assert item_category(_write(kind="flywheel_rule", action="register_rule", path=None)) == "rule"
    # 草稿正文里的一句声明不算：只读开头的 frontmatter。
    private = "---\nsensitivity: private_sensitive\n---\n正文"
    assert item_category(_write(preview=private)) == "private_page"
    assert item_category(_write(preview="提到 sensitivity: private_sensitive 的普通笔记")) == "routine_note"
    # 私有页落在事故目录或配置页类型里，类别仍是私有页。
    assert item_category(_write(preview=private, page_type="incident")) == "private_page"
    assert item_category(_write(preview=private, page_type="project-config")) == "private_page"
    # 删除与覆盖核心文件，任何目标类型都归为破坏性写入。
    for kind, action in (
        ("knowledge_doc", "delete"),
        ("knowledge_doc", "overwrite_core"),
        ("skill_improvement", "delete"),
        ("flywheel_rule", "delete"),
    ):
        assert item_category(_write(kind=kind, action=action, path=None)) == "destructive", (kind, action)
    # 别的动作与目标类型各有去处。
    assert item_category(_write(action="archive")) == "routine_note"
    assert item_category(_write(kind="flywheel_rule", action="update", path=None)) == "rule"
    assert item_category(_write(kind="agent_definition", action="create", path=None)) == "other"


def test_any_planned_writes_are_approvable_in_every_mode(tmp_path: Path):
    rt = _runtime(tmp_path)
    private = "---\nsensitivity: private_sensitive\n---\n正文"
    writes = [
        _write(),
        _write(action="update", path="notes/a.md"),
        _write(preview=private),
        _write(action="update", page_type="project-config", requires_approval=True),
        _write(path="wiki/ai-incidents/2026-12-15-one.md", page_type="incident", requires_approval=True),
        _write(kind="skill_improvement", action="update", path=None, requires_approval=True),
        _write(kind="flywheel_rule", action="register_rule", path=None),
        _write(action="delete", path="core/README.md", requires_approval=True),
        _write(action="overwrite_core", path="core/README.md", requires_approval=True),
    ]
    for mode in ("smart", "always", "auto"):
        run = _run(rt, status=RunStatus.AWAITING_APPROVAL, writes=writes, approval_mode=mode)
        # 全量批准与只批其中几项（含私有页、事故卡、破坏性写入）：没有任何一项被留着等维护者。
        assert approval_refusal(run, None, "逐项核对过来源会话", {"checked": True}) is None, mode
        assert approval_refusal(run, [2, 4, 7], "逐项核对过来源会话", {"checked": True}) is None, mode
    # 请求自身的检查照旧：序号要在计划里、至少选一项、理由要有内容、证据要非空且不超长。
    run = _run(rt, status=RunStatus.AWAITING_APPROVAL, writes=writes[:2])
    assert approval_refusal(run, [2], "逐项核对过来源会话", {"checked": True}).code == "invalid_index"
    assert approval_refusal(run, [-1], "逐项核对过来源会话", {"checked": True}).code == "invalid_index"
    assert approval_refusal(run, [], "逐项核对过来源会话", {"checked": True}).code == "nothing_approved"
    assert approval_refusal(run, None, "   ", {"checked": True}).code == "reason_required"
    assert approval_refusal(run, None, "逐项核对过", {}).code == "evidence_required"
    assert approval_refusal(run, None, "逐项核对过", {"blob": "x" * (MAX_EVIDENCE_CHARS + 10)}).code == "evidence_too_large"


#: 私有声明在 frontmatter 里可以怎么写。每一种，审批门与主管的类别都读得出它是私有页。
PRIVATE_FORMS: tuple[tuple[str, str], ...] = (
    ("block", "---\ntitle: 页\nsensitivity: private_sensitive\n---\n正文"),
    ("flow-style", "---\n{title: 页, sensitivity: private_sensitive}\n---\n正文"),
    ("leading-blank-line", "\n---\nsensitivity: private_sensitive\n---\n正文"),
    ("leading-space", "  ---\nsensitivity: private_sensitive\n---\n正文"),
    ("space-before-colon", "---\nsensitivity : private_sensitive\n---\n正文"),
    ("quoted-key", "---\n\"sensitivity\": private_sensitive\n---\n正文"),
    ("credentials-capitalised", "---\ncontains_credentials: True\n---\n正文"),
    ("credentials-in-flow-style", "---\n{contains_credentials: yes}\n---\n正文"),
    ("credentials-quoted-true", "---\ncontains_credentials: \"on\"\n---\n正文"),
    ("long-frontmatter", "---\ntitle: 页\nsummary: " + "长" * 9000 + "\nsensitivity: private_sensitive\n---\n正文"),
)
#: 同样的写法，没有声明私有。
ORDINARY_FORMS: tuple[tuple[str, str], ...] = (
    ("flow-style", "---\n{title: 页, sensitivity: public}\n---\n正文"),
    ("leading-blank-line", "\n---\ntitle: 页\n---\n正文"),
    ("leading-space", "  ---\ntitle: 页\n---\n正文"),
    ("space-before-colon", "---\ntype : note\n---\n正文"),
    ("quoted-key", "---\n\"type\": \"note\"\n---\n正文"),
    ("credentials-false", "---\ncontains_credentials: False\n---\n正文"),
    ("credentials-no", "---\ncontains_credentials: no\n---\n正文"),
    ("credentials-zero", "---\ncontains_credentials: 0\n---\n正文"),
    ("credentials-quoted-false", "---\ncontains_credentials: \"false\"\n---\n正文"),
    ("long-frontmatter", "---\ntitle: 页\nsummary: " + "长" * 9000 + "\n---\n正文"),
    ("no-frontmatter", "提到 sensitivity: private_sensitive 的一句正文"),
    ("increment", "只有增量"),
    ("horizontal-rule", "----\n正文"),
)


@pytest.mark.parametrize("preview", [form for _name, form in PRIVATE_FORMS], ids=[name for name, _form in PRIVATE_FORMS])
def test_a_private_declaration_is_a_private_page(preview: str):
    assert declares_private_page(preview)
    assert is_sensitive_write(_write(preview=preview)) is True
    assert item_category(_write(preview=preview)) == "private_page"
    # 事故卡与项目配置页用同样的写法声明私有，类别同样是私有页。
    assert item_category(_write(preview=preview, page_type="project-config")) == "private_page"


@pytest.mark.parametrize("preview", [form for _name, form in ORDINARY_FORMS], ids=[name for name, _form in ORDINARY_FORMS])
def test_an_ordinary_page_is_not_read_as_private(preview: str):
    assert not declares_private_page(preview)
    assert is_sensitive_write(_write(preview=preview)) is False
    assert item_category(_write(preview=preview)) == "routine_note"


def test_a_private_page_is_approvable_and_its_preview_is_shown(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    marker = "PRIVATE-PREVIEW-MARKER"
    private = f"---\ntitle: 私有笔记\nsensitivity: private_sensitive\n---\n{marker}"
    run = _awaiting_run(rt, [_write(title="私有笔记", path="notes/private.md", preview=private), _write(title="公开笔记", path="notes/public.md", preview="公开正文")])
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    with _client(rt) as client:
        detail = client.get(f"/api/supervisor/runs/{run.run_id}", headers=AUTH)
        status = client.get("/api/supervisor/status", headers=AUTH)
        # 只批私有页这一项：与门户的局部批准语义一致，没批的那一项不落盘。
        resp = _approve(client, run.run_id, {"approved_indices": [0], "reason": "私有页逐行核对过", "evidence": {"item": 0}})
        assert resp.status_code == 200 and resp.json()["background"] is True
    assert detail.status_code == 200 and status.status_code == 200
    first, second = detail.json()["items"]
    assert (first["category"], first["sensitive"], first["content_preview"]) == ("private_page", True, private)
    assert (second["category"], second["sensitive"], second["content_preview"]) == ("routine_note", False, "公开正文")
    assert detail.json()["run"]["planned_writes"][0]["content_preview"] == private
    batch = status.json()["awaiting_approval"][0]
    assert batch["sensitive_item_count"] == 1
    assert [(item["index"], item["category"], item["sensitive"]) for item in batch["items"]] == [
        (0, "private_page", True),
        (1, "routine_note", False),
    ]
    assert "content_preview" not in batch["items"][0]  # 概览不带正文
    assert spy.done.wait(5) and spy.calls == [run.run_id]
    assert [write.approved for write in spy.runs[0].planned_writes] == [True, False]
    review = _events(rt, run.run_id, "supervisor_review")[0]["payload"]
    assert review["approved_indices"] == [0] and review["not_approved_indices"] == [1]
    assert review["approved_categories"] == {"private_page": 1}


def test_a_private_page_on_disk_can_be_updated_by_the_supervisor(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    marker = "PRIVATE-PREVIEW-MARKER"
    _private_page(rt, "notes/private.md")
    # 不只是新建：往磁盘上已经声明私有的页里做增量更新，主管同样可以批准。
    run = _awaiting_run(rt, [_write(action="update", path="notes/private.md", preview=marker)])
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    with _client(rt) as client:
        detail = client.get(f"/api/supervisor/runs/{run.run_id}", headers=AUTH)
        resp = _approve(client, run.run_id)
    assert detail.status_code == 200 and detail.json()["items"][0]["content_preview"] == marker
    assert resp.status_code == 200
    assert spy.done.wait(5) and spy.calls == [run.run_id]


def test_a_batch_with_a_destructive_item_is_approved_whole(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    writes = [_write(title="笔记"), _write(action="delete", path="core/README.md", requires_approval=True, reason="涉及核心文档")]
    run = _awaiting_run(rt, writes)
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    with _client(rt) as client:
        detail = client.get(f"/api/supervisor/runs/{run.run_id}", headers=AUTH)
        resp = _approve(client, run.run_id)
    assert detail.status_code == 200
    assert [(item["index"], item["category"], item["sensitive"]) for item in detail.json()["items"]] == [
        (0, "routine_note", False),
        (1, "destructive", True),
    ]
    assert resp.status_code == 200
    assert spy.done.wait(5) and spy.calls == [run.run_id]
    assert [write.approved for write in spy.runs[0].planned_writes] == [True, True]
    review = _events(rt, run.run_id, "supervisor_review")[0]["payload"]
    assert review["approved_indices"] == [0, 1] and review["not_approved_indices"] == []
    assert review["approved_categories"] == {"routine_note": 1, "destructive": 1}
    assert rt.db.get_decision_card(f"card-{run.run_id}")["selected_option"] == SUPERVISOR_APPROVE_OPTION


def test_a_partial_approval_approves_only_the_selected_items(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    writes = [_write(title="甲"), _write(title="乙", path="notes/b.md"), _write(action="delete", path="core/x.md")]
    run = _awaiting_run(rt, writes)
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    with _client(rt) as client:
        resp = _approve(client, run.run_id, {"approved_indices": [0, 2], "reason": "只核对了两项", "evidence": {"n": 2}})
        assert resp.status_code == 200 and resp.json()["background"] is True
        # 一份都没选不是批准，是取消；序号超出计划、负数，都在认领之前被拒。
        second = _awaiting_run(rt, [_write(title="丁"), _write(title="戊", path="notes/e.md")])
        for body, code in (
            ({"approved_indices": [], "reason": "r", "evidence": {"n": 1}}, "nothing_approved"),
            ({"approved_indices": [0, 5], "reason": "r", "evidence": {"n": 1}}, "invalid_index"),
            ({"approved_indices": [-1], "reason": "r", "evidence": {"n": 1}}, "invalid_index"),
        ):
            refused = _approve(client, second.run_id, body)
            assert (refused.status_code, refused.json()["detail"]["code"]) == (400, code), body
    assert spy.done.wait(5) and spy.calls == [run.run_id]
    claimed = spy.runs[0]
    assert [write.approved for write in claimed.planned_writes] == [True, False, True]
    review = _events(rt, run.run_id, "supervisor_review")[0]["payload"]
    assert review["approved_indices"] == [0, 2]
    assert review["not_approved_indices"] == [1]
    assert review["approved_categories"] == {"routine_note": 1, "destructive": 1}
    # 被拒的请求什么都没留下：批次还在等，没有审查记录，也没有认领。
    assert rt.db.get_workflow_run(second.run_id).status == RunStatus.AWAITING_APPROVAL
    assert _event_types(rt, second.run_id) == []


@pytest.mark.parametrize(
    "indices",
    [[True, False], ["0", "1"], [1.0, 0.0], ["0"], [0, "1"], 0, True],
    ids=["booleans", "numeric-strings", "floats", "one-string", "mixed", "not-a-list", "not-a-list-either"],
)
def test_an_approval_index_must_be_an_integer(tmp_path: Path, monkeypatch, indices):
    rt = _runtime(tmp_path)
    _enable(rt)
    # 两项写入的批次。按布尔、字符串或浮点宽松地读，这些请求都会被当成「批准第 0 项与第 1 项」。
    run = _awaiting_run(rt, [_write(title="甲"), _write(title="乙", path="notes/b.md")])
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    with _client(rt) as client:
        resp = _approve(client, run.run_id, {"approved_indices": indices, "reason": "逐项核对过", "evidence": {"n": 2}})
        assert resp.status_code == 422, indices
        assert TOKEN not in resp.text
        # 整数照常：两项都批。
        assert _approve(client, run.run_id, {"approved_indices": [1, 0], "reason": "逐项核对过", "evidence": {"n": 2}}).status_code == 200
    assert spy.done.wait(5) and spy.calls == [run.run_id]
    assert [event["event_type"] for event in _events(rt, run.run_id)] == ["approved", "supervisor_review"]
    assert _events(rt, run.run_id, "supervisor_review")[0]["payload"]["approved_indices"] == [0, 1]


@pytest.mark.parametrize(
    "body, code",
    [
        ({"reason": "   ", "evidence": {"checked": 1}}, "reason_required"),
        ({"reason": "<private>只有一段私密备注</private>", "evidence": {"checked": 1}}, "reason_required"),
        ({"reason": "核对过", "evidence": {}}, "evidence_required"),
    ],
    ids=["blank-reason", "private-only-reason", "no-evidence"],
)
def test_an_approval_needs_a_reason_and_evidence(tmp_path: Path, monkeypatch, body, code):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()])
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    with _client(rt) as client:
        resp = _approve(client, run.run_id, body)
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == code
        # 字段缺失或多出字段：请求体模型拒绝。
        for malformed in ({"reason": "r"}, {"reason": "r", "evidence": {"a": 1}, "source": "portal"}):
            assert _approve(client, run.run_id, malformed).status_code == 422
    assert rt.db.get_workflow_run(run.run_id).status == RunStatus.AWAITING_APPROVAL
    assert _event_types(rt, run.run_id) == []
    assert spy.calls == []


def test_an_oversized_evidence_object_is_refused(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()])
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    with _client(rt) as client:
        resp = _approve(client, run.run_id, {"reason": "r", "evidence": {"blob": "x" * (MAX_EVIDENCE_CHARS + 10)}})
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == "evidence_too_large"
    assert spy.calls == [] and _event_types(rt, run.run_id) == []


def test_the_always_mode_is_approvable(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()], approval_mode="always")
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    with _client(rt) as client:
        resp = _approve(client, run.run_id)
        assert resp.status_code == 200
    assert spy.done.wait(5) and spy.calls == [run.run_id]
    assert _events(rt, run.run_id, "approved")[0]["payload"]["source"] == SUPERVISOR_SOURCE
    assert _events(rt, run.run_id, "supervisor_review")[0]["payload"]["approval_mode"] == "always"


def test_a_lock_held_elsewhere_refuses_the_claim_and_leaves_a_trace(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()])
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    assert rt.db.acquire_workflow_lock("run-other") is True
    with _client(rt) as client:
        resp = _approve(client, run.run_id)
        assert resp.status_code == 409
        assert resp.json()["detail"]["code"] == "supervisor_approval_lock_busy"
    assert rt.db.get_workflow_run(run.run_id).status == RunStatus.AWAITING_APPROVAL
    assert rt.db.get_decision_card(f"card-{run.run_id}")["state"] == "open"
    assert rt.db.get_workflow_lock()["run_id"] == "run-other"
    types = _event_types(rt, run.run_id)  # 最新在前：审查记录先写，认领被拒在后
    assert types == ["supervisor_approval_refused", "supervisor_review"]
    assert _events(rt, run.run_id, "supervisor_approval_refused")[0]["payload"]["reason_code"] == "lock_busy"
    assert spy.calls == []


def test_a_review_record_that_cannot_be_written_approves_nothing(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()])
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)

    def broken(**_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(rt.db, "append_audit_event", broken)
    with _client(rt) as client:
        resp = _approve(client, run.run_id)
        assert resp.status_code == 500
        assert resp.json()["detail"]["code"] == "supervisor_review_not_recorded"
        assert "disk full" not in resp.text
    assert rt.db.get_workflow_run(run.run_id).status == RunStatus.AWAITING_APPROVAL
    assert rt.db.get_decision_card(f"card-{run.run_id}")["state"] == "open"
    assert rt.db.get_workflow_lock() is None
    assert spy.calls == []


# ---------------------------------------------------------------- 4. 留痕


def test_a_supervisor_approval_is_recorded_before_the_claim(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    writes = [_write(title="笔记"), _write(kind="flywheel_rule", action="register_rule", title="规则", path=None)]
    run = _awaiting_run(rt, writes)
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    evidence = {"checks": [{"index": 0, "result": "pass"}], "sessions": 1}
    with _client(rt) as client:
        resp = _approve(client, run.run_id, {"reason": "逐项核对过来源会话", "evidence": evidence})
        assert resp.status_code == 200
        assert resp.json()["background"] is True
        assert resp.json()["run"]["run_id"] == run.run_id
    assert spy.done.wait(5) and spy.calls == [run.run_id]

    types = _event_types(rt, run.run_id)  # 最新在前
    assert types == ["approved", "supervisor_review"]
    approved, review = _events(rt, run.run_id)[0], _events(rt, run.run_id)[1]
    assert approved["seq"] > review["seq"]
    assert approved["actor"] == SUPERVISOR_SOURCE
    assert approved["payload"]["source"] == SUPERVISOR_SOURCE
    assert approved["payload"]["selected_option"] == SUPERVISOR_APPROVE_OPTION
    assert review["actor"] == SUPERVISOR_SOURCE
    payload = review["payload"]
    assert payload["authority_version"] == SUPERVISOR_AUTHORITY_VERSION
    assert payload["decision"] == "approve"
    assert payload["approved_indices"] == [0, 1] and payload["not_approved_indices"] == []
    assert payload["planned_count"] == 2
    assert payload["approved_categories"] == {"routine_note": 1, "rule": 1}
    assert payload["reason"] == "逐项核对过来源会话"
    assert payload["evidence"] == evidence
    assert payload["approval_mode"] == "smart" and payload["runner_mode"] == "dry_run"

    card = rt.db.get_decision_card(f"card-{run.run_id}")
    assert card["state"] == "decided" and card["selected_option"] == SUPERVISOR_APPROVE_OPTION
    assert rt.db.get_workflow_run(run.run_id).status == RunStatus.RUNNING


def test_the_review_record_is_scrubbed_before_it_is_stored(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()])
    spy = _ResumeSpy()
    monkeypatch.setattr(rt.orchestrator, "resume_claimed_run", spy)
    body = {
        "reason": "逐项核对 <private>内部备注：略</private> 来源会话",
        "evidence": {"checks": [SYNTHETIC_KEY], "note": "密钥在别处保管"},
    }
    with _client(rt) as client:
        assert _approve(client, run.run_id, body).status_code == 200
    assert spy.done.wait(5) and spy.calls == [run.run_id]
    review = _events(rt, run.run_id, "supervisor_review")[0]
    stored = json.dumps(review, ensure_ascii=False)
    assert "内部备注" not in stored and SYNTHETIC_KEY not in stored
    assert review["payload"]["reason"] == "逐项核对 [REDACTED_PRIVATE] 来源会话"
    assert review["payload"]["evidence"]["checks"] == ["[REDACTED]"]
    assert review["payload"]["evidence"]["note"] == "密钥在别处保管"


def test_a_supervisor_approval_carries_a_real_batch_through_to_pass(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    _seed_session(rt)
    run = rt.orchestrator.start_run(trigger="test", phase="daily")
    assert run.status == RunStatus.AWAITING_APPROVAL  # 默认 always：批次停在审批门
    assert run.planned_writes
    # 这一批的写入项都是常规项。把记录的审批模式改回 smart，相当于一批因为项数多而被挂起的常规批次。
    _relabel(rt, run.run_id, "smart")
    with _client(rt) as client:
        resp = _approve(client, run.run_id, {"reason": "逐项核对过来源会话", "evidence": {"items": len(run.planned_writes)}})
        assert resp.status_code == 200
        assert resp.json()["background"] is True

    stored = _wait_for_status(rt, run.run_id, {RunStatus.PASS, RunStatus.FAILED, RunStatus.CANCELLED})
    assert stored is not None and stored.status == RunStatus.PASS, stored.error if stored else None
    types = _event_types(rt, run.run_id)  # 最新在前
    assert types.index("approved") < types.index("supervisor_review")
    approved = _events(rt, run.run_id, "approved")[0]
    assert approved["actor"] == SUPERVISOR_SOURCE
    # 批次自己的锁被接着用，而不是被别的运行接管：和门户、飞书是同一个认领原语。
    assert approved["payload"]["lock_continuously_held"] is True
    assert rt.db.get_workflow_lock() is None


def test_a_supervisor_rejection_cancels_the_batch_and_returns_the_sessions(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    _seed_session(rt)
    run = rt.orchestrator.start_run(trigger="test", phase="daily")
    assert run.status == RunStatus.AWAITING_APPROVAL
    session_key = run.admitted_sessions[0]
    knowledge_before = _tree(rt.cfg.knowledge_root_path)
    with _client(rt) as client:
        resp = client.post(
            f"/api/supervisor/runs/{run.run_id}/reject", headers=AUTH, json={"reason": "内容与来源会话不符"}
        )
        assert resp.status_code == 200
        assert resp.json()["run"]["status"] == "CANCELLED"
        # 已经不在等待审批：再说一次取消是 409，不是又一次取消。
        again = client.post(f"/api/supervisor/runs/{run.run_id}/reject", headers=AUTH, json={"reason": "r"})
        assert again.status_code == 409
        assert again.json()["detail"]["code"] == "run_not_awaiting_approval"
        assert _approve(client, run.run_id).json()["detail"]["code"] == "run_not_awaiting_approval"

    assert rt.db.get_workflow_run(run.run_id).status == RunStatus.CANCELLED
    assert rt.db.get_session(session_key).status == SessionStatus.PENDING
    assert rt.db.get_workflow_lock() is None
    assert rt.db.get_decision_card(f"card-{run.run_id}")["state"] == "closed"
    assert _tree(rt.cfg.knowledge_root_path) == knowledge_before  # 没有任何写入
    rejected = _events(rt, run.run_id, "rejected")
    assert len(rejected) == 1
    assert rejected[0]["actor"] == SUPERVISOR_SOURCE
    assert rejected[0]["payload"] == {"source": SUPERVISOR_SOURCE, "reason": "内容与来源会话不符"}


@pytest.mark.parametrize("reason", ["   ", "<private>只有私密片段</private>"], ids=["blank", "private-only"])
def test_a_rejection_needs_a_reason_it_may_store(tmp_path: Path, reason):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()])
    with _client(rt) as client:
        resp = client.post(f"/api/supervisor/runs/{run.run_id}/reject", headers=AUTH, json={"reason": reason})
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == "reason_required"
        # 理由缺失或多出字段：请求体模型拒绝。
        assert client.post(f"/api/supervisor/runs/{run.run_id}/reject", headers=AUTH, json={}).status_code == 422
        assert client.post(
            f"/api/supervisor/runs/{run.run_id}/reject", headers=AUTH, json={"reason": "r", "source": "portal"}
        ).status_code == 422
    assert rt.db.get_workflow_run(run.run_id).status == RunStatus.AWAITING_APPROVAL
    assert _event_types(rt, run.run_id) == []


@pytest.mark.parametrize("reason", ["   ", "内容与来源会话不符"], ids=["blank-reason", "valid-reason"])
def test_a_rejection_reports_the_batch_before_the_reason(tmp_path: Path, reason):
    rt = _runtime(tmp_path)
    _enable(rt)
    settled = _settled_run(rt, RunStatus.PASS, "2026-01-01T01:00:00+00:00")
    with _client(rt) as client:
        # 与批准同一个次序：先找批次、看它是否还在等待审批，然后才看理由。
        missing = client.post("/api/supervisor/runs/run-none/reject", headers=AUTH, json={"reason": reason})
        assert (missing.status_code, missing.json()["detail"]["code"]) == (404, "run_not_found")
        done = client.post(f"/api/supervisor/runs/{settled.run_id}/reject", headers=AUTH, json={"reason": reason})
        assert (done.status_code, done.json()["detail"]["code"]) == (409, "run_not_awaiting_approval")
    assert rt.db.get_workflow_run(settled.run_id).status == RunStatus.PASS
    assert _event_types(rt, settled.run_id) == []


def test_a_rejection_returns_the_run_record_with_its_previews(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    marker = "PRIVATE-PREVIEW-MARKER"
    writes = [
        _write(title="私有笔记", path="notes/private.md", preview=f"---\nsensitivity: private_sensitive\n---\n{marker}"),
        _write(title="公开笔记", path="notes/public.md", preview="公开正文"),
    ]
    run = _awaiting_run(rt, writes)
    with _client(rt) as client:
        detail = client.get(f"/api/supervisor/runs/{run.run_id}", headers=AUTH)
        resp = client.post(f"/api/supervisor/runs/{run.run_id}/reject", headers=AUTH, json={"reason": "这一批含私有页"})
        assert resp.status_code == 200
    assert detail.status_code == 200 and marker in detail.text  # 全权口径：私有页的正文草稿照常给
    body = resp.json()
    assert body["run"]["status"] == "CANCELLED"
    assert [write["title"] for write in body["run"]["planned_writes"]] == ["私有笔记", "公开笔记"]
    assert [write["content_preview"] for write in body["run"]["planned_writes"]] == [
        writes[0].content_preview,
        "公开正文",
    ]
    # 取消只换了状态：库里的记录原样。
    stored = rt.db.get_workflow_run(run.run_id)
    assert stored.planned_writes[0].content_preview == writes[0].content_preview


# ---------------------------------------------------------------- 5. 接口


def test_an_unknown_run_is_a_clean_404(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    with _client(rt) as client:
        assert client.get("/api/supervisor/runs/run-none", headers=AUTH).status_code == 404
        approve_body = {"reason": "r", "evidence": {"a": 1}}
        assert _approve(client, "run-none", approve_body).status_code == 404
        reject = client.post("/api/supervisor/runs/run-none/reject", headers=AUTH, json={"reason": "r"})
        assert reject.status_code == 404


def test_status_says_what_there_is_to_do(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    # 配置要的是 auto；安全阀没开自动放行，所以生效的是 smart。状态报的是生效值。
    rt.cfg.workflow.approval_mode = "auto"
    rt.cfg.workflow.daily_cron = "0 21 * * *"
    rt.cfg.workflow.schedule_enabled = False
    run = _awaiting_run(rt, [_write(title="笔记"), _write(kind="flywheel_rule", action="register_rule", title="规则", path=None)])
    with _client(rt) as client:
        resp = client.get("/api/supervisor/status", headers=AUTH)
        assert resp.status_code == 200
        body = resp.json()
    assert body["source"] == SUPERVISOR_SOURCE
    assert body["authority_version"] == SUPERVISOR_AUTHORITY_VERSION
    assert rt.cfg.safety_valves.auto_approve_writes is False
    assert body["workflow"] == {"enabled": True, "approval_mode": "smart", "runner_mode": "dry_run"}
    assert body["scheduler"] == {"schedule_enabled": False, "daily_cron": "0 21 * * *"}
    assert body["lock"] is None and body["active_run"] is None
    assert [batch["run_id"] for batch in body["awaiting_approval"]] == [run.run_id]
    batch = body["awaiting_approval"][0]
    assert batch["item_count"] == 2 and batch["sensitive_item_count"] == 0
    assert "blocked_count" not in batch
    assert [(item["index"], item["category"], item["sensitive"]) for item in batch["items"]] == [
        (0, "routine_note", False),
        (1, "rule", False),
    ]
    assert "content_preview" not in batch["items"][0]  # 概览不带正文
    assert body["work_pending"] is True
    assert body["queue"] == {"queued": 0, "processing": 0, "total": 0, "estimated_batches": 0}
    assert TOKEN not in resp.text


def test_a_busy_lock_shows_in_the_status(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    running = _run(rt, status=RunStatus.RUNNING, writes=[_write(), _write(action="delete", path="core/x.md")])
    assert rt.db.acquire_workflow_lock(running.run_id) is True
    with _client(rt) as client:
        body = client.get("/api/supervisor/status", headers=AUTH).json()
    assert body["lock"]["run_id"] == running.run_id
    assert body["active_run"]["run_id"] == running.run_id
    # 主管一眼看到这一批里有敏感项：敏感计数与逐项类别、敏感标记。
    assert body["active_run"]["sensitive_item_count"] == 1
    assert [(item["category"], item["sensitive"]) for item in body["active_run"]["items"]] == [
        ("routine_note", False),
        ("destructive", True),
    ]
    assert body["awaiting_approval"] == [] and body["work_pending"] is False


def test_a_quiet_service_still_hands_back_a_usable_cursor(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    with _client(rt) as client:
        before = datetime.now(timezone.utc) - timedelta(seconds=1)
        body = client.get("/api/supervisor/status", headers=AUTH).json()
        after = datetime.now(timezone.utc) + timedelta(seconds=1)
    assert body["work_pending"] is False
    cursor = datetime.fromisoformat(body["next_cursor"])
    assert before <= cursor <= after and cursor.utcoffset() is not None


def test_each_ending_is_reported_once_by_the_cursor(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    anchor = "2026-01-01T00:00:00+00:00"
    passed = _settled_run(rt, RunStatus.PASS, "2026-01-01T01:00:00+00:00")
    failed = _settled_run(rt, RunStatus.FAILED, "2026-01-01T02:00:00+00:00")
    _settled_run(rt, RunStatus.CANCELLED, anchor)  # 正好结束在游标上：上一次已经报过
    awaiting = _awaiting_run(rt, [_write()])

    with _client(rt) as client:
        # 不带游标：只给锚点，不翻旧账。
        fresh = client.get("/api/supervisor/status", headers=AUTH).json()
        assert fresh["settled"] == [] and fresh["work_pending"] is True

        body = client.get("/api/supervisor/status", headers=AUTH, params={"since": anchor}).json()
        assert [batch["run_id"] for batch in body["settled"]] == [passed.run_id, failed.run_id]  # 由早到晚
        assert [batch["run_id"] for batch in body["awaiting_approval"]] == [awaiting.run_id]  # 仍是当前全量
        failed_view = body["settled"][1]
        assert failed_view["failed_node"] == "P04_WRITE_VERIFY"
        assert failed_view["approval_source"] == "auto"
        assert [(node["node_id"], node["status"]) for node in failed_view["nodes"]][4] == ("P04_WRITE_VERIFY", "FAILED")
        cursor = body["next_cursor"]
        assert datetime.fromisoformat(cursor) >= datetime.fromisoformat("2026-01-01T02:00:00+00:00")

        # 之后又有一次结束：时间戳晚于游标，所以还会被报出来，而且只报一次。
        late = _settled_run(rt, RunStatus.FAILED, "2099-01-01T00:00:00+00:00")
        second = client.get("/api/supervisor/status", headers=AUTH, params={"since": cursor}).json()
        assert [batch["run_id"] for batch in second["settled"]] == [late.run_id]
        assert second["work_pending"] is True
        third = client.get("/api/supervisor/status", headers=AUTH, params={"since": second["next_cursor"]}).json()
        assert third["settled"] == []
        assert third["work_pending"] is True  # 还有批次在等审批
        assert third["next_cursor"] == second["next_cursor"]


def test_an_ending_reports_who_released_the_batch(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _settled_run(rt, RunStatus.PASS, "2026-01-01T01:00:00+00:00")
    rt.db.append_audit_event(
        entity_type="workflow_run",
        entity_id=run.run_id,
        event_type="approved",
        actor=SUPERVISOR_SOURCE,
        payload={"source": SUPERVISOR_SOURCE},
    )
    with _client(rt) as client:
        body = client.get("/api/supervisor/status", headers=AUTH, params={"since": "2026-01-01T00:00:00+00:00"}).json()
    assert body["settled"][0]["approval_source"] == SUPERVISOR_SOURCE


def test_a_long_trail_still_says_who_released_the_batch(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _settled_run(rt, RunStatus.PASS, "2026-01-01T01:00:00+00:00")
    rt.db.append_audit_event(
        entity_type="workflow_run", entity_id=run.run_id, event_type="awaiting_approval", actor="orchestrator"
    )
    rt.db.append_audit_event(
        entity_type="workflow_run", entity_id=run.run_id, event_type="supervisor_review", actor=SUPERVISOR_SOURCE,
        summary="主管审查通过",
    )
    rt.db.append_audit_event(
        entity_type="workflow_run", entity_id=run.run_id, event_type="approved", actor=SUPERVISOR_SOURCE,
        payload={"source": SUPERVISOR_SOURCE},
    )
    # 放行之后又记了很多条：一个批次给一百多份文档各记一条路由事件，再加两次节点事件。
    with rt.db.write_tx() as conn:
        for index in range(120):
            rt.db.insert_audit_event(
                conn, entity_type="workflow_run", entity_id=run.run_id, event_type="planned_doc_routed",
                actor="orchestrator", summary=f"已路由第 {index} 份文档",
            )
    with _client(rt) as client:
        status = client.get("/api/supervisor/status", headers=AUTH, params={"since": "2026-01-01T00:00:00+00:00"}).json()
        detail = client.get(f"/api/supervisor/runs/{run.run_id}", headers=AUTH).json()
    assert status["settled"][0]["approval_source"] == SUPERVISOR_SOURCE  # 不是 auto
    assert detail["events_truncated"] is True and len(detail["events"]) == 50
    assert {event["event_type"] for event in detail["events"]} == {"planned_doc_routed"}  # 最近一页里没有决定事件
    # 决定事件按时间先后给全，不论这之后又记了多少条；放行的事件写明是谁放行的。
    assert [(event["event_type"], event.get("source")) for event in detail["decision_events"]] == [
        ("awaiting_approval", None),
        ("supervisor_review", None),
        ("approved", SUPERVISOR_SOURCE),
    ]
    assert "payload" not in json.dumps(detail["decision_events"])


def test_a_short_trail_is_reported_whole(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write()])
    rt.db.append_audit_event(
        entity_type="workflow_run", entity_id=run.run_id, event_type="awaiting_approval", actor="orchestrator",
        payload={"SECRET-PAYLOAD-MARKER": True},
    )
    with _client(rt) as client:
        detail = client.get(f"/api/supervisor/runs/{run.run_id}", headers=AUTH).json()
    assert detail["events_truncated"] is False
    assert [event["event_type"] for event in detail["decision_events"]] == ["awaiting_approval"]
    assert "SECRET-PAYLOAD-MARKER" not in json.dumps(detail)


def test_the_status_says_when_its_window_cannot_hold_every_run(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    old_awaiting = _awaiting_run(rt, [_write(title="早先挂起的批次")])
    with _client(rt) as client:
        def status() -> dict:
            return client.get("/api/supervisor/status", headers=AUTH).json()

        assert status()["window"] == {"runs": 1, "truncated": False}
        assert [batch["run_id"] for batch in status()["awaiting_approval"]] == [old_awaiting.run_id]

        # 状态只看最近的一窗运行。正好装满一窗时，等待审批的批次仍在列表里。
        _clone_runs(rt, old_awaiting, 499, status="PASS")
        full = status()
        assert full["window"] == {"runs": 500, "truncated": False}
        assert [batch["run_id"] for batch in full["awaiting_approval"]] == [old_awaiting.run_id]
        assert full["work_pending"] is True

        # 再多一个运行，窗口就装不下它了。应答如实说明，而不是报成「没有等待审批的批次」。
        _clone_runs(rt, old_awaiting, 1, status="PASS", first=499)
        cut = status()
        assert cut["window"] == {"runs": 500, "truncated": True}
        assert cut["awaiting_approval"] == []
        assert cut["work_pending"] is False


def test_an_unreadable_cursor_is_refused(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    with _client(rt) as client:
        for since in ("yesterday", "2026-01-01T00:00:00", "1767225600", "   "):
            resp = client.get("/api/supervisor/status", headers=AUTH, params={"since": since})
            assert resp.status_code == 400, since
            assert resp.json()["detail"]["code"] == "invalid_cursor"
        # 读不出来的游标不能悄悄当成没带：不带游标时一个结束都不报，主管会以为什么都没发生。
        assert client.get("/api/supervisor/status", headers=AUTH).json()["settled"] == []
        # 带时区的 ISO 8601，末尾的 Z，两边带空白，都认；空的 since 等于没带。
        for since in ("2026-01-01T08:00:00+08:00", "2026-01-01T00:00:00Z", " 2026-01-01T00:00:00Z "):
            assert client.get("/api/supervisor/status", headers=AUTH, params={"since": since}).status_code == 200
        assert client.get("/api/supervisor/status", headers=AUTH, params={"since": ""}).status_code == 200


def test_run_detail_gives_items_with_previews_and_nodes_without_payloads(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    run = _awaiting_run(rt, [_write(title="公开笔记", preview="公开正文")])
    for node in run.nodes:
        node.payload = {"note": "NODE-PAYLOAD-MARKER"}
    rt.db.save_workflow_run(run)
    rt.db.append_audit_event(
        entity_type="workflow_run",
        entity_id=run.run_id,
        event_type="awaiting_approval",
        actor="orchestrator",
        summary="挂起等待审批",
        payload={"note": "EVENT-PAYLOAD-MARKER"},
    )
    with _client(rt) as client:
        resp = client.get(f"/api/supervisor/runs/{run.run_id}", headers=AUTH)
    assert resp.status_code == 200
    body = resp.json()
    assert body["run"]["run_id"] == run.run_id and body["run"]["status"] == "AWAITING_APPROVAL"
    assert "nodes" not in body["run"]  # 节点单独给，不带载荷
    assert [node["node_id"] for node in body["nodes"]] == [node_id for node_id, _, _ in NODE_TEMPLATES]
    assert all("payload" not in node for node in body["nodes"])
    assert [event["event_type"] for event in body["events"]] == ["awaiting_approval"]
    assert body["events"][0]["summary"] == "挂起等待审批" and "payload" not in body["events"][0]
    item = body["items"][0]
    assert item["content_preview"] == "公开正文"
    assert (item["category"], item["sensitive"]) == ("routine_note", False)
    # 旧权限口径里的逐项裁决字段不再出现：没有哪一项被主管的接口判成「不许批」。
    assert "allowed" not in item and "content_withheld" not in item
    assert "NODE-PAYLOAD-MARKER" not in resp.text and "EVENT-PAYLOAD-MARKER" not in resp.text
    assert TOKEN not in resp.text


def test_a_batch_the_supervisor_starts_is_recorded_as_the_supervisors(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    _seed_session(rt)
    with _client(rt) as client:
        resp = client.post("/api/supervisor/runs", headers=AUTH, json={"phase": "daily"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["background"] is True and body["run"] is None
        run_id = body["run_id"]
        assert run_id.startswith("run-")
        # 启动之后马上看：批次在跑，锁在它手里。
        starting = client.get("/api/supervisor/status", headers=AUTH).json()

    stored = _wait_for_status(rt, run_id, {RunStatus.AWAITING_APPROVAL, RunStatus.PASS, RunStatus.FAILED})
    assert stored is not None and stored.status == RunStatus.AWAITING_APPROVAL  # 默认 always：停下来等人
    assert stored.trigger == SUPERVISOR_TRIGGER
    started = _events(rt, run_id, "run_started")
    assert len(started) == 1 and started[0]["actor"] == SUPERVISOR_TRIGGER
    assert started[0]["payload"]["approval_mode"] == "always"  # 没要求自动放行
    assert _events(rt, run_id, "auto_approve_vetoed") == []
    # 请求线程先取锁再应答，所以锁一定已经在它手里；运行记录由工作线程写，
    # 这一眼里它可能还没登记，但状态里不会出现别的批次。
    assert starting["lock"]["run_id"] == run_id
    assert starting["active_run"] is None or starting["active_run"]["run_id"] == run_id
    assert [batch["run_id"] for batch in starting["awaiting_approval"]] in ([], [run_id])


def test_the_supervisor_start_accepts_the_same_parameters_as_the_portal(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    _seed_session(rt, "claude:supervisor-a")
    _seed_session(rt, "claude:supervisor-b")
    with _client(rt) as client:
        # 未知字段与清单外的取值：请求体模型拒绝，没有批次、没有锁。
        for body in (
            {"auto_approve_override": True},
            {"trigger": "scheduled"},
            {"phase": "monthly"},
        ):
            refused = client.post("/api/supervisor/runs", headers=AUTH, json=body)
            assert refused.status_code == 422, body
        assert rt.db.list_workflow_runs(limit=10) == [] and rt.db.get_workflow_lock() is None

        # 阶段、只取哪些会话、要不要自动放行：与门户的请求体同名同义。
        resp = client.post(
            "/api/supervisor/runs",
            headers=AUTH,
            json={"phase": "weekly", "session_keys": ["claude:supervisor-b"], "auto_approve": False},
        )
        assert resp.status_code == 200
        run_id = resp.json()["run_id"]

    stored = _wait_for_status(rt, run_id, {RunStatus.AWAITING_APPROVAL, RunStatus.PASS, RunStatus.FAILED})
    # auto_approve=false 即 always：批次照旧停下来等人。
    assert stored is not None and stored.status == RunStatus.AWAITING_APPROVAL
    assert (stored.trigger, stored.phase, stored.approval_mode) == (SUPERVISOR_TRIGGER, "weekly", "always")
    assert stored.admitted_sessions == ["claude:supervisor-b"]
    assert _events(rt, run_id, "run_started")[0]["payload"]["approval_mode"] == "always"
    assert _events(rt, run_id, "auto_approve_vetoed") == []


def test_auto_approve_is_honoured_and_the_safety_valve_still_has_the_last_word(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    _seed_session(rt, "claude:supervisor-01")
    # 安全阀没开：主管可以像门户一样请求自动放行，但安全阀把它降到 smart，并留一条被否决的记录。
    with _client(rt) as client:
        vetoed_resp = client.post("/api/supervisor/runs", headers=AUTH, json={"auto_approve": True})
        assert vetoed_resp.status_code == 200
        vetoed_id = vetoed_resp.json()["run_id"]
    vetoed = _wait_for_status(rt, vetoed_id, {RunStatus.AWAITING_APPROVAL, RunStatus.PASS, RunStatus.FAILED})
    assert vetoed is not None
    assert _events(rt, vetoed_id, "run_started")[0]["payload"]["approval_mode"] == "smart"
    assert [row["payload"]["effective"] for row in _events(rt, vetoed_id, "auto_approve_vetoed")] == ["smart"]

    # 安全阀打开：同一句 auto_approve=true 就是 auto，批次不经审批门直接走完。
    rt.cfg.safety_valves.auto_approve_writes = True
    with _client(rt) as client:
        auto_resp = client.post("/api/supervisor/runs", headers=AUTH, json={"auto_approve": True})
        assert auto_resp.status_code == 200
        auto_id = auto_resp.json()["run_id"]
    auto = _wait_for_status(rt, auto_id, {RunStatus.PASS, RunStatus.FAILED, RunStatus.AWAITING_APPROVAL})
    assert auto is not None and auto.status == RunStatus.PASS, auto.error if auto else None
    assert auto.approval_mode == "auto"
    assert _events(rt, auto_id, "run_started")[0]["payload"]["approval_mode"] == "auto"
    assert _events(rt, auto_id, "awaiting_approval") == []


def test_a_busy_lock_refuses_a_supervisor_start(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    assert rt.db.acquire_workflow_lock("run-other") is True
    with _client(rt) as client:
        resp = client.post("/api/supervisor/runs", headers=AUTH, json={})
        assert resp.status_code == 409
        assert "lock" in resp.json()["detail"].lower()
    assert rt.db.get_workflow_lock()["run_id"] == "run-other"
    assert rt.db.list_workflow_runs(limit=10) == []


def test_a_closed_safety_valve_refuses_a_supervisor_start(tmp_path: Path):
    rt = _runtime(tmp_path)
    _enable(rt)
    rt.cfg.safety_valves.workflow_enabled = False
    with _client(rt) as client:
        resp = client.post("/api/supervisor/runs", headers=AUTH, json={})
        assert resp.status_code == 400
        assert "safety valve" in resp.json()["detail"]
        assert client.get("/api/supervisor/status", headers=AUTH).json()["workflow"]["enabled"] is False
    assert rt.db.get_workflow_lock() is None
    assert rt.db.list_workflow_runs(limit=10) == []


def test_the_supervisor_recovers_through_the_portals_own_entry(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path)
    _enable(rt)
    calls: list[str] = []
    report = {"reaped_count": 2, "reaped_run_ids": ["run-a", "run-b"], "checked_at": "2026-01-01T00:00:00+00:00"}

    def fake_recovery() -> dict:
        calls.append("called")
        return dict(report)

    monkeypatch.setattr(rt.automation, "run_recovery_now", fake_recovery)
    with _client(rt) as client:
        mine = client.post("/api/supervisor/recover", headers=AUTH)
        assert mine.status_code == 200 and mine.json() == report
        portal = client.post("/api/site/automations/recover")
        assert portal.status_code == 200
    assert calls == ["called", "called"]  # 同一个入口，各走一次


def test_the_console_names_the_supervisors_batches():
    labels = (REPO_ROOT / "frontend" / "src" / "lib" / "labels.ts").read_text(encoding="utf-8")
    assert "supervisor: '主管调度'" in labels
    panel = (REPO_ROOT / "frontend" / "src" / "components" / "workflows" / "RunsPipelinePanel.tsx").read_text(
        encoding="utf-8"
    )
    assert '<option value="supervisor">主管调度</option>' in panel
