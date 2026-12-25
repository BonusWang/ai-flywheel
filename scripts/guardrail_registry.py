"""The positive-control registry behind the repository gate.

Every checker the gate trusts — the hygiene scan, the structural predicates, the
Wiki write gate and its post-write hooks — gets at least one *must-fail* sample in
one place. ``scripts/verify_repo.py`` runs this registry on every invocation and
fails when any checker lets its sample through: a check that silently stopped
finding anything (an empty scan root, a dead regex, a loosened rule) can no longer
report the tree clean.

Clean controls live beside the must-fail samples: a sample that trips some *other*
rule would also count as "caught", so each family seeds a well-formed baseline and
requires it to come back with zero findings.

Sample strings are assembled from fragments so this file does not carry the tokens
it tests for. Everything outside the public repository (temp roots) is written on
purpose: the samples are synthetic names, never a person or a real path.

Stdlib plus the package's own pure modules; it imports ``verify_repo`` lazily and
never writes to the repository.
"""
from __future__ import annotations

import sys
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class SelfCheckRow:
    """One checker and whether its must-fail sample (or clean control) held."""

    id: str
    family: str
    summary: str
    ok: bool
    findings: int = 0
    error: str = ""


@dataclass(frozen=True)
class CheckerControl:
    id: str
    family: str
    summary: str
    probe: Callable[[], list[str]]
    #: False for a clean control: the probe must return an empty list.
    expect_findings: bool = True


@dataclass(frozen=True)
class RootGuard:
    """A scanner entry point whose missing/broken target must raise, never report clean."""

    id: str
    summary: str
    expected: tuple[type[BaseException], ...]
    run: Callable[[], Any]


def _verify_repo() -> Any:
    import sys

    for name in ("verify_repo", "flywheel_verify_repo"):
        module = sys.modules.get(name)
        if module is not None and hasattr(module, "hygiene_violations"):
            return module
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import verify_repo  # type: ignore[import-not-found]

    return verify_repo


def _arch_guards() -> Any:
    import sys

    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import arch_guards  # type: ignore[import-not-found]

    return arch_guards


# ---------------------------------------------------------------- hygiene samples

#: Marker files that make a directory the repository root for the hygiene scan.
_MARKERS = {
    "pyproject.toml": "[project]\nname = \"ai-flywheel\"\n",
    "backend/ai_flywheel/__init__.py": "\"\"\"Synthetic repo root marker.\"\"\"\n",
    "scripts/verify_repo.py": "\"\"\"Synthetic repo root marker.\"\"\"\n",
}
_CLEAN_CHANGELOG = "## [Unreleased]\n\n### Added\n\n- a clean sample entry\n"


def _seed_repo_root(root: Path) -> None:
    for rel, content in _MARKERS.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    (root / "CHANGELOG.md").write_text(_CLEAN_CHANGELOG, encoding="utf-8")


def _hygiene_probe(
    sample_rel: str,
    sample_bytes: bytes,
    *,
    kind: str,
    detail: str,
    only_kind: str | None = None,
) -> Callable[[], list[str]]:
    """Run the real hygiene scan over a synthetic repo root holding one bad file."""

    def run() -> list[str]:
        vr = _verify_repo()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_repo_root(root)
            target = root / sample_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(sample_bytes)
            findings = [*vr.hygiene_violations(root), *vr.changelog_violations(root)]
            return [
                violation.render()
                for violation in findings
                if violation.file == sample_rel
                and violation.kind == kind
                and detail in violation.detail
            ]

    return run


def _clean_repo_probe() -> Callable[[], list[str]]:
    def run() -> list[str]:
        vr = _verify_repo()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_repo_root(root)
            (root / "backend" / "ai_flywheel" / "sample_clean.py").write_text(
                "\"\"\"A clean module.\"\"\"\n\nVALUE = 1\n", encoding="utf-8"
            )
            findings = [*vr.hygiene_violations(root), *vr.changelog_violations(root)]
            return [violation.render() for violation in findings]

    return run


def _personal_path_sample(parts: tuple[str, ...]) -> str:
    return "".join(parts)


def _hygiene_controls() -> list[CheckerControl]:
    vr = _verify_repo()
    ctrl = _exec_fragments()
    personal_samples = {
        "windows-home": (_personal_path_sample(("C:", "\\", "Us", "ers", "\\", "realperson", "\\notes.md")), "a Windows home directory"),
        "macos-home": (_personal_path_sample(("/Us", "ers/", "realperson", "/notes.md")), "a macOS home directory"),
        "private-home-repo": (_personal_path_sample(("D:", "\\", "work", "\\", "ai", "-", "home", "\\notes")), "the private home repository"),
        "private-knowledge-base": (_personal_path_sample(("E:", "\\", "wiki", "\\", "index.md")), "the private knowledge base"),
        "local-checkout": (_personal_path_sample(("E:", "\\", "github", "\\", "checkout", "\\readme")), "a local checkout path"),
        "operator-nickname": ("note: " + ctrl["nickname"] + " reviewed this", "the operator nickname"),
    }
    controls: list[CheckerControl] = []
    for name, (text, detail) in personal_samples.items():
        controls.append(
            CheckerControl(
                id=f"hygiene.personal-path.{name}",
                family="repo-hygiene",
                summary=f"personal path pattern catches {detail}",
                probe=_hygiene_probe("backend/ai_flywheel/sample_leak.py", f"# {text}\n".encode("utf-8"), kind="personal-path", detail=detail),
            )
        )
    controls.append(
        CheckerControl(
            id="hygiene.personal-identity.owner-handle",
            family="repo-hygiene",
            summary="owner handle outside LICENSE/README is caught",
            probe=_hygiene_probe(
                "backend/ai_flywheel/sample_owner.py",
                f"# owner: {ctrl['owner']}\n".encode("utf-8"),
                kind="personal-identity",
                detail="the owner handle",
            ),
        )
    )
    # The same handle in README.md is allowed and must not be flagged.
    def _owner_allowed_probe() -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_repo_root(root)
            (root / "README.md").write_text(f"Maintainer: {ctrl['owner']}\n", encoding="utf-8")
            return [v.render() for v in vr.hygiene_violations(root)]

    controls.append(
        CheckerControl(
            id="hygiene.personal-identity.owner-handle-allowed-files",
            family="repo-hygiene",
            summary="owner handle in README.md/LICENSE is allowed",
            probe=_owner_allowed_probe,
            expect_findings=False,
        )
    )
    # A fixture-shaped home directory is a placeholder user: it must stay clean.
    placeholder_home = _personal_path_sample(("C:", "\\", "Us", "ers", "\\", "example", "\\notes.md"))

    def _placeholder_probe() -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_repo_root(root)
            (root / "backend" / "ai_flywheel" / "sample_placeholder.py").write_text(
                f"# {placeholder_home}\n", encoding="utf-8"
            )
            return [v.render() for v in vr.hygiene_violations(root)]

    controls.append(
        CheckerControl(
            id="hygiene.personal-path.placeholder-clean",
            family="repo-hygiene",
            summary="a placeholder home directory is not a leak",
            probe=_placeholder_probe,
            expect_findings=False,
        )
    )

    credential_samples = {
        "openai-key": (_personal_path_sample(("sk", "-", "proj", "-", "A" * 24)), "OpenAI/Anthropic API Key"),
        "github-pat": (_personal_path_sample(("gh", "p_", "A" * 36)), "GitHub Personal Access Token"),
        "github-fine-grained": (_personal_path_sample(("github", "_pat_", "A" * 24)), "GitHub Fine-Grained Token"),
        "aws-access-key": (_personal_path_sample(("AK", "IA", "A" * 16)), "AWS Access Key ID"),
        "slack-token": (_personal_path_sample(("xo", "xb-", "A" * 16)), "Slack Token"),
        "private-key-block": (_personal_path_sample(("-----BEGIN ", "RSA ", "PRIVATE KEY-----")), "Private Key Block"),
        "supervisor-token": (_personal_path_sample(("fw", "sp_", "a" * 32)), "Supervisor Service Token"),
    }
    for name, (text, label) in credential_samples.items():
        controls.append(
            CheckerControl(
                id=f"hygiene.credential.{name}",
                family="repo-hygiene",
                summary=f"credential pattern catches {label}",
                probe=_hygiene_probe("backend/ai_flywheel/sample_secret.py", f"# {text}\n".encode("utf-8"), kind="credential", detail=label),
            )
        )

    bom = "﻿".encode("utf-8") + b"VALUE = 1\n"
    controls.append(
        CheckerControl(
            id="hygiene.encoding.utf8-bom",
            family="repo-hygiene",
            summary="UTF-8 BOM in a Python source is caught",
            probe=_hygiene_probe("backend/ai_flywheel/sample_bom.py", bom, kind="encoding", detail="a UTF-8 BOM"),
        )
    )
    controls.append(
        CheckerControl(
            id="hygiene.dead-code.unused-method",
            family="repo-hygiene",
            summary="an _unused_ method is caught",
            probe=_hygiene_probe(
                "backend/ai_flywheel/sample_dead.py",
                ("def " + "_unused" + "_probe():\n    return 1\n").encode("utf-8"),
                kind="dead-code",
                detail="an unused method",
            ),
        )
    )
    controls.append(
        CheckerControl(
            id="hygiene.dead-code.if-false",
            family="repo-hygiene",
            summary="an if-False dead branch is caught",
            probe=_hygiene_probe(
                "backend/ai_flywheel/sample_dead.py",
                ("if " + "False:\n    VALUE = 1\n").encode("utf-8"),
                kind="dead-code",
                detail="a dead branch",
            ),
        )
    )
    for index, token in enumerate(vr.HOLD_HOOK_TOKENS):
        controls.append(
            CheckerControl(
                id=f"hygiene.production-hook.{token.lower()}",
                family="repo-hygiene",
                summary=f"{token} in backend/ is caught",
                probe=_hygiene_probe(
                    "backend/ai_flywheel/sample_hook.py",
                    f"TOKEN = os.environ.get({token!r})\n".encode("utf-8"),
                    kind="production-hook",
                    detail=token,
                ),
            )
        )

    def _changelog_probe(text: str, detail: str) -> Callable[[], list[str]]:
        def run() -> list[str]:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _seed_repo_root(root)
                (root / "CHANGELOG.md").write_text(text, encoding="utf-8")
                return [
                    v.render()
                    for v in vr.changelog_violations(root)
                    if v.file == "CHANGELOG.md" and v.kind == "changelog" and detail in v.detail
                ]

        return run

    controls.append(
        CheckerControl(
            id="hygiene.changelog.duplicate-heading",
            family="repo-hygiene",
            summary="a duplicate heading inside one release section is caught",
            probe=_changelog_probe(
                "## [Unreleased]\n\n### Added\n\n- one\n\n### Added\n\n- two\n",
                "already appears at line",
            ),
        )
    )
    controls.append(
        CheckerControl(
            id="hygiene.changelog.non-keep-a-changelog-heading",
            family="repo-hygiene",
            summary="a non Keep-a-Changelog heading is caught",
            probe=_changelog_probe(
                "## [Unreleased]\n\n### Improvements\n\n- one\n",
                "not a Keep-a-Changelog heading",
            ),
        )
    )
    controls.append(
        CheckerControl(
            id="hygiene.clean-repo",
            family="repo-hygiene",
            summary="a clean synthetic repository root reports zero violations",
            probe=_clean_repo_probe(),
            expect_findings=False,
        )
    )
    return controls


