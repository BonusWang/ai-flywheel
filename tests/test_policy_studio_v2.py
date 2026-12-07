"""Policy Studio v2 and the collaboration contract.

Covers the public-repo half of one read-only audit (P0-01, P1-02 .. P1-07, P2-01 .. P2-03)
and the independent final review that followed it (B1, M1 .. M7):

1. the public snapshot is a field whitelist over the built-in defaults, never the local view;
2. a web override is a typed, sparse patch that follows later YAML changes instead of masking them,
   validated against one editable contract, migrated, written and reset on a single transaction;
3. the preferences card carries three dimensions and is re-injected when its content changes;
4. the hard gates consume what they claim to consume, and their fixed invariants stay fixed;
5. retro advice is graded by signal kind and evidence fields, never by a keyword;
6. review, promotion and the core card never fill a missing check with a slogan, a rule is judged
   only at the version the session saw, and an observation promotes only once it is concrete;
7. `processed`, successful receipts and demo data say what they are.

Every sample is fictional.
"""
from __future__ import annotations

import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from ai_flywheel import cli
from ai_flywheel.adapters.runners import normalize_rule_payload
from ai_flywheel.adapters.runners.prompts import _build_p02_prompt, _build_p03_prompt
from ai_flywheel.adapters.wiki.routing_models import IncidentRouting, RoutingCandidates
from ai_flywheel.app import create_app
from ai_flywheel.config import FlywheelConfig, _merge_external_project_mappings
from ai_flywheel.core.activation import ObservationPromotionError, rule_content_version
from ai_flywheel.core.core_card import render_core_card
from ai_flywheel.core.hooks import retry_alert_threshold
from ai_flywheel.core.policies import (
    ADDRESS_AS_MAX_LENGTH,
    ALERT_ATTEMPT_RANGE,
    EDITABLE_FIELDS,
    EDITABLE_POLICY_IDS,
)
from ai_flywheel.core.receipts import OutcomeGateError
from ai_flywheel.mcp_server import build_mcp_server
from ai_flywheel.models import (
    CheckResult,
    CreateRuleRequest,
    NodeExecution,
    NodeStatus,
    OutcomeCheck,
    OutcomeOrigin,
    OutcomeStatus,
    PlannedWrite,
    PreflightRequest,
    RecordOutcomeRequest,
    ReportSignalRequest,
    RetroItem,
    RuleRecord,
    RuleStatus,
    SessionRecord,
    SignalKind,
    VerificationKind,
    WorkflowRunRecord,
)
from ai_flywheel.runtime import FlywheelRuntime
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.db.dict_repo import BUILTIN_DICT_SEEDS
from ai_flywheel.storage.fs_store import canonical_hash
from ai_flywheel.storage.seed import seed_demo_data

REPO_ROOT = Path(__file__).resolve().parent.parent
PROFILE = REPO_ROOT / "profile"

# Fictional markers standing in for everything that must never leave the machine.
PRIVATE_NICKNAME = "FICTIONAL-NICKNAME-Q7X"
PRIVATE_REDLINE = "FICTIONAL-REDLINE-Q7X"
PRIVATE_PROJECT = "fictional-project-q7x"
PRIVATE_PATTERN = "FICTIONAL-HIGH-RISK-Q7X"
PRIVATE_TOOL = "fictional_web_tool_q7x"
PRIVATE_CUSTOM = "FICTIONAL-CUSTOM-POLICY-Q7X"
# What only the web layer holds.
PRIVATE_WEB = "FICTIONAL-WEB-RULE-Q7X"
# Local text that is not a policy value at all: the site profile, a rule, a session, a run.
PRIVATE_SITE = "FICTIONAL-SITE-MOTTO-Q7X"
PRIVATE_RULE = "FICTIONAL-RULE-TITLE-Q7X"
PRIVATE_SESSION = "fictional-session-q7x"
PRIVATE_PATH = "notes/fictional-local-note-q7x.md"
# The markers a policy layer can hold; the rest live in the site profile, rules, sessions and runs.
POLICY_MARKERS = (PRIVATE_NICKNAME, PRIVATE_REDLINE, PRIVATE_PATTERN, PRIVATE_TOOL, PRIVATE_CUSTOM, PRIVATE_WEB)
PRIVATE_MARKERS = (
    *POLICY_MARKERS,
    PRIVATE_PROJECT,
    PRIVATE_SITE,
    PRIVATE_RULE,
    PRIVATE_SESSION,
    PRIVATE_PATH,
)
PRIVATE_SESSION_KEY = f"codex:{PRIVATE_SESSION}"

# The expression defaults after the test edit to the YAML below (the first words replaced).
EDITED_EXPRESSION_STYLE = [
    "后改的表达偏好：先给结论，多事项状态优先使用结构化表格或清晰清单，避免冗长空洞段落",
    "使用清晰名词与已核验数字，不迎合、不空洞表扬，缺口与风险直接暴露",
]


def _runtime(tmp_path: Path, *, override: Path | None = None) -> FlywheelRuntime:
    shutil.copytree(PROFILE, tmp_path / "profile")
    cfg = FlywheelConfig(base_dir=tmp_path)
    if override is not None:
        cfg.profile.override_dir = str(override)
        # What ``load_config`` does for an override directory: the project mappings belong
        # to the triage configuration, not to the policy set.
        _merge_external_project_mappings(cfg)
    return FlywheelRuntime(cfg)


def _private_override(tmp_path: Path) -> Path:
    """An external override directory holding every kind of private data a profile can carry."""
    override = tmp_path / "private-profile"
    (override / "policies").mkdir(parents=True)
    (override / "site.yaml").write_text(
        "brand:\n"
        f"  name: {PRIVATE_SITE}\n"
        f"  tagline: {PRIVATE_SITE} tagline\n"
        f"  motto: {PRIVATE_SITE}\n"
        f"  subtitle: {PRIVATE_SITE}\n"
        f"  owner_display: {PRIVATE_NICKNAME}\n"
        f"  internal_note: {PRIVATE_SITE}\n"
        "loop_steps:\n"
        "  - step: 1\n"
        "    key: goal_boundary\n"
        f"    title: {PRIVATE_SITE}\n"
        f"    owner: {PRIVATE_NICKNAME}\n",
        encoding="utf-8",
    )
    (override / "policies" / "user_preferences.yaml").write_text(
        "policy_id: user_preferences\n"
        f"address_as: {PRIVATE_NICKNAME}\n"
        "non_negotiables:\n"
        f"  - {PRIVATE_REDLINE}\n",
        encoding="utf-8",
    )
    (override / "policies" / "hard_gates.yaml").write_text(
        "policy_id: hard_gates\n"
        f"high_risk_patterns: ['{PRIVATE_PATTERN}']\n"
        "retry_breaker:\n"
        f"  ignore_tools: ['{PRIVATE_TOOL}']\n",
        encoding="utf-8",
    )
    (override / "policies" / "custom_policy.yaml").write_text(
        f"policy_id: custom_private\nname: {PRIVATE_CUSTOM}\nenabled: true\n",
        encoding="utf-8",
    )
    # A YAML with no policy identity, wherever it sits: never a policy.
    (override / "policies" / "notes.yaml").write_text(f"address_as: {PRIVATE_NICKNAME}\n", encoding="utf-8")
    (override / "project_mappings.yaml").write_text(
        yaml.safe_dump({"workspace_project_rules": {PRIVATE_PROJECT: [PRIVATE_PROJECT]}}),
        encoding="utf-8",
    )
    return override


def _marker_counts(text: str) -> dict[str, int]:
    return {marker: text.count(marker) for marker in PRIVATE_MARKERS}


_NO_PRIVATE_MARKER = dict.fromkeys(PRIVATE_MARKERS, 0)


def _seed_local_records(rt: FlywheelRuntime) -> None:
    """A rule, a session, a retro item and a run whose every free-text field holds a private marker."""
    rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-local-demo",
            title=f"{PRIVATE_RULE} 标题",
            triggers=[PRIVATE_PROJECT],
            checklist=[f"核对 {PRIVATE_RULE}"],
            forbidden_routes=[PRIVATE_PATH],
            source_pointers=[f"codex/sessions/{PRIVATE_SESSION}.jsonl", PRIVATE_PATH],
            origin_session_key=PRIVATE_SESSION_KEY,
        )
    )
    rt.db.upsert_session(
        SessionRecord(
            session_key=PRIVATE_SESSION_KEY,
            client="codex",
            session_id=PRIVATE_SESSION,
            title=PRIVATE_RULE,
            project=PRIVATE_PROJECT,
        )
    )
    rt.db.enqueue_retro(
        RetroItem(
            retro_id="retro-local-demo",
            session_key=PRIVATE_SESSION_KEY,
            client="codex",
            kind=SignalKind.CUSTOM,
            severity="warning",
            summary=PRIVATE_RULE,
            tool_name=PRIVATE_TOOL,
            detail={"note": PRIVATE_PATH},
        )
    )
    run = WorkflowRunRecord(
        run_id="run-local-demo",
        trigger="manual",
        digest_markdown=f"# {PRIVATE_RULE}",
        error=f"failed at {PRIVATE_PATH}",
    )
    run.admitted_sessions = [PRIVATE_SESSION_KEY]
    run.planned_writes = [
        PlannedWrite(
            target_kind="knowledge_doc",
            action="create",
            title=PRIVATE_RULE,
            summary=PRIVATE_NICKNAME,
            relative_path=f"lessons/{PRIVATE_PATH}",
            content_preview=PRIVATE_REDLINE,
            source_session_keys=[PRIVATE_SESSION_KEY],
        )
    ]
    run.nodes = [
        NodeExecution(
            node_id="P04_WRITE_VERIFY",
            name="写入核验",
            actor="orchestrator",
            status=NodeStatus.PASS,
            artifacts=[PRIVATE_PATH],
            summary=PRIVATE_RULE,
            payload={"written_to": PRIVATE_PATH},
            internal_checks=[{"name": PRIVATE_RULE, "status": "PASS"}],
        ),
        # A node id outside the fixed registry is not exported at all.
        NodeExecution(node_id=PRIVATE_TOOL, name=PRIVATE_RULE, actor=PRIVATE_SESSION, summary=PRIVATE_PATH),
    ]
    rt.db.save_workflow_run(run)
    rt.db.acquire_workflow_lock(run_id=f"run-{PRIVATE_SESSION}", ttl_seconds=600)


# ---------------------------------------------------------------- 1. the public snapshot


def test_the_private_view_still_sees_every_layer_while_the_public_snapshot_sees_none(tmp_path: Path):
    rt = _runtime(tmp_path, override=_private_override(tmp_path))
    # The top layer: a web override, stored the way the portal stores it.
    rt.policies.update_policy("anti_laziness", {"baseline": {"rules": [PRIVATE_WEB]}})

    # Positive control: the private policy view does hold every private policy value...
    private_view = json.dumps(rt.policies.list_policies(), ensure_ascii=False)
    policy_markers = _marker_counts(private_view)
    assert all(policy_markers[marker] >= 1 for marker in POLICY_MARKERS), policy_markers
    # ...and the project mapping reaches the one loader that owns it, without becoming a policy.
    assert any(rule["project"] == PRIVATE_PROJECT for rule in rt.cfg.sessions.triage.workspace_project_rules)
    assert policy_markers[PRIVATE_PROJECT] == 0
    assert "notes" not in rt.policies.list_policies()

    dumped = json.dumps(rt.publication.export_public_snapshot(), ensure_ascii=False)
    assert _marker_counts(dumped) == _NO_PRIVATE_MARKER
    assert set(json.loads(dumped)["policies"]) == {"anti_laziness", "hard_gates"}


def test_the_public_policies_are_whitelisted_metadata_read_from_the_defaults_alone(tmp_path: Path):
    rt = _runtime(tmp_path, override=_private_override(tmp_path))
    rt.policies.update_policy("anti_laziness", {"enabled": False})

    public = rt.policies.list_public_default_policies()

    assert set(public) == {"anti_laziness", "hard_gates"}
    assert set(public["hard_gates"]) == {"policy_id", "name", "version", "description", "enabled", "_source"}
    assert public["hard_gates"]["_source"] == "default"
    # Not the merged document: no pattern list, no web override, no private custom policy.
    assert "high_risk_patterns" not in public["hard_gates"]
    assert "ignore_tools" not in public["hard_gates"]
    assert public["hard_gates"]["name"] != PRIVATE_CUSTOM
    assert public["anti_laziness"]["enabled"] is True
    assert "custom_private" not in public
    assert PRIVATE_CUSTOM not in json.dumps(public, ensure_ascii=False)


def test_the_public_site_profile_is_the_shipped_default_file_and_its_whitelisted_keys(tmp_path: Path):
    rt = _runtime(tmp_path, override=_private_override(tmp_path))

    # The private portal merges the external override in...
    assert rt.policies.load_site_profile()["brand"]["owner_display"] == PRIVATE_NICKNAME

    public = rt.policies.load_public_site_profile()

    default = yaml.safe_load((PROFILE / "site.yaml").read_text(encoding="utf-8"))
    assert public["brand"] == default["brand"]
    assert public["loop_steps"] == default["loop_steps"]
    assert set(public["brand"]) == {
        "name", "tagline", "motto", "subtitle", "owner_display", "mcp_prefix", "version",
    }
    assert set(public["loop_steps"][0]) == {"step", "key", "title", "short", "phase"}
    assert _marker_counts(json.dumps(public, ensure_ascii=False)) == _NO_PRIVATE_MARKER


