import type { AuditEventRecord, OutcomeRecord } from '../../types'
import type { PendingItem } from './deskTypes'

/** How many timeline events the drawer shows before older ones collapse. */
export const TIMELINE_VISIBLE = 3

/** How many receipts the drawer lists before pointing at the full receipt modal. */
export const RECEIPTS_VISIBLE = 3

export interface TimelineSplit {
  latest: AuditEventRecord[]
  older: AuditEventRecord[]
}

/**
 * Newest first. The engine returns events in chronological order; the drawer reads
 * the latest three at a glance and keeps the rest behind one expand control.
 */
export function timelineOf(events: AuditEventRecord[]): TimelineSplit {
  const sorted = [...events].sort((a, b) => {
    const ta = Date.parse(a.created_at)
    const tb = Date.parse(b.created_at)
    const na = Number.isFinite(ta) ? ta : 0
    const nb = Number.isFinite(tb) ? tb : 0
    if (nb !== na) return nb - na
    return (b.seq ?? 0) - (a.seq ?? 0)
  })
  return {
    latest: sorted.slice(0, TIMELINE_VISIBLE),
    older: sorted.slice(TIMELINE_VISIBLE),
  }
}

/** Where an item's timeline events come from. */
export function eventSourceOf(
  item: PendingItem
): { kind: 'run'; id: string } | { kind: 'queue'; id: string } | null {
  const detail = item.detail
  if (detail.type === 'retryable') return { kind: 'queue', id: detail.queueId }
  if (detail.type === 'approval' || detail.type === 'run-failure' || detail.type === 'blocked') {
    return { kind: 'run', id: detail.runId }
  }
  return null
}

/**
 * Receipts (outcomes) that belong to this item: the sessions admitted to the run, or
 * the queue item's own session. Newest first.
 */
export function receiptsOf(item: PendingItem, outcomes: OutcomeRecord[]): OutcomeRecord[] {
  const detail = item.detail
  let keys: string[] = []
  if (detail.type === 'retryable') keys = [detail.sessionKey]
  else if (detail.type === 'approval' || detail.type === 'run-failure' || detail.type === 'blocked') {
    keys = detail.admittedSessions
  }
  if (keys.length === 0) return []
  const wanted = new Set(keys)
  return outcomes
    .filter((o) => wanted.has(o.session_key))
    .sort((a, b) => {
      const ta = Date.parse(a.created_at)
      const tb = Date.parse(b.created_at)
      return (Number.isFinite(tb) ? tb : 0) - (Number.isFinite(ta) ? ta : 0)
    })
}

export type RetryPlan =
  | { kind: 'start-run'; phase: string }
  | { kind: 'requeue'; queueId: string }

/**
 * What "retry" actually does for an item. The engine has no retry-run endpoint:
 * a failed run is retried by starting a new round with the same phase, and a
 * dead-lettered queue item is re-queued for the next round.
 */
export function retryPlanOf(item: PendingItem): RetryPlan | null {
  const detail = item.detail
  if (detail.type === 'run-failure') {
    const phase = ['daily', 'weekly', 'both'].includes(detail.phase) ? detail.phase : 'auto'
    return { kind: 'start-run', phase }
  }
  if (detail.type === 'retryable') {
    return { kind: 'requeue', queueId: detail.queueId }
  }
  return null
}

/** The indices the approval API takes: every planned write of the run. */
export function approvalIndicesOf(item: PendingItem): number[] {
  if (item.detail.type !== 'approval') return []
  return item.detail.writes.map((w) => w.index)
}