def _exec_fragments() -> dict[str, str]:
    return {
        "nickname": "J" + "T",
        "owner": "Bon" + "us" + "Wan" + "g",
    }


# ---------------------------------------------------------------- structural samples


def _arch_controls() -> list[CheckerControl]:
    ag = _arch_guards()
    controls: list[CheckerControl] = []

    def add(
        id: str,
        summary: str,
        run: Callable[[], list[str]],
        *,
        clean: Callable[[], list[str]] | None = None,
    ) -> None:
        controls.append(CheckerControl(id=id, family="arch-structure", summary=summary, probe=run))
        if clean is not None:
            controls.append(
                CheckerControl(
                    id=f"{id}.clean",
                    family="arch-structure",
                    summary=f"{summary} (clean control)",
                    probe=clean,
                    expect_findings=False,
                )
            )

    cycle = {"ai_flywheel.adapters.x": {"ai_flywheel.core.y"}, "ai_flywheel.core.y": {"ai_flywheel.adapters.x"}}
    add(
        "arch.runtime-cycles",
        "a two-module import cycle is caught",
        lambda: [str(item) for item in ag.runtime_cycles(cycle)],
        clean=lambda: [str(item) for item in ag.runtime_cycles({"ai_flywheel.core.y": {"ai_flywheel.storage.db"}})],
    )
    upward = {"ai_flywheel.storage.db.rule_repo": {"ai_flywheel.core.governance"}}
    add(
        "arch.layer-direction",
        "a storage->core upward dependency is caught",
        lambda: ag.layer_direction_violations(upward),
        clean=lambda: ag.layer_direction_violations({"ai_flywheel.core.x": {"ai_flywheel.storage.db"}}),
    )
    forbidden_edges = {
        "ai_flywheel.storage.outbox": {"ai_flywheel.plugins.contracts"},
        "ai_flywheel.core.orchestrator": {"ai_flywheel.plugins.feishu.card"},
        "ai_flywheel.adapters.sessions": {"ai_flywheel.plugins.feishu.lark_cli"},
    }
    add(
        "arch.plugin-isolation",
        "the three forbidden plugin edges are caught",
        lambda: ag.plugin_isolation_violations(forbidden_edges),
        clean=lambda: ag.plugin_isolation_violations(
            {
                "ai_flywheel.runtime": {"ai_flywheel.plugins.feishu.channel"},
                "ai_flywheel.core.doctor": {"ai_flywheel.plugins.contracts"},
            }
        ),
    )
    add(
        "arch.shared-leaf-upward",
        "a shared leaf primitive importing core is caught",
        lambda: ag.shared_leaf_upward_deps({"ai_flywheel.models": {"ai_flywheel.core.governance"}}),
        clean=lambda: ag.shared_leaf_upward_deps({"ai_flywheel.models": {"ai_flywheel.core.time_utils"}}),
    )
    dup_sources = {
        "sample.py": "class Sample:\n    def work(self):\n        return 1\n    def work(self):\n        return 2\n"
    }
    add(
        "arch.duplicate-methods",
        "a class defining the same method twice is caught",
        lambda: ag.duplicate_method_definitions(dup_sources),
        clean=lambda: ag.duplicate_method_definitions(
            {"sample.py": "class Sample:\n    def work(self):\n        return 1\n"}
        ),
    )
    add(
        "arch.mixin-method-collisions",
        "two mixins defining the same method are caught",
        lambda: [str(x) for x in ag.mixin_method_collisions(
            {
                "rule_repo.py": "class RuleRepo:\n    def load(self):\n        return 1\n",
                "queue_repo.py": "class QueueRepo:\n    def load(self):\n        return 2\n",
            }
        ).items()],
    )
    add(
        "arch.legacy-shim-imports",
        "an import of a retired compatibility shim is caught",
        lambda: ag.legacy_shim_import_offenders(
            {"sample.py": "from ai_flywheel.core.feishu_card import render\n"}
        ),
        clean=lambda: ag.legacy_shim_import_offenders({"sample.py": "from ai_flywheel.core import privacy\n"}),
    )
    add(
        "arch.ad-hoc-frontmatter-split",
        "a literal .split('---', 2) outside markdown_utils is caught",
        lambda: ag.ad_hoc_frontmatter_split_offenders(
            {"core/other.py": "parts = text.split('---', 2)\n"}
        ),
        clean=lambda: ag.ad_hoc_frontmatter_split_offenders(
            {"core/markdown_utils.py": "parts = text.split('---', 2)\n"}
        ),
    )
    add(
        "arch.sensitivity-parser-duplication",
        "an ad-hoc contains_credentials parser is caught",
        lambda: ag.sensitivity_parser_offenders(
            "def check(fm):\n    raw = fm.get('contains_credentials')\n"
            "    return raw is True or str(raw).lower() in {'1', 'true', 'yes', 'on'}\n",
            "core/sample.py",
        ),
        clean=lambda: ag.sensitivity_parser_offenders(
            "def check(fm):\n    return bool(fm.get('title'))\n", "core/sample.py"
        ),
    )
    add(
        "arch.frontend-direct-fetch",
        "fetch() outside api.ts is caught",
        lambda: ag.frontend_direct_fetch_offenders(
            {"pages/Page.tsx": "fetch('/api/site/overview')\n"}
        ),
        clean=lambda: ag.frontend_direct_fetch_offenders({"api.ts": "fetch('/api/site/overview')\n"}),
    )
    add(
        "arch.frontend-event-source",
        "new EventSource() outside App.tsx is caught",
        lambda: ag.frontend_event_source_offenders(
            {"pages/Page.tsx": "new EventSource('/api/events')\n"}
        ),
        clean=lambda: ag.frontend_event_source_offenders(
            {"App.tsx": "new EventSource('/api/events')\n"}
        ),
    )
    add(
        "arch.frontend-catch-any",
        "catch (...: any) is caught",
        lambda: ag.frontend_typed_any_catch_offenders(
            {"lib/x.ts": "try { f() } catch (err: any) { console.log(err) }\n"}
        ),
        clean=lambda: ag.frontend_typed_any_catch_offenders(
            {"lib/x.ts": "try { f() } catch (err: unknown) { console.log(err) }\n"}
        ),
    )
    add(
        "arch.frontend-as-any",
        "an `as any` cast is caught",
        lambda: ag.frontend_as_any_offenders({"lib/x.ts": "const v = raw as any\n"}),
        clean=lambda: ag.frontend_as_any_offenders({"lib/x.ts": "const v: unknown = raw\n"}),
    )
    return controls


