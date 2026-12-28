from __future__ import annotations

import copy
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, PrivateAttr, field_validator

from ai_flywheel.core.privacy import find_secret_shape


def _normalize_workspace_project_rules(rules: Any) -> list[dict[str, Any]]:
    """Accept either ``[{"project": name, "patterns": [...]}]`` or ``{name: [...]}``."""
    if isinstance(rules, list):
        return [rule for rule in rules if isinstance(rule, dict)]
    if isinstance(rules, dict):
        out: list[dict[str, Any]] = []
        for proj_name, patterns in rules.items():
            proj = str(proj_name or "").strip()
            if not proj:
                continue
            if isinstance(patterns, (list, tuple)):
                pat_list = [str(p).strip() for p in patterns if str(p).strip()]
            elif isinstance(patterns, str) and patterns.strip():
                pat_list = [patterns.strip()]
            else:
                pat_list = []
            if pat_list:
                out.append({"project": proj, "patterns": pat_list})
        return out
    return []


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override into base without mutating inputs."""
    merged = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], val)
        else:
            merged[key] = copy.deepcopy(val)
    return merged


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    data_dir: str = "./data"
    # Extra Host names the portal (and MCP HTTP) accept besides loopback
    # (`127.0.0.1`, `localhost`, `[::1]`, any port). Entries are host names without a
    # port; IPv6 literals may be written bracketed. Default is empty: loopback only.
    allowed_hosts: list[str] = Field(default_factory=list)
    # Extra exact origins allowed to call the portal API cross-origin, in the form
    # `scheme://host[:port]` (for example `https://app.example.com`). Same-origin
    # requests are always allowed; another loopback port is not allowed by default.
    allowed_origins: list[str] = Field(default_factory=list)


class ProfileConfig(BaseModel):
    default_dir: str = "./profile"
    override_dir: str | None = None


class CapabilitiesConfig(BaseModel):
    skills_dirs: list[str] = Field(default_factory=list)


class ScanSourceConfig(BaseModel):
    client: str
    path: str
    glob: str = "**/*.jsonl"


class SessionTriageConfig(BaseModel):
    enabled: bool = True
    min_chars: int = 600
    gray_workspace_min_chars: int = 1500
    min_turns: int = 2
    exclude_filename_prefixes: list[str] = Field(
        default_factory=lambda: ["agent-", "subagent-", "warmup-"]
    )
    exclude_content_prefixes: list[str] = Field(default_factory=list)
    # Workspace path → project name mapping. Each rule is
    # ``{"project": "<name>", "patterns": ["<path segment or substring>", ...]}``;
    # the workspace is normalized (``\`` → ``/``, lower case) and the first rule whose
    # pattern matches a path segment or a substring names the project. Rules are matched
    # in order, so the order is the precedence. Business project names are private: put
    # them in ``<profile.override_dir>/project_mappings.yaml`` rather than in this
    # repository. Empty means "no mapping": the project stays whatever the caller said.
    workspace_project_rules: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("workspace_project_rules", mode="before")
    @classmethod
    def _coerce_workspace_project_rules(cls, value: Any) -> list[dict[str, Any]]:
        if value is None:
            return []
        if isinstance(value, dict):
            return _normalize_workspace_project_rules(value)
        return value
    # Phrases that identify a controlled knowledge-base write dispatch in this
    # installation (see `is_controlled_write_dispatch`): a heading of its dispatch
    # template, the name of its writer skill. A session whose only instruction
    # carries one is the writing of a document, not a conversation to distill, and
    # is excluded. The built-in rule already recognises a dispatch that hands over
    # an approved write-set and names the write contract; a phrase only one
    # installation uses belongs here, in the private configuration, never in the code.
    controlled_write_markers: list[str] = Field(default_factory=list)
    project_workspace_patterns: list[str] = Field(
        default_factory=lambda: ["projects", "github", "repos", "workspace", "wiki", "src", "ideaprojects"]
    )
    temp_workspace_patterns: list[str] = Field(
        default_factory=lambda: ["chat", "temp", "tmp", "scratch", "desktop", "downloads"]
    )
    exclude_workspace_patterns: list[str] = Field(
        default_factory=lambda: ["node_modules", ".cache"]
    )


class SessionsConfig(BaseModel):
    scan_sources: list[ScanSourceConfig] = Field(default_factory=list)
    # Codex strict-archive sources: only sessions that land in one of these
    # archive directories (or are declared explicitly through MCP / the portal)
    # enter the distill queue. An active, unarchived session is never queued.
    codex_archive_sources: list[ScanSourceConfig] = Field(default_factory=list)
    triage: SessionTriageConfig = Field(default_factory=SessionTriageConfig)
    # Distill queue: per-item character cap (a larger session is compacted, then
    # split into ordered chunks 1/N..N/N), the retry budget before a poison item
    # is isolated into the dead-letter state, and the interval of the background
    # archive reconciliation loop that the serve role runs.
    queue_max_item_chars: int = 24000
    queue_max_retries: int = 3
    codex_archive_sync_interval_seconds: int = 60
    # How long an Antigravity transcript must have gone unchanged before a
    # passive scan reads it, in seconds (900 = 15 minutes). Antigravity keeps no
    # archive directory that marks a finished conversation, so a transcript that
    # still changes in place is an ongoing one: the scan leaves it out of the
    # pass and picks it up once it has gone quiet. 0 switches the window off.
    scan_quiet_window_seconds: int = Field(default=900, ge=0)


class KnowledgeSinkConfig(BaseModel):
    type: str = "builtin_kb"  # builtin_kb | local_markdown_wiki
    root: str = "./data/knowledge"
    allowed_write_prefixes: list[str] = Field(
        default_factory=lambda: ["lessons/", "topics/", "projects/"]
    )
    max_write_set: int = 8

    # D4 (2026-11-23): P04 write gate for a schema-governed Markdown Wiki.
    # The gate is contract-driven: it reads .wiki-schema.md at the sink root.
    # Script paths stay empty by default so the public repo carries no personal
    # absolute paths; a private flywheel.yaml (gitignored) or the env vars below
    # supply them.  When the sink root is a Wiki and scripts are required but
    # missing, writes fail closed instead of silently skipping index/validator.
    wiki_gate_enabled: bool = True
    wiki_gate_require_scripts: bool = True
    # Neutral name of the post-write verification hook (SchemaWriteGate). Any
    # schema-governed root can supply one; it need not be a Wiki-specific D2 script.
    postflight_hook_script: str = ""
    # Legacy name of the same hook. Kept 100% backward compatible: existing
    # configurations and env vars keep working, and `effective_postflight_script`
    # falls back to it whenever the neutral name is unset.
    wiki_d2_postflight_script: str = ""
    wiki_lint_script: str = ""
    wiki_python: str = ""
    wiki_bash: str = "bash"
    wiki_gate_timeout_seconds: int = 300
    wiki_gate_evidence_dir: str = ""
    # Differential postflight (opt-in). The core validator behind many postflight hooks
    # judges the whole Wiki, so one standing error anywhere blocks every future write.
    # When on, the sink first invokes the same hook with `--phase pre` (read-only: the
    # hook must only run its checks and print its issue list), keeps that JSON as the
    # pre-write baseline and passes it to the post-write call as `--baseline <path>`.
    # The hook then blocks only on errors that are new against the baseline or that sit
    # on a written file; standing debt elsewhere is reported, not fatal. Off by default:
    # a hook that does not know `--phase pre` keeps the exact legacy contract.
    postflight_baseline: bool = False
    # Batch D2 postflight (default on): when P04 writes multiple knowledge documents in
    # one batch on a schema-governed Wiki, run D2 preflight once before the loop and
    # postflight once over the combined write-set after the loop, instead of 2*N per-doc
    # subprocesses. Any batch postflight failure rolls back every document and index
    # written in the batch using its captured preimage bytes (reverse order) and resyncs.
    batch_postflight: bool = True
    # Name of the environment variable the D2 script reads as its work root. Empty means
    # the neutral default (FLYWHEEL_WORK_ROOT); a deployment whose script expects a
    # legacy name sets it here (or via the FLYWHEEL_D2_WORK_ROOT_ENV variable).
    wiki_d2_work_root_env: str = ""

    # Catch-all project for knowledge documents routed on EVIDENCE, i.e. plans of the zero-config
    # dry_run planner (source session's workspace path first, then project identifiers in the draft).
    # api / cli plans declare their route in the P03 plan and are never redirected here: a note that
    # is declared unattributed, or whose declaration is contradicted by the evidence, is skipped and
    # surfaced. Set this to a project directory name (a folder under the projects partition that
    # has 实战笔记/) to catch the evidence-routed cards instead.
    practice_fallback_project: str = ""

    # Opt-in P04 audit trail: after a batch's writes are verified, commit exactly those
    # written files to the local Git repository they live in (one commit per repository,
    # only the written paths staged, never a push). A path outside a repository, a missing
    # git binary or a failing commit is recorded as an audit event and never fails P04.
    auto_git_commit: bool = False

    # Explicit override for the empty-root guard of `sync_fts_index` (default off). While
    # the knowledge root holds nothing to index but the index table still has rows (no
    # candidate document because the root was deleted or emptied, or candidate files that
    # are all 0 bytes), a full rebuild is skipped and the table is kept with a WARNING in
    # the log. Turning this on lets that rebuild run and replace the table with what the
    # root holds.
    allow_empty_root_rebuild: bool = False

    @property
    def effective_postflight_script(self) -> str:
        """The post-write hook that actually runs.

        The neutral `postflight_hook_script` wins; the legacy `wiki_d2_postflight_script`
        stays a fully supported alias and is used whenever the neutral name is blank.
        """
        return self.postflight_hook_script.strip() or self.wiki_d2_postflight_script.strip()


class WorkflowConfig(BaseModel):
    schedule_enabled: bool = False
    daily_cron: str = "0 20 * * *"
    friday_weekly_enabled: bool = True
    approval_mode: str = "always"  # smart | always | auto
    high_write_count_threshold: int = 6
    # Optional smart-approval stratification & same-batch split (all off by default so public
    # safety defaults remain unchanged):
    #   smart_auto_approve_incidents      - non-private incident cards pass without pausing under smart/auto.
    #   smart_auto_approve_project_config - non-private project-config pages pass under smart; pages that
    #                                       declare sensitivity: private_sensitive or contains_credentials: true
    #                                       (draft OR existing file on disk) ALWAYS require manual approval.
    #   split_routine_and_sensitive       - under smart mode, mixed batches auto-execute routine items first
    #                                       (PASS) and spawn a follow-up approval run (trigger="approval_split")
    #                                       carrying only the sensitive items.
    smart_auto_approve_incidents: bool = False
    smart_auto_approve_project_config: bool = False
    split_routine_and_sensitive: bool = False
    max_writes_per_run: int = 8
    # Project-domain increment pages (the table / configuration / architecture /
    # algorithm pages the mounted Wiki's `deposit_routing` names) are counted
    # apart from every other write item, under this cap: an investigation that
    # touches several tables must not crowd the main experience card or a rule
    # out of the plan. 0 plans no domain page. Whatever the two caps allow, the
    # batch as a whole still ends at `knowledge_sink.max_write_set` physical
    # paths, and the high-write approval threshold counts the final items.
    max_domain_writes_per_run: int = Field(default=8, ge=0, le=32)
    # Per-run cap on skill_improvement items (0 = unlimited). Excess valid Skill proposals
    # are recorded in PlanDiagnostics.deferred_skill_candidates rather than dropped as errors.
    max_skill_writes_per_run: int = Field(default=0, ge=0, le=16)
    # When true, daily batches (phase == "daily") defer new Skill creation (action == "create")
    # to the weekly review while still permitting incremental Skill updates (action == "update").
    skill_create_weekly_only: bool = False
    auto_approve_writes: bool = False
    max_sessions_per_run: int = 10
    max_chars_per_run: int = 180000
    # How late the daily_flywheel job may still run after its fire time. A host
    # that slept or was busy past the cron time resumes the batch on wake-up
    # instead of losing it; 14400 is four hours. The same value bounds the
    # window in which a missed fire (the service was not running at all) is
    # caught up by the recovery loop.
    misfire_grace_seconds: int = Field(default=14400, ge=60)
    # Serve role only: when today's scheduled fire was missed and the grace
    # window is still open, the recovery loop starts one catch-up batch
    # (trigger="scheduled") instead of only recording the miss.
    catchup_missed_schedule: bool = True


class CliRunnerConfig(BaseModel):
    command: str = ""
    args: list[str] = Field(default_factory=list)
    timeout_seconds: int = 180
    working_dir: str | None = None


class ApiRunnerConfig(BaseModel):
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    timeout_seconds: int = 240
    extra_headers: dict[str, str] = Field(default_factory=dict)
    # Reasoning effort sent to an OpenAI-compatible endpoint ("low", "medium", "high").
    # Empty means the parameter is omitted from the request, which keeps the runner portable
    # to endpoints that do not know it. A non-empty value also enters the cache key: a
    # different effort asks a different question and must not hit an older reply.
    reasoning_effort: str = ""
    # How many times a timed-out or refused connection is retried at once (no backoff).
    # 0 disables the retry; 1 means one extra attempt after the first one.
    transport_retries: int = 1
    # How much of one session's text the P02 review prompt may carry, in
    # characters (default 16000, range 2000..64000). A session longer than this
    # keeps its head and its tail around one explicit omission marker; a session
    # within the budget is carried whole, so a root cause in the middle of a long
    # investigation reaches the reviewer.
    p02_session_char_limit: int = Field(default=16000, ge=2000, le=64000)
    # Top-K bounds for the P02 prompt's auxiliary context (feat-lean-context-loading).
    # Skills are ranked by token overlap with this batch's session text and their
    # descriptions cut to 60 characters; observations and preflight rules are capped
    # to keep the review prompt bounded.
    p02_max_skills: int = Field(default=15, ge=1, le=120)
    p02_max_observations: int = Field(default=10, ge=1, le=100)
    p02_max_preflight_rules: int = Field(default=10, ge=1, le=50)
    # Per-stage model layering. Each key falls back to `model` / `reasoning_effort`
    # when empty, so a configuration written before these keys existed keeps its
    # meaning. The effective pair of a stage enters the api_cache key: switching
    # a stage to another model never reuses the reply the old one produced.
    review_model: str = ""
    review_reasoning_effort: str = ""
    plan_model: str = ""
    plan_reasoning_effort: str = ""
    # Structured JSON output mode: "auto" sends response_format={"type":"json_object"} and
    # falls back once per endpoint on HTTP 400/422; "json_object" always sends it; "off" omits it.
    json_mode: Literal["auto", "json_object", "off"] = "auto"


class RunnerConfig(BaseModel):
    mode: str = "dry_run"  # dry_run | api | cli
    api: ApiRunnerConfig = Field(default_factory=ApiRunnerConfig)
    cli: CliRunnerConfig = Field(default_factory=CliRunnerConfig)


class WebhookDeliveryConfig(BaseModel):
    """A generic JSON webhook: the outbound channel that is not tied to one vendor.

    Every string the channel sends passes the privacy gate first, and the payload
    is signed when ``secret`` is set. The secret is never logged and is masked in
    every configuration dump.
    """

    enabled: bool = False
    url: str = ""
    # Optional HMAC-SHA256 signing key. When non-empty, every request carries
    # ``X-Flywheel-Signature: sha256=<hex>`` over the raw UTF-8 JSON body.
    secret: str = ""
    timeout_seconds: int = 10
    # Routine 'fyi' notices are opt-in; approval and failure notices are not.
    notify_on_fyi: bool = False


class FeishuCliConfig(BaseModel):
    enabled: bool = False
    command: str = "lark-cli"
    # Extra argv inserted between the resolved executable and the subcommand
    # (test doubles inject e.g. ["path/to/fake_lark_cli.py"] with command = python).
    command_args: list[str] = Field(default_factory=list)
    identity: str = "bot"
    user_id: str = ""
    chat_id: str = ""
    notify_on_fyi: bool = False
    # Interactive approval cards (feat-feishu-approval-card-loop). Changes to
    # command / command_args / identity only take effect after a restart.
    interactive: bool = False
    approver_open_ids: list[str] = Field(default_factory=list)

    @property
    def effective_approver_ids(self) -> list[str]:
        """Deduplicated, order-stable approver set: non-blank approver_open_ids plus a non-blank user_id."""
        seen: list[str] = []
        for raw in [*self.approver_open_ids, self.user_id]:
            val = raw.strip()
            if val and val not in seen:
                seen.append(val)
        return seen

    @property
    def interaction_ready(self) -> bool:
        """Interactive mode entry conditions: private-chat recipient, bot identity, non-empty approvers."""
        return bool(self.enabled and self.interactive and self.user_id and self.identity == "bot" and self.effective_approver_ids)


class DeliveryConfig(BaseModel):
    """The P07 delivery channels.

    A ``flywheel.yaml`` written before v1.0 may still name the retired ``git_closure``
    block and the ``safety_valves.git_closure_enabled`` valve: unknown keys are ignored
    on load and dropped at the next save. The Git audit trail is
    ``knowledge_sink.auto_git_commit``.
    """

    local_portal: bool = True
    webhook: WebhookDeliveryConfig = Field(default_factory=WebhookDeliveryConfig)
    feishu_cli: FeishuCliConfig = Field(default_factory=FeishuCliConfig)


class SafetyValvesConfig(BaseModel):
    workflow_enabled: bool = True
    cli_execution_enabled: bool = True
    # The truthful name of the model-execution valve: it gates every runner that
    # calls a model or a local CLI. `None` means "follow cli_execution_enabled",
    # so a configuration written before this field existed keeps its meaning.
    model_execution_enabled: bool | None = None
    skill_write_enabled: bool = True
    auto_approve_writes: bool = False
    # There is deliberately no valve for the public export: it always projects through
    # a field whitelist (`core/publication.py`). A switch that turned that off would turn
    # a public export into the local view, and a key of this name in an older
    # `flywheel.yaml` is simply ignored.

    @property
    def effective_model_execution_enabled(self) -> bool:
        """Whether a runner may call a model or a local CLI.

        `model_execution_enabled` is the name that says what it does; the older
        `cli_execution_enabled` is kept for backward compatibility and decides
        whenever the new field is unset.
        """
        if self.model_execution_enabled is not None:
            return bool(self.model_execution_enabled)
        return bool(self.cli_execution_enabled)


class SupervisorConfig(BaseModel):
    """The service identity an external supervisor uses to track and review batches.

    Off by default. The credential itself is never part of this configuration:
    the configuration only says which file holds it, so no export of the
    configuration can carry the token.
    """

    enabled: bool = False
    # Empty means `<data_dir>/supervisor.token`; anything else is resolved like
    # every other path here (an absolute path stays, a relative one is against
    # the runtime root).
    token_file: str = ""


class GovernanceConfig(BaseModel):
    """High-order rule governance thresholds and parked blind-test auto-pruning."""

    max_active_rules: int = Field(default=15, ge=1, le=200)
    park_after_days: int = Field(default=60, ge=1, le=3650)
    park_retire_days: int = Field(default=14, ge=1, le=3650)
    block_single_project_rules: bool = True
    # Weekly dream: a low-severity single-occurrence observation gone this long
    # without recurrence is archived automatically.
    stale_observation_days: int = Field(default=14, ge=1, le=365)


class ContextBudgetConfig(BaseModel):
    """Per-layer and total character budgets for one preflight `compact_context`.

    Layers are trimmed inside themselves first; the total is the last line of
    defence. Collaboration red lines, hard-gate / anti-laziness core lines and
    the execution-mode closing reminder are never trimmed.
    """

    total_chars: int = Field(default=2400, ge=600)
    policy_chars: int = Field(default=900, ge=100)
    rules_chars: int = Field(default=700, ge=100)
    skills_chars: int = Field(default=400, ge=50)
    knowledge_chars: int = Field(default=300, ge=50)
    reminder_chars: int = Field(default=120, ge=50)


class LeanContextConfig(BaseModel):
    """Lean preflight context loading.

    One master switch for the whole feature so it can be rolled back in a
    single line: knowledge project scoping and zero-help card exclusion,
    skill / rule dispatch tightening, the merged policy block and the layered
    context budget. With `enabled: false` every one of them behaves exactly as
    before the change; receipts still record `used_chars` and `elapsed_ms`.
    """

    enabled: bool = True
    # A knowledge card surfaced at least this often without ever being helped
    # or cited is kept out of preflight results (direct search is unaffected).
    zero_help_surface_threshold: int = Field(default=15, ge=1)
    # Upper bound of knowledge pointers per turn; pointers must still pass the
    # relevance gates, so fewer than this is the normal case.
    knowledge_max_pointers: int = Field(default=4, ge=0, le=8)
    # Skills need a primary hit (rule-bound or name) to qualify and at most this
    # many are suggested per turn, in every mode.
    skill_max_per_turn: int = Field(default=3, ge=1, le=10)
    # A rule whose `projects` is only `generic` needs at least this many signal
    # hits (triggers or title tokens) to be injected.
    rule_generic_min_hits: int = Field(default=2, ge=1)
    context_budget: ContextBudgetConfig = Field(default_factory=ContextBudgetConfig)


class FlywheelConfig(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    profile: ProfileConfig = Field(default_factory=ProfileConfig)
    capabilities: CapabilitiesConfig = Field(default_factory=CapabilitiesConfig)
    sessions: SessionsConfig = Field(default_factory=SessionsConfig)
    knowledge_sink: KnowledgeSinkConfig = Field(default_factory=KnowledgeSinkConfig)
    workflow: WorkflowConfig = Field(default_factory=WorkflowConfig)
    governance: GovernanceConfig = Field(default_factory=GovernanceConfig)
    runner: RunnerConfig = Field(default_factory=RunnerConfig)
    delivery: DeliveryConfig = Field(default_factory=DeliveryConfig)
    safety_valves: SafetyValvesConfig = Field(default_factory=SafetyValvesConfig)
    supervisor: SupervisorConfig = Field(default_factory=SupervisorConfig)
    lean_context: LeanContextConfig = Field(default_factory=LeanContextConfig)

    # Resolved runtime root (not serialized to YAML)
    base_dir: Path = Field(default_factory=lambda: Path.cwd(), exclude=True)
    config_path: Path | None = Field(default=None, exclude=True)
    _external_workspace_project_rules: list[dict[str, Any]] = PrivateAttr(default_factory=list)
    _external_exclude_content_prefixes: list[str] = PrivateAttr(default_factory=list)

    def resolve_path(self, raw: str) -> Path:
        expanded = Path(os.path.expanduser(raw))
        if expanded.is_absolute():
            return expanded
        return (self.base_dir / expanded).resolve()

    @property
    def data_path(self) -> Path:
        return self.resolve_path(self.server.data_dir)

    @property
    def db_path(self) -> Path:
        return self.data_path / "flywheel.db"

    @property
    def receipts_dir(self) -> Path:
        return self.data_path / "receipts"

    @property
    def default_profile_path(self) -> Path:
        candidate = self.resolve_path(self.profile.default_dir)
        if candidate.exists():
            return candidate
        # When launched with an external --config / FLYWHEEL_CONFIG (so base_dir
        # points outside the checkout), fall back to the bundled profile/.
        if self.profile.default_dir in {"./profile", "profile"}:
            bundled = (Path(__file__).resolve().parents[2] / "profile").resolve()
            if bundled.exists():
                return bundled
        return candidate

    @property
    def override_profile_path(self) -> Path | None:
        if not self.profile.override_dir:
            return None
        return self.resolve_path(self.profile.override_dir)

    @property
    def knowledge_root_path(self) -> Path:
        if self.knowledge_sink.type == "builtin_kb":
            return self.resolve_path(self.knowledge_sink.root or "./data/knowledge")
        return self.resolve_path(self.knowledge_sink.root)

    @property
    def wiki_gate_evidence_path(self) -> Path:
        raw = self.knowledge_sink.wiki_gate_evidence_dir or (self.data_path / "wiki-gate")
        return self.resolve_path(str(raw))

    @property
    def primary_skills_dir(self) -> Path:
        if self.capabilities.skills_dirs:
            return self.resolve_path(self.capabilities.skills_dirs[0])
        return self.data_path / "skills"

    @property
    def supervisor_token_path(self) -> Path:
        """The file the supervisor's credential is read from, request by request."""
        if self.supervisor.token_file:
            return self.resolve_path(self.supervisor.token_file)
        return self.data_path / "supervisor.token"

    @property
    def effective_auto_approve(self) -> bool:
        """Whether writes may be approved without a human.

        The safety valve has the last word: `safety_valves.auto_approve_writes =
        False` vetoes auto-approval even when the workflow asks for it
        (`workflow.auto_approve_writes` or `workflow.approval_mode = "auto"`).
        """
        return bool(
            self.safety_valves.auto_approve_writes
            and (self.workflow.auto_approve_writes or self.workflow.approval_mode == "auto")
        )

    @property
    def effective_approval_mode(self) -> str:
        """The approval mode this configuration really runs with.

        `auto` needs the safety valve open. With the valve closed an `auto`
        request is downgraded to `smart` — routine writes pass, sensitive ones
        still wait for a human — instead of bypassing the gate.
        """
        mode = (self.workflow.approval_mode or "always").strip().lower()
        if mode not in {"smart", "always", "auto"}:
            mode = "always"
        if mode == "auto":
            return "auto" if self.safety_valves.auto_approve_writes else "smart"
        if self.effective_auto_approve:
            return "auto"
        return mode