def _assert_the_public_pages_carry_no_private_value(rt: FlywheelRuntime, client: TestClient) -> None:
    for path in ("/api/v1/overview", "/api/v1/about", "/api/v1/public-snapshot", "/llms.txt"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert _marker_counts(resp.text) == _NO_PRIVATE_MARKER, path


def test_the_public_pages_hold_whitelisted_states_and_counts_not_local_text(tmp_path: Path):
    rt = _runtime(tmp_path, override=_private_override(tmp_path))
    rt.policies.update_policy("user_preferences", {"address_as": PRIVATE_NICKNAME})
    _seed_local_records(rt)
    # A client name only this installation uses, and a queue item under it.
    rt.db.upsert_session(
        SessionRecord(session_key=f"{PRIVATE_TOOL}:s-queue", client=PRIVATE_TOOL, session_id="s-queue")
    )
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        _assert_the_public_pages_carry_no_private_value(rt, client)
        overview = client.get("/api/v1/overview").json()
        about = client.get("/api/v1/about").json()
        snapshot = client.get("/api/v1/public-snapshot").json()
        # Positive control: the private pages show all of it. The public projection is what
        # keeps it in, not an empty store.
        private_overview = client.get("/api/site/overview")
        private_about = client.get("/api/site/about")
        for marker in (PRIVATE_SITE, PRIVATE_RULE, PRIVATE_PATH, PRIVATE_SESSION, PRIVATE_TOOL, PRIVATE_NICKNAME):
            assert marker in private_overview.text, marker
        assert PRIVATE_RULE in private_about.text and PRIVATE_SITE in private_about.text

    assert snapshot["schema_version"] == 2
    assert set(snapshot["overview"]) == set(overview)
    # The site profile is the default file's brand and loop steps, nothing merged over them.
    assert overview["site"] == rt.policies.load_public_site_profile()
    (rule,) = snapshot["rules"]
    assert rule == {
        "status": "unverified_active",
        "version": 1,
        "hit_count": 0,
        "natural_pass_count": 0,
        "recurrence_count": 0,
        "trigger_count": 1,
        "check_count": 1,
        "forbidden_route_count": 1,
        "source_pointer_count": 2,
        "last_hit_at": None,
        "dormant_at": None,
        "effective_from": rule["effective_from"],
        "effective_to": None,
        "created_at": rule["created_at"],
        "updated_at": rule["updated_at"],
    }
    assert rule["effective_from"] and rule["created_at"]
    (run,) = snapshot["runs"]
    assert set(run) == {
        "batch_date", "batch_seq", "trigger", "phase", "status", "started_at", "finished_at",
        "session_count", "node_count", "planned_write_count", "nodes", "planned_writes",
    }
    assert (run["session_count"], run["node_count"], run["planned_write_count"]) == (1, 2, 1)
    # A node is exported under a fixed node id or not at all; no artifact, summary or payload.
    assert [node["node_id"] for node in run["nodes"]] == ["P04_WRITE_VERIFY"]
    assert set(run["nodes"][0]) == {
        "node_id", "status", "started_at", "finished_at", "duration_ms", "check_count", "artifact_count",
    }
    assert (run["nodes"][0]["check_count"], run["nodes"][0]["artifact_count"]) == (1, 1)
    # A planned write is its kind and action: no title, no summary, no path, no preview.
    assert run["planned_writes"] == [{"target_kind": "knowledge_doc", "action": "create", "requires_approval": False}]
    # A value outside the closed lists leaves as "other", never as itself.
    assert overview["latest_run"] == run
    assert overview["recent_rules"] == [rule]
    (retro,) = overview["recent_retro"]
    assert (set(retro), retro["kind"], retro["severity"], retro["status"]) == (
        {"kind", "severity", "status", "created_at"},
        "custom",
        "warning",
        "open",
    )
    assert retro["created_at"]
    assert set(overview["queue_summary"]) == {"total", "by_status", "by_channel", "estimated_batches"}
    assert set(overview["safety_valves"]) == {
        "workflow_enabled", "cli_execution_enabled", "skill_write_enabled", "auto_approve_writes",
        "git_closure_enabled", "model_execution_enabled",
    }
    assert all(value is True or value is False for value in overview["safety_valves"].values())
    assert set(overview["workflow_lock"]) == {"acquired_at", "expires_at", "heartbeat_at"}
    # The portal's "river" names a source by its kind alone.
    assert {source["name"] for source in about["river_sources"]} == {"会话信号", "规则信号", "复盘信号"}
    assert {source["kind"] for source in about["river_sources"]} == {"session", "rule", "retro"}
    assert about["llms_txt"].startswith("# AI Flywheel\n")
    assert "> 以目标开局" in about["llms_txt"]


def test_a_stored_value_outside_the_closed_lists_is_exported_as_other(tmp_path: Path):
    rt = _runtime(tmp_path)
    run = WorkflowRunRecord(run_id="run-odd", trigger=PRIVATE_TOOL, phase=PRIVATE_RULE, batch_date=PRIVATE_SESSION)
    run.planned_writes = [
        PlannedWrite(target_kind=PRIVATE_PATH, action=PRIVATE_RULE, title=PRIVATE_RULE, summary="s"),
        PlannedWrite(target_kind="skill_improvement", action="register_rule", title="t", summary="s"),
    ]
    rt.db.save_workflow_run(run)
    rt.db.acquire_workflow_lock(run_id=f"run-{PRIVATE_SESSION}", ttl_seconds=600)
    rt.db.enqueue_retro(
        RetroItem(
            retro_id="retro-odd",
            session_key=PRIVATE_SESSION_KEY,
            client="codex",
            kind=SignalKind.CUSTOM,
            severity=PRIVATE_RULE,
            summary=PRIVATE_RULE,
        )
    )

    (exported,) = rt.publication.export_public_snapshot()["runs"]

    assert (exported["batch_date"], exported["trigger"], exported["phase"]) == ("", "other", "other")
    assert [write["target_kind"] for write in exported["planned_writes"]] == ["other", "skill_improvement"]
    assert [write["action"] for write in exported["planned_writes"]] == ["other", "register_rule"]
    (retro,) = rt.publication.get_overview(public_mode=True)["recent_retro"]
    assert retro["severity"] == "other"
    assert _marker_counts(json.dumps(rt.publication.get_overview(public_mode=True), ensure_ascii=False)) == _NO_PRIVATE_MARKER


def test_the_http_and_cli_public_exports_carry_no_private_value(tmp_path: Path):
    rt = _runtime(tmp_path, override=_private_override(tmp_path))
    rt.policies.update_policy("user_preferences", {"address_as": PRIVATE_NICKNAME})
    _seed_local_records(rt)
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        _assert_the_public_pages_carry_no_private_value(rt, client)

    # The CLI export reads its own configuration file and opens the same store: the same
    # private override, the same local rules and runs, and the same result.
    cli_dir = tmp_path / "cli"
    cli_dir.mkdir()
    config_path = cli_dir / "flywheel.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "server": {"data_dir": str(tmp_path / "data")},
                "profile": {
                    "default_dir": str(tmp_path / "profile"),
                    "override_dir": str(tmp_path / "private-profile"),
                },
            }
        ),
        encoding="utf-8",
    )
    out_path = cli_dir / "public-snapshot.json"
    assert cli.main(["--config", str(config_path), "export-public", "--output", str(out_path)]) == 0
    exported = out_path.read_text(encoding="utf-8")
    assert _marker_counts(exported) == _NO_PRIVATE_MARKER
    snapshot = json.loads(exported)
    assert set(snapshot["policies"]) == {"anti_laziness", "hard_gates"}
    # The local rule and run were exported — as state and counts.
    assert [item["status"] for item in snapshot["rules"]] == ["unverified_active"]
    assert [item["session_count"] for item in snapshot["runs"]] == [1]


def test_a_root_level_yaml_without_a_policy_id_is_not_a_policy(tmp_path: Path):
    override = tmp_path / "flat-profile"
    override.mkdir()
    (override / "project_mappings.yaml").write_text(
        yaml.safe_dump({"workspace_project_rules": {PRIVATE_PROJECT: [PRIVATE_PROJECT]}}),
        encoding="utf-8",
    )
    (override / "notes.yaml").write_text("workspace_project_rules: {}\naddress_as: someone\n", encoding="utf-8")
    (override / "user_preferences.yaml").write_text(
        "policy_id: user_preferences\naddress_as: Maintainer\n", encoding="utf-8"
    )
    rt = _runtime(tmp_path, override=override)

    policies = rt.policies.list_policies()

    # The project mapping still reaches the one loader that owns it.
    assert "project_mappings" not in policies and "notes" not in policies
    assert PRIVATE_PROJECT not in json.dumps(policies, ensure_ascii=False)
    assert any(rule["project"] == PRIVATE_PROJECT for rule in rt.cfg.sessions.triage.workspace_project_rules)
    # A root-level YAML without a policy identity changes nothing, whatever it contains.
    assert policies["user_preferences"]["address_as"] != "someone"
    # An explicit flat policy file is still merged as a profile override.
    assert (policies["user_preferences"]["address_as"], policies["user_preferences"]["_source"]) == (
        "Maintainer",
        "profile_override",
    )


# ---------------------------------------------------------------- 2. sparse, typed web overrides


def _edit_default_yaml(tmp_path: Path, policy_id: str, old: str, new: str) -> None:
    path = tmp_path / "profile" / "policies" / f"{policy_id}.yaml"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_a_web_override_stores_only_the_patch_and_follows_later_yaml_changes(tmp_path: Path):
    rt = _runtime(tmp_path)

    rt.policies.update_policy("user_preferences", {"address_as": "Maintainer-Custom"})

    # Only what was submitted is stored: no merged snapshot of the whole policy.
    assert rt.db.get_policy_overrides() == {"user_preferences": {"address_as": "Maintainer-Custom"}}
    assert rt.policies.get_policy("user_preferences")["address_as"] == "Maintainer-Custom"

    # A later YAML change shows through for every field the patch left out.
    _edit_default_yaml(
        tmp_path,
        "user_preferences",
        "结论先行再列证据",
        "后改的表达偏好：先给结论",
    )
    prefs = rt.policies.get_policy("user_preferences")
    assert prefs["expression_style"][0].startswith("后改的表达偏好：先给结论，")
    assert prefs["expression_style"][1] == "使用清晰名词与已核验数字，不迎合、不空洞表扬，缺口与风险直接暴露"
    assert prefs["address_as"] == "Maintainer-Custom"
    assert (prefs["_source"], prefs["_override_fields"]) == ("ui_override", ["address_as"])

    # Two sparse patches on one policy accumulate instead of replacing each other.
    rt.policies.update_policy("user_preferences", {"non_negotiables": ["仅保留一条自定义红线"]})
    assert rt.db.get_policy_overrides()["user_preferences"] == {
        "address_as": "Maintainer-Custom",
        "non_negotiables": ["仅保留一条自定义红线"],
    }


def test_an_explicit_empty_list_clears_and_a_missing_field_still_inherits(tmp_path: Path):
    rt = _runtime(tmp_path)

    rt.policies.update_policy("user_preferences", {"expression_style": []})

    prefs = rt.policies.get_policy("user_preferences")
    assert prefs["expression_style"] == []
    assert prefs["non_negotiables"] and prefs["thinking_framework"]  # untouched: still the YAML's
    assert prefs["address_as"] == "Developer"


def _policy_audit(rt: FlywheelRuntime, policy_id: str) -> list[dict[str, Any]]:
    # Newest first from the store; read the ledger in the order it was written.
    return list(reversed(rt.db.list_audit_events(entity_type="policy", entity_id=policy_id, limit=50)))


def test_a_legacy_whole_snapshot_that_repeated_the_defaults_no_longer_masks_the_yaml(tmp_path: Path):
    rt = _runtime(tmp_path)
    # What an older build stored: the whole merged policy, not a patch.
    whole = {k: v for k, v in rt.policies.get_policy("user_preferences").items() if not k.startswith("_")}
    rt.db.save_policy_override("user_preferences", whole)

    events = rt.policies.migrate_legacy_overrides()

    # Nothing in it differed from the layers below, so there is nothing left to override...
    assert [event["policy_id"] for event in events] == ["user_preferences"]
    assert rt.db.get_policy_overrides() == {}
    # ...the rewrite is on the ledger, with the row as it was...
    (audit,) = _policy_audit(rt, "user_preferences")
    assert audit["event_type"] == "policy_override_migrated"
    assert audit["payload"]["previous_snapshot"] == whole
    assert audit["payload"]["kept_fields"] == []
    # Every leaf that only repeated the layers below is named.
    assert audit["payload"]["dropped_fields"] == [
        "address_as",
        "description",
        "enabled",
        "expression_style",
        "name",
        "non_negotiables",
        "policy_id",
        "thinking_framework",
        "version",
    ]
    assert audit["payload"]["stripped_fields"] == {}
    # ...and a second pass finds nothing to do.
    assert rt.policies.migrate_legacy_overrides() == []
    assert len(_policy_audit(rt, "user_preferences")) == 1

    _edit_default_yaml(tmp_path, "user_preferences", 'address_as: "Developer"', 'address_as: "Maintainer-After-Yaml"')

    prefs = rt.policies.get_policy("user_preferences")
    assert prefs["address_as"] == "Maintainer-After-Yaml"
    assert (prefs["_source"], prefs["_override_fields"]) == ("default", [])


def test_a_legacy_whole_snapshot_keeps_what_it_really_changed_and_says_so(tmp_path: Path):
    rt = _runtime(tmp_path)
    # Cross-version whole snapshot (1.0.0 vs current 2.0.0): cannot tell real customization
    # from stale old defaults, so differing fields are quarantined in the audit ledger rather
    # than silently overriding the upgraded YAML.
    rt.db.save_policy_override(
        "user_preferences",
        {
            "policy_id": "user_preferences",
            "name": "个人协作偏好与红线",
            "version": "1.0.0",
            "enabled": True,
            "address_as": "Maintainer-Custom",
            "expression_style": ["旧版默认的表达偏好"],
        },
    )

    (event,) = rt.policies.migrate_legacy_overrides()

    assert event["kept_fields"] == []
    assert event["quarantined_fields"] == ["address_as", "expression_style"]
    assert event["quarantined_for_confirmation"] is True
    assert "user_preferences" not in rt.db.get_policy_overrides()
    prefs = rt.policies.get_policy("user_preferences")
    assert prefs["_source"] == "default"
    assert prefs["address_as"] == "Developer"
    audit_payload = _policy_audit(rt, "user_preferences")[0]["payload"]
    assert audit_payload["version_changed"] is True
    assert audit_payload["quarantined_fields"] == ["address_as", "expression_style"]
    assert audit_payload["previous_snapshot"]["address_as"] == "Maintainer-Custom"

    # Same-version whole snapshot: genuinely differs from YAML on same schema, so kept cleanly.
    current_ver = prefs["version"]
    rt.db.save_policy_override(
        "user_preferences",
        {
            "policy_id": "user_preferences",
            "version": current_ver,
            "enabled": True,
            "address_as": "Maintainer-Confirmed",
            "expression_style": prefs["expression_style"],
        },
    )
    (same_ver_event,) = rt.policies.migrate_legacy_overrides()
    assert same_ver_event["kept_fields"] == ["address_as"]
    assert same_ver_event["quarantined_fields"] == []
    prefs = rt.policies.get_policy("user_preferences")
    assert prefs["_source"] == "ui_override"
    assert prefs["_override_fields"] == ["address_as"]
    assert prefs["address_as"] == "Maintainer-Confirmed"
    rt.policies.reset_policy("user_preferences")
    assert "user_preferences" not in rt.db.get_policy_overrides()
    assert rt.policies.get_policy("user_preferences")["_source"] == "default"


def test_a_store_that_still_holds_whole_snapshots_is_migrated_when_it_is_opened(tmp_path: Path):
    rt = _runtime(tmp_path)
    rt.db.save_policy_override(
        "hard_gates",
        {"policy_id": "hard_gates", "version": "1.2.0", "enabled": True, "retry_breaker": {"alert_at_attempt": 7}},
    )

    reopened = FlywheelRuntime(rt.cfg)

    # The nested field that really differed is kept, at its own depth, and reported by leaf path.
    assert reopened.db.get_policy_overrides()["hard_gates"] == {"retry_breaker": {"alert_at_attempt": 7}}
    assert reopened.policies.get_policy("hard_gates")["retry_breaker"]["alert_at_attempt"] == 7
    assert reopened.policies.get_policy("hard_gates")["_override_fields"] == ["retry_breaker.alert_at_attempt"]
    assert [event["event_type"] for event in _policy_audit(reopened, "hard_gates")] == ["policy_override_migrated"]
    # A row without the identity key is already a sparse patch and is not touched again.
    assert reopened.policies.migrate_legacy_overrides() == []
    assert len(_policy_audit(reopened, "hard_gates")) == 1


def test_a_patch_cannot_move_an_override_to_another_policy_id(tmp_path: Path):
    rt = _runtime(tmp_path)

    with pytest.raises(ValueError, match="不一致"):
        rt.policies.update_policy("user_preferences", {"policy_id": "anti_laziness", "enabled": False})
    assert rt.db.get_policy_overrides() == {}

    # The identity key echoed back by a form is dropped, never stored.
    rt.policies.update_policy("user_preferences", {"policy_id": "user_preferences", "address_as": "Maintainer"})
    assert rt.db.get_policy_overrides() == {"user_preferences": {"address_as": "Maintainer"}}


def test_reset_returns_to_the_layer_below_and_reports_its_source(tmp_path: Path):
    override = tmp_path / "home-profile"
    override.mkdir()
    (override / "policies").mkdir()
    (override / "policies" / "user_preferences.yaml").write_text(
        "policy_id: user_preferences\naddress_as: Maintainer\n", encoding="utf-8"
    )
    rt = _runtime(tmp_path, override=override)

    rt.policies.update_policy("user_preferences", {"address_as": "Maintainer-Custom"})
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        assert client.get("/api/site/policies").json()["policies"]["user_preferences"]["_source"] == "ui_override"
        reset = client.post("/api/site/policies/user_preferences/reset")

    assert reset.status_code == 200
    restored = reset.json()["policy"]
    # "Reset" clears the web customization only: the external override is still in force.
    assert (restored["address_as"], restored["_source"]) == ("Maintainer", "profile_override")
    assert "user_preferences" not in rt.db.get_policy_overrides()


def test_a_web_edit_and_a_reset_are_on_the_ledger(tmp_path: Path):
    rt = _runtime(tmp_path)

    # A patch that is refused changes nothing, so there is nothing to explain.
    with pytest.raises(ValueError):
        rt.policies.update_policy("user_preferences", {"address_as": ["not", "a", "string"]})
    assert _policy_audit(rt, "user_preferences") == []

    rt.policies.update_policy("user_preferences", {"address_as": "Maintainer"})
    rt.policies.update_policy(
        "user_preferences",
        {"address_as": "Maintainer-Custom", "non_negotiables": ["仅保留一条自定义红线"]},
    )

    first, second = _policy_audit(rt, "user_preferences")
    assert [event["event_type"] for event in (first, second)] == ["policy_override_updated"] * 2
    assert first["payload"] == {
        "fields": ["address_as"],
        "patch": {"address_as": "Maintainer"},
        "previous_override": {},
        "override_fields": ["address_as"],
        "stripped_fields": {},
    }
    # What the edit replaced is on the ledger too, so a mistaken save can be undone from it.
    assert second["payload"]["previous_override"] == {"address_as": "Maintainer"}
    assert second["payload"]["patch"] == {
        "address_as": "Maintainer-Custom",
        "non_negotiables": ["仅保留一条自定义红线"],
    }
    assert second["payload"]["override_fields"] == ["address_as", "non_negotiables"]

    rt.policies.reset_policy("user_preferences")
    (reset,) = _policy_audit(rt, "user_preferences")[2:]
    assert reset["event_type"] == "policy_override_reset"
    assert reset["payload"] == {
        "cleared_fields": ["address_as", "non_negotiables"],
        "previous_override": {
            "address_as": "Maintainer-Custom",
            "non_negotiables": ["仅保留一条自定义红线"],
        },
    }
    # Resetting a policy that has no web override changes nothing and says nothing.
    rt.policies.reset_policy("user_preferences")
    assert len(_policy_audit(rt, "user_preferences")) == 3


# ---- the web-editable contract (M1)


def test_the_editable_contract_is_one_authoritative_whitelist():
    assert EDITABLE_POLICY_IDS == ("anti_laziness", "user_preferences", "hard_gates")
    assert {spec.path for spec in EDITABLE_FIELDS["anti_laziness"]} == {
        "enabled",
        "baseline.rules",
        "execution.rules",
        "execution.trigger_keywords",
    }
    assert {spec.path for spec in EDITABLE_FIELDS["user_preferences"]} == {
        "address_as",
        "expression_style",
        "thinking_framework",
        "non_negotiables",
    }
    assert {spec.path for spec in EDITABLE_FIELDS["hard_gates"]} == {
        "enabled",
        "retry_breaker.enabled",
        "retry_breaker.alert_at_attempt",
        "outcome_gate.require_evidence_for_applied_rules",
        "high_risk_patterns",
    }
    assert (ALERT_ATTEMPT_RANGE, ADDRESS_AS_MAX_LENGTH) == ((2, 10), 64)