# ---------------------------------------------------------------- wiki write gate


_WIKI_SCHEMA_TEXT = textwrap.dedent(
    """\
    ---
    title: Guardrail Control Wiki Schema
    description: Minimal contract for positive-control samples
    type: protocol
    created: 2026-01-01
    updated: 2026-01-01
    status: active
    core_contract:
      version: "2.1"
      core_files: [.wiki-schema.md, index-索引.md]
      required_fields: [title, description, type, created, updated]
    partition_contract:
      version: "1.0"
      partitions:
        projects:
          root: wiki-知识库/projects-项目
        topics:
          root: wiki-知识库/topics-主题
    content_contract:
      schema_id: guardrail-control
      version: "1.4.1"
      legacy_type_aliases:
        old-practice-note: project-practice-note
      scope_profiles:
        formal_active:
          partition_ids: [projects, topics]
      page_types:
        project-practice-index:
          partition: projects
          required_fields: [title, description, type, project_id, created, updated, status]
          path_pattern: '^[^/]+/实战笔记/笔记索引\\.md$'
          allowed_status: [active, deprecated, archived]
        project-practice-note:
          partition: projects
          required_fields: [title, description, type, project_id, record_id, event_date, load_policy, default_load, created, updated, status]
          path_pattern: '^[^/]+/实战笔记/([^/]+|(原文|提炼)/.+)\\.md$'
          allowed_status: [active, deprecated, archived]
          load_policy: on_demand
          conditional_required_fields:
            valid_until:
              required_when: "sensitivity == confidential"
        project-practice-lite:
          partition: projects
          required_fields: [title, description, type, project_id, record_id, load_policy, default_load, created, updated, status]
          path_pattern: '^[^/]+/实战笔记/[^/]+\\.md$'
          allowed_status: [active, deprecated, archived]
        project-config:
          partition: projects
          required_fields: [title, description, type, created, updated, status]
          path_pattern: '^[^/]+/项目配置/[^/]+\\.md$'
          allowed_status: [active]
        topic:
          partition: topics
          required_fields: [title, description, type, tags, sources, confidence, created, updated, status]
          file_pattern: '^[^/]+-note\\.md$'
          allowed_status: [active]
          doc_kind_values: [note, guide]
    ---

    # Guardrail Control Wiki Schema
    """
)


def _wiki_schema() -> dict[str, Any]:
    import yaml

    fm_text = _WIKI_SCHEMA_TEXT.split("---", 2)[1]
    return yaml.safe_load(fm_text)


NOTE_PATH = "wiki-知识库/projects-项目/demo/实战笔记/demo-2026-11-23-cache.md"
LITE_PATH = "wiki-知识库/projects-项目/demo/实战笔记/demo-2026-11-23-lite.md"
CONFIG_PATH = "wiki-知识库/projects-项目/demo/项目配置/demo-config.md"
TOPIC_PATH = "wiki-知识库/topics-主题/demo-note.md"

_NOTE_FM: dict[str, Any] = {
    "title": "缓存雪崩排查",
    "description": "症状：缓存命中率骤降；组件：Redis；环境：本地",
    "type": "project-practice-note",
    "project_id": "demo",
    "record_id": "demo-2026-11-23-cache",
    "event_date": "2026-11-23",
    "load_policy": "on_demand",
    "default_load": False,
    "created": "2026-11-23",
    "updated": "2026-11-23",
    "status": "active",
    "tags": ["缓存", "redis"],
    "sensitivity": "internal",
}

_NOTE_BODY = textwrap.dedent(
    """\
    # 缓存雪崩排查

    > 背景与结论：缓存命中率骤降导致接口超时；根因是同一窗口批量过期。

    ## 好流程（照此执行）

    预热并打散过期时间。

    ## 错误示范（坑）

    全部 key 同一秒过期。

    ## 关键事项（已收口事实）

    {facts}

    ## 遗留与待办

    无

    ## 证据指针

    - `demo`

    > 分流判定：算法/口径 → 无：本次为运行态排障。
    """
)

_NOTE_V5_BODY = textwrap.dedent(
    """\
    # 缓存雪崩排查

    {head}> 一句话结论：同窗口批量过期导致缓存雪崩。

    ## 可执行做法

    预热并打散过期时间。

    ## 避坑红线

    别让全部 key 同一秒过期。

    ## 关键事实与边界

    单实例 Redis 读缓存。

    ## 证据指针

    - `demo`
    """
)

_LITE_FM: dict[str, Any] = {
    "title": "缓存键排查",
    "description": "症状：命中率骤降；组件：Redis；环境：本地",
    "type": "project-practice-lite",
    "project_id": "demo",
    "record_id": "demo-2026-11-23-lite",
    "load_policy": "on_demand",
    "default_load": False,
    "created": "2026-11-23",
    "updated": "2026-11-23",
    "status": "active",
}

_LITE_BODY = textwrap.dedent(
    """\
    # 缓存键排查

    ## {conclusion}

    {conclusion_body}

    ## 适用范围

    单实例 Redis 读缓存。

    ## 来源

    - `demo`
    """
)

_CONFIG_FM: dict[str, Any] = {
    "title": "项目配置页",
    "description": "项目配置与访问范围",
    "type": "project-config",
    "created": "2026-11-23",
    "updated": "2026-11-23",
    "status": "active",
    "sensitivity": "private_sensitive",
    "load_policy": "explicit_or_task_required",
    "default_load": False,
    "access_scope": "team",
}

_TOPIC_FM: dict[str, Any] = {
    "title": "缓存雪崩主题",
    "description": "主题页样例",
    "type": "topic",
    "tags": ["缓存"],
    "sources": ["demo"],
    "confidence": "high",
    "created": "2026-11-23",
    "updated": "2026-11-23",
    "status": "active",
}


