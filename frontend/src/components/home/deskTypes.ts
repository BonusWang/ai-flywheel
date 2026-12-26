import type {
  AutomationsSnapshot,
  DistillQueueItem,
  OverviewResponse,
  RunStatus,
} from '../../types'

// ---------------------------------------------------------------------------
// Data state (the load dimension)
// ---------------------------------------------------------------------------

/**
 * The one state value of the home desk data. A discriminated union, never a set of
 * booleans: `loading` (skeleton), `ready` (loaded bundle), `empty` (loaded, but the
 * engine has no run yet) and `failed` (error or timeout; old data is cleared).
 */
export type HomeLoadState =
  | { status: 'loading' }
  | { status: 'ready'; data: HomeData; loadedAt: string }
  | { status: 'empty' }
  | { status: 'failed'; reason: 'error' | 'timeout'; message: string; failedAt: string }

/** Everything one home load reads: the three read-only endpoints, all or nothing. */
export interface HomeData {
  overview: OverviewResponse
  automations: AutomationsSnapshot
  /** Dead-lettered queue items (server order: newest enqueued first). */
  deadLetters: DistillQueueItem[]
  /** Server-side dead-letter total; may be larger than `deadLetters.length`. */
  deadLetterTotal: number
}

/**
 * What the app shell holds for the home page. `data` stays available while the
 * state is `ready` or `empty` (the shell reads the brand and nav badges from it)
 * and is `null` while loading or after a failure — old data is never kept.
 */
export interface HomeDeskStore {
  loadState: HomeLoadState
  data: HomeData | null
  /** ISO time of the last successful load in this session; `null` until the first one. */
  lastSuccessfulLoadAt: string | null
  /** Starts a new load. Stable identity; coalesces with an in-flight load. */
  reload: () => void
}

// ---------------------------------------------------------------------------
// The pending list (the work-item dimension)
// ---------------------------------------------------------------------------

export type PendingKind = 'approval' | 'run-failure' | 'blocked' | 'retryable' | 'awaiting-info'

/** Severity of a work item, highest first. Never merged with the type tag. */
export type Severity = 'blocked' | 'failed' | 'needs-decision' | 'attention'

export type PendingAction =
  | 'open-approval'
  | 'approve'
  | 'reject'
  | 'view-cause'
  | 'retry'
  | 'open-run'
  | 'open-batch'

export interface PendingItem {
  id: string
  kind: PendingKind
  severity: Severity
  title: string
  /** Work-item status in plain Chinese (待处理 / 失败 / 已阻塞). */
  statusLabel: string
  /** When the item started waiting for a human; drives the oldest-first tie break. */
  occurredAt: string
  /** Impact scope: what the item covers, in one phrase. */
  scope: string | null
  /** Latest cause or event, in one line. */
  latestEvent: string | null
  actions: PendingAction[]
  runId: string | null
  batchId: string | null
  /** Approval id; the engine gives an approval no id of its own today, so always `null`. */
  approvalId: string | null
  /** The full detail page for this item (complex work continues there). */
  detailHref: string
  detail: PendingDetail
}

/** One planned write as the approval drawer shows it. */
export interface ApprovalWriteView {
  /** Index in the run's `planned_writes`; the approval API takes these indices. */
  index: number
  title: string
  targetKindLabel: string
  actionLabel: string
  relativePath: string | null
  summary: string
  contentPreview: string
  sensitive: boolean
  approvalReason: string | null
  sideEffectCount: number
}

export interface ApprovalDetail {
  type: 'approval'
  runId: string
  batchId: string | null
  runStatus: RunStatus
  triggerLabel: string
  runnerModeLabel: string
  approvalModeLabel: string
  phaseLabel: string
  plannedWriteCount: number
  /** Target scope in one phrase, e.g. "知识笔记 2 篇、避坑规则 1 条". */
  targetScope: string
  /** Distinct target paths (or a side-effect target) of the planned writes. */
  targetPaths: string[]
  writes: ApprovalWriteView[]
  sensitiveCount: number
  /** Deterministic risk hints derived from the plan; empty when nothing stands out. */
  riskHints: string[]
  admittedCount: number
  /** Session keys admitted to this batch (the keys receipts are stored under). */
  admittedSessions: string[]
  startedAt: string
  waitingSince: string
  summary: string
}