def test_every_editable_field_changes_what_its_consumer_does(tmp_path: Path):
    rt = _runtime(tmp_path)
    rt.policies.update_policy("anti_laziness", {"execution": {"trigger_keywords": ["fictional-trigger-q7x"]}})
    assert rt.policies.determine_anti_laziness_mode("请处理 fictional-trigger-q7x") == "execution"
    assert rt.policies.determine_anti_laziness_mode("一个不相关的任务") == "baseline"
    rt.policies.update_policy(
        "anti_laziness",
        {"baseline": {"rules": ["FICTIONAL-BASELINE-Q7X"]}, "execution": {"rules": ["FICTIONAL-EXECUTION-Q7X"]}},
    )
    card = rt.policies.render_anti_laziness_card("execution")
    assert "FICTIONAL-BASELINE-Q7X" in card and "FICTIONAL-EXECUTION-Q7X" in card
    rt.policies.update_policy("anti_laziness", {"enabled": False})
    assert rt.policies.render_anti_laziness_card("execution") == ""

    rt.policies.update_policy("user_preferences", {"expression_style": ["FICTIONAL-STYLE-Q7X"]})
    rt.policies.update_policy("user_preferences", {"thinking_framework": [{"when": "排障时", "action": "先定位根因"}]})
    rt.policies.update_policy("user_preferences", {"non_negotiables": ["FICTIONAL-REDLINE-Q7X"]})
    prefs_card = rt.policies.render_user_preferences_card()
    assert "FICTIONAL-STYLE-Q7X" in prefs_card and "排障时：先定位根因" in prefs_card
    assert PRIVATE_REDLINE in prefs_card

    call = {"command": "rm -rf ./build && pytest tests/test_demo.py"}
    # Four calls of one command inside one turn: the third is the first the breaker reports.
    assert "高危观察" in json.dumps(_pre_tool(rt, "Bash", call, turn="t-breaker-on"), ensure_ascii=False)
    assert "死循环保护" in [_pre_tool(rt, "Bash", call, turn="t-breaker-on") for _ in range(3)][1]["hookSpecificOutput"]["additionalContext"]
    rt.policies.update_policy("hard_gates", {"retry_breaker": {"enabled": False}})
    assert all("死循环保护" not in json.dumps(_pre_tool(rt, "Bash", call, turn="t-breaker-off")) for _ in range(5))
    rt.policies.update_policy("hard_gates", {"high_risk_patterns": []})
    assert "高危观察" not in json.dumps(_pre_tool(rt, "Bash", call, turn="t-patterns-off"), ensure_ascii=False)
    rt.policies.update_policy("hard_gates", {"outcome_gate": {"require_evidence_for_applied_rules": False}})
    rule = rt.activation.register_rule(CreateRuleRequest(title="演示规则", triggers=["演示"]))
    without_evidence = [
        OutcomeCheck(name="核对", result=CheckResult.PASS, kind=VerificationKind.STATIC, rule_id=rule.rule_id)
    ]
    # With the one configurable switch off, the receipt gate no longer asks for the evidence.
    rt.receipts.validate_outcome_request(_outcome(checks=without_evidence, applied_rule_ids=[rule.rule_id]))
    rt.policies.update_policy("hard_gates", {"high_risk_patterns": ["rm -rf"]})
    assert "高危观察" in json.dumps(_pre_tool(rt, "Bash", call, turn="t-gate-on"), ensure_ascii=False)
    rt.policies.update_policy("hard_gates", {"enabled": False})
    assert "高危观察" not in json.dumps(_pre_tool(rt, "Bash", call, turn="t-gate-off"), ensure_ascii=False)


def test_the_contract_accepts_its_boundary_values_and_stores_what_it_checked(tmp_path: Path):
    rt = _runtime(tmp_path)
    client = TestClient(create_app(runtime=rt, process_role="cli"))

    # A form of address is stored without the whitespace around it.
    assert client.put("/api/site/policies/user_preferences", json={"address_as": "  Maintainer  "}).status_code == 200
    assert rt.db.get_policy_overrides()["user_preferences"] == {"address_as": "Maintainer"}
    assert client.put("/api/site/policies/user_preferences", json={"address_as": "称" * 64}).status_code == 200
    assert len(rt.db.get_policy_overrides()["user_preferences"]["address_as"]) == 64
    # Both ends of the alert range are inside it.
    for value in (2, 10):
        assert client.put("/api/site/policies/hard_gates", json={"retry_breaker": {"alert_at_attempt": value}}).status_code == 200
        assert retry_alert_threshold(rt.policies.get_policy("hard_gates")["retry_breaker"]) == value


def test_every_key_outside_the_contract_is_refused_with_422_and_nothing_is_written(tmp_path: Path):
    rt = _runtime(tmp_path)
    client = TestClient(create_app(runtime=rt, process_role="cli"))
    refused = [
        # An id no policy file declares.
        ("ai_soul", {"address_as": "Maintainer"}, "未知策略"),
        ("project_mappings", {"enabled": True}, "未知策略"),
        # Fields of the policy the web may not change: the tool lists, the section switches, the version.
        ("hard_gates", {"command_tool_patterns": ["bash"]}, "只读字段"),
        ("hard_gates", {"retry_breaker": {"ignore_tools": ["bash"]}}, "只读字段"),
        ("hard_gates", {"retry_breaker": {"max_same_cause_retries": 4}}, "只读字段"),
        ("hard_gates", {"retry_breaker": {"mode": "enforce"}}, "只读字段"),
        ("hard_gates", {"version": "9.9.9"}, "只读字段"),
        ("anti_laziness", {"baseline": {"enabled": False}}, "只读字段"),
        ("anti_laziness", {"execution": {"enabled": False}}, "只读字段"),
        ("anti_laziness", {"baseline": {"tag": "[改过的标签]"}}, "只读字段"),
        ("anti_laziness", {"version": "9.9.9", "name": "改过的名字"}, "只读字段"),
        ("user_preferences", {"enabled": False}, "只读字段"),
        ("user_preferences", {"version": "9.9.9"}, "只读字段"),
        ("user_preferences", {"_source": "default"}, "只读字段"),
        # Keys nothing declares at all.
        ("user_preferences", {"tone": "warm"}, "未知字段"),
        ("hard_gates", {"retry_breaker": {"sensitivity": 3}}, "未知字段"),
        ("anti_laziness", {"execution": {"keyword": ["关键词"]}}, "未知字段"),
        # A group has to be an object.
        ("anti_laziness", {"baseline": []}, "必须是对象"),
        ("hard_gates", {"retry_breaker": True}, "必须是对象"),
        # A blank form of address, a missing one, and one too long to be one.
        ("user_preferences", {"address_as": ""}, "不能为空"),
        ("user_preferences", {"address_as": "   "}, "不能为空"),
        ("user_preferences", {"address_as": None}, "必须是字符串"),
        ("user_preferences", {"address_as": "称" * 65}, "不能超过 64 个字符"),
        # The alert threshold: an integer in [2, 10] — never out of range, a boolean, a string or a fraction.
        ("hard_gates", {"retry_breaker": {"alert_at_attempt": 1}}, "2 到 10 之间的整数"),
        ("hard_gates", {"retry_breaker": {"alert_at_attempt": 11}}, "2 到 10 之间的整数"),
        ("hard_gates", {"retry_breaker": {"alert_at_attempt": False}}, "必须是整数"),
        ("hard_gates", {"retry_breaker": {"alert_at_attempt": "3"}}, "必须是整数"),
        ("hard_gates", {"retry_breaker": {"alert_at_attempt": 3.5}}, "必须是整数"),
        ("hard_gates", {"enabled": 0}, "必须是布尔值"),
        ("hard_gates", {"high_risk_patterns": "rm -rf"}, "必须是列表"),
        ("hard_gates", {"high_risk_patterns": [1]}, "必须是字符串"),
        ("anti_laziness", {"baseline": {"rules": "一条规矩"}}, "必须是列表"),
        ("anti_laziness", {"execution": {"trigger_keywords": {"关键词": True}}}, "必须是列表"),
    ]
    for policy_id, patch, reason in refused:
        resp = client.put(f"/api/site/policies/{policy_id}", json=patch)
        assert resp.status_code == 422, (policy_id, patch, resp.text)
        detail = resp.json()["detail"]
        # The message is in Chinese and names the field; a refused key also says what is allowed.
        assert policy_id in detail and reason in detail, resp.text
        if reason in {"只读字段", "未知字段", "未知策略"}:
            assert "网页可改的字段只有" in detail or "网页可编辑的策略只有" in detail, resp.text

    # Nothing was written, and a refused request leaves nothing on the ledger.
    assert rt.db.get_policy_overrides() == {}
    assert rt.db.list_audit_events(entity_type="policy") == []
    assert rt.policies.get_policy("user_preferences")["address_as"] == "Developer"

    # An empty object, an identity echo on its own and an empty group update nothing.
    for policy_id, patch in (
        ("user_preferences", {}),
        ("user_preferences", {"policy_id": "user_preferences"}),
        ("anti_laziness", {"baseline": {}}),
    ):
        resp = client.put(f"/api/site/policies/{policy_id}", json=patch)
        assert resp.status_code == 422 and "没有可更新的字段" in resp.json()["detail"], resp.text
    assert rt.db.get_policy_overrides() == {}
    assert rt.db.list_audit_events(entity_type="policy") == []
    # A reset of an id no policy file declares is not found.
    assert client.post("/api/site/policies/ai_soul/reset").status_code == 404


# ---- one loading rule and one migration (M2)


def test_one_loading_rule_for_every_policy_directory(tmp_path: Path):
    rt = _runtime(tmp_path)
    # A file without a policy identity contributes nothing, in the built-in directory too:
    # its name is not an identity.
    (tmp_path / "profile" / "policies" / "loop_contract.yaml").write_text("enabled: true\n", encoding="utf-8")
    (tmp_path / "profile" / "policies" / "notes.yaml").write_text(f"address_as: {PRIVATE_NICKNAME}\n", encoding="utf-8")
    override = tmp_path / "home-profile"
    (override / "policies").mkdir(parents=True)
    (override / "policies" / "notes.yaml").write_text(f"address_as: {PRIVATE_NICKNAME}\n", encoding="utf-8")
    (override / "policies" / "project_mappings.yaml").write_text(
        yaml.safe_dump({"workspace_project_rules": {PRIVATE_PROJECT: [PRIVATE_PROJECT]}}), encoding="utf-8"
    )
    (override / "policies" / "user_preferences.yaml").write_text(
        "policy_id: user_preferences\naddress_as: Maintainer\n", encoding="utf-8"
    )
    rt.cfg.profile.override_dir = str(override)
    rt.policies.invalidate_cache()

    policies = rt.policies.list_policies()

    assert set(policies) == {"anti_laziness", "hard_gates", "user_preferences"}
    assert (policies["user_preferences"]["address_as"], policies["user_preferences"]["_source"]) == (
        "Maintainer",
        "profile_override",
    )
    assert PRIVATE_NICKNAME not in json.dumps(policies, ensure_ascii=False)
    assert PRIVATE_PROJECT not in json.dumps(policies, ensure_ascii=False)
    # The mappings file only counts in the root of the override directory, where its loader looks.
    assert all(rule["project"] != PRIVATE_PROJECT for rule in rt.cfg.sessions.triage.workspace_project_rules)
    # The same rule for the public metadata, read from the built-in directory.
    assert set(rt.policies.list_public_default_policies()) == {"anti_laziness", "hard_gates"}


def test_an_orphan_override_and_malformed_values_are_migrated_in_one_pass(tmp_path: Path):
    rt = _runtime(tmp_path)
    # What an old store holds: a whole-snapshot override for a policy no file declares any
    # more, and — under an editable field — a value of the wrong type, stored before any
    # type was checked.
    orphan = {"policy_id": "ai_soul", "name": "旧版人设策略", "address_as": PRIVATE_NICKNAME, "tone": "warm"}
    rt.db.save_policy_override("ai_soul", orphan)
    rt.db.save_policy_override("user_preferences", {"address_as": True})

    # Even before the migration runs, an override with no policy below it is never shown as a policy.
    rt.policies.invalidate_cache()
    assert "ai_soul" not in rt.policies.list_policies()

    events = rt.policies.migrate_legacy_overrides()

    (retired,) = [event for event in events if event["event_type"] == "policy_override_retired"]
    assert (retired["policy_id"], retired["reason"], retired["previous_snapshot"]) == (
        "ai_soul",
        "no_policy_below",
        orphan,
    )
    (migrated,) = [event for event in events if event["event_type"] == "policy_override_migrated"]
    assert migrated["policy_id"] == "user_preferences"
    assert (migrated["kept_fields"], migrated["stripped_fields"]) == ([], {"address_as": "invalid_value"})
    assert migrated["previous_snapshot"] == {"address_as": True}
    # The orphan is gone and so is the malformed value: there was nothing legal to keep.
    assert rt.db.get_policy_overrides() == {}
    assert "ai_soul" not in rt.policies.list_policies()
    audit = {event["entity_id"]: event for event in rt.db.list_audit_events(entity_type="policy")}
    assert set(audit) == {"ai_soul", "user_preferences"}
    assert audit["ai_soul"]["payload"]["previous_snapshot"] == orphan
    assert audit["user_preferences"]["payload"]["previous_snapshot"] == {"address_as": True}
    # A second pass finds nothing to do.
    assert rt.policies.migrate_legacy_overrides() == []
    assert len(rt.db.list_audit_events(entity_type="policy")) == 2

    # The malformed historical value no longer decides what the field accepts: a valid
    # string is accepted, and the card shows it.
    rt.policies.update_policy("user_preferences", {"address_as": "Maintainer"})
    assert rt.db.get_policy_overrides() == {"user_preferences": {"address_as": "Maintainer"}}
    assert rt.policies.render_user_preferences_card().startswith("[协作对象] 称呼：Maintainer")


def test_a_legacy_snapshot_loses_the_fields_the_web_may_not_change_and_keeps_the_rest(tmp_path: Path):
    rt = _runtime(tmp_path)
    rt.db.save_policy_override(
        "hard_gates",
        {
            "policy_id": "hard_gates",
            "version": "1.2.0",
            "enabled": True,
            "retry_breaker": {"alert_at_attempt": 7, "ignore_tools": ["bash"]},
            "command_tool_patterns": ["bash"],
            "custom": 1,
        },
    )

    (event,) = rt.policies.migrate_legacy_overrides()

    assert event["kept_fields"] == ["retry_breaker.alert_at_attempt"]
    # What only repeated the layers below, what the policy declares but the web may not
    # change, and what nothing declares: three different reasons, each named.
    assert event["dropped_fields"] == [
        "enabled",
        "policy_id",
        "version",
    ]
    assert event["stripped_fields"] == {
        "command_tool_patterns": "read_only_field",
        "retry_breaker.ignore_tools": "read_only_field",
        "custom": "unknown_field",
    }
    assert (event["version_changed"], event["snapshot_version"], event["current_version"]) == (
        False,
        "1.2.0",
        "1.2.0",
    )
    assert rt.db.get_policy_overrides() == {"hard_gates": {"retry_breaker": {"alert_at_attempt": 7}}}
    assert retry_alert_threshold(rt.policies.get_policy("hard_gates")["retry_breaker"]) == 7
    # The tool lists are the YAML's again, as they always should have been.
    assert rt.policies.get_policy("hard_gates")["command_tool_patterns"] != ["bash"]


def test_a_sparse_row_with_an_illegal_field_is_corrected_and_an_old_receipt_is_left_alone(tmp_path: Path):
    rt = _runtime(tmp_path)
    # A sparse row that predates the contract: one legal field, one the web may not change.
    rt.db.save_policy_override(
        "anti_laziness",
        {"execution": {"rules": ["网页改过的执行规矩"]}, "command_tool_patterns": ["bash"], "not_a_field": 1},
    )
    # A row that already fits the contract is not rewritten and writes no event.
    rt.db.save_policy_override("user_preferences", {"address_as": "Maintainer"})

    (event,) = rt.policies.migrate_legacy_overrides()

    assert event["policy_id"] == "anti_laziness"
    assert (event["kept_fields"], event["dropped_fields"]) == (["execution.rules"], [])
    assert event["stripped_fields"] == {
        "command_tool_patterns": "unknown_field",
        "not_a_field": "unknown_field",
    }
    assert rt.db.get_policy_overrides() == {
        "anti_laziness": {"execution": {"rules": ["网页改过的执行规矩"]}},
        "user_preferences": {"address_as": "Maintainer"},
    }
    written = rt.db.list_audit_events(entity_type="policy")
    assert [(row["entity_id"], row["event_type"]) for row in written] == [
        ("anti_laziness", "policy_override_migrated")
    ]


# ---- what the web layer holds, and reset (M3)