def _doc(fm: dict[str, Any] | None, body: str) -> str:
    import yaml

    if fm is None:
        return body
    fm_yaml = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False, width=1000).strip()
    return f"---\n{fm_yaml}\n---\n\n{body}"


def _note(**overrides: Any) -> str:
    fm = dict(_NOTE_FM)
    for key, value in overrides.items():
        if value is _DROP:
            fm.pop(key, None)
        else:
            fm[key] = value
    return _doc(fm, _NOTE_BODY.format(facts="预热与过期时间打散。"))


class _Drop:
    pass


_DROP = _Drop()


def _lite(conclusion: str = "结论", conclusion_body: str = "用 INFO keyspace 确认雪崩窗口。") -> str:
    return _doc(
        dict(_LITE_FM),
        _LITE_BODY.format(conclusion=conclusion, conclusion_body=conclusion_body),
    )


def _config(**overrides: Any) -> str:
    fm = dict(_CONFIG_FM)
    for key, value in overrides.items():
        if value is _DROP:
            fm.pop(key, None)
        else:
            fm[key] = value
    return _doc(fm, "# 项目配置页\n")


def _topic(**overrides: Any) -> str:
    fm = dict(_TOPIC_FM)
    for key, value in overrides.items():
        if value is _DROP:
            fm.pop(key, None)
        else:
            fm[key] = value
    return _doc(fm, "# 缓存雪崩主题\n")


def _validator_codes(content: str, path: str = NOTE_PATH, *, schema: dict[str, Any] | None = None) -> list[str]:
    from ai_flywheel.plugins.wiki_schema.validator import validate_document

    data = _wiki_schema() if schema is None else schema
    result = validate_document(
        applicable=True,
        schema_loader=lambda: data,
        relative_path=path,
        content=content,
    )
    return [str(issue.get("code") or "") for issue in result.issues]