def _apply_env_valves(raw: dict[str, Any]) -> dict[str, Any]:
    valves = raw.setdefault("safety_valves", {})
    env_map = {
        "FLYWHEEL_WORKFLOW_ENABLED": "workflow_enabled",
        "FLYWHEEL_CLI_EXECUTION_ENABLED": "cli_execution_enabled",
        "FLYWHEEL_MODEL_EXECUTION_ENABLED": "model_execution_enabled",
        "FLYWHEEL_AUTO_APPROVE_WRITES": "auto_approve_writes",
    }
    for env_key, field_name in env_map.items():
        val = os.environ.get(env_key)
        if val is not None:
            valves[field_name] = val.strip().lower() in {"1", "true", "yes", "on"}
    return raw


def _apply_env_knowledge_sink(raw: dict[str, Any]) -> dict[str, Any]:
    sink = raw.setdefault("knowledge_sink", {})
    bool_map = {
        "FLYWHEEL_WIKI_GATE_ENABLED": "wiki_gate_enabled",
        "FLYWHEEL_WIKI_GATE_REQUIRE_SCRIPTS": "wiki_gate_require_scripts",
        "FLYWHEEL_POSTFLIGHT_BASELINE": "postflight_baseline",
    }
    for env_key, field_name in bool_map.items():
        val = os.environ.get(env_key)
        if val is not None:
            sink[field_name] = val.strip().lower() in {"1", "true", "yes", "on"}
    str_map = {
        "FLYWHEEL_POSTFLIGHT_HOOK_SCRIPT": "postflight_hook_script",
        "FLYWHEEL_WIKI_D2_POSTFLIGHT": "wiki_d2_postflight_script",
        "FLYWHEEL_WIKI_LINT_SCRIPT": "wiki_lint_script",
        "FLYWHEEL_WIKI_PYTHON": "wiki_python",
        "FLYWHEEL_WIKI_BASH": "wiki_bash",
        "FLYWHEEL_WIKI_GATE_EVIDENCE_DIR": "wiki_gate_evidence_dir",
        "FLYWHEEL_D2_WORK_ROOT_ENV": "wiki_d2_work_root_env",
    }
    for env_key, field_name in str_map.items():
        val = os.environ.get(env_key)
        if val:
            sink[field_name] = val
    timeout = os.environ.get("FLYWHEEL_WIKI_GATE_TIMEOUT")
    if timeout:
        try:
            sink["wiki_gate_timeout_seconds"] = int(timeout)
        except ValueError:
            pass
    return raw