export interface RunFailureDetail {
  type: 'run-failure'
  runId: string
  batchId: string | null
  /** Raw engine phase (`daily` / `weekly` / `both`) and its plain label. */
  phase: string
  phaseLabel: string
  triggerLabel: string
  runnerModeLabel: string
  failedNodeId: string | null
  failedNodeLabel: string
  /** One-line cause. */
  reason: string
  /** Full error text, shown only in the separate full-log entry. */
  rawError: string
  digestMarkdown: string
  artifacts: string[]
  admittedCount: number
  admittedSessions: string[]
  startedAt: string
  finishedAt: string | null
}

export interface BlockedRunDetail {
  type: 'blocked'
  runId: string
  batchId: string | null
  phaseLabel: string
  runnerModeLabel: string
  currentStepId: string | null
  currentStepLabel: string
  startedAt: string
  lastHeartbeatAt: string | null
  staleAfterSeconds: number
  /** True when the lock row belongs to a different run than the stuck one. */
  lockHeldByAnotherRun: boolean
  admittedCount: number
  admittedSessions: string[]
  reason: string
}

export interface RetryableQueueDetail {
  type: 'retryable'
  queueId: string
  sessionKey: string
  title: string
  project: string
  clientLabel: string
  chunkLabel: string | null
  retryCount: number
  maxRetries: number
  lastError: string
  runId: string | null
  enqueuedAt: string
  lastAttemptAt: string
  focusNote: string
}

/** The awaiting-info kind has no reader route for decision cards today; kept for the union. */
export interface AwaitingInfoDetail {
  type: 'awaiting-info'
  note: string
}

export type PendingDetail =
  | ApprovalDetail
  | RunFailureDetail
  | BlockedRunDetail
  | RetryableQueueDetail
  | AwaitingInfoDetail

// ---------------------------------------------------------------------------
// System health & run pulse (the system dimension)
// ---------------------------------------------------------------------------

export type HealthLevel = 'ok' | 'attention' | 'failed'

export interface HealthFactor {
  id: string
  level: HealthLevel
  label: string
  detail: string
}

export interface SystemHealth {
  level: HealthLevel
  label: string
  factors: HealthFactor[]
}

export interface PulseSchedule {
  enabled: boolean
  humanSchedule: string
  /** Next fire when the scheduler is armed or the cron preview is known; `null` otherwise. */
  nextRunAt: string | null
  missedToday: boolean
  cronError: string | null
}

export interface PulseRunning {
  runId: string
  batchId: string | null
  stepLabel: string
  /** True when the executor heartbeat is gone (the run shows as RUNNING but nothing drives it). */
  stalled: boolean
}

export interface PulseLatestRun {
  runId: string
  status: RunStatus
  statusLabel: string
  batchId: string | null
  /** The moment the result is about: finish time, or start time while still running. */
  at: string | null
  triggerLabel: string
}

export interface PulseRecentRun {
  runId: string
  batchId: string | null
  at: string | null
}

export interface DeskPulse {
  health: SystemHealth
  schedule: PulseSchedule
  running: PulseRunning | null
  queue: {
    queued: number
    processing: number
    deadLetter: number
    estimatedBatches: number
  }
  latestRun: PulseLatestRun | null
  /** Most recent PASS in the run history window (`automations.recent_runs`). */
  lastSuccessfulRun: PulseRecentRun | null
  /** How many runs the history window holds; 0 means the engine has no run data. */
  runHistorySize: number
  runnerModeLabel: string
  approvalModeLabel: string
}
