export interface SiteProfile {
  brand: {
    name: string
    tagline: string
    motto: string
    subtitle: string
    version: string
  }
}

export interface RuleRecord {
  rule_id: string
  title: string
  domain: string
  triggers: string[]
  checklist: string[]
  forbidden_routes: string[]
  source_pointers: string[]
  status: 'unverified_active' | 'verified_active' | 'needs_revision' | 'dormant' | 'parked' | 'retired'
  version: number
  hit_count: number
  natural_pass_count: number
  last_hit_at?: string | null
  root_cause_key?: string | null
  supersedes_rule_id?: string | null
  effective_from?: string | null
  effective_to?: string | null
  /** High-order rule fields: why it exists, when it applies, and when it may retire. */
  why?: string
  sunset_condition?: string
  apply_when?: string
  /** Set while the rule is `parked` for a blind-test period; the backend clears it on unpark. */
  parked_at?: string | null
  created_at: string
  updated_at: string
}

export interface MistakeObservation {
  obs_id: string
  root_cause_key: string
  severity_grade: 'red_silent' | 'yellow_caught' | 'green_minor'
  title: string
  truth: string
  thinking_root_cause: string
  occurrence_count: number
  session_keys: string[]
  status: 'observing' | 'promoted' | 'archived'
  created_at: string
  updated_at: string
}

export interface DissentRecord {
  dissent_id: string
  target_type: 'rule' | 'knowledge_doc' | 'skill'
  target_id: string
  target_title?: string
  counter_claim: string
  condition_scope: string
  evidence_pointer: string
  session_key: string
  status: 'open' | 'merged' | 'dismissed'
  created_at: string
  updated_at: string
}

export interface GrowthMetricsLive {
  red_count: number
  observing_pool_count: number
  self_catch_rate: number
  active_rule_count: number
  dormant_rule_count: number
  open_dissent_count: number
  expired_card_count: number
  stale_skill_count: number
  sample_sufficient: boolean
}

export interface GrowthMetricsPayload {
  live: GrowthMetricsLive
}

export interface RetroAdvisory {
  group_key: string
  normalized_summary: string
  attempt: number
  verdict: 'ignore' | 'review' | 'keep'
  verdict_label: string
  reason: string
}

/** The layer a policy's effective values currently come from (lowest to highest). */
export type PolicySource = 'default' | 'profile_override' | 'ui_override'

export type PolicyId = 'anti_laziness' | 'user_preferences' | 'hard_gates'

/**
 * One policy as the YAML editor reads it: the document in force plus the text of its layers.
 * The fields themselves stay untyped on purpose — the editor shows YAML and delegates parsing,
 * validation and preview rendering to the backend.
 */
export interface PolicyItem extends Record<string, unknown> {
  policy_id?: string
  /** The document in force, serialized without comments: what the engine reads. */
  effective_yaml: string
  /** The text of the local override file (`override_path`); empty when none is stored. */
  override_yaml: string
  /** Where a local override is stored, relative to the base directory; never absolute. */
  override_path: string
  /** Authoritative dotted paths editable from the console, straight from backend `EDITABLE_FIELDS`. */
  editable_fields?: string[]
  /** The layer in force; an older backend omits it and only `default` applies. */
  _source?: PolicySource
  /** Dotted leaf field paths whose value in effect differs from the YAML layers below. */
  _override_fields?: string[]
  /** A local override file is stored for this policy, whatever its values. Reset is decided by this. */
  _has_ui_override?: boolean
  /** Why the stored file is not in force at all (it could not be read or parsed); present only then. */
  _override_error?: string
}

/** Every policy keyed by id. */
export type PolicySet = Record<string, PolicyItem>

/** Read-only server-side validation and rendered preview returned by `POST /api/site/policies/{id}/preview`. */
export interface PolicyPreviewResponse {
  ok: boolean
  issues: string[]
  effective_yaml: string
  preview_text: string
  preview_modes?: Record<string, string>
}

/** What the read-only rule audit recommends for one rule; the backend's `AUDIT_ACTION_LABELS`. */
export type RuleAuditAction = 'keep' | 'merge' | 'demote_to_card' | 'suggest_park' | 'graduate_to_code'

export interface RuleAuditItem {
  rule_id: string
  title: string
  status: RuleRecord['status']
  hit_count: number
  action: RuleAuditAction
  action_label: string
  reasons: string[]
  why: string
  apply_when: string
  sunset_condition: string
  /** The high-order fields (`why` / `apply_when` / `sunset_condition`) this rule leaves empty; `[]` when complete or out of force. */
  missing_fields: string[]
  parked_at: string | null
}