def _apply_env_delivery(raw: dict[str, Any]) -> dict[str, Any]:
    """Environment overrides for the webhook endpoint and its signing secret.

    A deployment can keep the secret entirely out of ``flywheel.yaml`` by setting
    ``FLYWHEEL_WEBHOOK_SECRET``. An empty or absent variable never overwrites a
    configured value.
    """
    webhook = raw.setdefault("delivery", {}).setdefault("webhook", {})
    for env_key, field_name in (
        ("FLYWHEEL_WEBHOOK_URL", "url"),
        ("FLYWHEEL_WEBHOOK_SECRET", "secret"),
    ):
        val = os.environ.get(env_key)
        if val:
            webhook[field_name] = val
    return raw


def _merge_external_project_mappings(cfg: FlywheelConfig) -> None:
    """Merge ``<profile.override_dir>/project_mappings.yaml`` into the triage configuration.

    Private business project names never belong in this public repository: they live in
    the external override directory. The file may carry ``workspace_project_rules`` and
    ``exclude_content_prefixes``; both are merged into ``sessions.triage`` — rules are
    appended after the configured ones, prefixes are unioned. A missing, unreadable or
    malformed file changes nothing.
    """
    override_dir = cfg.override_profile_path
    if override_dir is None:
        return
    path = override_dir / "project_mappings.yaml"
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return
    if not isinstance(loaded, dict):
        return
    triage = cfg.sessions.triage
    rules = loaded.get("workspace_project_rules")
    normalized_rules = _normalize_workspace_project_rules(rules)
    if normalized_rules:
        cfg._external_workspace_project_rules = list(normalized_rules)
        triage.workspace_project_rules = [
            *triage.workspace_project_rules,
            *normalized_rules,
        ]
    prefixes = loaded.get("exclude_content_prefixes")
    if isinstance(prefixes, list):
        existing_prefixes = set(triage.exclude_content_prefixes)
        added_prefixes = [
            str(prefix) for prefix in prefixes if str(prefix).strip() and str(prefix) not in existing_prefixes
        ]
        cfg._external_exclude_content_prefixes = list(dict.fromkeys(added_prefixes))
        triage.exclude_content_prefixes = list(
            dict.fromkeys([*triage.exclude_content_prefixes, *added_prefixes])
        )