def test_an_override_row_is_reported_while_it_equals_the_yaml_and_reset_deletes_it(tmp_path: Path):
    rt = _runtime(tmp_path)
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        # UI = B.
        rt.policies.update_policy("user_preferences", {"address_as": "Maintainer-Web"})
        # YAML = B: the stored row now says the same as the file below it.
        _edit_default_yaml(tmp_path, "user_preferences", 'address_as: "Developer"', 'address_as: "Maintainer-Web"')
        doc = rt.policies.get_policy("user_preferences")
        assert (doc["address_as"], doc["_source"]) == ("Maintainer-Web", "default")
        # Nothing is in effect from the web layer, and yet a row is stored...
        assert (doc["_has_ui_override"], doc["_ui_override_fields"], doc["_override_fields"]) == (
            True,
            ["address_as"],
            [],
        )
        assert "_override_legacy" not in doc
        assert rt.db.get_policy_overrides() == {"user_preferences": {"address_as": "Maintainer-Web"}}
        listed = client.get("/api/site/policies").json()["policies"]["user_preferences"]
        assert (listed["_has_ui_override"], listed["_ui_override_fields"]) == (True, ["address_as"])

        # ...so the row takes effect again the moment the YAML moves on.
        _edit_default_yaml(tmp_path, "user_preferences", 'address_as: "Maintainer-Web"', 'address_as: "Maintainer-Yaml-2"')
        doc = rt.policies.get_policy("user_preferences")
        assert (doc["address_as"], doc["_source"], doc["_override_fields"]) == (
            "Maintainer-Web",
            "ui_override",
            ["address_as"],
        )

        # Reset deletes the row even though a reader comparing values would have called it idle.
        reset = client.post("/api/site/policies/user_preferences/reset")

    assert reset.status_code == 200
    restored = reset.json()["policy"]
    assert (restored["address_as"], restored["_source"]) == ("Maintainer-Yaml-2", "default")
    assert (restored["_has_ui_override"], restored["_ui_override_fields"], restored["_override_fields"]) == (False, [], [])
    assert "user_preferences" not in rt.db.get_policy_overrides()
    audit = _policy_audit(rt, "user_preferences")
    assert [event["event_type"] for event in audit] == ["policy_override_updated", "policy_override_reset"]
    assert audit[1]["payload"]["cleared_fields"] == ["address_as"]

    # YAML = C takes effect, because nothing is stored over it any more.
    _edit_default_yaml(
        tmp_path, "user_preferences", 'address_as: "Maintainer-Yaml-2"', 'address_as: "Maintainer-Yaml-Three"'
    )
    assert rt.policies.render_user_preferences_card().startswith("[协作对象] 称呼：Maintainer-Yaml-Three\n")
    # Resetting again changes nothing and says nothing.
    rt.policies.reset_policy("user_preferences")
    assert len(_policy_audit(rt, "user_preferences")) == 2


def test_a_row_that_only_holds_the_legacy_flag_is_reported_as_no_override(tmp_path: Path):
    rt = _runtime(tmp_path)
    rt.db.save_policy_override("user_preferences", {"_legacy_snapshot": True})
    rt.policies.invalidate_cache()

    doc = rt.policies.get_policy("user_preferences")

    assert (doc["_has_ui_override"], doc["_ui_override_fields"], doc["_source"]) == (False, [], "default")


# ---- one transaction for the row and its trail (M4)


def test_a_failed_audit_write_rolls_the_override_back_and_leaves_the_cache_alone(tmp_path, monkeypatch):
    rt = _runtime(tmp_path)
    rt.policies.update_policy("user_preferences", {"address_as": "Maintainer"})
    before = rt.policies.get_policy("user_preferences")
    rt.policies.get_policy("user_preferences")  # the read cache now holds the state before the write
    invalidations: list[int] = []
    invalidate = rt.policies.invalidate_cache
    monkeypatch.setattr(rt.policies, "invalidate_cache", lambda: (invalidations.append(1), invalidate()))
    assert len(invalidations) == 0

    def closed_ledger(*args: Any, **kwargs: Any) -> int:
        raise RuntimeError("ledger is closed")

    monkeypatch.setattr(rt.db, "insert_audit_event", closed_ledger)
    with pytest.raises(RuntimeError, match="ledger is closed"):
        rt.policies.update_policy("user_preferences", {"address_as": "Maintainer-Custom"})
    # The row is what it was, the trail says nothing about a write that did not happen, and
    # the read cache was not dropped: a dropped cache would be a trace of a write that never landed.
    assert rt.db.get_policy_overrides() == {"user_preferences": {"address_as": "Maintainer"}}
    assert rt.policies.get_policy("user_preferences") == before
    assert len(_policy_audit(rt, "user_preferences")) == 1
    assert len(invalidations) == 0

    # The same for a reset: the row stays, the cache stays.
    with pytest.raises(RuntimeError, match="ledger is closed"):
        rt.policies.reset_policy("user_preferences")
    assert rt.db.get_policy_overrides() == {"user_preferences": {"address_as": "Maintainer"}}
    assert rt.policies.get_policy("user_preferences") == before
    assert len(invalidations) == 0

    # And for the migration: a whole snapshot stays as it was, not half rewritten.
    rt.db.save_policy_override("hard_gates", {"policy_id": "hard_gates", "version": "1.2.0", "enabled": True})
    with pytest.raises(RuntimeError, match="ledger is closed"):
        rt.policies.migrate_legacy_overrides()
    assert rt.db.get_policy_overrides()["hard_gates"] == {
        "policy_id": "hard_gates",
        "version": "1.2.0",
        "enabled": True,
    }
    assert len(invalidations) == 0

    # The store is writable again once the ledger is back.
    monkeypatch.undo()
    rt.policies.update_policy("user_preferences", {"address_as": "Maintainer-After"})
    assert rt.db.get_policy_overrides()["user_preferences"] == {"address_as": "Maintainer-After"}
    assert rt.policies.get_policy("user_preferences")["address_as"] == "Maintainer-After"


def test_two_engines_on_one_store_never_lose_each_others_fields(tmp_path: Path):
    rt = _runtime(tmp_path)
    other = FlywheelRuntime(rt.cfg)

    # The other engine reads first and caches "no override yet"...
    assert other.policies.get_policy("user_preferences")["_source"] == "default"
    # ...then this engine saves a field...
    rt.policies.update_policy("user_preferences", {"address_as": "Maintainer-A"})
    # ...and the other engine saves a different one. The merge reads the row inside the
    # write transaction, not the stale cache: both fields survive.
    other.policies.update_policy("user_preferences", {"non_negotiables": ["另一侧保存的红线"]})

    assert rt.db.get_policy_overrides()["user_preferences"] == {
        "address_as": "Maintainer-A",
        "non_negotiables": ["另一侧保存的红线"],
    }

    # Concurrent writers on separate engines queue on the store instead of overwriting each other.
    engines = [FlywheelRuntime(rt.cfg) for _ in range(3)]
    patches = [
        {"expression_style": ["引擎一的表达偏好"]},
        {"thinking_framework": ["引擎二的思考判断"]},
        {"address_as": "Maintainer-B"},
    ]

    def save(pair: tuple[FlywheelRuntime, dict[str, Any]]) -> str:
        engine, patch = pair
        engine.policies.update_policy("user_preferences", patch)
        return "saved"

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(save, zip(engines, patches))) == ["saved"] * 3
    stored = rt.db.get_policy_overrides()["user_preferences"]
    assert stored["expression_style"] == ["引擎一的表达偏好"]
    assert stored["thinking_framework"] == ["引擎二的思考判断"]
    assert (stored["address_as"], stored["non_negotiables"]) == ("Maintainer-B", ["另一侧保存的红线"])


def _console_save_requests() -> list[tuple[str, dict[str, Any]]]:
    """What the shipped console sends when its save button is pressed: three policies at once.

    The console's own patch builders (`antiLazinessPatch`, `userPreferencesPatch`,
    `hardGatesPatch`) send only keys of the editable contract. ``max_same_cause_retries``
    is among them nowhere: the console reads it to derive a threshold and never writes it.
    """
    anti = yaml.safe_load((PROFILE / "policies" / "anti_laziness.yaml").read_text(encoding="utf-8"))
    prefs = yaml.safe_load((PROFILE / "policies" / "user_preferences.yaml").read_text(encoding="utf-8"))
    return [
        (
            "anti_laziness",
            {
                "enabled": True,
                "baseline": {"rules": anti["baseline"]["rules"]},
                "execution": {"rules": anti["execution"]["rules"], "trigger_keywords": anti["execution"]["trigger_keywords"]},
            },
        ),
        ("user_preferences", {"address_as": "Maintainer", "non_negotiables": prefs["non_negotiables"]}),
        (
            "hard_gates",
            {
                "enabled": True,
                "retry_breaker": {"enabled": True, "alert_at_attempt": 5},
                "outcome_gate": {"require_evidence_for_applied_rules": True},
            },
        ),
    ]


def test_the_request_the_shipped_console_sends_is_still_accepted_and_stored_sparsely(tmp_path: Path):
    rt = _runtime(tmp_path)
    client = TestClient(create_app(runtime=rt, process_role="cli"))

    def send(request: tuple[str, dict[str, Any]]) -> int:
        policy_id, patch = request
        return client.put(f"/api/site/policies/{policy_id}", json=patch).status_code

    # The console saves its three policies concurrently.
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(send, _console_save_requests())) == [200, 200, 200]

    # Only what the console changed is stored; a field it merely echoed keeps following the YAML.
    assert rt.db.get_policy_overrides() == {
        "user_preferences": {"address_as": "Maintainer"},
        "hard_gates": {"retry_breaker": {"alert_at_attempt": 5}},
    }
    prefs = rt.policies.get_policy("user_preferences")
    assert prefs["_override_fields"] == ["address_as"]
    assert prefs["expression_style"] and prefs["thinking_framework"]  # the console never sends these
    assert rt.policies.get_policy("anti_laziness")["_source"] == "default"
    assert retry_alert_threshold(rt.policies.get_policy("hard_gates")["retry_breaker"]) == 5


def test_two_saves_of_different_fields_of_one_policy_both_survive(tmp_path: Path):
    rt = _runtime(tmp_path)
    client = TestClient(create_app(runtime=rt, process_role="cli"))
    patches = [{"address_as": "Maintainer"}, {"non_negotiables": ["仅保留一条自定义红线"]}]

    def send(patch: dict[str, Any]) -> int:
        return client.put("/api/site/policies/user_preferences", json=patch).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(send, patches)) == [200, 200]

    assert rt.db.get_policy_overrides()["user_preferences"] == {
        "address_as": "Maintainer",
        "non_negotiables": ["仅保留一条自定义红线"],
    }


def test_a_malformed_patch_is_rejected_with_422_and_nothing_is_written(tmp_path: Path):
    rt = _runtime(tmp_path)
    client = TestClient(create_app(runtime=rt, process_role="cli"))
    malformed = [
        ("user_preferences", {"address_as": ["Not", "A", "String"]}),
        ("user_preferences", {"expression_style": "结论先行"}),
        ("user_preferences", {"non_negotiables": "一条红线"}),
        ("user_preferences", {"expression_style": [1, 2, 3]}),
        ("user_preferences", {"thinking_framework": [{"when": "排障时", "action": 7}]}),
        # A structured entry is read only where the card renders one: nowhere else, and with no
        # key the renderer does not know (a typo would be stored and then silently dropped).
        ("user_preferences", {"thinking_framework": [{"when": "排障时", "action": "先定位根因", "don_when": "笔误"}]}),
        ("user_preferences", {"non_negotiables": [{"text": "结构化红线"}]}),
        ("user_preferences", {"enabled": "false"}),
        ("user_preferences", {"not_a_field": {"nested": "object"}}),
        ("hard_gates", {"retry_breaker": {"alert_at_attempt": "3"}}),
        ("hard_gates", {"retry_breaker": {"alert_at_attempt": True}}),
        ("hard_gates", {"retry_breaker": {"ignore_tools": "bash"}}),
        ("hard_gates", {"retry_breaker": {"alert_at_attempt": 3.5}}),
        ("hard_gates", {"enabled": 0}),
        # The tool list is a read-only key under the contract: refused for that reason now,
        # where an older build only checked the type of its value.
        ("hard_gates", {"retry_breaker": {"ignore_tools": ["bash"]}}),
        ("hard_gates", {"retry_breaker": {"ignore_tools": {}}}),
    ]
    for policy_id, patch in malformed:
        resp = client.put(f"/api/site/policies/{policy_id}", json=patch)
        assert resp.status_code == 422, (policy_id, patch, resp.text)
        assert resp.json()["detail"].startswith(policy_id), resp.text

    assert rt.db.get_policy_overrides() == {}
    assert rt.policies.get_policy("user_preferences")["address_as"] == "Developer"

    # Positive control: a well-typed patch on the same fields is accepted.
    ok = client.put(
        "/api/site/policies/user_preferences",
        json={
            "address_as": "Maintainer",
            "thinking_framework": [{"id": "first_principles", "when": "排障时", "action": "先定位根因", "done_when": "记下证据"}],
        },
    )
    assert ok.status_code == 200
    assert ok.json()["policy"]["address_as"] == "Maintainer"
    assert len(ok.json()["policy"]["thinking_framework"]) == 1
    # The structured entry is one a consumer reads: the card renders it.
    assert "[思考判断] 排障时：先定位根因（收口：记下证据）" in rt.policies.render_user_preferences_card()


# ---------------------------------------------------------------- 3. the three-dimension preferences card


def test_the_default_card_carries_all_three_dimensions(tmp_path: Path):
    rt = _runtime(tmp_path)

    card = rt.policies.render_user_preferences_card()

    assert card.startswith("[协作对象] 称呼：Developer\n")
    for section in ("[表达偏好]", "[思考判断]", "[协作红线]"):
        assert section in card
    assert card.index("[表达偏好]") < card.index("[思考判断]") < card.index("[协作红线]")
    assert "第一性原理追根因" in card and "价值与最小闭环提醒" in card
    assert "授权缺失时停在只读或草稿" in card


def test_a_structured_thinking_entry_is_rendered_as_a_readable_sentence(tmp_path: Path):
    override = tmp_path / "home-profile"
    (override / "policies").mkdir(parents=True)
    (override / "policies" / "user_preferences.yaml").write_text(
        "policy_id: user_preferences\n"
        "expression_style: [先给结论]\n"
        "thinking_framework:\n"
        "  - id: first_principles\n"
        "    when: 复杂排障时\n"
        "    action: 沿调用链定位根因\n"
        "    done_when: 记下支持证据与剩余未知\n"
        "  - id: value_check\n"
        "    action: 说明成本与影响\n",
        encoding="utf-8",
    )
    rt = _runtime(tmp_path, override=override)

    card = rt.policies.render_user_preferences_card()

    assert "[思考判断] 复杂排障时：沿调用链定位根因（收口：记下支持证据与剩余未知）；说明成本与影响" in card
    assert "first_principles" not in card  # the id is a key, not something to read out


def test_a_malformed_value_stored_by_an_older_build_reads_as_an_empty_section(tmp_path: Path):
    rt = _runtime(tmp_path)
    rt.db.save_policy_override("user_preferences", {"expression_style": "结论先行", "non_negotiables": {"a": 1}})
    rt.policies.invalidate_cache()

    card = rt.policies.render_user_preferences_card()

    assert "[表达偏好]" not in card and "[协作红线]" not in card
    assert card.startswith("[协作对象] 称呼：Developer")
    assert "[思考判断]" in card


def test_a_disabled_preferences_policy_renders_no_card(tmp_path: Path):
    override = tmp_path / "home-profile"
    (override / "policies").mkdir(parents=True)
    (override / "policies" / "user_preferences.yaml").write_text(
        "policy_id: user_preferences\nenabled: false\n", encoding="utf-8"
    )
    rt = _runtime(tmp_path, override=override)

    # The section switch is not web-editable: it is set in a policy file, and it is honoured.
    assert rt.policies.render_user_preferences_card() == ""


def test_a_continuation_turn_reinjects_the_card_only_when_its_content_changed(tmp_path: Path):
    rt = _runtime(tmp_path)
    request = PreflightRequest(task="修复登录超时", project="demo", client="codex", session_id="s-prefs", turn_id="t-1")

    first = rt.activation.preflight_activate(request)
    assert "[协作红线]" in first.compact_context and "[思考判断]" in first.compact_context

    # Same session, unchanged preferences: the card is not repeated.
    second = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-2", "task": "继续"}))
    assert second.compact_context == ""

    # The preferences change (a web edit here; a YAML edit behaves the same): the current card is news.
    rt.policies.update_policy("user_preferences", {"address_as": "Maintainer"})
    third = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-3", "task": "继续"}))
    assert third.compact_context.startswith("[协作对象] 称呼：Maintainer\n")
    assert "[协作红线]" in third.compact_context

    # ...and once told, it is not repeated again.
    fourth = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-4", "task": "继续"}))
    assert fourth.compact_context == ""


def _prefs_hash(rt: FlywheelRuntime) -> str:
    return canonical_hash({"user_preferences_card": rt.policies.render_user_preferences_card()})[:16]