/** `GET /api/site/rules/audit`: a read-only evaluation of every rule; it writes nothing. */
export interface RuleAuditReport {
  readonly: boolean
  generated_at: string
  active_rules: number
  max_active_rules: number
  over_cap: boolean
  /** Active / trial / needs-revision rules still missing at least one high-order field. */
  incomplete_active_count: number
  counts: Record<RuleAuditAction, number>
  items: RuleAuditItem[]
  merge_candidates: Array<{ rule_a: string; title_a: string; rule_b: string; title_b: string; trigger_overlap: number }>
  demote_to_card_candidates: Array<{ rule_id: string; title: string; project: string; status: string; reason: string }>
  graduate_to_code_candidates: Array<{
    rule_id: string
    title: string
    status: string
    suggested_mechanism: string
    reason: string
  }>
}

export interface RetroItem {
  retro_id: string
  session_key: string
  client: string
  kind: string
  summary: string
  tool_name: string | null
  rule_id: string | null
  detail: Record<string, unknown>
  status: 'open' | 'in_review' | 'resolved' | 'dismissed'
  advisory?: RetroAdvisory
  has_queued_session?: boolean
  created_at: string
  updated_at: string
}

export interface SessionRecord {
  session_key: string
  client: string
  session_id: string
  title: string
  project: string
  workspace: string
  summary: string | null
  content: string | null
  tags: string[]
  priority: string
  status: 'pending' | 'in_progress' | 'processed' | 'archived'
  metadata?: Record<string, unknown>
  /** The user's opt-out from distillation, recorded on the session profile. */
  opt_out?: boolean
  created_at: string
  updated_at: string
}

/** The lifecycle of one distill-queue item (one revision / chunk of a session). */
export type QueueStatus = 'queued' | 'processing' | 'processed' | 'excluded' | 'withdrawn' | 'dead_letter'

/** How a distill-queue item entered the queue. */
export type IngressChannel = 'mcp_explicit' | 'manual_portal' | 'codex_archive' | 'claude_exit' | 'legacy_scan'

/** One row of the unified code dictionary (`sys_dict_items`). */
export interface DictItem {
  dict_type: string
  code: string
  label_zh: string
  group_key: string
  description: string
  enabled: boolean
  meta: Record<string, unknown>
  created_at: string
  updated_at: string
}

/** One unit of distill work: a session revision, optionally one chunk of it. */
export interface DistillQueueItem {
  queue_id: string
  session_key: string
  parent_session_key?: string
  is_subagent?: boolean
  client: string
  project: string
  workspace: string
  title: string
  revision: number
  chunk_index: number
  chunk_total: number
  ingress_channel: IngressChannel
  status: QueueStatus
  priority: string
  exclude_reason_code: string
  exclude_reason_detail: string
  focus_note: string
  is_oversized: boolean
  retry_count: number
  max_retries: number
  last_error: string
  run_id: string | null
  payload: Record<string, unknown>
  created_at: string
  updated_at: string
}

/** The inventory aggregation of `distill_queue`. */
export interface QueueSummary {
  total: number
  by_status: Record<QueueStatus, number>
  by_client: Record<string, Record<string, number>>
  by_channel: Record<IngressChannel, number>
  estimated_batches: number
}

/** The maintainer interventions the queue control plane accepts. */
export type QueueAction = 'requeue' | 'exclude' | 'withdraw' | 'opt_out' | 'clear_opt_out'

/** One item's pending transition in a rule re-triage pass. */
export interface QueueReTriageChange {
  queue_id: string
  session_key: string
  from_status: QueueStatus
  to_status: QueueStatus
  reason_code: string
  detail: string
}

/** The answer of `POST /api/site/queue/re-triage`. */
export interface QueueReTriageResult {
  dry_run: boolean
  /** How many queued / rule-excluded items the pass looked at. */
  checked: number
  /** How many items the pass would change (or did change, when applied). */
  changed_count: number
  /** How many items had display title / workspace / parentage metadata refreshed. */
  metadata_refresh_count?: number
  /** Items a real apply would move to `excluded`. */
  would_exclude: QueueReTriageChange[]
  /** Items a real apply would move back to `queued`. */
  would_admit: QueueReTriageChange[]
  summary?: QueueSummary
}

/** The answer of `POST /api/site/queue/sync`. */
export interface QueueSyncResult {
  /** The per-source reconcile report (`scanned / enqueued / excluded / withdrawn`). */
  sync: Record<string, unknown>
  summary: QueueSummary
}

