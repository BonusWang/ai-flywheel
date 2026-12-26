import type {
  AuditEventRecord,
  AutomationsSnapshot,
  DistillQueueItem,
  NodeExecution,
  OutcomeRecord,
  OverviewResponse,
  PlannedWrite,
  WorkflowLock,
  WorkflowRunRecord,
} from '../types'

/** 2026-12-26 20:00:00 Shanghai. */
export const T_RUN_START = '2026-12-26T20:00:00+08:00'
export const T_RUN_FINISH = '2026-12-26T20:03:00+08:00'
export const T_NOW = new Date('2026-12-26T20:10:00+08:00')

export function makeNode(overrides: Partial<NodeExecution> & { node_id: string }): NodeExecution {
  return {
    name: overrides.node_id,
    status: 'PASS',
    started_at: T_RUN_START,
    finished_at: T_RUN_FINISH,
    duration_ms: 1000,
    internal_checks: [],
    artifacts: [],
    summary: '',
    error: null,
    payload: {},
    ...overrides,
  }
}

export function makePlannedWrite(overrides: Partial<PlannedWrite> = {}): PlannedWrite {
  return {
    target_kind: 'knowledge_doc',
    relative_path: 'projects/demo/notes/a.md',
    action: 'create',
    title: '示例知识笔记',
    summary: '从对话里沉淀的一条经验',
    content_preview: '# 示例知识笔记\n\n正文',
    ...overrides,
  }
}

export function makeRun(overrides: Partial<WorkflowRunRecord> = {}): WorkflowRunRecord {
  return {
    run_id: 'run-pass-1',
    batch_date: '2026-12-26',
    batch_seq: 1,
    trigger: 'scheduled',
    phase: 'daily',
    runner_mode: 'api:test-model',
    approval_mode: 'smart',
    status: 'PASS',
    admitted_sessions: ['claude-code:sess-1'],
    nodes: [
      makeNode({ node_id: 'P00_PREPARE', summary: '准备完成' }),
      makeNode({ node_id: 'P01_BEGIN', summary: '已取得工作流锁' }),
      makeNode({ node_id: 'P02_REVIEW', summary: '审查完成' }),
      makeNode({ node_id: 'P03_ROUTE_PLAN', summary: '生成计划' }),
      makeNode({ node_id: 'P04_WRITE_VERIFY', summary: '写入并核验完成' }),
      makeNode({ node_id: 'P05_SETTLE', summary: '台账已结算' }),
      makeNode({ node_id: 'P06_REPORT', summary: '日报已生成' }),
      makeNode({ node_id: 'P07_DELIVER', summary: '交付完成' }),
    ],
    planned_writes: [],
    digest_markdown: '## 批次摘要\n\n一切正常。',
    error: null,
    started_at: T_RUN_START,
    finished_at: T_RUN_FINISH,
    created_at: T_RUN_START,
    updated_at: T_RUN_FINISH,
    ...overrides,
  }
}

export function makeAwaitingRun(overrides: Partial<WorkflowRunRecord> = {}): WorkflowRunRecord {
  const nodes = makeRun().nodes.map((n) =>
    n.node_id === 'P04_WRITE_VERIFY'
      ? { ...n, status: 'AWAITING_APPROVAL' as const, summary: '已暂停等待确认（包含敏感写入）', finished_at: null }
      : n.node_id === 'P05_SETTLE' ||
          n.node_id === 'P06_REPORT' ||
          n.node_id === 'P07_DELIVER'
        ? { ...n, status: 'PENDING' as const, started_at: null, finished_at: null }
        : n
  )
  return makeRun({
    run_id: 'run-awaiting-1',
    batch_seq: 2,
    status: 'AWAITING_APPROVAL',
    nodes,
    planned_writes: [
      makePlannedWrite({
        target_kind: 'knowledge_doc',
        relative_path: 'projects/demo/notes/a.md',
        action: 'create',
        title: '把复盘写成检查清单',
        summary: '复盘时把结论落成可执行检查项',
      }),
      makePlannedWrite({
        target_kind: 'flywheel_rule',
        relative_path: null,
        action: 'register_rule',
        title: '避坑规则：写文件前先确认目标路径',
        summary: '避免覆盖同名文件',
      }),
      makePlannedWrite({
        target_kind: 'skill_improvement',
        relative_path: 'skills/demo-writer/SKILL.md',
        action: 'update',
        title: '更新 demo-writer Skill',
        summary: '追加一条核对步骤',
        approval_reason: '涉及 Skill 追加更新',
      }),
    ],
    finished_at: null,
    updated_at: '2026-12-26T20:05:00+08:00',
    ...overrides,
  })
}