def test_a_card_that_changes_back_is_told_again_a_to_b_to_a(tmp_path: Path):
    rt = _runtime(tmp_path)
    request = PreflightRequest(task="修复登录超时", project="demo", client="codex", session_id="s-aba", turn_id="t-1")
    hash_a = _prefs_hash(rt)

    rt.activation.preflight_activate(request)
    rt.policies.update_policy("user_preferences", {"address_as": "Maintainer-B"})
    hash_b = _prefs_hash(rt)
    rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-2", "task": "继续"}))
    rt.policies.reset_policy("user_preferences")

    third = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-3", "task": "继续"}))

    # A was told in the first turn and B in the second: compared with "everything this
    # session was ever told" A is old news, and the third turn would stay silent. What
    # counts is the card told last, which was B — so A is told again.
    assert _prefs_hash(rt) == hash_a and hash_a != hash_b
    assert "[协作对象] 称呼：Developer\n" in third.compact_context
    assert rt.db.get_latest_preflight_preferences("codex:s-aba")["user_preferences_hash"] == hash_a


def _file_receipt(rt: FlywheelRuntime, index: int, prefs_hash: str) -> None:
    rt.db.save_preflight_receipt(
        receipt_id=f"pf-old-{index:04d}",
        receipt_hash="h",
        client="codex",
        session_id="s-long",
        turn_id=f"t-{index}",
        project="demo",
        task_fingerprint="fp",
        anti_laziness_mode="baseline",
        matched_rule_ids=[],
        payload={"user_preferences_hash": prefs_hash},
    )


def test_the_card_is_compared_with_the_latest_receipt_however_long_the_history(tmp_path: Path):
    rt = _runtime(tmp_path)
    request = PreflightRequest(task="修复登录超时", project="demo", client="codex", session_id="s-long", turn_id="t-now")
    hash_a = _prefs_hash(rt)

    # More history than one page of receipts reads, all of it carrying the same card...
    for index in range(206):
        _file_receipt(rt, index, hash_a)
    rt.policies.update_policy("user_preferences", {"address_as": "Maintainer-B"})
    rt.activation.preflight_activate(request)
    rt.policies.reset_policy("user_preferences")
    assert _prefs_hash(rt) == hash_a

    # ...and the card changes back after the newest of them. The first 200 receipts all
    # say A: a reader that stops there finds A "already told" and stays silent.
    latest = rt.db.get_latest_preflight_preferences("codex:s-long")
    assert latest["user_preferences_hash"] != hash_a
    assert latest["receipt_id"] not in {f"pf-old-{index:04d}" for index in range(206)}
    third = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-after"}))

    assert "[协作对象] 称呼：Developer\n" in third.compact_context
    assert rt.db.get_latest_preflight_preferences("codex:s-long")["user_preferences_hash"] == hash_a


def test_the_latest_preferences_receipt_skips_what_carries_no_hash_and_rejects_bad_keys(tmp_path: Path):
    db = FlywheelDB(tmp_path / "flywheel.db")

    def save(receipt_id: str, payload: dict[str, Any]) -> None:
        db.save_preflight_receipt(
            receipt_id=receipt_id,
            receipt_hash="h",
            client="codex",
            session_id="s-latest",
            turn_id=receipt_id,
            project="demo",
            task_fingerprint="fp",
            anti_laziness_mode="baseline",
            matched_rule_ids=[],
            payload=payload,
        )

    # Filed oldest first. The two newest carry nothing to compare: an empty hash, and a
    # payload that is not JSON at all. Neither is "the card told last".
    save("pf-a", {"user_preferences_hash": "hash-a"})
    save("pf-b", {"user_preferences_hash": "hash-b"})
    save("pf-empty", {"user_preferences_hash": ""})
    save("pf-broken", {})
    with db.connect() as conn:
        conn.execute(
            "UPDATE preflight_receipts SET payload_json = ? WHERE receipt_id = 'pf-broken'", ("{not json",)
        )

    latest = db.get_latest_preflight_preferences("codex:s-latest")

    assert set(latest) == {"receipt_id", "user_preferences_hash", "created_at"}
    assert (latest["receipt_id"], latest["user_preferences_hash"]) == ("pf-b", "hash-b")
    # A session told nothing yet, an empty key, a key without a client part and an unknown session.
    assert db.get_latest_preflight_preferences("codex:s-never") is None
    for bad_key in ("", "no-colon", "codex:", ":s-latest"):
        assert db.get_latest_preflight_preferences(bad_key) is None


def test_two_receipts_of_the_same_second_are_ordered_by_insertion(tmp_path: Path):
    db = FlywheelDB(tmp_path / "flywheel.db")
    for receipt_id, prefs_hash in (("pf-same-a", "hash-a"), ("pf-same-b", "hash-b")):
        db.save_preflight_receipt(
            receipt_id=receipt_id,
            receipt_hash="h",
            client="codex",
            session_id="s-same",
            turn_id=receipt_id,
            project="demo",
            task_fingerprint="fp",
            anti_laziness_mode="baseline",
            matched_rule_ids=[],
            payload={"user_preferences_hash": prefs_hash},
        )

    # Same timestamp to the second: the one stored later is the newer.
    latest = db.get_latest_preflight_preferences("codex:s-same")
    assert (latest["receipt_id"], latest["user_preferences_hash"]) == ("pf-same-b", "hash-b")


# ---------------------------------------------------------------- 4. hard gates


def _pre_tool(rt: FlywheelRuntime, tool: str, tool_input: dict[str, Any], turn: str = "t-1") -> dict[str, Any]:
    return rt.hooks.handle(
        "codex",
        {"hook_event_name": "PreToolUse", "session_id": "s-gate", "turn_id": turn, "tool_name": tool, "tool_input": tool_input},
    )


def test_the_top_level_switch_turns_both_observations_off(tmp_path: Path):
    gate_on = _runtime(tmp_path / "on")
    risky = {"command": "rm -rf ./build"}

    # Positive control: with the gate on, the same calls are observed.
    warned = _pre_tool(gate_on, "Bash", risky)
    assert "高危观察" in json.dumps(warned, ensure_ascii=False)
    assert {item.kind for item in gate_on.db.list_retro_items()} == {SignalKind.HIGH_RISK_TOOL}

    gate_off = _runtime(tmp_path / "off")
    gate_off.policies.update_policy("hard_gates", {"enabled": False})
    outputs = [_pre_tool(gate_off, "Bash", risky) for _ in range(5)]

    assert all("hookSpecificOutput" not in out for out in outputs)
    assert gate_off.db.list_retro_items() == []


def test_the_retry_alert_threshold_has_one_authority(tmp_path: Path):
    assert retry_alert_threshold({"alert_at_attempt": 5, "max_same_cause_retries": 2}) == 5
    # Only the older key given: the alert fires on the attempt after the last allowed retry.
    assert retry_alert_threshold({"max_same_cause_retries": 2}) == 3
    assert retry_alert_threshold({}) == 3
    # A threshold that cannot be read never silences the breaker.
    assert retry_alert_threshold({"alert_at_attempt": "not-a-number"}) == 3
    assert retry_alert_threshold({"max_same_cause_retries": "two"}) == 3
    assert retry_alert_threshold({"alert_at_attempt": 0}) == 1

    rt = _runtime(tmp_path)
    rt.policies.update_policy("hard_gates", {"retry_breaker": {"alert_at_attempt": 2}})
    call = {"command": "pytest tests/test_demo.py"}

    assert "hookSpecificOutput" not in _pre_tool(rt, "Bash", call)
    second = _pre_tool(rt, "Bash", call)
    assert "死循环保护" in second["hookSpecificOutput"]["additionalContext"]
    # The hook cannot see why the last call failed, so it says what it does see.
    assert "相同输入" in second["hookSpecificOutput"]["additionalContext"]


def test_the_default_policy_declares_no_ghost_switch_and_no_short_ignore_entry():
    doc = yaml.safe_load((PROFILE / "policies" / "hard_gates.yaml").read_text(encoding="utf-8"))

    assert doc["version"] == "1.2.0"
    assert set(doc["outcome_gate"]) == {"require_evidence_for_applied_rules"}
    assert "write_set" not in doc
    for ghost in ("reject_static_as_real", "allow_empty_applied_rules", "require_readback_verify"):
        assert ghost not in json.dumps(doc)
    # A short entry would match unrelated tool names; the read-only tools are built in elsewhere.
    assert all(
        len(str(entry)) > 4 or "_" in str(entry) or "-" in str(entry)
        for entry in doc["retry_breaker"]["ignore_tools"]
    )
    assert not {"read", "glob", "grep", "ls"} & {str(entry).lower() for entry in doc["retry_breaker"]["ignore_tools"]}
    # The legacy key is kept only to derive the alert threshold.
    assert doc["retry_breaker"]["alert_at_attempt"] == doc["retry_breaker"]["max_same_cause_retries"] + 1


def _outcome(**overrides: Any) -> RecordOutcomeRequest:
    base: dict[str, Any] = {
        "client": "codex",
        "session_key": "codex:s-outcome",
        "status": OutcomeStatus.SUCCESS,
        "summary": "演示回执",
        "checks": [],
    }
    base.update(overrides)
    return RecordOutcomeRequest(**base)


def test_the_outcome_invariants_hold_even_with_the_gate_switched_off(tmp_path: Path):
    rt = _runtime(tmp_path)
    rule = rt.activation.register_rule(CreateRuleRequest(title="演示规则", triggers=["演示"]))
    applied = [
        OutcomeCheck(name="核对", result=CheckResult.PASS, kind=VerificationKind.STATIC, rule_id=rule.rule_id)
    ]
    # Positive control: with the gate on, an applied rule needs a check that carries evidence.
    with pytest.raises(OutcomeGateError, match="non-empty evidence"):
        rt.receipts.validate_outcome_request(_outcome(checks=applied, applied_rule_ids=[rule.rule_id]))

    rt.policies.update_policy("hard_gates", {"enabled": False})

    # The one configurable switch follows the top-level gate...
    rt.receipts.validate_outcome_request(_outcome(checks=applied, applied_rule_ids=[rule.rule_id]))
    # ...the fixed invariants do not.
    real_without_evidence = [OutcomeCheck(name="真实验证", result=CheckResult.PASS, kind=VerificationKind.REAL)]
    with pytest.raises(OutcomeGateError, match="claims real verification pass without evidence"):
        rt.receipts.validate_outcome_request(_outcome(checks=real_without_evidence))
    required_not_passed = [
        OutcomeCheck(name="必填项", result=CheckResult.FAIL, kind=VerificationKind.TEST, required=True, evidence=["失败输出"]),
        OutcomeCheck(name="真实验证", result=CheckResult.PASS, kind=VerificationKind.REAL, required=True, evidence=["命令输出"]),
    ]
    with pytest.raises(OutcomeGateError, match="Cannot mark outcome 'success'"):
        rt.receipts.validate_outcome_request(_outcome(checks=required_not_passed))


def test_the_hook_only_ever_advises_whatever_the_mode_says(tmp_path: Path):
    override = tmp_path / "home-profile"
    (override / "policies").mkdir(parents=True)
    # `mode` is a read-only key of the policy file: a label of the fixed fail-open
    # behaviour, not a switch. Nothing it can say turns the observation into a block.
    (override / "policies" / "hard_gates.yaml").write_text(
        "policy_id: hard_gates\nretry_breaker:\n  mode: enforce\n", encoding="utf-8"
    )
    rt = _runtime(tmp_path, override=override)
    call = {"command": "rm -rf ./build && pytest tests/test_demo.py"}

    # Four calls of one command inside one turn: the third is the first the breaker reports.
    outputs = [_pre_tool(rt, "Bash", call) for _ in range(4)]

    assert all("hookSpecificOutput" in out for out in outputs)
    for out in outputs:
        assert set(out) <= {"continue", "hookSpecificOutput"}
        assert out.get("continue", True) is True
        assert set(out["hookSpecificOutput"]) == {"hookEventName", "additionalContext"}
    assert "高危观察" in outputs[0]["hookSpecificOutput"]["additionalContext"]
    assert "死循环保护" in outputs[2]["hookSpecificOutput"]["additionalContext"]


# ---------------------------------------------------------------- 5. retro advice


def _retro(kind: SignalKind, summary: str, **fields: Any) -> Any:
    from ai_flywheel.models import RetroItem

    return RetroItem(retro_id="r-demo", session_key="codex:s-retro", client="codex", kind=kind, severity="warning", summary=summary, **fields)


def test_an_ordinary_summary_with_evidence_words_is_only_a_prompt_to_look(tmp_path: Path):
    from ai_flywheel.core.retro_advisory import advise_retro_item

    clue = _retro(SignalKind.CUSTOM, "请列出证据字段名供参考")

    advice = advise_retro_item(clue)

    assert (advice["verdict"], advice["recommended_action"]) == ("review", "resolved")
    assert "人工核对" in advice["verdict_label"] and "高价值" not in advice["verdict_label"]
    assert advice["matched_preference"] == ""


def test_a_recurrence_is_graded_by_its_evidence_fields(tmp_path: Path):
    from ai_flywheel.core.retro_advisory import advise_retro_item

    bare = advise_retro_item(_retro(SignalKind.RULE_RECURRENCE, "同一个坑又踩了一次"))
    assert (bare["verdict"], bare["verdict_label"]) == ("review", "建议核对证据")

    by_rule = advise_retro_item(_retro(SignalKind.RULE_RECURRENCE, "同一个坑又踩了一次", rule_id="rule-demo"))
    assert (by_rule["verdict"], by_rule["recommended_action"]) == ("keep", "promote")

    by_detail = advise_retro_item(
        _retro(SignalKind.RULE_RECURRENCE, "同一个坑又踩了一次", detail={"outcome_id": "out-demo", "evidence": ["命令输出"]})
    )
    assert by_detail["verdict"] == "keep"


def test_the_policy_resource_names_what_reads_each_policy(tmp_path: Path):
    import asyncio

    rt = _runtime(tmp_path)
    mcp = build_mcp_server(rt)

    resources = asyncio.run(mcp.list_resources())
    listed = {str(resource.uri) for resource in resources}
    assert "flywheel://policies/active" in listed
    uri = next(resource.uri for resource in resources if str(resource.uri) == "flywheel://policies/active")
    content = next(iter(asyncio.run(mcp.read_resource(uri))))
    shown = json.loads(content.content)

    assert set(shown) == set(rt.policies.list_policies())
    for pid, doc in shown.items():
        assert doc["_runtime_consumers"], pid
        assert all("::" in consumer for consumer in doc["_runtime_consumers"])
    assert "core/receipts.py::validate_outcome_request" in shown["hard_gates"]["_runtime_consumers"]


# ---------------------------------------------------------------- 6. review and promotion evidence


def test_the_review_prompt_states_where_the_precedents_come_from_and_asks_for_evidence():
    sessions = [
        (
            SessionRecord(session_key="codex:s-p02", client="codex", session_id="s-p02", title="演示会话"),
            "用户：排查缓存。助手：先核对了失效键。",
        )
    ]
    offered = [
        {
            "rule_id": "rule-demo",
            "title": "缓存失效键必须核对",
            "checklist": ["核对失效键"],
            "forbidden_routes": ["跳过失效键核对"],
            "session_keys": ["codex:s-p02"],
        }
    ]

    prompt = _build_p02_prompt(sessions, [], None, "daily", preflight_rules=offered)

    assert "this batch's preflight receipts recorded for these sessions" in prompt
    # The checks are what the sessions were shown, at the version they saw. The note no
    # longer hedges about a rule text that "may differ": P02 offers only a matching version.
    assert "exactly the ones its listed sessions were given" in prompt
    assert "judge each listed session against those and nothing else" in prompt
    assert "may differ from the version the session actually saw" not in prompt
    assert "unknown rule version" not in prompt
    assert "quote the session evidence" in prompt
    assert "when the evidence is insufficient" in prompt and "not_applicable" in prompt
    # The claim that could not be backed: the rule text is not what the session was shown.
    assert "injected into these sessions before they ran" not in prompt

    # The shown checks and forbidden routes are carried as given: a shorter list would have
    # the reviewer judge a check the session never saw.
    shown = [
        {
            "rule_id": "rule-demo",
            "title": "缓存失效键必须核对",
            "checklist": ["核对失效键", "核对过期时间"],
            "forbidden_routes": ["跳过失效键核对"],
            "session_keys": ["codex:s-p02"],
        }
    ]
    payload = json.loads(_build_p02_prompt(sessions, [], None, "daily", preflight_rules=shown).rsplit("\n\n", 1)[1])
    assert payload["preflight_rules"] == shown


def test_the_rule_version_follows_what_a_session_is_told():
    base = RuleRecord(
        rule_id="rule-version-demo",
        title="缓存失效键必须核对",
        triggers=["缓存"],
        checklist=["核对失效键"],
        forbidden_routes=["跳过失效键核对"],
    )
    untouched = base.model_copy(
        update={
            "hit_count": 9,
            "natural_pass_count": 3,
            "version": 7,
            "triggers": ["别的触发词"],
            "projects": ["别的项目"],
            "status": RuleStatus.VERIFIED_ACTIVE,
        }
    )

    # Counters, the integer version, the triggers and the status are not what a session is told.
    assert rule_content_version(base) == rule_content_version(untouched)
    assert len(rule_content_version(base)) == 12
    for change in ({"title": "别的标题"}, {"checklist": ["核对失效键", "核对过期时间"]}, {"forbidden_routes": []}):
        assert rule_content_version(base.model_copy(update=change)) != rule_content_version(base)
    # The same record read as plain JSON gives the same fingerprint.
    assert rule_content_version(base.model_dump(mode="json")) == rule_content_version(base)