export interface PlannedWrite {
  experience_id?: string
  /** Engine-bound snapshot of the experience candidate this write carries. */
  experience?: Record<string, unknown> | null
  target_kind: 'knowledge_doc' | 'flywheel_rule' | 'skill_improvement'
  relative_path: string | null
  action: string
  title: string
  summary: string
  content_preview: string
  /** Additional paths committed under the same approval item, such as a project practice index. */
  side_effects?: Array<{
    kind: string
    target_path: string
    action: string
    status: string
    entry_preview: string
  }>
  approval_reason?: string
}

/** What an existing Skill looks like, read-only, before it is updated. */
export interface SkillPreview {
  exists: boolean
  skill_name: string
  valid: boolean
  error: string | null
  line_count: number
  headings: string[]
  content: string
}

export interface CallTelemetry {
  model?: string
  duration_ms?: number | null
  attempts?: number | null
  prompt_tokens?: number | null
  completion_tokens?: number | null
  reasoning_tokens?: number | null
  /** Prompt tokens the gateway served from its own prefix cache (a different cache from `cache_hit`). */
  cached_tokens?: number | null
  cache_hit?: boolean
}

export interface DreamNodeSummary {
  period_key?: string
  auto_dormant_rules?: unknown[]
  expired_cards?: unknown[]
  open_dissents_count?: number
  proposals?: string[]
}

export interface TriageReportSummary {
  checked?: number
  skipped?: number
}

export interface ReviewFindingSummary {
  worthy?: boolean
}

export interface NodeExecutionPayload extends Record<string, unknown> {
  call_telemetry?: CallTelemetry | null
  dream?: DreamNodeSummary | null
  triage_report?: TriageReportSummary | null
  findings?: ReviewFindingSummary[]
}

export interface NodeExecution {
  node_id: string
  name: string
  status: 'PENDING' | 'RUNNING' | 'AWAITING_APPROVAL' | 'PASS' | 'PARTIAL' | 'FAILED' | 'SKIPPED'
  started_at: string | null
  finished_at: string | null
  duration_ms: number | null
  internal_checks: Array<{ name: string; status: string; detail?: unknown }>
  artifacts: string[]
  summary: string
  error: string | null
  payload: NodeExecutionPayload
}

export interface WorkflowRunRecord {
  run_id: string
  batch_date?: string
  batch_seq?: number
  trigger: string
  phase: string
  runner_mode: string
  approval_mode?: string
  status: 'PENDING' | 'RUNNING' | 'AWAITING_APPROVAL' | 'PASS' | 'PARTIAL' | 'CANCELLED' | 'FAILED'
  admitted_sessions: string[]
  nodes: NodeExecution[]
  planned_writes: PlannedWrite[]
  digest_markdown: string
  error: string | null
  /** The revision of this run record; it grows with every saved change. */
  version?: number
  started_at: string
  finished_at: string | null
  created_at?: string
  updated_at?: string
}

/** The single exclusive workflow lock. */
export interface WorkflowLock {
  run_id: string
}

export interface AuditEventRecord {
  seq: number
  entity_type: string
  event_type: string
  summary: string
  payload: Record<string, unknown>
  /** Structured state transition; empty strings on events that are not transitions. */
  from_status?: string
  to_status?: string
  reason_code?: string
  created_at: string
}

export interface DeliveryMetrics {
  total: number
  first_decisions: number
  first_passed: number
  first_pass_rate: number | null
  pending_confirmation: number
}

export interface OverviewResponse {
  hook_stats?: {
    skip_reasons: Record<string, number>
    retry_alerts: number
    retry_alert_deduped: number
    retry_counters_live: number
  }
  site: SiteProfile
  metrics: {
    preflight_activations: number
    sessions_total: number
    sessions_pending: number
    rules_total: number
    rules_by_status: Record<string, number>
    natural_outcomes_total: number
    real_verification_rate: number | null
    deliveries?: DeliveryMetrics
    experience?: {
      deliveries: number
      unobserved?: number
      recommended?: number
      delivered?: number
      delivery_unknown?: number
      read?: number
      read_unknown?: number
      adopted?: number
      effective?: number
      clear?: number
      recurred?: number
      unknown?: number
      excluded?: number
      reasons: Record<string, number>
      supply: Record<string, number>
      review: number
      reuse: number
    }
    open_retro_count: number
    workflow_runs_total: number
    probed_skills_count: number
  }
  latest_run: WorkflowRunRecord | null
  recent_rules: RuleRecord[]
  queue_summary?: QueueSummary
  safety_valves: Record<string, boolean>
  workflow_lock?: WorkflowLock | null
}

