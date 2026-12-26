"""P02 auxiliary-context Top-K and configurable head/tail budget (feat-lean-context-loading).

All sessions, Skills, observations and rules are neutral fixtures under ``tmp_path``.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from ai_flywheel.adapters.runners import (
    OpenAICompatibleRunner,
    _build_p02_prompt,
    excerpt_session_text,
)
from ai_flywheel.adapters.runners import clients as clients_mod
from ai_flywheel.adapters.runners import prompts as prompts_mod
from ai_flywheel.adapters.runners.prompts import (
    P02_EXISTING_OBSERVATIONS_LIMIT,
    P02_MAX_SKILLS,
    P02_MIDDLE_OMITTED,
    P02_PREFLIGHT_RULES_LIMIT,
    P02_SESSION_TEXT_LIMIT,
    P02_SKILL_DESCRIPTION_CHARS,
)
from ai_flywheel.config import ApiRunnerConfig, FlywheelConfig
from ai_flywheel.core.activation import rule_content_version
from ai_flywheel.models import CreateRuleRequest, SessionRecord
from ai_flywheel.storage.fs_store import ImmutableFileStore

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sessions() -> list[tuple[SessionRecord, str]]:
    return [
        (
            SessionRecord(
                session_key="codex:s1",
                client="codex",
                session_id="s1",
                title="接口超时排查",
                project="proj-a",
                summary="记录接口超时的根因",
            ),
            "用户：sqlite migration rollback 报错怎么排查。助手：先核对迁移脚本与回滚路径。",
        )
    ]


def _review_json() -> str:
    return json.dumps(
        {
            "findings": [
                {
                    "session_key": "codex:s1",
                    "client": "codex",
                    "project": "proj-a",
                    "title": "接口超时排查",
                    "worthy": True,
                    "category": "project",
                    "skip_reason": "",
                    "facts": ["连接池上限过小导致超时"],
                    "anomalies": [],
                    "tags": ["proj-a"],
                    "suggest_rule": False,
                    "skill_route": {
                        "hit": False,
                        "action": "none",
                        "target_skill": "",
                        "reason": "单次任务",
                    },
                }
            ],
            "mistakes": [],
            "dissents": [],
            "repeated_workflows": [],
        },
        ensure_ascii=False,
    )


def _observation(index: int) -> dict[str, Any]:
    return {
        "root_cause_key": f"root-cause-{index:02d}",
        "title": f"第{index}类错题",
        "severity_grade": "yellow_caught",
        "occurrence_count": index + 1,
    }


def _preflight_rule(index: int) -> dict[str, Any]:
    return {
        "rule_id": f"rule-{index:02d}",
        "title": f"先例规则 {index}",
        "checklist": ["核对步骤"],
        "forbidden_routes": ["跳过核对"],
        "session_keys": ["codex:s1"],
    }


# ---------------------------------------------------------------- 配置键 (task 14)


def test_api_runner_config_exposes_p02_topk_defaults_and_bounds() -> None:
    api = ApiRunnerConfig()
    assert (api.p02_max_skills, api.p02_max_observations, api.p02_max_preflight_rules) == (15, 10, 10)
    for field, invalid_values in (
        ("p02_max_skills", (0, 121)),
        ("p02_max_observations", (0, 101)),
        ("p02_max_preflight_rules", (0, 51)),
    ):
        for value in invalid_values:
            with pytest.raises(ValidationError):
                ApiRunnerConfig(**{field: value})

    example = yaml.safe_load((REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8"))
    runner_api = example["runner"]["api"]
    assert runner_api["p02_max_skills"] == 15
    assert runner_api["p02_max_observations"] == 10
    assert runner_api["p02_max_preflight_rules"] == 10


# ---------------------------------------------------------------- 头尾摘录预算 (task 16)


def test_excerpt_session_text_splits_the_configured_budget_evenly() -> None:
    body = "".join(f"{i:04d}" for i in range(7500))  # 30000 chars
    excerpt = excerpt_session_text(body, 24000)
    head_chars = (24000 - len(P02_MIDDLE_OMITTED)) // 2
    tail_chars = 24000 - len(P02_MIDDLE_OMITTED) - head_chars

    # The old fixed 7800 + 7800 cap would give 15624; the configured budget really applies.
    assert len(excerpt) == 24000 > 15624
    head, marker, tail = excerpt.partition(P02_MIDDLE_OMITTED)
    assert marker == P02_MIDDLE_OMITTED
    assert head == body[:head_chars] and tail == body[-tail_chars:]

    # 16000 still carries a 12000-char session whole.
    short = "x" * 12000
    assert excerpt_session_text(short, P02_SESSION_TEXT_LIMIT) == short


# ---------------------------------------------------------------- 辅助上下文 Top-K (task 15)


def test_skill_summaries_rank_by_batch_overlap_topk_and_description_60() -> None:
    skills = [
        {"name": f"skill-{index:02d}", "description": "通用工程说明 " + "说明" * 40}
        for index in range(48)
    ]
    skills[30] = {
        "name": "sqlite-migration-helper",
        "description": "sqlite migration rollback schema check " + "长" * 100,
    }
    skills[31] = {
        "name": "unrelated-helper",
        "description": "unrelated wording only",
    }
    sessions = _sessions()
    prompt = _build_p02_prompt(sessions, [], skills, "daily")
    payload = json.loads(prompt.rsplit("\n\n", 1)[1])
    brief = payload["existing_skills"]

    assert len(brief) == P02_MAX_SKILLS == 15
    assert brief[0]["name"] == "sqlite-migration-helper"
    assert len(brief[0]["description"]) == P02_SKILL_DESCRIPTION_CHARS == 60
    assert all(len(entry["description"]) <= 60 for entry in brief)
    assert "unrelated-helper" not in [entry["name"] for entry in brief]

    narrowed = json.loads(
        _build_p02_prompt(sessions, [], skills, "daily", max_skills=2).rsplit("\n\n", 1)[1]
    )
    assert [entry["name"] for entry in narrowed["existing_skills"]] == [
        "sqlite-migration-helper",
        "skill-00",
    ]


def test_observations_and_preflight_rules_are_bounded_topk() -> None:
    observations = [_observation(index) for index in range(30)]
    rules = [_preflight_rule(index) for index in range(12)]
    prompt = _build_p02_prompt(
        _sessions(),
        [],
        None,
        "daily",
        existing_observations=observations,
        preflight_rules=rules,
    )
    payload = json.loads(prompt.rsplit("\n\n", 1)[1])

    obs = payload["existing_observations"]
    assert len(obs) == P02_EXISTING_OBSERVATIONS_LIMIT == 10
    assert [entry["root_cause_key"] for entry in obs] == [
        f"root-cause-{index:02d}" for index in range(10)
    ]
    offered = payload["preflight_rules"]
    assert len(offered) == P02_PREFLIGHT_RULES_LIMIT == 10
    assert [entry["rule_id"] for entry in offered] == [
        f"rule-{index:02d}" for index in range(10)
    ]

    configured = json.loads(
        _build_p02_prompt(
            _sessions(),
            [],
            [{"name": f"s{i}", "description": "d"} for i in range(6)],
            "daily",
            existing_observations=observations,
            preflight_rules=rules,
            max_skills=3,
            max_observations=4,
            max_preflight_rules=5,
        ).rsplit("\n\n", 1)[1]
    )
    assert len(configured["existing_skills"]) == 3
    assert len(configured["existing_observations"]) == 4
    assert len(configured["preflight_rules"]) == 5


def test_api_runner_passes_configured_p02_topk_into_the_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.runner.mode = "api"
    cfg.runner.api.base_url = "http://127.0.0.1:9999/v1"
    cfg.runner.api.model = "mock-model"
    cfg.runner.api.p02_max_skills = 2
    cfg.runner.api.p02_max_observations = 3
    cfg.runner.api.p02_max_preflight_rules = 4
    runner = OpenAICompatibleRunner(cfg, ImmutableFileStore(tmp_path / "receipts"))

    seen: dict[str, Any] = {}
    real = prompts_mod._build_p02_prompt

    def spy(
        sessions,
        open_retros,
        existing_skills,
        phase,
        *,
        session_char_limit=None,
        existing_observations=None,
        preflight_rules=None,
        max_skills=None,
        max_observations=None,
        max_preflight_rules=None,
    ):
        seen.update(
            session_char_limit=session_char_limit,
            max_skills=max_skills,
            max_observations=max_observations,
            max_preflight_rules=max_preflight_rules,
        )
        return real(
            sessions,
            open_retros,
            existing_skills,
            phase,
            session_char_limit=session_char_limit,
            existing_observations=existing_observations,
            preflight_rules=preflight_rules,
            max_skills=max_skills,
            max_observations=max_observations,
            max_preflight_rules=max_preflight_rules,
        )

    monkeypatch.setattr(clients_mod, "_build_p02_prompt", spy)
    prompts: list[str] = []

    def fake_call(prompt: str, system_prompt: str) -> str:
        prompts.append(prompt)
        return _review_json()

    runner._call_chat_completion = fake_call  # type: ignore[method-assign]
    review = runner.review_sessions(
        _sessions(),
        [],
        existing_skills=[{"name": f"s{i}", "description": "d"} for i in range(6)],
        existing_observations=[_observation(index) for index in range(10)],
        preflight_rules=[_preflight_rule(index) for index in range(8)],
    )
    assert review["findings"]

    assert seen == {
        "session_char_limit": 16000,
        "max_skills": 2,
        "max_observations": 3,
        "max_preflight_rules": 4,
    }
    payload = json.loads(prompts[0].rsplit("\n\n", 1)[1])
    assert len(payload["existing_skills"]) == 2
    assert len(payload["existing_observations"]) == 3
    assert len(payload["preflight_rules"]) == 4


def test_stage_offers_only_rules_shown_to_this_batch_and_honours_the_limit(
    make_runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = make_runtime()
    rules = []
    for index in range(12):
        rules.append(
            rt.activation.register_rule(
                CreateRuleRequest(
                    rule_id=f"rule-{index:02d}",
                    title=f"先例规则 {index}",
                    projects=["proj-a"],
                    triggers=["核对"],
                    checklist=["核对步骤"],
                    forbidden_routes=["跳过核对"],
                )
            )
        )
    session = SessionRecord(
        session_key="codex:batch-s1",
        client="codex",
        session_id="batch-s1",
        title="批次会话",
        project="proj-a",
    )
    shown_for_session = {
        rule.rule_id: {
            "rule_version": rule_content_version(rule),
            "shown_checks": ["核对步骤"],
            "shown_forbidden_routes": ["跳过核对"],
        }
        for rule in rules
    }

    def fake_shown(sent_keys: list[str]) -> dict[str, dict[str, dict[str, Any]]]:
        if "codex:batch-s1" in sent_keys:
            return {"codex:batch-s1": shown_for_session}
        return {}

    monkeypatch.setattr(rt.db, "list_session_shown_rules", fake_shown)
    admitted = [(session, "对话")]

    offered, versions = rt.orchestrator._offered_preflight_rules(admitted)
    assert len(offered) == 10
    assert len(versions) == 10
    assert all(entry["session_keys"] == ["codex:batch-s1"] for entry in offered)

    rt.cfg.runner.api.p02_max_preflight_rules = 3
    capped, capped_versions = rt.orchestrator._offered_preflight_rules(admitted)
    assert len(capped) == 3
    assert len(capped_versions) == 3
    assert rt.orchestrator._preflight_rules_for_review(admitted) == capped