def _schema_with(mutate: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    schema = _wiki_schema()
    mutate(schema)
    return schema


def _domain_schema() -> dict[str, Any]:
    schema = _wiki_schema()
    content = schema["content_contract"]
    content["project_template_contract"] = {
        "templates": {
            "config-tpl": {
                "id": "config-tpl",
                "name": "配置模板",
                "page_type": "project-config",
                "knowledge_kind": "configuration",
                "load_policy": "explicit_or_task_required",
                "body_sections": [],
            },
            "algorithm-tpl": {
                "id": "algorithm-tpl",
                "name": "算法模板",
                "page_type": "project-practice-note",
                "knowledge_kind": "algorithm",
                "load_policy": "on_demand",
                "body_sections": [],
            },
        }
    }
    content["deposit_routing"] = {
        "version": "1.0",
        "domains": [
            {"domain": "项目配置", "trigger": "配置", "target": "{project}/项目配置/", "template": "config-tpl"},
            {"domain": "算法", "trigger": "算法", "target": "{project}/算法与实现/", "template": "algorithm-tpl"},
        ],
    }
    return schema


def _domain_codes(code: str, path: str, page_type: str, fm: dict[str, Any]) -> list[str]:
    from ai_flywheel.plugins.wiki_schema.validator import domain_page_issues

    issues = domain_page_issues(_domain_schema(), path, page_type, fm)
    return [issue[0] for issue in issues]


def _wiki_validator_cases() -> dict[str, Callable[[], list[str]]]:
    """Each issue code of ``validate_document`` / ``domain_page_issues`` and its must-fail sample."""
    note_body_without_h1 = _NOTE_BODY.replace("# 缓存雪崩排查\n\n", "").format(facts="预热。")
    tail = "> 分流判定：算法/口径 → 无：本次为运行态排障。"
    tail_before_evidence = _NOTE_BODY.replace(
        "## 证据指针", f"{tail}\n\n## 证据指针"
    ).format(facts="预热。")
    return {
        "BOM_PRESENT": lambda: _validator_codes("﻿" + _note()),
        "CONDITIONAL_FIELD_REQUIRED": lambda: _validator_codes(_note(sensitivity="confidential")),
        "CORE_FILE_BLOCKED": lambda: _validator_codes(_topic(), "index-索引.md"),
        "CREDENTIAL_ACCESS_SCOPE": lambda: _validator_codes(_config(access_scope=_DROP), CONFIG_PATH),
        "CREDENTIAL_DEFAULT_LOAD": lambda: _validator_codes(_config(default_load=_DROP), CONFIG_PATH),
        "CREDENTIAL_LOAD_POLICY": lambda: _validator_codes(_config(load_policy="always"), CONFIG_PATH),
        "CREDENTIAL_PAGE_PLACEMENT": lambda: _validator_codes(
            _config(), "wiki-知识库/projects-项目/demo/实战笔记/demo-config.md"
        ),
        "DATE_FORMAT": lambda: _validator_codes(_note(event_date="2026/11/23")),
        "DATE_INVALID": lambda: _validator_codes(_note(event_date="2026-02-31")),
        "DATE_IN_FUTURE": lambda: _validator_codes(_note(event_date="2999-01-01")),
        "DESCRIPTION_TOO_LONG": lambda: _validator_codes(_note(description="长" * 130)),
        "FIELD_REQUIRED": lambda: _validator_codes(_note(record_id=_DROP)),
        "FIELD_SUPERSET": lambda: _validator_codes(_note(author="demo")),
        "FIELD_VALUE_NOT_ALLOWED": lambda: _validator_codes(_topic(doc_kind="bogus"), TOPIC_PATH),
        "FILE_PATTERN_MISMATCH": lambda: _validator_codes(_topic(), "wiki-知识库/topics-主题/plain.md"),
        "FORBIDDEN_PATH": lambda: _validator_codes("# 无\n", "raw-原始素材/demo.md"),
        "FRONTMATTER_MISSING": lambda: _validator_codes("# 没有 frontmatter\n"),
        "FRONTMATTER_NOT_MAPPING": lambda: _validator_codes("---\n- one\n- two\n---\n\n# T\n"),
        "H1_COUNT": lambda: _validator_codes(_doc(dict(_NOTE_FM), note_body_without_h1)),
        "LEGACY_DOUBLE_LAYER": lambda: _validator_codes(
            _note(), "wiki-知识库/projects-项目/demo/实战笔记/原文/cache.md"
        ),
        "LEGACY_TYPE_ALIAS": lambda: _validator_codes(_note(type="old-practice-note")),
        "LOAD_POLICY_CONTRACT": lambda: _validator_codes(_note(load_policy="always")),
        "LOAD_POLICY_INVALID": lambda: _validator_codes(_note(load_policy="sometimes")),
        "PARTITION_UNKNOWN": lambda: _validator_codes(
            _topic(),
            TOPIC_PATH,
            schema=_schema_with(lambda s: s["content_contract"]["page_types"]["topic"].update(partition="ghost")),
        ),
        "PLACEMENT_OUTSIDE_PARTITION": lambda: _validator_codes(
            _topic(), "wiki-知识库/projects-项目/demo/实战笔记/demo-note.md"
        ),
        "PRACTICE_DEFAULT_LOAD": lambda: _validator_codes(_note(default_load=True)),
        "PRACTICE_LOAD_POLICY": lambda: _validator_codes(_note(load_policy="always")),
        "PATH_PATTERN_MISMATCH": lambda: _validator_codes(
            _note(), "wiki-知识库/projects-项目/demo/notes/demo-2026-11-23-cache.md"
        ),
        "SCHEMA_UNREADABLE": lambda: _schema_unreadable_codes(),
        "SCHEMA_VERSION_UNSUPPORTED": lambda: _validator_codes(
            _note(),
            schema=_schema_with(lambda s: s["content_contract"].update(version="2.0.0")),
        ),
        "STATUS_NOT_ALLOWED": lambda: _validator_codes(_note(status="bogus")),
        "TAGS_NOT_LIST": lambda: _validator_codes(_note(tags="缓存, redis")),
        "TAGS_TOO_MANY": lambda: _validator_codes(_note(tags=[f"t{i}" for i in range(9)])),
        "UNKNOWN_PAGE_TYPE": lambda: _validator_codes(_note(type="mystery")),
        "YAML_INVALID": lambda: _validator_codes("---\ntitle: [unclosed\n---\n\n# T\n"),
        "T5_HEAD_MISSING": lambda: _validator_codes(
            _doc(dict(_NOTE_FM), _NOTE_BODY.replace("> 背景与结论：", "背景说明：").format(facts="预热。"))
        ),
        "T5_TAIL_ORDER": lambda: _validator_codes(_doc(dict(_NOTE_FM), tail_before_evidence)),
        "T5_TAIL_MISSING": lambda: _validator_codes(
            _doc(dict(_NOTE_FM), _NOTE_BODY.replace(tail, "").format(facts="预热。"))
        ),
        "T5_SECTIONS": lambda: _validator_codes(
            _doc(dict(_NOTE_FM), _NOTE_BODY.replace("## 好流程（照此执行）", "## 概述").format(facts="预热。"))
        ),
        "T5_V5_HEAD_MISSING": lambda: _validator_codes(
            _doc(
                dict(_NOTE_FM),
                _NOTE_V5_BODY.format(head="").replace(
                    "> 一句话结论：同窗口批量过期导致缓存雪崩。\n", "快速说明：缺少块引用。\n"
                ),
            )
        ),
        "T5_V5_BACKGROUND_PRESENT": lambda: _validator_codes(
            _doc(dict(_NOTE_FM), _NOTE_V5_BODY.format(head="> 背景与结论：旧格式摘要。\n"))
        ),
        "T5_V5_TAIL_PRESENT": lambda: _validator_codes(
            _doc(dict(_NOTE_FM), _NOTE_V5_BODY.format(head="") + f"\n{tail}\n")
        ),
        "T5B_SECTIONS": lambda: _validator_codes(_lite(conclusion="范围"), LITE_PATH),
        "T5B_HEAD_MISSING": lambda: _validator_codes(
            _lite(conclusion_body="用 INFO keyspace 确认雪崩窗口。").replace(
                "## 结论\n\n用 INFO keyspace 确认雪崩窗口。\n\n", ""
            ),
            LITE_PATH,
        ),
        "T5B_BACKGROUND_PRESENT": lambda: _validator_codes(
            _lite(conclusion_body="> 背景与结论：旧摘要。\n\n用 INFO keyspace 确认雪崩窗口。"), LITE_PATH
        ),
        "T5B_TAIL_PRESENT": lambda: _validator_codes(
            _lite(conclusion_body="用 INFO keyspace 确认雪崩窗口。\n\n> 分流判定：旧尾注。"), LITE_PATH
        ),
        "BODY_TOO_LONG": lambda: _validator_codes(
            _note_with_facts("\n".join(f"- 事实条目 {i}" for i in range(90)))
        ),
        "DOMAIN_PLACEMENT": lambda: _domain_codes(
            "DOMAIN_PLACEMENT",
            "wiki-知识库/projects-项目/demo/实战笔记/x.md",
            "project-practice-note",
            dict(_NOTE_FM),
        ),
        "DOMAIN_KNOWLEDGE_KIND": lambda: _domain_codes(
            "DOMAIN_KNOWLEDGE_KIND",
            "wiki-知识库/projects-项目/demo/算法与实现/x.md",
            "project-practice-note",
            {**dict(_NOTE_FM), "knowledge_kind": "wrong"},
        ),
        "DOMAIN_LOAD_POLICY": lambda: _domain_codes(
            "DOMAIN_LOAD_POLICY",
            "wiki-知识库/projects-项目/demo/算法与实现/x.md",
            "project-practice-note",
            {**dict(_NOTE_FM), "load_policy": "always"},
        ),
        "DOMAIN_DEFAULT_LOAD": lambda: _domain_codes(
            "DOMAIN_DEFAULT_LOAD",
            "wiki-知识库/projects-项目/demo/项目配置/x.md",
            "project-config",
            {k: v for k, v in _CONFIG_FM.items() if k != "default_load"},
        ),
    }


def _note_with_facts(facts: str) -> str:
    return _doc(dict(_NOTE_FM), _NOTE_BODY.format(facts=facts))


def _schema_unreadable_codes() -> list[str]:
    from ai_flywheel.plugins.wiki_schema.schema import WikiGateError
    from ai_flywheel.plugins.wiki_schema.validator import validate_document

    def broken() -> dict[str, Any]:
        raise WikiGateError("synthetic unreadable schema")

    result = validate_document(
        applicable=True, schema_loader=broken, relative_path=NOTE_PATH, content=_note()
    )
    return [str(issue.get("code") or "") for issue in result.issues]


_WIKI_VALIDATOR_CODES = frozenset(_wiki_validator_cases())


def _wiki_gate_controls() -> list[CheckerControl]:
    controls: list[CheckerControl] = []
    cases = _wiki_validator_cases()
    for code in sorted(cases):
        controls.append(
            CheckerControl(
                id=f"wiki.validator.{code}",
                family="wiki-validator",
                summary=f"validate_document reports {code} for its must-fail sample",
                probe=(lambda c=code, f=cases[code]: [c] if c in f() else []),
            )
        )
    # The clean baseline needs a valid sample for every page type family.
    controls.append(
        CheckerControl(
            id="wiki.validator.clean-note",
            family="wiki-validator",
            summary="a valid practice note and a valid config page report zero issues",
            probe=lambda: [
                *[c for c in _validator_codes(_note())],
                *[c for c in _validator_codes(_config(), CONFIG_PATH)],
                *[c for c in _validator_codes(_lite(), LITE_PATH)],
                *[c for c in _validator_codes(_topic(), TOPIC_PATH)],
            ],
            expect_findings=False,
        )
    )
    controls.extend(_wiki_postflight_controls())
    controls.extend(_wiki_checker_controls())
    return controls


def _wiki_postflight_controls() -> list[CheckerControl]:
    """Positive controls for ``run_topic_lint`` / ``run_postflight`` issue codes."""

    def _sink(tmp: Path, **overrides: Any) -> Any:
        from ai_flywheel.config import KnowledgeSinkConfig

        params: dict[str, Any] = {
            "root": str(tmp / "wiki"),
            "wiki_gate_enabled": True,
            "wiki_lint_script": "",
            "wiki_d2_postflight_script": "",
            "postflight_hook_script": "",
            "wiki_gate_require_scripts": False,
            "wiki_python": sys.executable,
            # The hook command is `<wiki_bash> <script> ...`: running the synthetic
            # Python hook under the interpreter itself keeps this probe cross-platform.
            "wiki_bash": sys.executable,
        }
        params.update(overrides)
        return KnowledgeSinkConfig(**params)

    def _result(page_type: str = "topic") -> Any:
        from ai_flywheel.plugins.wiki_schema.validator import WikiGateResult

        return WikiGateResult(applicable=True, page_type=page_type)

    def _make_script(tmp: Path, name: str, exit_code: int) -> Path:
        script = tmp / name
        script.write_text(f"import sys\nsys.exit({exit_code})\n", encoding="utf-8")
        return script

    def _run_topic_lint(tmp: Path, **sink_overrides: Any) -> list[str]:
        from ai_flywheel.plugins.wiki_schema.postflight import run_topic_lint

        result = _result("topic")
        run_topic_lint(result, TOPIC_PATH, sink=_sink(tmp, **sink_overrides), root=tmp / "wiki")
        return [str(issue["code"]) for issue in result.issues]

    def _run_postflight(tmp: Path, exit_code: int, **sink_overrides: Any) -> list[str]:
        import sys

        from ai_flywheel.plugins.wiki_schema.postflight import run_postflight

        script = _make_script(tmp, "d2_hook.py", exit_code)
        result = _result("topic")
        run_postflight(
            result,
            [TOPIC_PATH],
            sink=_sink(tmp, wiki_d2_postflight_script=str(script), wiki_python=sys.executable, **sink_overrides),
            root=tmp / "wiki",
            evidence_dir=tmp / "evidence",
        )
        return [str(issue["code"]) for issue in result.issues]

    def _run_postflight_missing(tmp: Path) -> list[str]:
        from ai_flywheel.plugins.wiki_schema.postflight import run_postflight

        (tmp / "wiki").mkdir(parents=True, exist_ok=True)
        result = _result("topic")
        run_postflight(
            result,
            [TOPIC_PATH],
            sink=_sink(tmp, wiki_gate_require_scripts=True),
            root=tmp / "wiki",
            evidence_dir=tmp / "evidence",
        )
        return [str(issue["code"]) for issue in result.issues]

    def _probe(code: str, run: Callable[[Path], list[str]]) -> Callable[[], list[str]]:
        def probe() -> list[str]:
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "wiki").mkdir(parents=True, exist_ok=True)
                return [code] if code in run(Path(tmp)) else []

        return probe

    return [
        CheckerControl(
            id="wiki.postflight.LINT_SCRIPT_MISSING",
            family="wiki-postflight",
            summary="a topic card without a lint script when scripts are required reports LINT_SCRIPT_MISSING",
            probe=_probe("LINT_SCRIPT_MISSING", lambda tmp: _run_topic_lint(tmp, wiki_gate_require_scripts=True)),
        ),
        CheckerControl(
            id="wiki.postflight.LINT_FAILED",
            family="wiki-postflight",
            summary="a non-zero topic lint script reports LINT_FAILED",
            probe=_probe(
                "LINT_FAILED",
                lambda tmp: _run_topic_lint(tmp, wiki_lint_script=str(_make_script(tmp, "lint.py", 1))),
            ),
        ),
        CheckerControl(
            id="wiki.postflight.D2_SCRIPT_MISSING",
            family="wiki-postflight",
            summary="a post-write hook missing while scripts are required reports D2_SCRIPT_MISSING",
            probe=_probe("D2_SCRIPT_MISSING", _run_postflight_missing),
        ),
        CheckerControl(
            id="wiki.postflight.D2_FAILED",
            family="wiki-postflight",
            summary="a post-write hook exiting 1 reports D2_FAILED",
            probe=_probe("D2_FAILED", lambda tmp: _run_postflight(tmp, 1)),
        ),
        CheckerControl(
            id="wiki.postflight.D2_BLOCKED",
            family="wiki-postflight",
            summary="a post-write hook exiting 3 reports D2_BLOCKED",
            probe=_probe("D2_BLOCKED", lambda tmp: _run_postflight(tmp, 3)),
        ),
        CheckerControl(
            id="wiki.postflight.clean-hooks",
            family="wiki-postflight",
            summary="a passing D2 hook and a passing topic lint report zero issues",
            probe=_clean_postflight_probe(_result, _sink, _make_script, TOPIC_PATH),
            expect_findings=False,
        ),
    ]