def _settle(
    rt: FlywheelRuntime,
    evaluations: list[dict[str, Any]],
    *,
    rule: RuleRecord | None = None,
    versions: str | dict[str, str] = "current",
    sessions: tuple[str, ...] = ("codex:s-settle",),
) -> list[dict[str, Any]]:
    """Settle verdicts the way P04 does: `versions` is the version map P02 handed over.

    ``"current"`` records the rule's version for every offered session; ``"missing"``
    leaves the map out, as a payload written before versions were recorded does.
    """
    rule = rule or rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-settle-demo", title="演示规则", triggers=["演示"], checklist=["核对失效键"])
    )
    offered = list(sessions)
    payload: dict[str, Any] = {
        "preflight_rule_ids": [rule.rule_id],
        "preflight_rule_sessions": {rule.rule_id: offered},
        "rule_evaluations": evaluations,
    }
    if versions == "current":
        payload["preflight_rule_versions"] = {rule.rule_id: dict.fromkeys(offered, rule_content_version(rule))}
    elif versions != "missing":
        payload["preflight_rule_versions"] = {rule.rule_id: dict(versions)}
    run = WorkflowRunRecord(run_id="run-settle-demo", admitted_sessions=offered)
    return rt.orchestrator._settle_rule_evaluations(run, payload, set())


def _rule_state(rt: FlywheelRuntime, rule_id: str) -> tuple[RuleStatus, int, int, int]:
    rule = rt.db.get_rule(rule_id)
    return (rule.status, rule.recurrence_count, rule.natural_pass_count, rule.hit_count)


def test_p04_downgrades_a_rule_only_on_a_violation_that_carries_evidence(tmp_path: Path):
    rt = _runtime(tmp_path)
    base = {"rule_id": "rule-settle-demo", "session_key": "codex:s-settle"}
    rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-settle-demo", title="演示规则", triggers=["演示"], checklist=["核对失效键"])
    )

    for evidence in ("", "   "):
        effects = _settle(rt, [{**base, "verdict": "violated", "evidence": evidence}])
        rule = rt.db.get_rule("rule-settle-demo")
        assert effects == [{"rule_id": "rule-settle-demo", "action": "skipped_violation_without_evidence"}]
        assert (rule.status, rule.recurrence_count, rule.natural_pass_count) == (RuleStatus.UNVERIFIED_ACTIVE, 0, 0)

    audit = rt.db.list_audit_events(entity_type="rule", entity_id="rule-settle-demo")
    assert [event["event_type"] for event in audit] == ["rule_p02_violation_without_evidence"] * 2

    # Positive control: the same verdict with evidence still downgrades the rule.
    _settle(rt, [{**base, "verdict": "violated", "evidence": "会话跳过了失效键核对"}])
    rule = rt.db.get_rule("rule-settle-demo")
    assert (rule.status, rule.recurrence_count) == (RuleStatus.NEEDS_REVISION, 1)


def test_an_unevidenced_violation_never_blocks_a_verdict_with_evidence(tmp_path: Path):
    rt = _runtime(tmp_path)
    rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-settle-demo", title="演示规则", triggers=["演示"], checklist=["核对失效键"])
    )
    rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-settle-two", title="第二条演示规则", triggers=["演示"], checklist=["核对索引"])
    )
    sessions = ("codex:s-claim", "codex:s-proof")

    # One session's verdict is an empty claim; the other's is a pass with evidence.
    effects = _settle(
        rt,
        [
            {"rule_id": "rule-settle-demo", "session_key": "codex:s-claim", "verdict": "violated", "evidence": ""},
            {
                "rule_id": "rule-settle-demo",
                "session_key": "codex:s-proof",
                "verdict": "passed",
                "evidence": "会话先核对了失效键，再改了配置",
            },
        ],
        rule=rt.db.get_rule("rule-settle-demo"),
        sessions=sessions,
    )
    # The claim is set aside on its own and named; it no longer ends the rule's settlement early.
    assert effects == [
        {"rule_id": "rule-settle-demo", "action": "skipped_violation_without_evidence"},
        {
            "rule_id": "rule-settle-demo",
            "action": "promoted",
            "from": "unverified_active",
            "to": "verified_active",
            "session_key": "codex:s-proof",
        },
    ]
    assert _rule_state(rt, "rule-settle-demo") == (RuleStatus.VERIFIED_ACTIVE, 0, 1, 0)
    audit = rt.db.list_audit_events(entity_type="rule", entity_id="rule-settle-demo")
    assert [event["event_type"] for event in audit] == ["rule_p02_review_pass", "rule_p02_violation_without_evidence"]
    assert audit[1]["payload"]["session_keys"] == ["codex:s-claim"]
    assert audit[0]["payload"]["session_key"] == "codex:s-proof"

    # The same with a violation that carries evidence from the other session: it downgrades.
    effects = _settle(
        rt,
        [
            {"rule_id": "rule-settle-two", "session_key": "codex:s-claim", "verdict": "violated", "evidence": "  "},
            {"rule_id": "rule-settle-two", "session_key": "codex:s-proof", "verdict": "violated", "evidence": "会话跳过了索引核对"},
        ],
        rule=rt.db.get_rule("rule-settle-two"),
        sessions=sessions,
    )
    assert effects == [
        {"rule_id": "rule-settle-two", "action": "skipped_violation_without_evidence"},
        {
            "rule_id": "rule-settle-two",
            "action": "downgraded_on_violation",
            "from": "unverified_active",
            "to": "needs_revision",
            "session_key": "codex:s-proof",
        },
    ]
    assert _rule_state(rt, "rule-settle-two") == (RuleStatus.NEEDS_REVISION, 1, 0, 0)


def test_a_verdict_without_a_recorded_version_changes_nothing(tmp_path: Path):
    rt = _runtime(tmp_path)
    rule = rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-settle-demo", title="演示规则", triggers=["演示"], checklist=["核对失效键"])
    )
    verdicts = [
        {"rule_id": rule.rule_id, "session_key": "codex:s-settle", "verdict": "violated", "evidence": "会话跳过了失效键核对"},
        {"rule_id": rule.rule_id, "session_key": "codex:s-settle", "verdict": "passed", "evidence": "会话核对了失效键"},
    ]

    # A payload with no version map at all, and one whose map names no version for the session.
    for versions in ("missing", {}):
        effects = _settle(rt, verdicts, rule=rule, versions=versions)
        assert effects == [{"rule_id": rule.rule_id, "action": "skipped_version_unknown"}], versions
        assert _rule_state(rt, rule.rule_id) == (RuleStatus.UNVERIFIED_ACTIVE, 0, 0, 0)

    audit = rt.db.list_audit_events(entity_type="rule", entity_id=rule.rule_id)
    assert [event["event_type"] for event in audit] == ["rule_p02_rule_version_unknown"] * 2
    assert audit[0]["payload"] == {
        "run_id": "run-settle-demo",
        "session_keys": ["codex:s-settle"],
        "current_version": rule_content_version(rule),
    }


def test_a_rule_revised_after_the_review_is_left_alone(tmp_path: Path):
    rt = _runtime(tmp_path)
    rule = rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-settle-demo", title="演示规则", triggers=["演示"], checklist=["核对失效键"])
    )
    reviewed_version = rule_content_version(rule)

    # The rule is revised while the batch waits for approval.
    rt.activation.register_rule(
        CreateRuleRequest(
            rule_id=rule.rule_id,
            title="演示规则（修订）",
            triggers=["演示"],
            checklist=["核对失效键", "核对后再改配置"],
            forbidden_routes=["直接改配置"],
        )
    )
    revised = rt.db.get_rule(rule.rule_id)
    assert rule_content_version(revised) != reviewed_version

    effects = _settle(
        rt,
        [
            {"rule_id": rule.rule_id, "session_key": "codex:s-settle", "verdict": "violated", "evidence": "会话直接改了配置"},
            {"rule_id": rule.rule_id, "session_key": "codex:s-settle", "verdict": "passed", "evidence": "会话核对了失效键"},
        ],
        rule=revised,
        versions={"codex:s-settle": reviewed_version},
    )

    # The verdicts were reached on the old text: the revised rule keeps its state.
    assert effects == [{"rule_id": rule.rule_id, "action": "skipped_version_mismatch"}]
    assert _rule_state(rt, rule.rule_id) == (RuleStatus.UNVERIFIED_ACTIVE, 0, 0, 0)
    (audit,) = rt.db.list_audit_events(entity_type="rule", entity_id=rule.rule_id)
    assert audit["event_type"] == "rule_p02_rule_version_mismatch"
    assert audit["payload"] == {
        "run_id": "run-settle-demo",
        "session_keys": ["codex:s-settle"],
        "current_version": rule_content_version(revised),
        "recorded_versions": {"codex:s-settle": reviewed_version},
    }


def test_a_verdict_of_unknown_version_is_set_aside_and_the_valid_one_still_settles(tmp_path: Path):
    rt = _runtime(tmp_path)
    rule = rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-settle-demo", title="演示规则", triggers=["演示"], checklist=["核对失效键"])
    )
    sessions = ("codex:s-unknown", "codex:s-settle")

    effects = _settle(
        rt,
        [
            {"rule_id": rule.rule_id, "session_key": "codex:s-unknown", "verdict": "violated", "evidence": "会话跳过了失效键核对"},
            {"rule_id": rule.rule_id, "session_key": "codex:s-settle", "verdict": "passed", "evidence": "会话核对了失效键"},
        ],
        rule=rule,
        versions={"codex:s-settle": rule_content_version(rule)},
        sessions=sessions,
    )

    assert [effect["action"] for effect in effects] == ["skipped_version_unknown", "promoted"]
    assert effects[1]["session_key"] == "codex:s-settle"
    assert _rule_state(rt, rule.rule_id) == (RuleStatus.VERIFIED_ACTIVE, 0, 1, 0)


def _preflight() -> PreflightRequest:
    return PreflightRequest(task="排查缓存失效", project="demo", client="codex", session_id="s-shown", turn_id="t-1")


def test_the_receipt_records_what_a_session_was_shown_and_p02_offers_exactly_that(tmp_path: Path):
    rt = _runtime(tmp_path)
    rule = rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-shown-demo",
            title="缓存失效键必须核对",
            triggers=["缓存"],
            checklist=["核对失效键", "核对过期时间", "核对命中率", "第四条检查不会展示"],
            forbidden_routes=["跳过失效键核对", "直接重启", "第三条路线不会展示"],
        )
    )

    response = rt.activation.preflight_activate(_preflight())

    # The compact context spells out three checks and two forbidden routes...
    assert "  必查: 核对失效键 | 核对过期时间 | 核对命中率" in response.compact_context
    assert "第四条检查不会展示" not in response.compact_context
    assert "  禁用路线: 跳过失效键核对 | 直接重启" in response.compact_context
    assert "第三条路线不会展示" not in response.compact_context
    # ...and the receipt records exactly that, with the version of the rule it was shown at.
    shown = rt.db.list_session_shown_rules(["codex:s-shown"])
    assert shown["codex:s-shown"]["rule-shown-demo"] == {
        "rule_version": rule_content_version(rule),
        "shown_checks": ["核对失效键", "核对过期时间", "核对命中率"],
        "shown_forbidden_routes": ["跳过失效键核对", "直接重启"],
        "receipt_id": response.receipt_id,
        "created_at": shown["codex:s-shown"]["rule-shown-demo"]["created_at"],
    }
    receipt = rt.db.list_session_preflight_history("codex:s-shown")[0]

    admitted = [(SessionRecord(session_key="codex:s-shown", client="codex", session_id="s-shown", title="演示会话"), "对话")]

    offered, versions = rt.orchestrator._offered_preflight_rules(admitted)

    # P02 passes the shown checks and the version through, as the receipts recorded them.
    assert offered == [
        {
            "rule_id": "rule-shown-demo",
            "title": "缓存失效键必须核对",
            "checklist": ["核对失效键", "核对过期时间", "核对命中率"],
            "forbidden_routes": ["跳过失效键核对", "直接重启"],
            "session_keys": ["codex:s-shown"],
        }
    ]
    assert versions == {"rule-shown-demo": {"codex:s-shown": rule_content_version(rule)}}
    prompt_payload = json.loads(
        _build_p02_prompt(admitted, [], None, "daily", preflight_rules=offered).rsplit("\n\n", 1)[1]
    )
    assert prompt_payload["preflight_rules"] == offered
    assert "第四条检查不会展示" not in json.dumps(prompt_payload, ensure_ascii=False)

    # A receipt that matched the rule but recorded no version is never offered: it cannot
    # say what the session saw. The older reader still reports the match.
    rt.db.save_preflight_receipt(
        receipt_id="pf-before-versions",
        receipt_hash="h",
        client="codex",
        session_id="s-before-versions",
        turn_id="t-1",
        project="demo",
        task_fingerprint="fp",
        anti_laziness_mode="baseline",
        matched_rule_ids=[rule.rule_id],
        payload={"matched_rule_ids": [rule.rule_id]},
    )
    assert rt.db.list_session_shown_rules(["codex:s-before-versions"]) == {}
    assert rt.db.list_preflight_matched_rule_ids(["codex:s-before-versions"]) == {"codex:s-before-versions": [rule.rule_id]}
    legacy = [(SessionRecord(session_key="codex:s-before-versions", client="codex", session_id="s-before-versions"), "对话")]
    assert rt.orchestrator._offered_preflight_rules(legacy) == ([], {})
    # A verdict that arrives for it anyway settles nothing.
    effects = _settle(
        rt,
        [{"rule_id": rule.rule_id, "session_key": "codex:s-before-versions", "verdict": "passed", "evidence": "会话核对了失效键"}],
        rule=rule,
        versions="missing",
        sessions=("codex:s-before-versions",),
    )
    assert effects == [{"rule_id": rule.rule_id, "action": "skipped_version_unknown"}]
    assert _rule_state(rt, rule.rule_id)[0] is RuleStatus.UNVERIFIED_ACTIVE
    assert receipt["receipt_id"] == response.receipt_id


def test_a_session_that_saw_a_superseded_version_is_not_offered(tmp_path: Path):
    rt = _runtime(tmp_path)
    rule = rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-shown-demo",
            title="缓存失效键必须核对",
            triggers=["缓存"],
            checklist=["核对失效键", "核对过期时间", "核对命中率"],
            forbidden_routes=["跳过失效键核对", "直接重启"],
        )
    )
    first_version = rule_content_version(rule)
    rt.activation.preflight_activate(_preflight())

    # The rule is revised, and a second session is shown the new text.
    rt.activation.register_rule(
        CreateRuleRequest(
            rule_id=rule.rule_id,
            title="缓存失效键必须逐个核对",
            triggers=["缓存"],
            checklist=["逐个核对失效键", "核对过期时间", "核对命中率"],
            forbidden_routes=["跳过失效键核对", "直接重启"],
        )
    )
    revised = rt.db.get_rule(rule.rule_id)
    second = rt.activation.preflight_activate(
        _preflight().model_copy(update={"session_id": "s-shown-2", "turn_id": "t-1"})
    )
    assert "必查: 逐个核对失效键" in second.compact_context

    sessions = [
        (SessionRecord(session_key="codex:s-shown", client="codex", session_id="s-shown"), "对话"),
        (SessionRecord(session_key="codex:s-shown-2", client="codex", session_id="s-shown-2"), "对话"),
    ]
    offered, versions = rt.orchestrator._offered_preflight_rules(sessions)

    # A verdict on the superseded text would say nothing about the rule in force: only the
    # session that saw the current version is offered, with the checks it was given.
    assert [(entry["rule_id"], entry["session_keys"]) for entry in offered] == [("rule-shown-demo", ["codex:s-shown-2"])]
    assert (offered[0]["title"], offered[0]["checklist"]) == (
        "缓存失效键必须逐个核对",
        ["逐个核对失效键", "核对过期时间", "核对命中率"],
    )
    assert versions == {"rule-shown-demo": {"codex:s-shown-2": rule_content_version(revised)}}
    assert first_version != rule_content_version(revised)
    assert rt.orchestrator._preflight_rules_for_review(sessions) == offered
    # The first session alone, with nothing current to be judged on, is offered nothing.
    assert rt.orchestrator._offered_preflight_rules(sessions[:1]) == ([], {})


def test_a_manual_edit_of_a_rule_record_changes_its_version_without_the_counter(tmp_path: Path):
    rt = _runtime(tmp_path)
    rule = rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-edited-demo", title="缓存失效键必须核对", triggers=["缓存"], checklist=["核对失效键"])
    )
    rt.activation.preflight_activate(_preflight())
    before = rule_content_version(rule)

    # Written straight to the store: the integer version is not bumped, the text is new.
    stored = rt.db.get_rule(rule.rule_id)
    stored.title = "缓存失效键必须逐个核对"
    rt.db.upsert_rule(stored)
    edited = rt.db.get_rule(rule.rule_id)
    assert edited.version == 1 and rule_content_version(edited) != before

    admitted = [(SessionRecord(session_key="codex:s-shown", client="codex", session_id="s-shown"), "对话")]

    # The session saw the earlier text, whatever the counter says: it is not offered.
    assert rt.orchestrator._offered_preflight_rules(admitted) == ([], {})


