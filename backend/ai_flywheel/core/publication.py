from __future__ import annotations

import re
from typing import Any

from ai_flywheel import __version__
from ai_flywheel.adapters.runners.contracts import SUPPORTED_TARGET_KINDS
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.activation import ActivationEngine
from ai_flywheel.core.pipeline.constants import NODE_TEMPLATES
from ai_flywheel.core.policies import PolicyEngine
from ai_flywheel.models import (
    OutcomeOrigin,
    RetroItem,
    RetroStatus,
    RuleRecord,
    RuleStatus,
    SessionStatus,
    WorkflowRunRecord,
)
from ai_flywheel.storage.db import FlywheelDB


FLYWHEEL_VERSION = __version__

# The rule states that count as "in force". A retired, dormant or
# needs-revision rule is not one of them and must not be shown as such.
ACTIVE_RULE_STATUSES = frozenset(
    {RuleStatus.VERIFIED_ACTIVE.value, RuleStatus.UNVERIFIED_ACTIVE.value}
)

# ---------------- the public whitelist ----------------
# A public export is a whitelist, field by field. It is never "the local view with the
# private parts taken out": a title, a summary, a path or a node payload is free text that
# can name a person, a project or a local directory, and no redaction can tell which of its
# words those are. So text a person or a model wrote does not enter a public export at all;
# what does is a status from a closed list, a count, a system timestamp, or a field of the
# built-in default profile. Every list below is closed: a stored value outside it leaves
# as "other", not as itself.

#: The shape of a batch date; anything else is exported empty.
_BATCH_DATE_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")

PUBLIC_RUN_TRIGGERS = frozenset({"scheduled", "api", "cli", "manual", "seed", "test"})
PUBLIC_RUN_PHASES = frozenset({"daily", "weekly", "both", "auto"})
PUBLIC_WRITE_ACTIONS = frozenset({"create", "update", "register_rule"})
PUBLIC_WRITE_TARGET_KINDS = frozenset(SUPPORTED_TARGET_KINDS)
PUBLIC_NODE_IDS = frozenset(node_id for node_id, _, _ in NODE_TEMPLATES)
PUBLIC_RETRO_SEVERITIES = frozenset({"info", "warning", "high"})
PUBLIC_QUEUE_SUMMARY_KEYS = ("total", "by_status", "by_channel", "estimated_batches")
PUBLIC_SAFETY_VALVES = (
    "workflow_enabled",
    "cli_execution_enabled",
    "skill_write_enabled",
    "auto_approve_writes",
    "git_closure_enabled",
)
PUBLIC_LOCK_KEYS = ("acquired_at", "expires_at", "heartbeat_at")
PUBLIC_SNAPSHOT_SCHEMA_VERSION = 2

#: How a public export names what feeds the portal's "river": by kind, never by content.
PUBLIC_SOURCE_NAMES = {"session": "会话信号", "rule": "规则信号", "retro": "复盘信号"}

_OUTSIDE_VOCABULARY = "other"

_ISO_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)?$"
)


def _listed(value: Any, allowed: frozenset[str]) -> str:
    """A stored value when it is in the closed list, ``"other"`` when it is not."""
    return value if isinstance(value, str) and value in allowed else _OUTSIDE_VOCABULARY


