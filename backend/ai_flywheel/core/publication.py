from __future__ import annotations

from typing import Any

from ai_flywheel import __version__
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.activation import ActivationEngine
from ai_flywheel.core.experience_feedback import experience_metrics
from ai_flywheel.core.policies import PolicyEngine
from ai_flywheel.models import (
    OutcomeOrigin,
    RetroStatus,
    RuleStatus,
    SessionStatus,
)
from ai_flywheel.storage.db import FlywheelDB


FLYWHEEL_VERSION = __version__

# The rule states that count as "in force". A retired, dormant or
# needs-revision rule is not one of them and must not be shown as such.
ACTIVE_RULE_STATUSES = frozenset(
    {RuleStatus.VERIFIED_ACTIVE.value, RuleStatus.UNVERIFIED_ACTIVE.value}
)


MCP_TOOL_CATALOG: list[dict[str, str]] = [
    {
        "name": "flywheel_register_session",
        "title_zh": "会话登记",
        "phase": "登记",
        "description_zh": "登记 AI 客户端会话元数据与本地日志路径，纳入后台飞轮待审队列。",
        "description": "Register an AI client session (local transcript path or summary/content).",
    },
    {
        "name": "flywheel_preflight_activate",
        "title_zh": "启程预检",
        "phase": "启程",
        "description_zh": "任务开局注入反偷懒策略、协作红线与命中先例，返回不可变哈希回执。",
        "description": "Retrieve anti-laziness policy card, user collaboration preferences, matched rules, and immutable receipt ID.",
    },
    {
        "name": "flywheel_report_signal",
        "title_zh": "异常上报",
        "phase": "监控",
        "description_zh": "上报重复报错死循环、高风险操作、复发或阻塞信号，推入复盘队列。",
        "description": "Report anomaly signals (retry loop, high-risk tool, recurrence, blocker) to retro queue.",
    },
    {
        "name": "flywheel_record_outcome",
        "title_zh": "证据回执",
        "phase": "验证",
        "description_zh": "提交分级验证回执（真实/测试/静态/未知）与硬门禁检查，驱动规则晋升或修订。",
        "description": "Submit evidence-backed verification outcome (real/test/static/unknown) with hard gate checks.",
    },
    {
        "name": "flywheel_ingest_session",
        "title_zh": "会话入队",
        "phase": "采集",
        "description_zh": "供纯 MCP 客户端（如 Claude Desktop）直接推送会话摘要、事实事件与可选的结构化证据摘要。",
        "description": "Push conversation digest, events and an optional structured evidence brief directly from MCP-only clients (e.g. Claude Desktop).",
    },
    {
        "name": "flywheel_session_intent",
        "title_zh": "会话意图",
        "phase": "采集",
        "description_zh": "对话内显式声明：enqueue 高优先入队、hand_distilled 已手工沉淀（仅治理或跳过）、opt_out 本会话永不沉淀、withdraw 撤回未消费排队项。",
        "description": "Declare an explicit queue intent for the current session: enqueue | hand_distilled | opt_out | withdraw.",
    },
    {
        "name": "flywheel_status",
        "title_zh": "健康态势",
        "phase": "观测",
        "description_zh": "查看飞轮全局健康指标、活跃规则分布与最近一次后台工作流状态。",
        "description": "Inspect flywheel health metrics and latest P00-P07 run status.",
    },
]


MCP_RESOURCE_CATALOG: list[dict[str, str]] = [
    {
        "uri": "flywheel://core-card",
        "title_zh": "核心索引卡",
        "description_zh": "自动派生的 ≤200 行跨智能体索引卡：生效规则（含未决分歧）、错题观察池聚类、活跃 Skill 实效账本、过期经验卡提醒。",
        "description": "Derived <=200-line cross-agent index card: active rules with open dissents, mistake-pool clusters, skill effectiveness ledger, expired card warnings.",
    },
    {
        "uri": "flywheel://policies/active",
        "title_zh": "现行策略",
        "description_zh": "现行策略的配置视图（反偷懒、协作偏好、硬门禁），标注每份策略的运行时消费者。",
        "description": "Configuration view of the active policies (anti-laziness, user preferences, hard gates), with the runtime consumers of each.",
    },
    {
        "uri": "flywheel://rules/active",
        "title_zh": "现行规则",
        "description_zh": "当前生效的先例避坑规则（试运行与已验证）。",
        "description": "Currently active precedent rules (unverified_active and verified_active).",
    },
    {
        "uri": "flywheel://runs/latest",
        "title_zh": "最新批次",
        "description_zh": "最近一次 P00–P07 自主工作流运行报告。",
        "description": "Latest P00-P07 autonomous workflow run report.",
    },
]