def test_normalize_rule_payload_never_fills_a_slogan_check():
    item = PlannedWrite(
        target_kind="flywheel_rule",
        relative_path=None,
        action="register_rule",
        title="批处理合同前先检查类型字段",
        summary="避免因缺少类型检查导致批量任务异常",
        rule_payload={"title": "批处理合同前先检查类型字段", "triggers": ["批处理", "类型检查"]},
        source_session_keys=["codex:s-plan"],
    )

    normalized = normalize_rule_payload(item)

    # Neither the plan item's summary nor a generic sentence becomes a check.
    assert normalized["checklist"] == []
    # Aliases that state something are still mapped.
    aliased = normalize_rule_payload(
        item.model_copy(
            update={
                "rule_payload": {
                    "scope": "文档批处理场景执行前检查",
                    "requirement": "先核对目标类型再执行",
                }
            }
        )
    )
    assert any("适用范围：" in check for check in aliased["checklist"])
    assert "先核对目标类型再执行" in aliased["checklist"]


def _pending_clue(rt: FlywheelRuntime) -> dict[str, Any]:
    """A clue nobody has looked into yet, moved into the observation pool the way the portal moves it."""
    item, _ = rt.receipts.report_signal(
        ReportSignalRequest(client="codex", session_id="s-clue", kind=SignalKind.CUSTOM, severity="warning", summary="演示线索")
    )
    return rt.governance.promote_retro_items([item.retro_id])["observation"]


def _manual_promotions(rt: FlywheelRuntime) -> list[dict[str, Any]]:
    return [event for event in rt.db.list_audit_events(limit=1000) if event["event_type"] == "manual_promoted"]


def test_promoting_an_observation_that_is_not_concrete_is_refused_and_creates_no_rule(tmp_path: Path):
    rt = _runtime(tmp_path)
    pending = _pending_clue(rt)
    assert "根因待查" in pending["truth"] and "根因待查" in pending["thinking_root_cause"]

    with pytest.raises(ObservationPromotionError) as refused:
        rt.activation.promote_observation(pending["obs_id"])

    # Nothing was created. The observation is where it was, no rule exists, and the refusal
    # names what the observation still lacks.
    assert refused.value.missing_fields == ["truth", "thinking_root_cause"]
    assert refused.value.code == "observation_not_promotable"
    assert "缺少" in str(refused.value) and "根因待查" in str(refused.value)
    assert rt.db.get_mistake_observation(pending["obs_id"])["status"] == "observing"
    assert rt.db.list_rules() == []
    assert _manual_promotions(rt) == []

    def observation(root_cause_key: str, truth: str, cause: str) -> dict[str, Any]:
        created, _ = rt.db.upsert_mistake_observation(
            root_cause_key=root_cause_key,
            title="演示观察错题",
            severity_grade="red_silent",
            truth=truth,
            thinking_root_cause=cause,
        )
        return created

    # An observation an older build filled with a slogan: the same refusal.
    legacy = observation(
        "legacy-slogan", "执行前核对前置条件并真实验证", "跳过前置核查直接盲改"
    )
    with pytest.raises(ObservationPromotionError) as slogan:
        rt.activation.promote_observation(legacy["obs_id"])
    assert slogan.value.missing_fields == ["truth", "thinking_root_cause"]

    # Each one missing on its own is named on its own.
    cause_pending = observation("cause-pending", "执行前真实验证 /health 接口返回 200", "根因待查：线索尚未定位")
    with pytest.raises(ObservationPromotionError) as no_cause:
        rt.activation.promote_observation(cause_pending["obs_id"])
    assert no_cause.value.missing_fields == ["thinking_root_cause"]

    check_generic = observation("check-generic", "执行前真实验证", "把写入成功当成注入成功")
    with pytest.raises(ObservationPromotionError) as no_check:
        rt.activation.promote_observation(check_generic["obs_id"])
    assert no_check.value.missing_fields == ["truth"]

    no_truth = observation("no-truth", "", "把写入成功当成注入成功")
    with pytest.raises(ObservationPromotionError) as empty:
        rt.activation.promote_observation(no_truth["obs_id"])
    assert empty.value.missing_fields == ["truth"]

    assert rt.db.list_rules() == []
    assert _manual_promotions(rt) == []
    assert {
        rt.db.get_mistake_observation(item["obs_id"])["status"]
        for item in (legacy, cause_pending, check_generic, no_truth)
    } == {"observing"}

    # Positive controls: what an observation really established becomes the rule, in both parts.
    specific, _ = rt.db.upsert_mistake_observation(
        root_cause_key="specific-check",
        title="上线前未实测健康检查接口",
        severity_grade="red_silent",
        truth="执行前真实验证 /health 接口返回 200",
        thinking_root_cause="跳过前置核查直接盲改了健康检查配置",
    )
    _obs, specific_rule = rt.activation.promote_observation(specific["obs_id"])
    assert specific_rule.checklist == ["执行前真实验证 /health 接口返回 200"]
    assert specific_rule.forbidden_routes == ["跳过前置核查直接盲改了健康检查配置"]

    concrete, _ = rt.db.upsert_mistake_observation(
        root_cause_key="concrete-check",
        title="回执写入前未确认注入",
        severity_grade="red_silent",
        truth="回执写入前确认已注入上下文",
        thinking_root_cause="把写入成功当成注入成功",
    )
    updated, concrete_rule = rt.activation.promote_observation(concrete["obs_id"])
    assert concrete_rule.checklist == ["回执写入前确认已注入上下文"]
    assert concrete_rule.forbidden_routes == ["把写入成功当成注入成功"]
    assert concrete_rule.status is RuleStatus.UNVERIFIED_ACTIVE
    assert updated["status"] == "promoted"
    audits = _manual_promotions(rt)
    assert len(audits) == 2
    audit = audits[0]
    assert audit["entity_id"] == concrete["obs_id"]
    # The ledger no longer has to report a missing check: a rule without one cannot exist.
    assert set(audit["payload"]) == {"rule_id", "check_count", "forbidden_route_count"}
    assert (audit["payload"]["check_count"], audit["payload"]["forbidden_route_count"]) == (1, 1)
    assert len(rt.db.list_rules()) == 2


def test_the_promotion_route_answers_422_with_the_missing_fields_and_changes_nothing(tmp_path: Path):
    rt = _runtime(tmp_path)
    pending = _pending_clue(rt)
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        resp = client.post(f"/api/site/observations/{pending['obs_id']}/promote")
        missing = client.post("/api/site/observations/obs-does-not-exist/promote")

    assert resp.status_code == 422
    body = resp.json()
    assert set(body) == {"detail", "code", "missing_fields"}
    # `detail` is a plain string: it is what the console's error helper shows.
    assert isinstance(body["detail"], str) and "缺少" in body["detail"]
    assert (body["code"], body["missing_fields"]) == (
        "observation_not_promotable",
        ["truth", "thinking_root_cause"],
    )
    assert rt.db.get_mistake_observation(pending["obs_id"])["status"] == "observing"
    assert rt.db.list_rules() == []
    assert _manual_promotions(rt) == []
    # An observation that does not exist is still "not found", not "not promotable".
    assert missing.status_code == 404


def test_a_filler_sentence_is_dropped_but_a_check_that_adds_something_is_kept():
    from ai_flywheel.adapters.runners.contracts import concrete_check_items, is_pending_root_cause

    assert concrete_check_items(
        ["- 执行前真实验证。", "", "根因待查：暂无已验证的做法", "核对 /health 返回 200", "核对 /health 返回 200"]
    ) == ["核对 /health 返回 200"]
    assert concrete_check_items(None) == []
    assert concrete_check_items("跳过前置核查直接盲改；") == []
    assert is_pending_root_cause("根因待查：线索尚未定位") and not is_pending_root_cause(None)


def test_the_core_card_shows_a_missing_check_as_missing(tmp_path: Path):
    rt = _runtime(tmp_path)
    rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-no-check", title="没有检查项的演示规则", triggers=["演示"], checklist=[])
    )
    rt.db.record_skill_usage(["demo-skill"], status="success")

    card = render_core_card(rt.db)

    assert "缺检查项，查看规则详情" in card
    assert "执行前真实验证" not in card
    assert "成功回执" in card and "实测通过" not in card


# ---------------------------------------------------------------- 7. what things are called


def test_a_settled_queue_item_is_not_called_sedimented(tmp_path: Path):
    rt = _runtime(tmp_path)

    stored = {item.code: item for item in rt.db.list_dicts(dict_type="queue_status")}
    assert stored["processed"].label_zh == "已回顾结算"
    assert "沉淀" not in stored["processed"].label_zh
    seeded = {item["code"]: item for item in BUILTIN_DICT_SEEDS if item["dict_type"] == "queue_status"}
    assert seeded["processed"]["label_zh"] == "已回顾结算"


def test_the_demo_seed_files_a_synthetic_receipt_that_changes_no_rule(tmp_path: Path):
    rt = FlywheelRuntime(FlywheelConfig(base_dir=tmp_path))
    shutil.copytree(PROFILE, tmp_path / "profile")

    seeded = seed_demo_data(rt.cfg, rt.db, rt.activation, rt.receipts)

    assert seeded["seeded"] == 1
    (outcome,) = rt.db.list_outcomes()
    assert outcome.origin is OutcomeOrigin.SYNTHETIC
    assert all(check.kind is not VerificationKind.REAL for check in outcome.checks)
    # The demo rule stays unverified: a synthetic receipt is not natural acceptance.
    assert rt.db.get_rule("rule-real-verify-first").status is RuleStatus.UNVERIFIED_ACTIVE
    (run,) = rt.db.list_workflow_runs()
    assert "自动晋升" not in run.digest_markdown
    assert "保持 `unverified_active`" in run.digest_markdown
    for node in run.nodes:
        assert node.summary.startswith("演示数据："), node.node_id


def test_the_planner_separates_a_typed_page_from_a_generic_note():
    def prompt(candidates: RoutingCandidates | None) -> str:
        return _build_p03_prompt(
            {"findings": [], "eligible_promotions": [], "repeated_workflows": []},
            [],
            [],
            5,
            "lessons/",
            "daily",
            routing_candidates=candidates,
        )

    plain = prompt(None)
    assert "Only a generic note with no page type of its own carries frontmatter" in plain
    assert "## 适用前提与失效条件" in plain and "## 分歧与反例" in plain
    assert "MUST NOT append the generic note sections" in plain
    for typed in ("an incident page", "a T5 practice card", "a T5b lite card"):
        assert typed in plain

    ledger = RoutingCandidates(
        page_types=["project-practice-note", "incident"],
        incident=IncidentRouting(directory="wiki-incidents", writable=True),
    )
    with_ledger = prompt(ledger)
    incident = with_ledger[with_ledger.index("INCIDENT PAGES:") : with_ledger.index("DOCUMENT DEPTH:")]
    assert "do not append the generic note sections" in incident
    assert "These five sections are the whole body" in incident


def test_the_public_policies_are_the_unified_three_plus_four_backbone():
    anti = yaml.safe_load((PROFILE / "policies" / "anti_laziness.yaml").read_text(encoding="utf-8"))
    prefs = yaml.safe_load((PROFILE / "policies" / "user_preferences.yaml").read_text(encoding="utf-8"))

    assert anti["version"] == "2.0.0"
    assert len(anti["baseline"]["rules"]) == 3 and len(anti["execution"]["rules"]) == 4
    keywords = anti["execution"]["trigger_keywords"]
    assert len(keywords) == 22 and len(set(keywords)) == 22
    assert {"沉淀", "构建", "压测", "导入"} <= set(keywords)

    assert prefs["version"] == "2.0.0"
    assert set(prefs) == {"policy_id", "name", "version", "enabled", "description", "address_as", "expression_style", "thinking_framework", "non_negotiables"}
    assert prefs["address_as"] == "Developer"
    assert (len(prefs["expression_style"]), len(prefs["thinking_framework"]), len(prefs["non_negotiables"])) == (2, 2, 3)


def test_the_loop_contract_left_the_policy_directory():
    assert not (PROFILE / "policies" / "loop_contract.yaml").exists()
    assert sorted(path.name for path in (PROFILE / "policies").glob("*.yaml")) == [
        "anti_laziness.yaml",
        "hard_gates.yaml",
        "user_preferences.yaml",
    ]
    methodology = (REPO_ROOT / "docs" / "methodology.md").read_text(encoding="utf-8")
    assert "不是运行时策略" in methodology
    for concept in ("回顾", "复盘", "沉淀", "优化", "迭代"):
        assert concept in methodology


def test_a_policy_directory_file_without_a_runtime_consumer_is_visible_as_such(tmp_path: Path):
    rt = _runtime(tmp_path)

    consumers = {pid: rt.policies.runtime_consumers(pid) for pid in rt.policies.list_policies()}

    assert all(consumers.values()), consumers
    assert rt.policies.runtime_consumers("loop_contract") == []


# ---- Codex xhigh re-review counterexample regression guards (B1/M1/M2/M7/M11)


def test_public_exports_ignore_custom_default_dir_host_port_and_malformed_timestamps(tmp_path: Path):
    from ai_flywheel.config import KnowledgeSinkConfig, ProfileConfig, ServerConfig
    from ai_flywheel.core.publication import _timestamp

    # Point profile.default_dir directly at a private directory AND set a custom private host/port.
    private_dir = _private_override(tmp_path)
    private_host = "audit-private-host.invalid"
    private_port = 49185
    cfg = FlywheelConfig(
        server=ServerConfig(host=private_host, port=private_port, data_dir=str(tmp_path / "data")),
        profile=ProfileConfig(default_dir=str(private_dir), override_dir=str(private_dir)),
        knowledge_sink=KnowledgeSinkConfig(root=str(tmp_path / "kb")),
    )
    rt = FlywheelRuntime(cfg)
    # Inject a non-ISO private marker into RuleRecord.created_at directly in SQLite.
    rule = rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-bad-ts",
            title=PRIVATE_RULE,
            triggers=["demo"],
            checklist=["核对接口返回 200"],
        )
    )
    with rt.db.connect() as conn:
        conn.execute("UPDATE rules SET created_at = ? WHERE rule_id = ?", (PRIVATE_SESSION, rule.rule_id))
        conn.commit()

    # Strict ISO-8601 datetime validation: reject arbitrary separators, date-only and invalid tz offsets.
    assert _timestamp("2026-12-07X12:34:56") is None
    assert _timestamp("2026-12-07") is None
    assert _timestamp("2026-12-07T12:34:56+00:60") is None
    assert _timestamp("2026-12-07T12:34:56+24:00") is None
    assert _timestamp("not-a-date") is None
    assert _timestamp("2026-12-07T12:34:56Z") == "2026-12-07T12:34:56+00:00"
    assert _timestamp("2026-12-07T12:34:56+08:00") == "2026-12-07T12:34:56+08:00"

    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        _assert_the_public_pages_carry_no_private_value(rt, client)
        for path in ("/api/v1/overview", "/api/v1/about", "/api/v1/public-snapshot", "/llms.txt"):
            body = client.get(path).text
            assert private_host not in body, f"{private_host} leaked in {path}"
            assert str(private_port) not in body, f"{private_port} leaked in {path}"
        pub_about = client.get("/api/v1/about").json()
        assert pub_about["endpoints"]["portal_url"] == "/"
        assert pub_about["endpoints"]["mcp_http_url"] == "/mcp"
        assert pub_about["endpoints"]["llms_txt_url"] == "/llms.txt"
        assert pub_about["endpoints"]["overview_api_url"] == "/api/v1/overview"
        # Private local About continues exposing the real local instance address.
        site_about = client.get("/api/site/about").json()
        assert site_about["endpoints"]["portal_url"] == f"http://{private_host}:{private_port}"
        assert site_about["endpoints"]["mcp_http_url"] == f"http://{private_host}:{private_port}/mcp"
        snap = client.get("/api/v1/public-snapshot").json()
        assert snap["rules"][0]["created_at"] is None
        assert PRIVATE_SITE not in json.dumps(snap, ensure_ascii=False)
        assert PRIVATE_CUSTOM not in json.dumps(snap, ensure_ascii=False)


def test_blank_pattern_entries_are_rejected_and_ignored_defensively(tmp_path: Path):
    rt = _runtime(tmp_path)
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        for pid, body in (
            ("anti_laziness", {"execution": {"trigger_keywords": [""]}}),
            ("anti_laziness", {"execution": {"trigger_keywords": ["   "]}}),
            ("hard_gates", {"high_risk_patterns": [""]}),
            ("hard_gates", {"high_risk_patterns": ["  "]}),
        ):
            r = client.put(f"/api/site/policies/{pid}", json=body)
            assert r.status_code == 422, (pid, body, r.status_code)
        # Explicit empty list [] remains valid.
        assert client.put("/api/site/policies/anti_laziness", json={"execution": {"trigger_keywords": []}}).status_code == 200
        assert client.put("/api/site/policies/hard_gates", json={"high_risk_patterns": []}).status_code == 200

    # Defensive consumer guard even if a legacy DB/YAML row holds an empty string.
    rt.db.save_policy_override("anti_laziness", {"execution": {"trigger_keywords": [""]}})
    rt.db.save_policy_override("hard_gates", {"high_risk_patterns": [""]})
    rt.policies.invalidate_cache()
    from ai_flywheel.core.hooks import ThinHookProcessor

    assert rt.policies.determine_anti_laziness_mode("hello") == "baseline"
    hook = ThinHookProcessor(rt)
    out = hook.handle(
        "codex",
        {"session_id": "s-def", "turn_id": "t-1", "event": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "echo hi"}},
    )
    assert "高危观察" not in str(out)