def _clean_postflight_probe(result_factory: Any, sink_factory: Any, make_script: Any, topic_path: str) -> Callable[[], list[str]]:
    import sys

    def run() -> list[str]:
        from ai_flywheel.plugins.wiki_schema.postflight import run_postflight, run_topic_lint

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "wiki").mkdir(parents=True, exist_ok=True)
            lint = make_script(root, "lint_ok.py", 0)
            d2 = make_script(root, "d2_ok.py", 0)
            sink = sink_factory(
                root,
                wiki_lint_script=str(lint),
                wiki_d2_postflight_script=str(d2),
                wiki_python=sys.executable,
            )
            result = result_factory("topic")
            run_topic_lint(result, topic_path, sink=sink, root=root / "wiki")
            run_postflight(result, [topic_path], sink=sink, root=root / "wiki", evidence_dir=root / "evidence")
            return [str(issue["code"]) for issue in result.issues]

    return run


def _gate_normalize_probe(*, break_mapper: bool) -> Callable[[], list[str]]:
    """``WikiGate.normalize_planned_document`` only returns a landing that passes the contract.

    ``break_mapper=True`` feeds a body mapper that keeps producing an invalid page, so the
    gate must answer ``None`` (the must-fail control). The clean control runs a real draft
    through the real mappers and expects a landing whose validation reports no issues.
    """

    def run() -> list[str]:
        import yaml

        from ai_flywheel.config import FlywheelConfig
        from ai_flywheel.plugins.wiki_schema import t5_adapter
        from ai_flywheel.plugins.wiki_schema.gate import WikiGate

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "wiki"
            practice = root / "wiki-知识库" / "projects-项目" / "demo" / "实战笔记"
            practice.mkdir(parents=True)
            (root / ".wiki-schema.md").write_text(_WIKI_SCHEMA_TEXT, encoding="utf-8")
            index_fm = {
                "title": "demo 索引",
                "description": "demo 实战经验卡索引",
                "type": "project-practice-index",
                "project_id": "demo",
                "created": "2026-11-23",
                "updated": "2026-11-23",
                "status": "active",
            }
            (practice / "笔记索引.md").write_text(
                f"---\n{yaml.safe_dump(index_fm, allow_unicode=True, sort_keys=False)}---\n\n# demo 索引\n",
                encoding="utf-8",
            )
            cfg = FlywheelConfig(base_dir=Path(tmp))
            cfg.knowledge_sink.type = "local_markdown_wiki"
            cfg.knowledge_sink.root = str(root)
            cfg.knowledge_sink.wiki_gate_enabled = True
            gate = WikiGate(cfg)

            # Over twenty points: a lite card is too long and promotes to a v5 note.
            draft = "## 结论\n\n" + "\n".join(f"- 要点{i}" for i in range(25)) + "\n\n## 边界\n\n不越权。\n"
            route = {"page_type": "project-practice-lite", "project": "demo", "reason": "positive-control probe"}
            original_map = dict(t5_adapter._CARD_BODY_MAPPERS)
            original_body = t5_adapter._practice_card_body
            if break_mapper:

                def _too_long(clean_title: str, description: str, layout: Any, sources_list: list[str]) -> str:
                    return f"# {clean_title}\n\n## 结论\n\n" + "\n".join(f"- 点{i}" for i in range(25)) + "\n"

                t5_adapter._CARD_BODY_MAPPERS["project-practice-lite"] = _too_long
                t5_adapter._practice_card_body = _too_long
            try:
                normalized = gate.normalize_planned_document(
                    "wiki-知识库/projects-项目/demo/实战笔记/2026-11-23-lite-probe.md",
                    "轻记卡探针",
                    "检查规范化结果是否合规。",
                    draft,
                    source_sessions=["claude-code:probe"],
                    wiki_route=route,
                )
            finally:
                t5_adapter._CARD_BODY_MAPPERS.clear()
                t5_adapter._CARD_BODY_MAPPERS.update(original_map)
                t5_adapter._practice_card_body = original_body
            if break_mapper:
                if normalized is None:
                    return ["normalize_planned_document rejected an unlandable page"]
                return []
            if normalized is None:
                return ["normalize_planned_document returned None for a valid draft"]
            rel, content = normalized
            return [str(issue.get("code") or "") for issue in gate.validate_document(rel, content).issues]

    return run