def load_config(config_path: str | Path | None = None, base_dir: str | Path | None = None) -> FlywheelConfig:
    """Load flywheel.yaml (or defaults if absent), applying environment safety valves."""
    resolved_base = Path(base_dir).resolve() if base_dir else Path.cwd().resolve()
    target_path: Path | None = None

    if config_path:
        target_path = Path(config_path).resolve()
        if not base_dir:
            resolved_base = target_path.parent
    else:
        env_cfg = os.environ.get("FLYWHEEL_CONFIG")
        if env_cfg:
            target_path = Path(env_cfg).resolve()
            if not base_dir:
                resolved_base = target_path.parent
        else:
            target_path = resolved_base / "flywheel.yaml"  # default load / save location

    raw: dict[str, Any] = {}
    if target_path and target_path.exists():
        loaded = yaml.safe_load(target_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded

    raw = _apply_env_valves(raw)
    raw = _apply_env_knowledge_sink(raw)
    raw = _apply_env_delivery(raw)
    cfg = FlywheelConfig.model_validate(raw)
    cfg.base_dir = resolved_base
    cfg.config_path = target_path
    _merge_external_project_mappings(cfg)
    return cfg


def save_config(cfg: FlywheelConfig, path: Path | None = None) -> Path:
    """Persist runtime config to flywheel.yaml (atomic write)."""
    target = path or cfg.config_path or (cfg.base_dir / "flywheel.yaml")
    target.parent.mkdir(parents=True, exist_ok=True)
    data = cfg.model_dump(mode="json")
    # Never bake externally merged override rules/prefixes back into local flywheel.yaml.
    ext_rules = getattr(cfg, "_external_workspace_project_rules", [])
    ext_prefixes = getattr(cfg, "_external_exclude_content_prefixes", [])
    if ext_rules and isinstance(data.get("sessions", {}).get("triage"), dict):
        triage_data = data["sessions"]["triage"]
        base_rules = list(triage_data.get("workspace_project_rules") or [])
        if len(base_rules) >= len(ext_rules) and base_rules[-len(ext_rules) :] == ext_rules:
            triage_data["workspace_project_rules"] = base_rules[: len(base_rules) - len(ext_rules)]
    if ext_prefixes and isinstance(data.get("sessions", {}).get("triage"), dict):
        triage_data = data["sessions"]["triage"]
        ext_set = set(ext_prefixes)
        triage_data["exclude_content_prefixes"] = [
            p for p in (triage_data.get("exclude_content_prefixes") or []) if p not in ext_set
        ]
    rendered = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    normalized = rendered.replace("\r\n", "\n").replace("\r", "\n")
    expected_bytes = normalized.encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(normalized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)
    actual_bytes = target.read_bytes()
    if actual_bytes != expected_bytes:
        raise OSError(f"Config write verification failed for {target}: read-back bytes mismatch")
    return target


# ---------------------------------------------------------------- what is in force, and where it came from


#: The settings ``flywheel config explain`` reports: where data goes, what may run, and
#: what may be written without a human.
EXPLAINED_KEYS: tuple[str, ...] = (
    "server.host",
    "server.port",
    "server.data_dir",
    "server.allowed_hosts",
    "server.allowed_origins",
    "profile.default_dir",
    "profile.override_dir",
    "knowledge_sink.type",
    "knowledge_sink.root",
    "knowledge_sink.auto_git_commit",
    "knowledge_sink.allow_empty_root_rebuild",
    "workflow.schedule_enabled",
    "workflow.daily_cron",
    "workflow.approval_mode",
    "workflow.max_sessions_per_run",
    "runner.mode",
    "runner.api.base_url",
    "runner.api.model",
    "runner.api.api_key",
    "runner.api.review_model",
    "runner.api.plan_model",
    "runner.cli.command",
    "delivery.webhook.enabled",
    "delivery.webhook.secret",
    "delivery.feishu_cli.enabled",
    "safety_valves.workflow_enabled",
    "safety_valves.cli_execution_enabled",
    "safety_valves.model_execution_enabled",
    "safety_valves.skill_write_enabled",
    "safety_valves.auto_approve_writes",
)

#: The credentials among them: the report says whether one is set, never what it is.
EXPLAINED_SECRET_KEYS = frozenset({"runner.api.api_key", "delivery.webhook.secret"})

#: A URL that logs in on its own (``https://user:password@host``): as much a credential as a key.
_URL_USERINFO_RE = re.compile(r"://[^\s/@]+@")


def _leaf_paths(node: Any, prefix: str = "") -> set[str]:
    """The dotted path of every leaf under ``node`` (a list or a scalar is one leaf)."""
    if isinstance(node, dict) and node:
        return set().union(*(_leaf_paths(value, f"{prefix}{key}.") for key, value in node.items()))
    return {prefix[:-1]} if prefix else set()


def explain_config(cfg: FlywheelConfig) -> list[dict[str, Any]]:
    """The core settings with the value in force and where each one came from.

    The source is ``env`` when an environment variable sets the key (the environment is
    applied last and wins), ``yaml`` when the loaded ``flywheel.yaml`` names it, and
    ``default`` otherwise. A credential is reported as ``configured`` or ``empty``, and
    so is any other value that carries a credential. Read-only: nothing here opens the
    database.
    """
    document: Any = None
    if cfg.config_path and cfg.config_path.exists():
        loaded = yaml.safe_load(cfg.config_path.read_text(encoding="utf-8"))
        document = loaded if isinstance(loaded, dict) else None
    # The environment is applied the same way to an empty document: what it leaves
    # behind is exactly what it sets, whichever values the file holds.
    from_env = _leaf_paths(_apply_env_delivery(_apply_env_knowledge_sink(_apply_env_valves({}))))
    from_yaml = _leaf_paths(document)

    def origin(path: str) -> str:
        return "env" if path in from_env else "yaml" if path in from_yaml else "default"

    items: list[dict[str, Any]] = []
    for key in EXPLAINED_KEYS:
        value: Any = cfg
        for part in key.split("."):
            value = getattr(value, part)
        source = origin(key)
        if key in EXPLAINED_SECRET_KEYS:
            value = "configured" if value else "empty"
        elif isinstance(value, str) and (
            find_secret_shape(value, strict=True) or _URL_USERINFO_RE.search(value)
        ):
            value = "configured"
        elif key == "safety_valves.model_execution_enabled" and value is None:
            # The one tri-state valve: unset, it runs with `cli_execution_enabled`
            # (`effective_model_execution_enabled`), so the report shows that value and
            # where that one came from.
            value = cfg.safety_valves.cli_execution_enabled
            source = origin("safety_valves.cli_execution_enabled")
        items.append({"key": key, "value": value, "source": source})
    return items