def test_reserved_non_policy_file_is_excluded_even_with_policy_id(tmp_path: Path):
    override_dir = tmp_path / "override"
    override_dir.mkdir()
    (override_dir / "project_mappings.yaml").write_text(
        "policy_id: project_mappings\nname: 私有项目映射\nworkspace_project_rules: []\n",
        encoding="utf-8",
    )
    rt = _runtime(tmp_path, override=override_dir)
    assert "project_mappings" not in rt.policies.list_policies()


def test_leaf_override_paths_isolate_sibling_fields_under_execution(tmp_path: Path):
    rt = _runtime(tmp_path)
    doc = rt.policies.update_policy("anti_laziness", {"execution": {"rules": ["自定义执行规矩"]}})
    assert doc["_override_fields"] == ["execution.rules"]
    assert doc["_ui_override_fields"] == ["execution.rules"]
    assert "execution.trigger_keywords" not in doc["_override_fields"]


def test_pending_root_cause_observation_is_blocked_across_p02_p03_and_p04(tmp_path: Path):
    from ai_flywheel.adapters.runners.heuristic import DryRunHeuristicRunner
    from ai_flywheel.core.pipeline.helpers import eligible_promotions

    rt = _runtime(tmp_path)
    obs, _ = rt.db.upsert_mistake_observation(
        root_cause_key="pending-auto-red",
        title="未核验直接提交",
        severity_grade="red_silent",
        truth="提交前核对真实响应 200",
        thinking_root_cause="根因待查：仅发现结果不一致",
    )
    # 1. Excluded from P02/P03 automatic promotion candidates
    assert eligible_promotions(rt.db, []) == []
    # 2. Heuristic P03 planner produces zero rules even if passed the incomplete observation
    runner = DryRunHeuristicRunner()
    plans = runner.plan_writes(
        {"session_findings": [], "eligible_promotions": [obs]},
        existing_rules=[],
        max_write_set=5,
    )
    assert [p for p in plans if p.target_kind == "flywheel_rule"] == []
    # 3. Even if a crafted/model P04 plan attempts to register a rule linked to that observation, P04 blocks it
    from ai_flywheel.core.pipeline.stage_pre_approval import StageTracker

    run = WorkflowRunRecord(run_id="run-p04-block", admitted_sessions=["codex:s-p04-block"])
    run.nodes = [
        NodeExecution(node_id="P02_REVIEW", name="全文审查", actor="reviewer", payload={}),
        NodeExecution(node_id="P04_WRITE_VERIFY", name="受控写入", actor="writer", payload={}),
    ]
    run.planned_writes = [
        PlannedWrite(
            target_kind="flywheel_rule",
            action="register_rule",
            title="避坑规则：未核验直接提交",
            summary="attempted auto promotion",
            approved=True,
            rule_payload={
                "obs_id": obs["obs_id"],
                "root_cause_key": "pending-auto-red",
                "title": "避坑规则：未核验直接提交",
                "triggers": ["提交"],
                "checklist": ["提交前核对真实响应 200"],
                "forbidden_routes": [],
            },
        )
    ]
    rt.db.save_workflow_run(run)
    rt.db.acquire_workflow_lock(run.run_id)
    p04_out = rt.orchestrator._run_p04_write_verify(run, StageTracker("P04_WRITE_VERIFY", 0.0), simulate_fail_node=None)
    assert p04_out.created_rules == []
    assert rt.db.list_rules() == []
    assert rt.db.get_mistake_observation(obs["obs_id"])["status"] == "observing"
    audits = rt.db.list_audit_events(entity_type="mistake_observation", entity_id=obs["obs_id"])
    assert any(e["event_type"] == "p04_promotion_blocked_incomplete" for e in audits)


def test_previously_migrated_legacy_marked_row_is_quarantined_and_cannot_shadow_yaml(tmp_path: Path):
    rt = _runtime(tmp_path)
    # Simulate an older migration build leaving `_legacy_snapshot: true` alongside unconfirmed fields.
    rt.db.save_policy_override("user_preferences", {"_legacy_snapshot": True, "address_as": "StaleOldAddress"})
    rt.policies.invalidate_cache()
    # Even before migration runs, the unconfirmed legacy-marked row must not shadow YAML.
    assert rt.policies.get_policy("user_preferences")["address_as"] == "Developer"

    events = rt.policies.migrate_legacy_overrides()
    assert len(events) == 1
    assert events[0]["event_type"] == "policy_override_migrated"
    assert events[0]["quarantined_fields"] == ["address_as"]
    assert events[0]["quarantined_for_confirmation"] is True
    assert events[0]["kept_fields"] == []
    assert events[0]["previous_snapshot"] == {"_legacy_snapshot": True, "address_as": "StaleOldAddress"}
    assert "user_preferences" not in rt.db.get_policy_overrides()
    assert rt.policies.get_policy("user_preferences")["address_as"] == "Developer"
    # Idempotent: second migration writes nothing.
    assert rt.policies.migrate_legacy_overrides() == []

    # When an audit record explicitly confirmed one field, that field stays while unconfirmed ones quarantine.
    rt.policies.update_policy("user_preferences", {"address_as": "ConfirmedUser"})
    rt.db.save_policy_override(
        "user_preferences",
        {"_legacy_snapshot": True, "address_as": "ConfirmedUser", "non_negotiables": ["StaleRedline"]},
    )
    rt.policies.invalidate_cache()
    events2 = rt.policies.migrate_legacy_overrides()
    assert len(events2) == 1
    assert events2[0]["kept_fields"] == ["address_as"]
    assert events2[0]["quarantined_fields"] == ["non_negotiables"]
    assert rt.db.get_policy_overrides()["user_preferences"] == {"address_as": "ConfirmedUser"}
    assert rt.policies.migrate_legacy_overrides() == []

    # Value-mismatch check: previously confirming `ExplicitlyConfirmed` must NOT bless a different legacy value.
    rt.policies.update_policy("user_preferences", {"address_as": "ExplicitlyConfirmed"})
    rt.db.save_policy_override(
        "user_preferences",
        {"_legacy_snapshot": True, "address_as": "UnconfirmedDifferent"},
    )
    rt.policies.invalidate_cache()
    events3 = rt.policies.migrate_legacy_overrides()
    assert len(events3) == 1
    assert events3[0]["kept_fields"] == []
    assert events3[0]["quarantined_fields"] == ["address_as"]
    assert rt.policies.get_policy("user_preferences")["address_as"] == "Developer"

    # Live PUT against an unmigrated `_legacy_snapshot: True` row must quarantine stale fields in the same tx
    # and immediately reflect the new confirmed value in the HTTP 200 response.
    rt.db.save_policy_override(
        "user_preferences",
        {"_legacy_snapshot": True, "address_as": "StaleBeforePut", "non_negotiables": ["StaleRedline"]},
    )
    rt.policies.invalidate_cache()
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        resp = client.put("/api/site/policies/user_preferences", json={"address_as": "FreshConfirmed"})
        assert resp.status_code == 200
        pol = resp.json()["policy"]
        assert pol["address_as"] == "FreshConfirmed"
        assert pol["_source"] == "ui_override"
        assert pol["_override_fields"] == ["address_as"]
        assert "_override_legacy" not in pol
        assert "StaleRedline" not in pol["non_negotiables"]
    assert rt.db.get_policy_overrides()["user_preferences"] == {"address_as": "FreshConfirmed"}


def test_heuristic_and_concrete_check_items_reject_non_string_metadata_values(tmp_path: Path):
    from ai_flywheel.adapters.runners.contracts import concrete_check_items
    from ai_flywheel.models import RegisterSessionRequest, RunStatus

    assert concrete_check_items([{"todo": True}, 123, True, None]) == []
    assert concrete_check_items({"todo": True}) == []
    assert concrete_check_items(123) == []

    rt = _runtime(tmp_path)
    rt.register_session(
        RegisterSessionRequest(
            client="codex",
            session_id="non-str-red-1",
            title="线上静默失败非字符串元数据测试",
            project="demo",
            summary="用户发现静默失败导致写丢",
            content="线上静默失败未检查返回",
            metadata={
                "root_cause_key": "non-str-meta-rc",
                "truth": {"todo": True},
                "thinking_root_cause": 123,
            },
        )
    )
    run = rt.orchestrator.start_run(trigger="test", phase="daily", auto_approve_override=True)
    assert run.status == RunStatus.PASS
    assert rt.db.list_rules() == []
    obs = rt.db.get_mistake_observation_by_root_cause_key("non-str-meta-rc")
    assert obs is not None
    assert obs["status"] == "observing"
    assert obs["truth"] == ""
    assert obs["thinking_root_cause"] == ""


def test_model_p02_and_p03_parsers_reject_non_string_mistake_and_checklist_entries_through_p04(tmp_path: Path):
    from ai_flywheel.adapters.runners import _plan_from_items
    from ai_flywheel.core.pipeline.helpers import candidate_mistakes, eligible_promotions
    from ai_flywheel.core.pipeline.stage_pre_approval import StageTracker

    rt = _runtime(tmp_path)

    # Path 1: Model P02 review emits non-string truth & thinking_root_cause -> normalized to "",
    # excluded from eligible_promotions, and even if paired with a P04 plan it produces 0 rules.
    cands = candidate_mistakes(
        [
            {
                "root_cause_key": "model-non-str-rc",
                "severity_grade": "red_silent",
                "title": "模型输出非字符串根因",
                "phenomenon": "线上写丢",
                "truth": {"todo": True},
                "thinking_root_cause": 123,
                "caught_by": "user",
                "session_key": "codex:s-model-m7",
            }
        ]
    )
    assert len(cands) == 1
    assert cands[0]["truth"] == ""
    assert cands[0]["thinking_root_cause"] == ""
    assert eligible_promotions(rt.db, cands) == []

    # Path 2: Model P03 plan emits non-string checklist & forbidden_routes -> coerced list stays empty,
    # and P04 blocks rule registration with audit & unwritten receipt.
    plan_outcome = _plan_from_items(
        [
            {
                "target_kind": "flywheel_rule",
                "action": "register_rule",
                "title": "模型输出非字符串检查项",
                "summary": "bad checklist types",
                "relative_path": None,
                "source_session_keys": ["codex:s-model-m7"],
                "rule_payload": {
                    "title": "模型输出非字符串检查项",
                    "triggers": ["部署"],
                    "checklist": [{"todo": True}, 123, True],
                    "forbidden_routes": [456, {"bad": 1}],
                },
            }
        ],
        source="model",
        max_write_set=5,
        default_doc_prefix="lessons/",
        skills_root=None,
    )
    assert len(plan_outcome.planned_writes) == 1
    pw = plan_outcome.planned_writes[0]
    assert pw.rule_payload["checklist"] == []
    assert pw.rule_payload["forbidden_routes"] == []

    # Drive both through real P04 write verification -> 0 rules created, observation stays observing.
    run = WorkflowRunRecord(run_id="run-model-non-str", admitted_sessions=["codex:s-model-m7"])
    run.nodes = [
        NodeExecution(
            node_id="P02_REVIEW",
            name="全文审查",
            actor="reviewer",
            payload={"candidate_mistakes": cands},
        ),
        NodeExecution(node_id="P04_WRITE_VERIFY", name="受控写入", actor="writer", payload={}),
    ]
    pw.approved = True
    run.planned_writes = [
        pw,
        PlannedWrite(
            target_kind="flywheel_rule",
            action="register_rule",
            title="尝试晋升非字符串观察",
            summary="attempt promote non-str obs",
            approved=True,
            source_session_keys=["codex:s-model-m7"],
            rule_payload={
                "root_cause_key": "model-non-str-rc",
                "title": "尝试晋升非字符串观察",
                "triggers": ["写丢"],
                "checklist": ["真实核对写入返回值"],
            },
        ),
    ]
    rt.db.save_workflow_run(run)
    rt.db.acquire_workflow_lock(run.run_id)
    p04_out = rt.orchestrator._run_p04_write_verify(run, StageTracker("P04_WRITE_VERIFY", 0.0), simulate_fail_node=None)
    assert p04_out.created_rules == []
    assert rt.db.list_rules() == []
    obs = rt.db.get_mistake_observation_by_root_cause_key("model-non-str-rc")
    assert obs is not None and obs["status"] == "observing" and obs["truth"] == "" and obs["thinking_root_cause"] == ""
    run_audits = {e["event_type"] for e in rt.db.list_audit_events(entity_type="workflow_run", entity_id=run.run_id)}
    assert "p04_rule_blocked_missing_checks" in run_audits
    obs_audits = {e["event_type"] for e in rt.db.list_audit_events(entity_type="mistake_observation", entity_id=obs["obs_id"])}
    assert "p04_promotion_blocked_incomplete" in obs_audits


def test_p04_blocks_invalid_mismatched_observation_links_and_scope_only_rules(tmp_path: Path):
    from ai_flywheel.core.pipeline.stage_pre_approval import StageTracker

    rt = _runtime(tmp_path)
    pending_obs, _ = rt.db.upsert_mistake_observation(
        root_cause_key="pending-rc",
        title="待查根因观察",
        severity_grade="red_silent",
        truth="提交前核对真实响应",
        thinking_root_cause="根因待查：尚未定位",
    )
    complete_obs, _ = rt.db.upsert_mistake_observation(
        root_cause_key="complete-rc",
        title="完整观察",
        severity_grade="red_silent",
        truth="发布前核对配置镜像版本",
        thinking_root_cause="直接沿用缓存镜像标签未校验",
    )

    run = WorkflowRunRecord(run_id="run-p04-links", admitted_sessions=["codex:s-p04-links"])
    run.nodes = [
        NodeExecution(node_id="P02_REVIEW", name="全文审查", actor="reviewer", payload={}),
        NodeExecution(node_id="P04_WRITE_VERIFY", name="受控写入", actor="writer", payload={}),
    ]
    run.planned_writes = [
        # 1. Invalid obs_id paired with pending root_cause_key -> must be blocked.
        PlannedWrite(
            target_kind="flywheel_rule",
            action="register_rule",
            title="规则一：失效观察ID",
            summary="invalid obs_id",
            approved=True,
            rule_payload={
                "obs_id": "obs-does-not-exist",
                "root_cause_key": "pending-rc",
                "title": "规则一：失效观察ID",
                "triggers": ["发布"],
                "checklist": ["核对真实响应"],
            },
        ),
        # 2. Complete obs_id mismatched with pending root_cause_key -> must be blocked, neither promoted.
        PlannedWrite(
            target_kind="flywheel_rule",
            action="register_rule",
            title="规则二：双键指向不同观察",
            summary="mismatched obs_id and root_cause_key",
            approved=True,
            rule_payload={
                "obs_id": complete_obs["obs_id"],
                "root_cause_key": "pending-rc",
                "title": "规则二：双键指向不同观察",
                "triggers": ["发布"],
                "checklist": ["核对镜像版本"],
            },
        ),
        # 3. Unlinked rule with only `scope` (no concrete check action) -> must be blocked.
        PlannedWrite(
            target_kind="flywheel_rule",
            action="register_rule",
            title="规则三：只有适用范围",
            summary="scope only",
            approved=True,
            rule_payload={
                "title": "规则三：只有适用范围",
                "triggers": ["发布"],
                "scope": "仅适用于测试环境部署",
            },
        ),
    ]
    rt.db.save_workflow_run(run)
    rt.db.acquire_workflow_lock(run.run_id)
    p04_out = rt.orchestrator._run_p04_write_verify(run, StageTracker("P04_WRITE_VERIFY", 0.0), simulate_fail_node=None)
    assert p04_out.created_rules == []
    assert rt.db.list_rules() == []
    assert rt.db.get_mistake_observation(pending_obs["obs_id"])["status"] == "observing"
    assert rt.db.get_mistake_observation(complete_obs["obs_id"])["status"] == "observing"
    run_audits = {e["event_type"] for e in rt.db.list_audit_events(entity_type="workflow_run", entity_id=run.run_id)}
    assert {
        "p04_promotion_blocked_invalid_link",
        "p04_promotion_blocked_link_mismatch",
        "p04_rule_blocked_missing_checks",
    }.issubset(run_audits)
    p04_node = next(n for n in run.nodes if n.node_id == "P04_WRITE_VERIFY")
    reason_codes = {r.get("reason_code") for r in p04_node.payload.get("write_receipts", [])}
    assert {
        "observation_link_not_found",
        "observation_link_mismatch",
        "rule_missing_concrete_checks",
    }.issubset(reason_codes)