export function makeFailedRun(overrides: Partial<WorkflowRunRecord> = {}): WorkflowRunRecord {
  const nodes = makeRun().nodes.map((n) =>
    n.node_id === 'P03_ROUTE_PLAN'
      ? {
          ...n,
          status: 'FAILED' as const,
          error: '模型返回超时：upstream timeout after 120s\n  at stage P03',
          summary: '计划生成失败',
          artifacts: ['receipts/run-failed-1/p03-error.txt'],
        }
      : n.node_id === 'P04_WRITE_VERIFY' || n.node_id === 'P05_SETTLE' || n.node_id === 'P06_REPORT' || n.node_id === 'P07_DELIVER'
        ? { ...n, status: 'SKIPPED' as const, started_at: null, finished_at: null }
        : n
  )
  return makeRun({
    run_id: 'run-failed-1',
    batch_seq: 3,
    status: 'FAILED',
    admitted_sessions: ['claude-code:sess-1', 'codex:sess-2'],
    nodes,
    error: 'P03 计划生成失败：模型返回超时',
    digest_markdown: '## 失败摘要\n\n**失败节点**：`P03_ROUTE_PLAN`\n\n模型返回超时',
    started_at: '2026-12-26T19:00:00+08:00',
    finished_at: '2026-12-26T19:02:00+08:00',
    updated_at: '2026-12-26T19:02:00+08:00',
    ...overrides,
  })
}

export function makeLock(runId: string, heartbeatAt: string | null): WorkflowLock {
  return {
    run_id: runId,
    acquired_at: T_RUN_START,
    expires_at: T_RUN_START,
    heartbeat_at: heartbeatAt,
  }
}

export function makeQueueItem(overrides: Partial<DistillQueueItem> = {}): DistillQueueItem {
  return {
    queue_id: 'q-1',
    session_key: 'claude-code:sess-9',
    client: 'claude-code',
    project: 'ai-flywheel',
    workspace: 'ai-flywheel',
    title: '排查写入失败的原因',
    revision: 1,
    chunk_index: 1,
    chunk_total: 2,
    ingress_channel: 'claude_exit',
    status: 'dead_letter',
    priority: 'normal',
    exclude_reason_code: '',
    exclude_reason_detail: '',
    focus_note: '',
    is_oversized: false,
    retry_count: 3,
    max_retries: 3,
    last_error: '模型返回超时：upstream timeout after 120s',
    run_id: 'run-awaiting-1',
    payload: {},
    created_at: '2026-12-26T18:00:00+08:00',
    updated_at: '2026-12-26T19:30:00+08:00',
    ...overrides,
  }
}

export function makeOverview(overrides: Partial<OverviewResponse> = {}): OverviewResponse {
  return {
    site: {
      brand: {
        name: 'AI Flywheel',
        tagline: '让每次协作都留下可复用的经验',
        motto: '',
        subtitle: '',
        version: '1.1.0',
      },
    },
    metrics: {
      preflight_activations: 10,
      sessions_total: 20,
      sessions_pending: 3,
      rules_total: 12,
      rules_by_status: { verified_active: 6, unverified_active: 2, parked: 1 },
      natural_outcomes_total: 8,
      real_verification_rate: 75,
      deliveries: undefined,
      open_retro_count: 0,
      workflow_runs_total: 5,
      probed_skills_count: 2,
    },
    latest_run: makeRun(),
    recent_rules: [],
    queue_summary: {
      total: 10,
      by_status: {
        queued: 3,
        processing: 0,
        processed: 5,
        excluded: 2,
        withdrawn: 0,
        dead_letter: 0,
      },
      by_client: {},
      by_channel: { mcp_explicit: 0, manual_portal: 0, codex_archive: 0, claude_exit: 0, legacy_scan: 0 },
      estimated_batches: 1,
    },
    safety_valves: {
      workflow_enabled: true,
      model_execution_enabled: true,
      auto_approve_writes: false,
      skill_write_enabled: true,
      webhook_enabled: false,
    },
    workflow_lock: null,
    ...overrides,
  }
}