/** What `PUT /api/site/config` answers with. */
export interface ConfigSaveResponse {
  status: string
  /** True when some of the saved settings only take effect after a restart. */
  restart_required: boolean
  /** Which settings need the restart. */
  restart_reasons: string[]
}

export interface PreflightResponse {
  anti_laziness_mode: string
  matched_rules: RuleRecord[]
  compact_context: string
  created_at: string
}

export interface KnowledgeDocSummary {
  doc_path: string
  title: string
  size_bytes: number
  freshness_tier?: 'volatile' | 'evolving' | 'evergreen' | string
  last_verified_at?: string | null
  valid_until?: string | null
  freshness_state?: string
  is_expired?: boolean
  surface_count?: number
  helped_count?: number
}

export type KnowledgeFreshnessAction = 'verify' | 'archive' | 'restore' | 'set_tier'

export interface KnowledgeFreshnessUpdateRequest {
  doc_path: string
  action: KnowledgeFreshnessAction
  freshness_tier?: 'volatile' | 'evolving' | 'evergreen'
}

export interface KnowledgeFreshnessUpdateResponse {
  card: KnowledgeDocSummary
  expired_total: number
}

/** Where a Skill row came from: a manual registration, a live probe, flywheel writes, or real outcomes. */
export type SkillOrigin = 'manual' | 'local_probed' | 'flywheel' | 'flywheel_created' | 'flywheel_updated' | 'observed'

/**
 * The Skill ledger's derived states, plus `untested` for a locally probed Skill
 * that has no ledger row yet (the merged console view only).
 */
export type SkillHealthState = 'active' | 'failing' | 'stale' | 'external' | 'retired' | 'untested'

export interface SkillAssetRecord {
  skill_name: string
  source_dir: string
  description: string
  origin: SkillOrigin
  sha256: string
  version: number
  invoke_count: number
  verified_pass_count: number
  fail_count: number
  last_used_at?: string | null
  health_state: SkillHealthState
  /** Present on a live probed Skill (merged view): where its SKILL.md lives. */
  path?: string
  created_at: string
  updated_at: string
}

export interface OutcomeCheckItem {
  knowledge_paths?: string[]
  evidence?: string[]
  experience?: {
    path?: string
    root_cause_key: string
    scope: string
    history_ref?: string
    captured?: boolean | null
    approved?: boolean | null
    delivered?: boolean | null
    read?: boolean | null
    adopted?: boolean | null
    executed?: boolean | null
    applicable?: boolean | null
    opportunity?: boolean | null
    scope_change?: boolean
    invalid_method?: boolean
    missed_check?: boolean
  } | null
  name: string
  result: 'pass' | 'fail' | 'unknown' | 'skipped'
  kind: 'real' | 'test' | 'static' | 'unknown'
  required?: boolean
  rule_id?: string | null
  note?: string
}

export interface OutcomeRecord {
  outcome_id: string
  session_key: string
  client: string
  origin: string
  status: 'success' | 'partial' | 'failed' | 'unverified'
  summary: string
  checks: OutcomeCheckItem[]
  applied_rule_ids: string[]
  used_skills: string[]
  artifacts: string[]
  used_knowledge_paths: string[]
  created_at: string
}

export interface CoreCardPayload {
  path: string
  lines: number
  bytes: number
  content: string
  source?: string
}

export interface DreamResult {
  dry_run?: boolean
  period_key: string
  auto_dormant_rules: Array<{ rule_id: string; title: string; created_at?: string }>
  auto_parked_rules?: Array<{
    rule_id: string
    title: string
    last_hit_at?: string | null
    created_at?: string
    parked_at?: string
  }>
  auto_retired_parked_rules?: Array<{
    rule_id: string
    title: string
    parked_at?: string | null
    effective_to?: string
  }>
  auto_archived_cards?: Array<{
    doc_path: string
    freshness_tier?: string
    valid_until?: string | null
    freshness_state?: string
    helped_count?: number
  }>
  expired_cards: Array<{
    doc_path: string
    freshness_tier?: string
    valid_until?: string | null
    freshness_state?: string
  }>
  merge_candidates: Array<{
    rule_a: string
    title_a: string
    rule_b: string
    title_b: string
    trigger_overlap: number
  }>
  demote_to_card_candidates?: Array<{
    rule_id: string
    title: string
    project: string
    status: string
    reason: string
  }>
  graduate_to_code_candidates?: Array<{
    rule_id: string
    title: string
    status: string
    suggested_mechanism: string
    reason: string
  }>
  skill_alerts: Array<{
    skill_name: string
    reason: string
    kind: string
  }>
  open_dissents_count: number
  proposals: string[]
}

