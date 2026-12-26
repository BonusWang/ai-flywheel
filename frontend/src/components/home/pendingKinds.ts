import type { PendingAction, PendingItem, PendingKind, Severity } from './deskTypes'

/**
 * One row of the pending-kind table: everything that is fixed per kind lives here,
 * so no conditional branch elsewhere has to know a tag, a severity or a default action.
 *
 * The type tag (`tag`) and the severity (`severity`) are two separate fields on purpose:
 * a retryable item is tagged 可重试 and still ranks as a failure.
 */
export interface PendingKindSpec {
  kind: PendingKind
  /** The type tag shown on every item of this kind. */
  tag: string
  /** Default severity of the kind; an item carries the severity it was projected with. */
  severity: Severity
  /** Default actions, in display order; the first one is the row's primary action. */
  defaultActions: PendingAction[]
  /** Work-item status labels (待处理 / 失败 / 已阻塞), keyed by status key. */
  statusLabels: Record<string, string>
}

export const PENDING_KINDS: Record<PendingKind, PendingKindSpec> = {
  approval: {
    kind: 'approval',
    tag: '待审批',
    severity: 'needs-decision',
    defaultActions: ['open-approval', 'approve', 'reject', 'open-run'],
    statusLabels: { awaiting: '待处理' },
  },
  'run-failure': {
    kind: 'run-failure',
    tag: '运行失败',
    severity: 'failed',
    defaultActions: ['view-cause', 'retry', 'open-run'],
    statusLabels: { failed: '失败' },
  },
  blocked: {
    kind: 'blocked',
    tag: '阻塞/等待人工确认',
    severity: 'blocked',
    defaultActions: ['view-cause', 'open-run'],
    statusLabels: { blocked: '已阻塞' },
  },
  retryable: {
    kind: 'retryable',
    tag: '可重试',
    severity: 'failed',
    defaultActions: ['view-cause', 'retry', 'open-batch'],
    statusLabels: { failed: '失败' },
  },
  'awaiting-info': {
    kind: 'awaiting-info',
    tag: '等待补充信息',
    severity: 'needs-decision',
    defaultActions: ['open-batch'],
    statusLabels: { pending: '待处理' },
  },
}

/** Severity rank: blocked > failed > needs a human decision > ordinary attention. */
export const SEVERITY_ORDER: Record<Severity, number> = {
  blocked: 0,
  failed: 1,
  'needs-decision': 2,
  attention: 3,
}

export const SEVERITY_LABELS: Record<Severity, string> = {
  blocked: '阻塞',
  failed: '失败',
  'needs-decision': '待人工决定',
  attention: '普通关注',
}

/**
 * Semantic colour per severity: red for failed or blocked, blue for actionable,
 * amber for ordinary attention. Green is reserved for healthy/ok states.
 */
export type SeverityTone = 'red' | 'blue' | 'amber'

export const SEVERITY_TONE: Record<Severity, SeverityTone> = {
  blocked: 'red',
  failed: 'red',
  'needs-decision': 'blue',
  attention: 'amber',
}

export const PENDING_ACTION_LABELS: Record<PendingAction, string> = {
  'open-approval': '查看审批详情',
  approve: '批准',
  reject: '驳回',
  'view-cause': '查看失败原因',
  retry: '重试',
  'open-run': '打开完整运行详情',
  'open-batch': '打开完整队列详情',
}

/** Actions that only look at the item and never ask for confirmation. */
export const VIEW_ACTIONS: ReadonlySet<PendingAction> = new Set<PendingAction>([
  'open-approval',
  'view-cause',
  'open-run',
  'open-batch',
])

/** Actions that change something and therefore go through a confirmation panel first. */
export const CONFIRMED_ACTIONS: ReadonlySet<PendingAction> = new Set<PendingAction>([
  'approve',
  'reject',
  'retry',
])

export function tagOf(kind: PendingKind): string {
  return PENDING_KINDS[kind].tag
}

export function statusLabelOf(kind: PendingKind, statusKey: string): string {
  return PENDING_KINDS[kind].statusLabels[statusKey] ?? statusKey
}

function timeValue(iso: string): number {
  const t = Date.parse(iso)
  return Number.isNaN(t) ? Number.MAX_SAFE_INTEGER : t
}

/**
 * The one comparator for the pending list: severity rank first, then the oldest
 * `occurredAt` first. The id is a stable last resort so equal items never reorder.
 */
export function comparePendingItems(a: PendingItem, b: PendingItem): number {
  const rank = SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity]
  if (rank !== 0) return rank
  const diff = timeValue(a.occurredAt) - timeValue(b.occurredAt)
  if (diff !== 0) return diff
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0
}