def _timestamp(value: Any) -> str | None:
    """A validated ISO-8601 datetime timestamp; free text, date-only or bad separators never leave a public export."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or len(raw) > 64 or not _ISO_TIMESTAMP_RE.match(raw):
        return None
    try:
        from datetime import datetime

        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return parsed.isoformat()
    except ValueError:
        return None


def public_rule(rule: RuleRecord) -> dict[str, Any]:
    """What a public export shows of one rule: its state and its counters.

    Nothing a person or a model wrote is in it — not the title, not the triggers, the
    checks or the forbidden routes, not the session it came from, and not
    ``source_pointers``: those name the local transcript and note files the evidence sits
    in, and a file name is as local as a path. The export carries how many there are.
    """
    return {
        "status": rule.status.value,
        "version": rule.version,
        "hit_count": rule.hit_count,
        "natural_pass_count": rule.natural_pass_count,
        "recurrence_count": rule.recurrence_count,
        "trigger_count": len(rule.triggers),
        "check_count": len(rule.checklist),
        "forbidden_route_count": len(rule.forbidden_routes),
        "source_pointer_count": len(rule.source_pointers),
        "last_hit_at": _timestamp(rule.last_hit_at),
        "dormant_at": _timestamp(rule.dormant_at),
        "effective_from": _timestamp(rule.effective_from),
        "effective_to": _timestamp(rule.effective_to),
        "created_at": _timestamp(rule.created_at),
        "updated_at": _timestamp(rule.updated_at),
    }


def public_run(run: WorkflowRunRecord) -> dict[str, Any]:
    """What a public export shows of one run: when, what phase, how it ended, how much.

    Left out is everything the run says in words: the digest, the error, the admitted
    sessions, the title and the preview of a planned write, and every path. A node is
    exported only under one of the fixed node ids; a planned write only as its kind and
    action from the closed lists.
    """
    return {
        "batch_date": run.batch_date if _BATCH_DATE_RE.match(run.batch_date or "") else "",
        "batch_seq": run.batch_seq,
        "trigger": _listed(run.trigger, PUBLIC_RUN_TRIGGERS),
        "phase": _listed(run.phase, PUBLIC_RUN_PHASES),
        "status": run.status.value,
        "started_at": _timestamp(run.started_at),
        "finished_at": _timestamp(run.finished_at),
        "session_count": len(run.admitted_sessions),
        "node_count": len(run.nodes),
        "planned_write_count": len(run.planned_writes),
        "nodes": [
            {
                "node_id": node.node_id,
                "status": node.status.value,
                "started_at": _timestamp(node.started_at),
                "finished_at": _timestamp(node.finished_at),
                "duration_ms": node.duration_ms,
                "check_count": len(node.internal_checks),
                "artifact_count": len(node.artifacts),
            }
            for node in run.nodes
            if node.node_id in PUBLIC_NODE_IDS
        ],
        "planned_writes": [
            {
                "target_kind": _listed(write.target_kind, PUBLIC_WRITE_TARGET_KINDS),
                "action": _listed(write.action, PUBLIC_WRITE_ACTIONS),
                "requires_approval": bool(write.requires_approval),
            }
            for write in run.planned_writes
        ],
    }


def public_retro(item: RetroItem) -> dict[str, Any]:
    """What a public export shows of one retro item: its kind, weight and state."""
    return {
        "kind": item.kind.value,
        "severity": _listed(item.severity, PUBLIC_RETRO_SEVERITIES),
        "status": item.status.value,
        "created_at": _timestamp(item.created_at),
    }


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
    """Single read model shared by Web Portal, REST API v1, MCP Resources, and /llms.txt.

    Inspired by AIHOT's publication/ invariant: all consumers read identical numbers.
    ``public_mode`` projects every record through the whitelist above and reads the site
    profile of the built-in default file alone; the private portal reads its own local view
    unchanged. There is no switch that turns the projection off: a public export without
    it would be the local view.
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

    def get_overview(self, public_mode: bool = False) -> dict[str, Any]:
        # A public export shows the site profile of the built-in default file, never the
        # one merged with an external override: the motto, the subtitle or the owner name
        # a private profile sets belong to the local portal.
        site = self.policies.load_public_site_profile() if public_mode else self.policies.load_site_profile()
        rules = self.db.list_rules()
        runs = self.db.list_workflow_runs(limit=20)
        preflight_count = self.db.count_preflights()

        # The counts are exact: they come from COUNT(*), not from a page of rows.
        # A page would cap the number at its size and the portal would say
        # "20 sessions" on a store that holds 200.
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
        # Only the rules that are in force are shown as active ones; a retired
        # or dormant rule would otherwise be counted and labelled as if it were.
        active_rules = [r for r in rules if r.status.value in ACTIVE_RULE_STATUSES]
        open_retro = sorted(
            [
                *self.db.list_retro_items(status=RetroStatus.OPEN.value, limit=5),
                *self.db.list_retro_items(status=RetroStatus.IN_REVIEW.value, limit=5),
            ],
            key=lambda item: item.created_at,
            reverse=True,
        )[:5]

        # No local Skill is probed for a public export: their names are the local set.
        skills = [] if public_mode else self.activation.probe_local_skills()
        queue_summary: dict[str, Any] = self.db.summarize_queue(
            max_sessions_per_run=self.cfg.workflow.max_sessions_per_run
        )
        valves = self.cfg.safety_valves
        lock = self.db.get_workflow_lock()
        if public_mode:
            queue_summary = {key: queue_summary.get(key) for key in PUBLIC_QUEUE_SUMMARY_KEYS}
            # The client names of the queue stay local: which clients this installation
            # serves is its own business.
            safety_valves: dict[str, Any] = {key: bool(getattr(valves, key)) for key in PUBLIC_SAFETY_VALVES}
            safety_valves["model_execution_enabled"] = bool(valves.effective_model_execution_enabled)
            workflow_lock: dict[str, Any] | None = (
                {key: _timestamp(lock.get(key)) for key in PUBLIC_LOCK_KEYS} if lock else None
            )
        else:
            safety_valves = valves.model_dump(mode="json")
            workflow_lock = lock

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
                "open_retro_count": open_retro_count,
                "workflow_runs_total": workflow_runs_total,
                "probed_skills_count": len(skills),
            },
            "latest_run": (
                (public_run(latest_run) if public_mode else latest_run.model_dump(mode="json"))
                if latest_run
                else None
            ),
            "recent_rules": [
                public_rule(r) if public_mode else r.model_dump(mode="json")
                for r in active_rules[:6]
            ],
            "recent_retro": [
                public_retro(r) if public_mode else r.model_dump(mode="json") for r in open_retro[:5]
            ],
            "queue_summary": queue_summary,
            "safety_valves": safety_valves,
            "workflow_lock": workflow_lock,
        }

    def build_llms_txt(self) -> str:
        overview = self.get_overview(public_mode=True)
        brand = overview["site"].get("brand", {})
        metrics = overview["metrics"]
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
            f"- Preflight Activations: {metrics['preflight_activations']}",
            f"- Active Rules: {metrics['rules_by_status']['verified_active']} verified / {metrics['rules_by_status']['unverified_active']} unverified",
            f"- Open Retro Items: {metrics['open_retro_count']}",
            f"- Workflow Runs: {metrics['workflow_runs_total']}",
        ]
        return "\n".join(lines) + "\n"

    def get_about_payload(self, public_mode: bool = False) -> dict[str, Any]:
        overview = self.get_overview(public_mode=public_mode)
        base_url = "" if public_mode else f"http://{self.cfg.server.host}:{self.cfg.server.port}"
        sessions = self.db.list_sessions(limit=40)
        rules = self.db.list_rules()
        retro = self.db.list_retro_items(limit=20)

        river_sources: list[dict[str, Any]] = []
        for s in sessions[:18]:
            river_sources.append(
                {
                    # In public mode a source is named by its kind alone: a session title
                    # and a client name are both local text.
                    "name": s.title if not public_mode else PUBLIC_SOURCE_NAMES["session"],
                    "kind": s.client if not public_mode else "session",
                    "signal_only": s.status == SessionStatus.PENDING,
                }
            )
        for r in [rule for rule in rules if rule.status.value in ACTIVE_RULE_STATUSES][:12]:
            river_sources.append(
                {
                    "name": r.title if not public_mode else PUBLIC_SOURCE_NAMES["rule"],
                    "kind": "rule",
                    "signal_only": r.status != RuleStatus.VERIFIED_ACTIVE,
                }
            )
        for item in retro[:10]:
            river_sources.append(
                {
                    "name": item.summary[:42] if not public_mode else PUBLIC_SOURCE_NAMES["retro"],
                    "kind": "retro",
                    "signal_only": True,
                }
            )

        return {
            "site": overview["site"],
            "metrics": overview["metrics"],
            "endpoints": {
                "portal_url": "/" if public_mode else base_url,
                "mcp_http_url": f"{base_url}/mcp",
                "mcp_stdio_cmd": "flywheel mcp-stdio",
                "llms_txt_url": f"{base_url}/llms.txt",
                "overview_api_url": f"{base_url}/api/v1/overview",
            },
            "mcp_tools": MCP_TOOL_CATALOG,
            "llms_txt": self.build_llms_txt(),
            "river_sources": river_sources,
            "recent_rules": overview["recent_rules"],
        }

    def export_public_snapshot(self) -> dict[str, Any]:
        """The public snapshot: the same whitelist as the public overview, as one file.

        Shared by ``GET /api/v1/public-snapshot`` and ``flywheel export-public``, so the
        two cannot drift apart.
        """
        return {
            "schema_version": PUBLIC_SNAPSHOT_SCHEMA_VERSION,
            "overview": self.get_overview(public_mode=True),
            # Metadata of the built-in default policies alone, never the merged policy set:
            # a private override, a web override or a custom policy cannot reach it.
            "policies": {
                pid: {k: v for k, v in pol.items() if not k.startswith("_")}
                for pid, pol in self.policies.list_public_default_policies().items()
            },
            "rules": [public_rule(rule) for rule in self.db.list_rules()],
            "runs": [public_run(run) for run in self.db.list_workflow_runs(limit=10)],
        }