class PublicationLayer:
    """Single read model shared by Web Portal, MCP Tools/Resources, and ``/llms.txt``.

    All local consumers read identical counts via ``get_overview()``; ``build_llms_txt()``
    reads only the bundled ``profile/site.yaml`` brand block plus four aggregate counters so
    no private profile text, host/port, or local path ever leaks.
    """

    def __init__(
        self,
        cfg: FlywheelConfig,
        db: FlywheelDB,
        policies: PolicyEngine,
        activation: ActivationEngine,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.policies = policies
        self.activation = activation

    def get_overview(self) -> dict[str, Any]:
        site = self.policies.load_site_profile()
        rules = self.db.list_rules()
        runs = self.db.list_workflow_runs(limit=20)
        preflight_count = self.db.count_preflights()

        # The counts are exact: they come from COUNT(*), not from a page of rows.
        sessions_total = self.db.count_sessions()
        sessions_pending = self.db.count_sessions(status=SessionStatus.PENDING.value)
        natural_outcomes_total = self.db.count_outcomes(origin=OutcomeOrigin.NATURAL.value)
        real_verified_outcomes = self.db.count_real_verified_natural_outcomes()
        open_retro_count = self.db.count_retro_items(
            status=RetroStatus.OPEN.value
        ) + self.db.count_retro_items(status=RetroStatus.IN_REVIEW.value)
        workflow_runs_total = self.db.count_workflow_runs()

        rule_counts = {
            RuleStatus.UNVERIFIED_ACTIVE.value: 0,
            RuleStatus.VERIFIED_ACTIVE.value: 0,
            RuleStatus.NEEDS_REVISION.value: 0,
            RuleStatus.DORMANT.value: 0,
            RuleStatus.PARKED.value: 0,
            RuleStatus.RETIRED.value: 0,
        }
        for r in rules:
            rule_counts[r.status.value] = rule_counts.get(r.status.value, 0) + 1

        real_verification_rate = (
            round(real_verified_outcomes / natural_outcomes_total * 100, 1)
            if natural_outcomes_total
            else None
        )

        active_total = rule_counts["unverified_active"] + rule_counts["verified_active"]
        verified_ratio = (
            round(rule_counts["verified_active"] / active_total * 100, 1)
            if active_total > 0
            else None
        )

        latest_run = runs[0] if runs else None
        active_rules = [r for r in rules if r.status.value in ACTIVE_RULE_STATUSES]
        open_retro = sorted(
            [
                *self.db.list_retro_items(status=RetroStatus.OPEN.value, limit=5),
                *self.db.list_retro_items(status=RetroStatus.IN_REVIEW.value, limit=5),
            ],
            key=lambda item: item.created_at,
            reverse=True,
        )[:5]

        skills = self.activation.probe_local_skills()
        queue_summary: dict[str, Any] = self.db.summarize_queue(
            max_sessions_per_run=self.cfg.workflow.max_sessions_per_run
        )
        safety_valves = self.cfg.safety_valves.model_dump(mode="json")
        workflow_lock = self.db.get_workflow_lock()

        return {
            "site": site,
            "metrics": {
                "preflight_activations": preflight_count,
                "sessions_total": sessions_total,
                "sessions_pending": sessions_pending,
                "rules_total": len(rules),
                "rules_by_status": rule_counts,
                "verified_rule_ratio": verified_ratio,
                "natural_outcomes_total": natural_outcomes_total,
                "real_verification_rate": real_verification_rate,
                "deliveries": self.db.delivery_metrics(),
                "experience": experience_metrics(self.db.experience_deliveries(), runs),
                "open_retro_count": open_retro_count,
                "workflow_runs_total": workflow_runs_total,
                "probed_skills_count": len(skills),
            },
            "latest_run": latest_run.model_dump(mode="json") if latest_run else None,
            "recent_rules": [r.model_dump(mode="json") for r in active_rules[:6]],
            "recent_retro": [r.model_dump(mode="json") for r in open_retro[:5]],
            "queue_summary": queue_summary,
            "safety_valves": safety_valves,
            "workflow_lock": workflow_lock,
        }

    def build_llms_txt(self) -> str:
        """Render machine-readable ``/llms.txt`` from bundled brand metadata and 4 aggregate counts."""
        brand = self.policies.load_public_site_profile().get("brand", {})
        preflight_activations = self.db.count_preflights()
        rules = self.db.list_rules()
        verified_active = sum(1 for r in rules if r.status == RuleStatus.VERIFIED_ACTIVE)
        unverified_active = sum(1 for r in rules if r.status == RuleStatus.UNVERIFIED_ACTIVE)
        open_retro_count = self.db.count_retro_items(
            status=RetroStatus.OPEN.value
        ) + self.db.count_retro_items(status=RetroStatus.IN_REVIEW.value)
        workflow_runs_total = self.db.count_workflow_runs()

        lines = [
            f"# {brand.get('name', 'AI Flywheel')}",
            "",
            f"> {brand.get('motto', '')}",
            f"> {brand.get('subtitle', '')}",
            f"> Version: {FLYWHEEL_VERSION}",
            "",
            "## MCP Endpoint",
            "- Streamable HTTP: /mcp",
            "- Stdio CLI: `flywheel mcp-stdio`",
            "",
            "## Available MCP Tools",
            *[f"- `{tool['name']}`: {tool['description']}" for tool in MCP_TOOL_CATALOG],
            "",
            "## Available MCP Resources (read-only)",
            *[f"- `{res['uri']}`: {res['description']}" for res in MCP_RESOURCE_CATALOG],
            "",
            "## Current Metrics",
            f"- Preflight Activations: {preflight_activations}",
            f"- Active Rules: {verified_active} verified / {unverified_active} unverified",
            f"- Open Retro Items: {open_retro_count}",
            f"- Workflow Runs: {workflow_runs_total}",
        ]
        return "\n".join(lines) + "\n"

    def get_about_payload(self) -> dict[str, Any]:
        overview = self.get_overview()
        base_url = f"http://{self.cfg.server.host}:{self.cfg.server.port}"
        sessions = self.db.list_sessions(limit=40)
        rules = self.db.list_rules()
        retro = self.db.list_retro_items(limit=20)

        river_sources: list[dict[str, Any]] = []
        for s in sessions[:18]:
            river_sources.append(
                {
                    "name": s.title,
                    "kind": s.client,
                    "signal_only": s.status == SessionStatus.PENDING,
                }
            )
        for r in [rule for rule in rules if rule.status.value in ACTIVE_RULE_STATUSES][:12]:
            river_sources.append(
                {
                    "name": r.title,
                    "kind": "rule",
                    "signal_only": r.status != RuleStatus.VERIFIED_ACTIVE,
                }
            )
        for item in retro[:10]:
            river_sources.append(
                {
                    "name": item.summary[:42],
                    "kind": "retro",
                    "signal_only": True,
                }
            )

        return {
            "site": overview["site"],
            "metrics": overview["metrics"],
            "endpoints": {
                "portal_url": base_url,
                "mcp_http_url": f"{base_url}/mcp",
                "mcp_stdio_cmd": "flywheel mcp-stdio",
                "llms_txt_url": f"{base_url}/llms.txt",
            },
            "mcp_tools": MCP_TOOL_CATALOG,
            "llms_txt": self.build_llms_txt(),
            "river_sources": river_sources,
            "recent_rules": overview["recent_rules"],
        }