export interface DreamStatusPayload {
  latest_event: AuditEventRecord | null
  preview: DreamResult
}

export interface McpToolSummary {
  name: string
  title_zh: string
  phase: string
  description_zh?: string
  description: string
}

export interface ConnectConfigSnapshot {
  profile?: { override_dir?: string | null }
  capabilities?: { skills_dirs?: string[] }
  knowledge_sink?: { type?: string; root?: string }
  runner?: {
    mode?: string
    api?: { base_url?: string; model?: string; api_key_configured?: boolean }
    cli?: { command?: string; args?: string[] }
  }
  workflow?: {
    approval_mode?: string
    auto_approve_writes?: boolean
    schedule_enabled?: boolean
    daily_cron?: string
  }
  safety_valves?: {
    auto_approve_writes?: boolean
    workflow_enabled?: boolean
    skill_write_enabled?: boolean
  }
  delivery?: {
    feishu_cli?: {
      enabled?: boolean
      user_id?: string
      notify_on_fyi?: boolean
      interactive?: boolean
      approver_open_ids?: string[]
    }
  }
}

export interface ConnectPayload {
  guides: {
    endpoints: {
      mcp_http_url: string
      mcp_stdio_cmd: string
    }
    clients: Array<{
      id: string
      name: string
      loop_guarantee: string
      mcp_label: string
      mcp_config: string
      hook_label: string
      hook_config: string
      notes: string
    }>
  }
  config: ConnectConfigSnapshot
  mcp_tools?: McpToolSummary[]
}

export interface RiverSource {
  name: string
  kind: string
  signal_only: boolean
}

export interface AboutPayload {
  site: SiteProfile
  metrics: OverviewResponse['metrics']
  endpoints: {
    mcp_http_url: string
    mcp_stdio_cmd: string
  }
  mcp_tools: McpToolSummary[]
  river_sources: RiverSource[]
  recent_rules: RuleRecord[]
}

export interface AutomationRunSummary {
  run_id: string
  batch_date: string
  batch_seq: number
  trigger: string
  phase: string
  status: WorkflowRunRecord['status']
  runner_mode: string
  approval_mode: string
  admitted_count: number
  planned_writes_count: number
  duration_ms: number
  started_at?: string | null
  finished_at?: string | null
  created_at: string
  error?: string | null
}

export interface AutomationsSnapshot {
  scheduler: {
    enabled: boolean
    running: boolean
    role_active: boolean
    timezone: string
    cron: string
    human_schedule: string
    friday_weekly_enabled: boolean
    next_run_at: string | null
    preview_next_run_at: string | null
    last_scheduled_run_at: string | null
    last_run_at: string | null
    last_run_status: WorkflowRunRecord['status'] | null
    last_run_trigger: string | null
    // When this process came up, and how a scheduled fire it was not awake for is
    // handled: how late a batch may still run, whether the recovery loop catches a
    // lost one up, and whether the latest fire is still outstanding. `scheduled_today`
    // is the fire `missed_today` is about — today's latest, or yesterday's while its
    // grace window is still open — and `catchup_window_until` the moment the recovery
    // loop stops catching it up. Optional because an older backend does not send them.
    started_at?: string | null
    misfire_grace_seconds?: number
    catchup_missed_schedule?: boolean
    missed_today?: boolean
    scheduled_today?: string | null
    catchup_window_until?: string | null
  }
  metrics: {
    today_date: string
    today_runs_count: number
    today_passed_count: number
    today_awaiting_count: number
    today_failed_count: number
    total_scheduled_runs: number
    total_scheduled_passed: number
    total_runs: number
    pending_sessions: number
  }
  policy: {
    workflow_enabled: boolean
    approval_mode: string
    effective_approval_mode: string
    runner_mode: string
    high_write_count_threshold?: number
    smart_auto_approve_incidents?: boolean
    smart_auto_approve_project_config?: boolean
    split_routine_and_sensitive?: boolean
  }
  daemons: {
    recovery: {
      role_active: boolean
      interval_seconds: number
      stale_after_seconds: number
      last_pass_at: string | null
      total_reaped_count: number
      last_error: string | null
    }
    feishu: {
      enabled: boolean
      interactive: boolean
      availability: string
      listener_state: string
      check_valid: boolean
    }
  }
  lock: WorkflowLock | null
  recent_runs: AutomationRunSummary[]
}

export interface FeishuCheckStatus {
  enabled?: boolean
  interactive?: boolean
  availability?: string
  state?: string
  running?: boolean
  valid?: boolean
  reason?: string
  at?: string
  listener?: {
    state: string
    reason: string
    ready?: boolean
  } | null
}