def _wiki_checker_controls() -> list[CheckerControl]:
    """Positive controls for routing, merge, build and contract helpers."""

    def _practice_card(title: str, body: str, sessions: list[str], *, description: str | None = None) -> dict[str, Any]:
        from ai_flywheel.plugins.wiki_schema.practice_dedup import build_practice_fingerprint

        fm = {**dict(_NOTE_FM), "title": title}
        if description is not None:
            fm["description"] = description
        content = _doc(fm, f"# {title}\n\n> 背景与结论：{body}\n")
        return build_practice_fingerprint(
            path=f"wiki-知识库/projects-项目/demo/实战笔记/{title}.md",
            title=title,
            summary=body,
            content=content,
            source_sessions=sessions,
            scope="on_disk",
        )

    def _dedupe_probe(*, same_session: bool) -> Callable[[], list[str]]:
        def run() -> list[str]:
            from ai_flywheel.plugins.wiki_schema.practice_dedup import check_practice_duplicate

            body = "缓存雪崩的同窗口批量过期使命中率骤降，需要预热并打散过期时间。"
            if same_session:
                existing = _practice_card("缓存雪崩排查", body, ["demo:1"])
                candidate = _practice_card("缓存雪崩复盘", body, ["demo:1"])
            else:
                existing = _practice_card("缓存雪崩排查", body, ["demo:1"])
                candidate = _practice_card("缓存雪崩复盘", body, ["demo:2"])
            block = check_practice_duplicate(candidate, [existing])
            return [str(block["reason_code"])] if block else []

        return run

    def _dedupe_clean() -> list[str]:
        from ai_flywheel.plugins.wiki_schema.practice_dedup import check_practice_duplicate

        existing = _practice_card("缓存雪崩排查", "缓存雪崩的同窗口批量过期使命中率骤降。", ["demo:1"])
        candidate = _practice_card(
            "Deployment Rollback Runbook",
            "kubectl rollout undo after canary latency regression; verify pod readiness before resuming traffic.",
            ["demo:2"],
            description="Canary rollout rollback steps and readiness checks",
        )
        block = check_practice_duplicate(candidate, [existing])
        return [str(block["reason_code"])] if block else []

    controls: list[CheckerControl] = [
        CheckerControl(
            id="wiki.dedupe.practice_duplicate_session",
            family="wiki-checker",
            summary="a same-session near-duplicate practice card is blocked",
            probe=_dedupe_probe(same_session=True),
        ),
        CheckerControl(
            id="wiki.dedupe.practice_near_duplicate",
            family="wiki-checker",
            summary="a cross-session near-duplicate practice card is blocked",
            probe=_dedupe_probe(same_session=False),
        ),
        CheckerControl(
            id="wiki.dedupe.clean-distinct-card",
            family="wiki-checker",
            summary="a distinct practice card is not blocked",
            probe=_dedupe_clean,
            expect_findings=False,
        ),
    ]

    existing_page = textwrap.dedent(
        """\
        ---
        title: 表格页
        type: project-config
        created: 2026-11-23
        updated: 2026-11-23
        ---

        # 表格页

        ## 字段语义表

        | 字段 | 含义 |
        | --- | --- |
        | a | 第一列 |
        """
    )

    def _merge_codes(increment: str) -> list[str]:
        from ai_flywheel.plugins.wiki_schema.domain_pages import merge_domain_increment

        merged = merge_domain_increment(existing_page, increment, template_sections=("字段语义表",))
        return list(merged.problems)

    controls.extend(
        [
            CheckerControl(
                id="wiki.merge.unknown-section",
                family="wiki-checker",
                summary="an increment section the page and template lack is refused",
                probe=lambda: _merge_codes("## 不存在的小节\n\n内容\n"),
            ),
            CheckerControl(
                id="wiki.merge.row-width-mismatch",
                family="wiki-checker",
                summary="an increment row whose width differs from the table header is refused",
                probe=lambda: _merge_codes("## 字段语义表\n\n| 字段 | 含义 |\n| --- | --- |\n| a | 第一列 | 多余列 |\n"),
            ),
            CheckerControl(
                id="wiki.preserves-existing",
                family="wiki-checker",
                summary="preserves_existing reports a merge that dropped a meaningful line",
                probe=lambda: []
                if not _preserves_false()
                else ["preserves_existing=False"],
            ),
            CheckerControl(
                id="wiki.build-domain-page.multiple-h1",
                family="wiki-checker",
                summary="a draft with several H1 titles is refused",
                probe=lambda: _build_domain_codes("# 标题一\n\n# 标题二\n"),
            ),
            CheckerControl(
                id="wiki.build-domain-page.unknown-section",
                family="wiki-checker",
                summary="a draft section the template does not declare is refused",
                probe=lambda: _build_domain_codes("# 标题\n\n## 不存在的小节\n\n内容\n"),
            ),
            CheckerControl(
                id="wiki.build-domain-page.clean",
                family="wiki-checker",
                summary="a draft that follows the template builds a page with zero problems",
                probe=lambda: _build_domain_codes_clean("# 标题\n\n## 概述\n\n内容\n"),
                expect_findings=False,
            ),
            CheckerControl(
                id="wiki.build-incident-card.missing-required-field",
                family="wiki-checker",
                summary="a required incident field the draft lacks is reported, not invented",
                probe=lambda: _incident_codes(required=["severity"]),
            ),
            CheckerControl(
                id="wiki.build-incident-card.empty-draft",
                family="wiki-checker",
                summary="an incident draft with no content is refused",
                probe=lambda: _incident_codes(required=["title"], content="---\ntitle: 事故\n---\n\n"),
            ),
            CheckerControl(
                id="wiki.build-incident-card.clean",
                family="wiki-checker",
                summary="a complete incident draft builds a page with zero problems",
                probe=lambda: []
                if not _incident_clean_problems()
                else _incident_clean_problems(),
                expect_findings=False,
            ),
            CheckerControl(
                id="wiki.secret-shape.strict-credential",
                family="wiki-checker",
                summary="find_secret_shape(strict=True) refuses a credential-shaped string",
                probe=lambda: _secret_shape_codes(),
            ),
            CheckerControl(
                id="wiki.single-table-name",
                family="wiki-checker",
                summary="is_single_table_name refuses a name listing several tables",
                probe=lambda: _single_table_codes(),
            ),
            CheckerControl(
                id="wiki.gate.normalize-unlandable",
                family="wiki-checker",
                summary="WikiGate.normalize_planned_document returns None when the normalized page still fails the contract",
                probe=_gate_normalize_probe(break_mapper=True),
            ),
            CheckerControl(
                id="wiki.gate.normalize-clean",
                family="wiki-checker",
                summary="WikiGate.normalize_planned_document returns a landing that validates for a valid draft",
                probe=_gate_normalize_probe(break_mapper=False),
                expect_findings=False,
            ),
        ]
    )
    return controls


def _preserves_false() -> bool:
    from ai_flywheel.plugins.wiki_schema.domain_pages import preserves_existing

    return preserves_existing("保留这一行\n", "换成了别的行\n") is False


_DOMAIN_TEMPLATE: dict[str, Any] = {
    "id": "tpl-domain",
    "name": "领域页模板",
    "page_type": "project-practice-note",
    "knowledge_kind": "algorithm",
    "load_policy": "on_demand",
    "body_sections": ["概述", "要点"],
}


def _build_domain_problems(draft_body: str) -> list[str]:
    from ai_flywheel.plugins.wiki_schema.domain_pages import build_domain_page

    page, problems = build_domain_page(
        title="领域页",
        summary="领域页摘要",
        content=draft_body,
        page_type="project-practice-note",
        project_id="demo",
        template=_DOMAIN_TEMPLATE,
        today="2026-11-23",
    )
    return problems if not page or problems else []


def _build_domain_codes(draft_body: str) -> list[str]:
    problems = _build_domain_problems(draft_body)
    return [f"build_domain_page:{p}" for p in problems]


def _build_domain_codes_clean(draft_body: str) -> list[str]:
    return _build_domain_codes(draft_body)


