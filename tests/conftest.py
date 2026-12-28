"""Shared pytest fixtures and factory helpers for the AI Flywheel test suite.

Provides reusable factories (`repo_root`, `make_runtime`, `make_db`,
`register_sample_session`) so test modules can construct isolated runtimes,
databases, and sample sessions without repeating directory/profile setup.
"""
from __future__ import annotations

import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_flywheel.config import FlywheelConfig, load_config  # noqa: E402
from ai_flywheel.models import RegisterSessionRequest, SessionRecord  # noqa: E402
from ai_flywheel.runtime import FlywheelRuntime  # noqa: E402
from ai_flywheel.storage.clock import Clock  # noqa: E402
from ai_flywheel.storage.db import FlywheelDB  # noqa: E402


def build_runtime(
    base_dir: Path,
    *,
    copy_profile: bool = True,
    skills_dir: Path | bool | None = True,
    approval_mode: str | None = None,
    auto_approve_writes: bool | None = None,
    runner_mode: str | None = None,
    api_base_url: str = "http://127.0.0.1:9999/v1",
    api_model: str = "mock-model",
    api_key: str | None = None,
    override_dir: Path | None = None,
    knowledge_sink_type: str | None = None,
    knowledge_root: Path | None = None,
    wiki_gate_enabled: bool | None = None,
    auto_git_commit: bool | None = None,
    schedule_enabled: bool | None = None,
    scan_sources: list[Any] | None = None,
    skip_fts_sync: bool = False,
    process_role: str = "cli",
    clock: Clock | None = None,
    use_load_config: bool = False,
    configure: Callable[[FlywheelConfig], None] | None = None,
) -> FlywheelRuntime:
    """Create an isolated `FlywheelRuntime` rooted under `base_dir`."""
    base_dir.mkdir(parents=True, exist_ok=True)
    if copy_profile and not (base_dir / "profile").exists():
        shutil.copytree(REPO_ROOT / "profile", base_dir / "profile")

    cfg = load_config(base_dir=base_dir) if use_load_config else FlywheelConfig(base_dir=base_dir)

    if skills_dir is True:
        skills_path = base_dir / "skills"
        skills_path.mkdir(parents=True, exist_ok=True)
        cfg.capabilities.skills_dirs = [str(skills_path)]
    elif isinstance(skills_dir, Path):
        skills_dir.mkdir(parents=True, exist_ok=True)
        cfg.capabilities.skills_dirs = [str(skills_dir)]
    elif skills_dir is False:
        cfg.capabilities.skills_dirs = []

    if override_dir is not None:
        cfg.profile.override_dir = str(override_dir)
    if knowledge_sink_type is not None:
        cfg.knowledge_sink.type = knowledge_sink_type
    if knowledge_root is not None:
        cfg.knowledge_sink.root = str(knowledge_root)
    if wiki_gate_enabled is not None:
        cfg.knowledge_sink.wiki_gate_enabled = wiki_gate_enabled
    if auto_git_commit is not None:
        cfg.knowledge_sink.auto_git_commit = auto_git_commit
    if schedule_enabled is not None:
        cfg.workflow.schedule_enabled = schedule_enabled
    if scan_sources is not None:
        cfg.sessions.scan_sources = list(scan_sources)

    if approval_mode is not None:
        cfg.workflow.approval_mode = approval_mode
        if auto_approve_writes is None:
            cfg.safety_valves.auto_approve_writes = approval_mode == "auto"
    if auto_approve_writes is not None:
        cfg.safety_valves.auto_approve_writes = auto_approve_writes

    if runner_mode is not None:
        cfg.runner.mode = runner_mode
        if runner_mode == "api":
            cfg.runner.api.base_url = api_base_url
            cfg.runner.api.model = api_model
            if api_key is not None:
                cfg.runner.api.api_key = api_key

    if configure is not None:
        configure(cfg)

    return FlywheelRuntime(
        cfg,
        skip_fts_sync=skip_fts_sync,
        clock=clock,
        process_role=process_role,
    )


def build_db(
    base_dir: Path,
    *,
    filename: str = "flywheel.db",
    clock: Clock | None = None,
) -> FlywheelDB:
    """Create an isolated `FlywheelDB` under `base_dir` (or directly at a `.db` path)."""
    if base_dir.suffix == ".db":
        base_dir.parent.mkdir(parents=True, exist_ok=True)
        db_path = base_dir
    else:
        base_dir.mkdir(parents=True, exist_ok=True)
        db_path = base_dir / filename
    return FlywheelDB(db_path, clock=clock)


def build_sample_session(
    rt: FlywheelRuntime,
    session_id: str = "s1",
    *,
    client: str = "codex",
    title: str = "接口超时排查",
    project: str = "demo",
    summary: str | None = "记录接口超时的根因",
    content: str | None = "用户：接口联调报错了怎么办。助手：先看日志，再核对连接池上限。",
    tags: list[str] | None = None,
    workspace: str | Path = "",
    **kwargs: Any,
) -> SessionRecord:
    """Register a fictional sample session in `rt` and return its record."""
    return rt.register_session(
        RegisterSessionRequest(
            client=client,
            session_id=session_id,
            title=title,
            project=project,
            workspace=str(workspace) if workspace else "",
            summary=summary,
            content=content,
            tags=list(tags) if tags is not None else [],
            **kwargs,
        )
    )


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """Repository root directory."""
    return REPO_ROOT


@pytest.fixture
def make_runtime(tmp_path: Path) -> Callable[..., FlywheelRuntime]:
    """Factory fixture producing an isolated `FlywheelRuntime` (defaults to `tmp_path`)."""

    def _factory(base_dir: Path | None = None, **kwargs: Any) -> FlywheelRuntime:
        return build_runtime(tmp_path if base_dir is None else base_dir, **kwargs)

    return _factory


@pytest.fixture
def make_db(tmp_path: Path) -> Callable[..., FlywheelDB]:
    """Factory fixture producing an isolated `FlywheelDB` (defaults to `tmp_path / 'flywheel.db'`)."""

    def _factory(base_dir: Path | None = None, **kwargs: Any) -> FlywheelDB:
        return build_db(tmp_path if base_dir is None else base_dir, **kwargs)

    return _factory


@pytest.fixture
def register_sample_session() -> Callable[..., SessionRecord]:
    """Factory fixture registering a fictional sample session on a runtime."""
    return build_sample_session


def _point_test_client_at_loopback() -> None:
    """Give ``TestClient(app)`` a loopback Host unless a test asks for another one.

    The portal validates ``Host`` against loopback host names in production. The test
    client's default ``http://testserver`` would be rejected, and ``testserver`` must
    not enter the production allow list, so the suite's default base URL is loopback.
    Tests that exercise Host or Origin validation pass their own ``base_url`` or
    ``headers``.
    """
    from fastapi.testclient import TestClient as _TestClient

    original_init = _TestClient.__init__
    if getattr(original_init, "_flywheel_loopback_default", False):
        return

    def __init__(self, app: Any, base_url: str = "http://127.0.0.1:8765", *args: Any, **kwargs: Any) -> None:
        original_init(self, app, base_url, *args, **kwargs)

    __init__._flywheel_loopback_default = True  # type: ignore[attr-defined]
    _TestClient.__init__ = __init__  # type: ignore[method-assign]


_point_test_client_at_loopback()