export function makeAutomations(
  overrides: Partial<AutomationsSnapshot> = {}
): AutomationsSnapshot {
  return {
    scheduler: {
      enabled: true,
      running: true,
      role_active: true,
      timezone: 'Asia/Shanghai',
      cron: '0 20 * * *',
      human_schedule: '每天 20:00（上海时间）',
      friday_weekly_enabled: false,
      next_run_at: '2026-12-27T20:00:00+08:00',
      preview_next_run_at: '2026-12-27T20:00:00+08:00',
      last_scheduled_run_at: T_RUN_START,
      last_run_at: T_RUN_START,
      last_run_status: 'PASS',
      last_run_trigger: 'scheduled',
      started_at: '2026-12-20T09:00:00+08:00',
      misfire_grace_seconds: 3600,
      catchup_missed_schedule: true,
      missed_today: false,
      scheduled_today: '2026-12-26T20:00:00+08:00',
      catchup_window_until: null,
    },
    metrics: {
      today_date: '2026-12-26',
      today_runs_count: 1,
      today_passed_count: 1,
      today_awaiting_count: 0,
      today_failed_count: 0,
      total_scheduled_runs: 5,
      total_scheduled_passed: 4,
      total_runs: 5,
      pending_sessions: 3,
    },
    policy: {
      workflow_enabled: true,
      approval_mode: 'smart',
      effective_approval_mode: 'smart',
      runner_mode: 'api:test-model',
      high_write_count_threshold: 5,
      smart_auto_approve_incidents: false,
      smart_auto_approve_project_config: false,
      split_routine_and_sensitive: true,
    },
    daemons: {
      recovery: {
        role_active: true,
        interval_seconds: 60,
        stale_after_seconds: 300,
        last_pass_at: '2026-12-26T20:09:00+08:00',
        total_reaped_count: 0,
        last_error: null,
      },
      feishu: {
        enabled: false,
        interactive: false,
        availability: 'disabled',
        listener_state: 'stopped',
        check_valid: false,
      },
    },
    lock: null,
    recent_runs: [
      {
        run_id: 'run-pass-1',
        batch_date: '2026-12-26',
        batch_seq: 1,
        trigger: 'scheduled',
        phase: 'daily',
        status: 'PASS',
        runner_mode: 'api:test-model',
        approval_mode: 'smart',
        admitted_count: 1,
        planned_writes_count: 0,
        duration_ms: 180000,
        started_at: T_RUN_START,
        finished_at: T_RUN_FINISH,
        created_at: T_RUN_START,
        error: null,
      },
    ],
    ...overrides,
  }
}

export function makeAuditEvent(overrides: Partial<AuditEventRecord> = {}): AuditEventRecord {
  return {
    seq: 1,
    entity_type: 'workflow_run',
    event_type: 'run_started',
    summary: '批次开始',
    payload: {},
    from_status: '',
    to_status: '',
    reason_code: '',
    created_at: T_RUN_START,
    ...overrides,
  }
}

export function makeOutcome(overrides: Partial<OutcomeRecord> = {}): OutcomeRecord {
  return {
    outcome_id: 'out-1',
    session_key: 'claude-code:sess-1',
    client: 'claude-code',
    origin: 'natural',
    status: 'success',
    summary: '交付后实测通过',
    checks: [],
    applied_rule_ids: [],
    used_skills: [],
    artifacts: [],
    used_knowledge_paths: [],
    created_at: T_RUN_FINISH,
    ...overrides,
  }
}