def _incident_codes(*, required: list[str], content: str | None = None) -> list[str]:
    from ai_flywheel.plugins.wiki_schema.t5_adapter import build_incident_card

    page, problems = build_incident_card(
        title="事故卡",
        summary="事故摘要",
        content=content if content is not None else "---\ntitle: 事故\n---\n\n## 定性\n\n配置错误。\n",
        required_fields=required,
        allowed_status=["active"],
        load_policy="on_demand",
        today="2026-11-23",
    )
    return [f"build_incident_card:{p}" for p in problems]


def _incident_clean_problems() -> list[str]:
    from ai_flywheel.plugins.wiki_schema.t5_adapter import build_incident_card

    page, problems = build_incident_card(
        title="事故卡",
        summary="事故摘要",
        content="---\ntitle: 事故\nseverity: high\n---\n\n## 定性\n\n配置错误。\n",
        required_fields=["severity"],
        allowed_status=["active"],
        load_policy="on_demand",
        today="2026-11-23",
    )
    if not page:
        return problems or ["no page built"]
    return problems


def _secret_shape_codes() -> list[str]:
    from ai_flywheel.core.privacy import find_secret_shape

    sample = "key = " + _personal_path_sample(("sk", "-", "proj", "-", "A" * 24))
    label = find_secret_shape(sample, strict=True)
    return [label] if label else []


def _single_table_codes() -> list[str]:
    from ai_flywheel.plugins.wiki_schema.domain_pages import is_single_table_name

    sample = "订单表、用户表"
    if is_single_table_name(sample):
        return []
    return [f"refused multi-table name {sample!r}"]


# ---------------------------------------------------------------- root guards


def _root_guards() -> tuple[RootGuard, ...]:
    vr = _verify_repo()

    def _missing_root() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vr.repo_files(Path(tmp) / "does-not-exist")

    def _not_repo_root() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vr.repo_files(Path(tmp))

    def _hygiene_missing_root() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vr.hygiene_violations(Path(tmp) / "does-not-exist")

    def _credentials_unavailable() -> None:
        original = vr._load_secret_patterns

        def broken() -> Any:
            raise ImportError("synthetic privacy import failure")

        vr._load_secret_patterns = broken
        try:
            vr._credential_patterns()
        finally:
            vr._load_secret_patterns = original

    def _practice_scan_missing_project_dir() -> None:
        from ai_flywheel.plugins.wiki_schema.practice_dedup import scan_project_practice_cards

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "wiki-知识库" / "projects-项目").mkdir(parents=True)
            scan_project_practice_cards(root, "wiki-知识库/projects-项目", "ghost-project")

    def _schema_loader_missing_schema() -> None:
        from ai_flywheel.plugins.wiki_schema.schema import WikiSchemaLoader

        with tempfile.TemporaryDirectory() as tmp:
            WikiSchemaLoader(Path(tmp)).load()

    def _practice_index_missing_index() -> None:
        from ai_flywheel.plugins.wiki_schema.practice_index import plan_practice_index_registration

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "wiki-知识库" / "projects-项目" / "demo" / "实战笔记").mkdir(parents=True)
            plan_practice_index_registration(
                root,
                "wiki-知识库/projects-项目/demo/实战笔记/demo-2026-11-23-cache.md",
                _lite(),
                today_ymd="2026-11-23",
            )

    def _malformed_deposit_routing() -> None:
        from ai_flywheel.plugins.wiki_schema.schema import WikiGateError, deposit_routing_rules

        schema = _wiki_schema()
        schema["content_contract"]["deposit_routing"] = {
            "version": "1.0",
            "domains": [
                {"domain": "算法", "target": "{project}/算法与实现/", "template": "missing-template"}
            ],
        }
        try:
            deposit_routing_rules(schema)
        except WikiGateError:
            raise
        raise AssertionError("deposit_routing_rules accepted a domain naming an undeclared template")

    def _unsupported_contract_version() -> None:
        from ai_flywheel.plugins.wiki_schema.schema import validate_content_contract_version

        validate_content_contract_version({"version": "2.0.0"})

    from ai_flywheel.plugins.wiki_schema.practice_index import PracticeIndexError
    from ai_flywheel.plugins.wiki_schema.schema import WikiGateError

    return (
        RootGuard(
            id="root.verify_repo.repo_files.missing-root",
            summary="repo_files raises when its scan root is missing",
            expected=(vr.ScanRootError,),
            run=_missing_root,
        ),
        RootGuard(
            id="root.verify_repo.repo_files.not-a-repo-root",
            summary="repo_files raises when the directory is not the repository root",
            expected=(vr.ScanRootError,),
            run=_not_repo_root,
        ),
        RootGuard(
            id="root.verify_repo.hygiene_violations.missing-root",
            summary="hygiene_violations raises when its scan root is missing",
            expected=(vr.ScanRootError,),
            run=_hygiene_missing_root,
        ),
        RootGuard(
            id="root.verify_repo.credential_patterns.unavailable",
            summary="credential patterns never fall back to an empty list",
            expected=(vr.GateError,),
            run=_credentials_unavailable,
        ),
        RootGuard(
            id="root.wiki.practice_dedup.missing-project-dir",
            summary="the practice-card scan raises for a project directory that does not exist",
            expected=(WikiGateError,),
            run=_practice_scan_missing_project_dir,
        ),
        RootGuard(
            id="root.wiki.schema_loader.missing-schema",
            summary="the schema loader raises when .wiki-schema.md is absent",
            expected=(OSError, WikiGateError),
            run=_schema_loader_missing_schema,
        ),
        RootGuard(
            id="root.wiki.practice_index.missing-index",
            summary="practice index registration raises when the project index is missing",
            expected=(PracticeIndexError,),
            run=_practice_index_missing_index,
        ),
        RootGuard(
            id="root.wiki.deposit_routing.malformed",
            summary="a deposit routing naming an undeclared template raises WikiGateError",
            expected=(WikiGateError,),
            run=_malformed_deposit_routing,
        ),
        RootGuard(
            id="root.wiki.content_contract.unsupported-version",
            summary="an unsupported content contract major version raises WikiGateError",
            expected=(WikiGateError,),
            run=_unsupported_contract_version,
        ),
    )


# ---------------------------------------------------------------- the registry


def checker_controls() -> tuple[CheckerControl, ...]:
    """The single registry: every checker the gate trusts -> its must-fail/clean sample."""
    return (
        *_hygiene_controls(),
        *_arch_controls(),
        *_wiki_gate_controls(),
    )


def root_guards() -> tuple[RootGuard, ...]:
    return _root_guards()


def run_self_check() -> list[SelfCheckRow]:
    rows: list[SelfCheckRow] = []
    for control in checker_controls():
        try:
            findings = control.probe()
        except Exception as exc:  # a probe that cannot run is a failed control
            rows.append(
                SelfCheckRow(
                    control.id,
                    control.family,
                    control.summary,
                    False,
                    0,
                    f"{type(exc).__name__}: {exc}",
                )
            )
            continue
        ok = bool(findings) if control.expect_findings else not findings
        rows.append(
            SelfCheckRow(
                control.id,
                control.family,
                control.summary,
                ok,
                len(findings),
                "",
            )
        )
    return rows


def run_root_guards() -> list[SelfCheckRow]:
    rows: list[SelfCheckRow] = []
    for guard in root_guards():
        try:
            result = guard.run()
        except guard.expected:
            rows.append(SelfCheckRow(guard.id, "root-guard", guard.summary, True, 1, ""))
            continue
        except Exception as exc:
            rows.append(
                SelfCheckRow(
                    guard.id,
                    "root-guard",
                    guard.summary,
                    False,
                    0,
                    f"raised unexpected {type(exc).__name__}: {exc}",
                )
            )
            continue
        rows.append(
            SelfCheckRow(
                guard.id,
                "root-guard",
                guard.summary,
                False,
                0,
                f"returned {result!r} instead of raising",
            )
        )
    return rows


def wiki_validator_codes() -> frozenset[str]:
    """Issue codes registered as validator positive controls (completeness is tested)."""
    return _WIKI_VALIDATOR_CODES
