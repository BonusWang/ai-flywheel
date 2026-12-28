"""Pure-file local YAML policy overrides (3-tier merge/preview) and rule audit/park/unpark HTTP API tests."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from ai_flywheel.app import create_app
from ai_flywheel.models import CreateRuleRequest, RuleStatus
from ai_flywheel.storage.db import FlywheelDB


def _seed_external_override(tmp_path: Path) -> Path:
    override = tmp_path / "ext-profile"
    (override / "policies").mkdir(parents=True)
    (override / "policies" / "user_preferences.yaml").write_text(
        "policy_id: user_preferences\n"
        'address_as: "ExtMaintainer"\n'
        "non_negotiables:\n"
        '  - "外部只读红线"\n',
        encoding="utf-8",
    )
    (override / "policies" / "hard_gates.yaml").write_text(
        "policy_id: hard_gates\n"
        "retry_breaker:\n"
        "  alert_at_attempt: 4\n",
        encoding="utf-8",
    )
    return override


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


# ---------------------------------------------------------------- 1. Policy pure-file YAML overrides


def test_three_tier_pure_file_merge_and_readonly_override_dir(tmp_path: Path, make_runtime):
    override_dir = _seed_external_override(tmp_path)
    before_override = _snapshot_tree(override_dir)
    rt = make_runtime(skills_dir=None, override_dir=override_dir)

    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        listed = client.get("/api/site/policies")
        assert listed.status_code == 200
        policies = listed.json()["policies"]
        prefs = policies["user_preferences"]
        assert prefs["address_as"] == "ExtMaintainer"
        assert prefs["_source"] == "profile_override"
        assert prefs["override_yaml"] == ""
        assert prefs["override_path"] == "data/policies/user_preferences.yaml"
        assert not Path(prefs["override_path"]).is_absolute()
        assert str(tmp_path) not in prefs["override_path"]
        assert "address_as: ExtMaintainer" in prefs["effective_yaml"]

        # Edit effective_yaml (including unchanged read-only metadata) via PUT /api/site/policies/{id}
        edited_yaml = prefs["effective_yaml"].replace("ExtMaintainer", "LocalYamlUser")
        saved = client.put("/api/site/policies/user_preferences", json={"raw_yaml": edited_yaml})
        assert saved.status_code == 200, saved.text
        updated = saved.json()["policy"]
        assert updated["address_as"] == "LocalYamlUser"
        assert updated["_source"] == "ui_override"
        assert updated["_override_fields"] == ["address_as"]
        assert "address_as: LocalYamlUser" in updated["override_yaml"]
        assert "policy_id:" not in updated["override_yaml"]  # sparse diff only

        # Verify persisted local YAML file on disk (LF endings, no CRLF)
        local_file = tmp_path / "data" / "policies" / "user_preferences.yaml"
        assert local_file.is_file()
        raw_bytes = local_file.read_bytes()
        assert b"\r\n" not in raw_bytes
        assert yaml.safe_load(raw_bytes.decode("utf-8")) == {"address_as": "LocalYamlUser"}

        # Render cache updated immediately
        assert "称呼：LocalYamlUser" in rt.policies.render_user_preferences_card()

        # DELETE /api/site/policies/{policy_id} deletes local file, clears render cache, falls back to override_dir
        deleted = client.delete("/api/site/policies/user_preferences")
        assert deleted.status_code == 200
        restored = deleted.json()["policy"]
        assert restored["address_as"] == "ExtMaintainer"
        assert restored["_source"] == "profile_override"
        assert restored["override_yaml"] == ""
        assert not local_file.exists()
        assert "称呼：ExtMaintainer" in rt.policies.render_user_preferences_card()

        # Unknown policy DELETE returns 404
        assert client.delete("/api/site/policies/nonexistent_policy").status_code == 404

    # External profile.override_dir stayed strictly read-only (byte-for-byte identical)
    assert _snapshot_tree(override_dir) == before_override


def test_put_policy_accepts_raw_yaml_only_and_rejects_legacy_json_variants(tmp_path: Path, make_runtime):
    rt = make_runtime(skills_dir=None)
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        # Variant 1: PUT /api/site/policies/{id} with {"raw_yaml": "..."}
        r1 = client.put(
            "/api/site/policies/hard_gates",
            json={"raw_yaml": "retry_breaker:\n  alert_at_attempt: 6\n"},
        )
        assert r1.status_code == 200, r1.text
        assert r1.json()["policy"]["retry_breaker"]["alert_at_attempt"] == 6
        assert (tmp_path / "data" / "policies" / "hard_gates.yaml").is_file()

        # Retired JSON patch and {"content": {...}} payloads are rejected with 422
        r2 = client.put(
            "/api/site/policies/hard_gates",
            json={"content": {"retry_breaker": {"alert_at_attempt": 8}}},
        )
        assert r2.status_code == 422
        r2_flat = client.put(
            "/api/site/policies/hard_gates",
            json={"retry_breaker": {"alert_at_attempt": 8}},
        )
        assert r2_flat.status_code == 422

        # Setting value back to base via raw_yaml deletes the local override file
        r3 = client.put(
            "/api/site/policies/hard_gates",
            json={"raw_yaml": "retry_breaker:\n  alert_at_attempt: 3\n"},
        )
        assert r3.status_code == 200, r3.text
        assert r3.json()["policy"]["_source"] == "default"
        assert not (tmp_path / "data" / "policies" / "hard_gates.yaml").exists()

        # Ambiguous mixed payload rejected with 422
        r4 = client.put(
            "/api/site/policies/hard_gates",
            json={"raw_yaml": "enabled: false\n", "content": {"enabled": True}},
        )
        assert r4.status_code == 422

        # Retired duplicate routes return 404/405
        assert client.put("/api/site/policies/hard_gates/yaml", json={"raw_yaml": "enabled: false\n"}).status_code in {404, 405}
        assert client.post("/api/site/policies/hard_gates/reset").status_code in {404, 405}


def test_yaml_validation_schema_and_privacy_gate_reject_invalid_writes(tmp_path: Path, make_runtime):
    rt = make_runtime(skills_dir=None)
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        # 1. Invalid YAML syntax
        bad_syntax = client.put(
            "/api/site/policies/user_preferences",
            json={"raw_yaml": "address_as: [unclosed\n"},
        )
        assert bad_syntax.status_code == 422
        assert "YAML" in bad_syntax.json()["detail"]

        # 2. Duplicate YAML keys rejected
        dup_keys = client.put(
            "/api/site/policies/user_preferences",
            json={"raw_yaml": "address_as: First\naddress_as: Second\n"},
        )
        assert dup_keys.status_code == 422

        # 3. Non-mapping YAML root rejected
        list_root = client.put(
            "/api/site/policies/user_preferences",
            json={"raw_yaml": "- item1\n- item2\n"},
        )
        assert list_root.status_code == 422

        # 4. Modified read-only key rejected (even when editable keys are valid)
        ro_mod = client.put(
            "/api/site/policies/hard_gates",
            json={"raw_yaml": "version: '9.9.9'\nretry_breaker:\n  alert_at_attempt: 5\n"},
        )
        assert ro_mod.status_code == 422
        assert "只读字段" in ro_mod.json()["detail"]

        # 5. Unknown key rejected
        unknown_key = client.put(
            "/api/site/policies/user_preferences",
            json={"raw_yaml": "unknown_extra_field: true\n"},
        )
        assert unknown_key.status_code == 422
        assert "未知字段" in unknown_key.json()["detail"]

        # 6. Out-of-range typed value rejected
        bad_range = client.put(
            "/api/site/policies/hard_gates",
            json={"raw_yaml": "retry_breaker:\n  alert_at_attempt: 99\n"},
        )
        assert bad_range.status_code == 422
        assert "2 到 10 之间的整数" in bad_range.json()["detail"]

        # 7. Privacy gate blocks API keys, tokens in comments, and <private> tags
        fake_key = "sk-" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9"
        fake_ghp = "ghp_" + "1234567890abcdefghij123456"
        for payload in (
            {"raw_yaml": f"expression_style:\n  - '使用 {fake_key} 调用接口'\n"},
            {"raw_yaml": f"# comment with {fake_ghp}\naddress_as: Dev\n"},
            {"raw_yaml": "expression_style:\n  - '<private>secret bio</private>'\n"},
            {"raw_yaml": f"address_as: '<private>me</private>'\n"},
        ):
            resp = client.put("/api/site/policies/user_preferences", json=payload)
            assert resp.status_code == 422, (payload, resp.text)
            assert "隐私门禁" in resp.json()["detail"]

    # None of the refused writes created any override file or audit entry
    assert not (tmp_path / "data" / "policies").exists() or list((tmp_path / "data" / "policies").glob("*.yaml")) == []
    assert rt.db.list_audit_events(entity_type="policy") == []


def test_preview_policy_yaml_endpoint_validates_renders_and_is_strictly_readonly(tmp_path: Path, make_runtime):
    override_dir = _seed_external_override(tmp_path)
    before_override = _snapshot_tree(override_dir)
    rt = make_runtime(skills_dir=None, override_dir=override_dir)

    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        # 1. Valid sparse override merges onto lower layers and renders real card text
        ok_prefs = client.post(
            "/api/site/policies/user_preferences/preview",
            json={
                "raw_yaml": (
                    "address_as: PreviewLead\n"
                    "expression_style:\n"
                    "  - |\n"
                    "    先给结论\n"
                    "    再附证据\n"
                    "non_negotiables:\n"
                    "  - >\n"
                    "    改动前先核对\n"
                    "    边界与授权\n"
                )
            },
        )
        assert ok_prefs.status_code == 200
        body = ok_prefs.json()
        assert body["ok"] is True
        assert body["issues"] == []
        assert body["has_override"] is True
        assert body["override_fields"] == ["address_as", "expression_style", "non_negotiables"]
        assert "称呼：PreviewLead" in body["preview_text"]
        assert "先给结论\n再附证据" in body["preview_text"]
        assert "改动前先核对 边界与授权" in body["preview_text"]
        assert "address_as: PreviewLead" in body["effective_yaml"]

        # 2. Anti-laziness preview renders both execution and baseline modes
        ok_anti = client.post(
            "/api/site/policies/anti_laziness/preview",
            json={"raw_yaml": "execution:\n  rules:\n    - 预览态执行规则\n"},
        )
        assert ok_anti.status_code == 200
        anti_body = ok_anti.json()
        assert anti_body["ok"] is True
        assert "预览态执行规则" in anti_body["preview_text"]
        assert "预览态执行规则" in anti_body["preview_modes"]["execution"]
        assert "预览态执行规则" not in anti_body["preview_modes"]["baseline"]

        # 3. Hard-gates preview summarizes the merged settings
        ok_gates = client.post(
            "/api/site/policies/hard_gates/preview",
            json={"raw_yaml": "retry_breaker:\n  alert_at_attempt: 7\n"},
        )
        assert ok_gates.status_code == 200
        gates_body = ok_gates.json()
        assert gates_body["ok"] is True
        assert "第 7 次相同失败起提醒" in gates_body["preview_text"]
        assert gates_body["override_fields"] == ["retry_breaker.alert_at_attempt"]

        # 4. Duplicate YAML keys rejected
        dup = client.post(
            "/api/site/policies/user_preferences/preview",
            json={"raw_yaml": "address_as: One\naddress_as: Two\n"},
        )
        assert dup.status_code == 200
        assert dup.json()["ok"] is False
        assert any("duplicate key" in issue for issue in dup.json()["issues"])
        assert dup.json()["preview_text"] == ""

        # 5. Privacy leak rejected (both API key and <private> tag)
        fake_key = "sk-" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9"
        for raw_yaml in (
            f"expression_style:\n  - '携带 {fake_key} 测试'\n",
            "address_as: '<private>secret</private>'\n",
        ):
            leak = client.post("/api/site/policies/user_preferences/preview", json={"raw_yaml": raw_yaml})
            assert leak.status_code == 200
            leak_body = leak.json()
            assert leak_body["ok"] is False
            assert any("隐私门禁" in issue for issue in leak_body["issues"])
            assert leak_body["preview_text"] == ""
            assert leak_body["effective_yaml"] == ""

        # 6. Unknown policy & read-only / unknown field rejected cleanly
        unk_pol = client.post("/api/site/policies/no_such/preview", json={"raw_yaml": "enabled: true\n"})
        assert unk_pol.status_code == 200 and unk_pol.json()["ok"] is False

        multi_err = client.post(
            "/api/site/policies/hard_gates/preview",
            json={"raw_yaml": "version: '9.9.9'\nunknown_key: 1\nretry_breaker:\n  alert_at_attempt: 99\n"},
        )
        assert multi_err.status_code == 200
        assert multi_err.json()["ok"] is False
        assert len(multi_err.json()["issues"]) == 3

        # 7. Strictly read-only guarantee: zero files created, zero audit events, base unchanged
        assert not (tmp_path / "data" / "policies").exists()
        assert rt.db.list_audit_events(entity_type="policy") == []
        assert rt.policies.get_policy("user_preferences")["address_as"] == "ExtMaintainer"
        assert _snapshot_tree(override_dir) == before_override


def test_growth_metrics_route_stops_passing_stale_skill_days(make_runtime, monkeypatch: pytest.MonkeyPatch):
    rt = make_runtime(skills_dir=None)
    captured: list[dict[str, object]] = []
    real_fn = rt.db.compute_live_growth_metrics

    def _spy(*args, **kwargs):
        captured.append(dict(kwargs))
        return real_fn(*args, **kwargs)

    monkeypatch.setattr(rt.db, "compute_live_growth_metrics", _spy)
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        resp = client.get("/api/site/growth-metrics")
        assert resp.status_code == 200
        assert "stale_skill_count" not in resp.json()["live"]
    assert captured == [{}]


def test_growth_metrics_snapshots_stop_exposing_the_retired_skill_column(make_runtime):
    """The stored snapshot keeps its legacy column (no migration); no reader exposes it."""
    rt = make_runtime(skills_dir=None)
    rt.db.save_metrics_snapshot({"period_key": "2026-W01", "expired_card_count": 2})
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE flywheel_metrics_snapshots SET stale_skill_count = 4 WHERE period_key = '2026-W01'"
        )

    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        body = client.get("/api/site/growth-metrics").json()
    assert "stale_skill_count" not in body["live"]
    assert body["latest_snapshot"]["period_key"] == "2026-W01"
    assert [row["period_key"] for row in body["history"]] == ["2026-W01"]
    for row in (body["latest_snapshot"], *body["history"]):
        assert "stale_skill_count" not in row
        assert row["expired_card_count"] == 2

    # Nothing is repaired: the stored row keeps the value it was written with.
    with rt.db.connect() as conn:
        stored = conn.execute(
            "SELECT stale_skill_count FROM flywheel_metrics_snapshots WHERE period_key = '2026-W01'"
        ).fetchone()[0]
    assert stored == 4
    # A snapshot written after retirement stores 0, whatever the caller passes in.
    assert "stale_skill_count" not in rt.db.save_metrics_snapshot(
        {"period_key": "2026-W02", "stale_skill_count": 9}
    )


def test_refuses_writing_when_data_dir_points_inside_override_dir(tmp_path: Path, make_runtime):
    override_dir = _seed_external_override(tmp_path)
    rt = make_runtime(
        skills_dir=None,
        override_dir=override_dir,
        configure=lambda cfg: setattr(cfg.server, "data_dir", str(override_dir / "nested-data")),
    )
    with pytest.raises(ValueError, match="profile.override_dir"):
        rt.policies.update_policy_yaml("user_preferences", "address_as: ShouldFail\n")


def test_legacy_sqlite_policy_overrides_table_is_dropped_on_startup(tmp_path: Path):
    db_path = tmp_path / "data" / "flywheel.db"
    db_path.parent.mkdir(parents=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE policy_overrides (policy_id TEXT PRIMARY KEY, content_json TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO policy_overrides VALUES ('user_preferences', '{\"address_as\":\"Old\"}', '2026-01-01T00:00:00Z')"
    )
    conn.commit()
    conn.close()

    db = FlywheelDB(db_path)
    with db.connect() as c:
        row = c.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'policy_overrides'"
        ).fetchone()
    assert row is None


# ---------------------------------------------------------------- 2. Rule audit / park / unpark APIs


def test_rules_create_list_audit_park_and_unpark_apis(tmp_path: Path, make_runtime):
    rt = make_runtime(skills_dir=None)
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        # 1. Create rule with high-order metadata fields
        created = client.post(
            "/api/site/rules",
            json={
                "rule_id": "rule-stage4a-1",
                "title": "跨项目数据库迁移先核对只读副本",
                "projects": ["proj-alpha", "proj-beta"],
                "triggers": ["迁移", "migration", "schema"],
                "checklist": ["核对目标库连接串与只读状态"],
                "why": "避免误对生产主库执行破坏性 DDL",
                "apply_when": "执行数据库 schema 变更或迁移脚本前",
                "sunset_condition": "所有环境强制启用自动化预检门禁后淘汰",
            },
        )
        assert created.status_code == 200, created.text
        created_rule = created.json()["rule"]
        assert created_rule["why"] == "避免误对生产主库执行破坏性 DDL"
        assert created_rule["apply_when"] == "执行数据库 schema 变更或迁移脚本前"
        assert created_rule["sunset_condition"] == "所有环境强制启用自动化预检门禁后淘汰"
        assert created_rule["parked_at"] is None

        # 2. List rules exposes why / sunset_condition / apply_when / parked_at
        listed = client.get("/api/site/rules")
        assert listed.status_code == 200
        rules_list = listed.json()["rules"]
        assert len(rules_list) == 1
        assert rules_list[0]["why"] == created_rule["why"]
        assert rules_list[0]["apply_when"] == created_rule["apply_when"]
        assert rules_list[0]["sunset_condition"] == created_rule["sunset_condition"]
        assert rules_list[0]["parked_at"] is None

        # Add a second rule that qualifies for demote_to_card (single-project) and an old verified rule for suggest_park
        rt.activation.register_rule(
            CreateRuleRequest(
                rule_id="rule-single-proj",
                title="仅单项目构建参数说明",
                projects=["proj-only-one"],
                triggers=["单项目构建"],
                checklist=["使用指定参数"],
            )
        )
        stale_rule = rt.activation.register_rule(
            CreateRuleRequest(
                rule_id="rule-stale-verified",
                title="长期未命中已验证规则",
                projects=["proj-alpha", "proj-beta"],
                triggers=["历史兼容"],
                checklist=["检查兼容开关"],
            )
        )
        old_ts = (datetime.now(timezone.utc) - timedelta(days=75)).isoformat()
        stale_rule.status = RuleStatus.VERIFIED_ACTIVE
        stale_rule.effective_from = old_ts
        stale_rule.last_hit_at = old_ts
        rt.db.upsert_rule(stale_rule)
        with rt.db.connect() as conn:
            conn.execute("UPDATE rules SET created_at = ? WHERE rule_id = ?", (old_ts, stale_rule.rule_id))

        # 3. GET /api/site/rules/audit is read-only and returns Stage 2 buckets
        audit_before_events = len(rt.db.list_audit_events(limit=100))
        audit_resp = client.get("/api/site/rules/audit")
        assert audit_resp.status_code == 200
        audit_data = audit_resp.json()
        assert audit_data["readonly"] is True
        assert audit_data["total_rules"] == 3
        assert audit_data["active_rules"] == 3
        assert audit_data["max_active_rules"] == rt.cfg.governance.max_active_rules
        assert audit_data["over_cap"] is False
        assert set(audit_data["counts"]) == {
            "keep",
            "merge",
            "demote_to_card",
            "suggest_park",
            "graduate_to_code",
        }
        items_by_id = {item["rule_id"]: item for item in audit_data["items"]}
        assert items_by_id["rule-stage4a-1"]["action"] == "keep"
        assert items_by_id["rule-stage4a-1"]["why"] == created_rule["why"]
        assert items_by_id["rule-stage4a-1"]["parked_at"] is None
        assert items_by_id["rule-single-proj"]["action"] == "demote_to_card"
        assert items_by_id["rule-stale-verified"]["action"] == "suggest_park"
        # Zero DB writes during audit
        assert len(rt.db.list_audit_events(limit=100)) == audit_before_events

        # 4. POST /api/site/rules/{rule_id}/park parks the rule, sets parked_at, writes audit, refreshes core card
        park_resp = client.post(
            "/api/site/rules/rule-stale-verified/park",
            json={"note": "进入 14 天盲测观察"},
        )
        assert park_resp.status_code == 200, park_resp.text
        parked = park_resp.json()["rule"]
        assert parked["status"] == "parked"
        assert parked["parked_at"] is not None
        assert (tmp_path / "data" / "FLYWHEEL-CORE.md").is_file()
        assert "1 条停放观察" in (tmp_path / "data" / "FLYWHEEL-CORE.md").read_text(encoding="utf-8")

        # Parking an already-parked rule returns 409; missing rule returns 404
        assert client.post("/api/site/rules/rule-stale-verified/park").status_code == 409
        assert client.post("/api/site/rules/rule-missing/park").status_code == 404

        # Audit now shows parked_at and active_rules decremented
        audit_after_park = client.get("/api/site/rules/audit").json()
        assert audit_after_park["active_rules"] == 2
        parked_item = next(i for i in audit_after_park["items"] if i["rule_id"] == "rule-stale-verified")
        assert parked_item["status"] == "parked"
        assert parked_item["parked_at"] == parked["parked_at"]

        # 5. POST /api/site/rules/{rule_id}/unpark restores verified_active, clears parked_at, records audit
        unpark_resp = client.post(
            "/api/site/rules/rule-stale-verified/unpark",
            json={"note": "人工确认需恢复生效"},
        )
        assert unpark_resp.status_code == 200, unpark_resp.text
        unparked = unpark_resp.json()["rule"]
        assert unparked["status"] == "verified_active"
        assert unparked["parked_at"] is None

        # Unparking a non-parked rule returns 409; missing rule returns 404
        assert client.post("/api/site/rules/rule-stale-verified/unpark").status_code == 409
        assert client.post("/api/site/rules/rule-missing/unpark").status_code == 404

        # Verify audit events recorded for both park and unpark
        rule_events = [
            e["event_type"]
            for e in reversed(rt.db.list_audit_events(entity_type="rule", entity_id="rule-stale-verified"))
        ]
        assert "rule_parked" in rule_events
        assert "rule_unparked" in rule_events

        # 6. Secret leak in POST /api/site/rules rejected with 422 (not 500)
        leak_resp = client.post(
            "/api/site/rules",
            json={
                "title": "包含凭据的规则",
                "why": "sk-" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9",
            },
        )
        assert leak_resp.status_code == 422
