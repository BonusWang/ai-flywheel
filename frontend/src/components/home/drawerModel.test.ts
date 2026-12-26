import { describe, expect, it } from 'vitest'
import {
  approvalIndicesOf,
  eventSourceOf,
  receiptsOf,
  retryPlanOf,
  timelineOf,
} from './drawerModel'
import { projectPendingItems } from './projectPending'
import {
  T_NOW,
  makeAuditEvent,
  makeAutomations,
  makeAwaitingRun,
  makeFailedRun,
  makeOutcome,
  makeOverview,
  makeQueueItem,
} from '../../test/fixtures'

function itemFor(overview: ReturnType<typeof makeOverview>, deadLetters: ReturnType<typeof makeQueueItem>[] = []) {
  const items = projectPendingItems(
    {
      overview,
      automations: makeAutomations(),
      deadLetters,
      deadLetterTotal: deadLetters.length,
    },
    T_NOW
  )
  return items
}

describe('timelineOf', () => {
  it('keeps the latest three events newest first and folds the rest into older', () => {
    const events = [1, 2, 3, 4, 5].map((seq) =>
      makeAuditEvent({
        seq,
        summary: `事件 ${seq}`,
        created_at: `2026-12-26T19:00:0${seq}+08:00`,
      })
    )
    const { latest, older } = timelineOf(events)
    expect(latest.map((e) => e.seq)).toEqual([5, 4, 3])
    expect(older.map((e) => e.seq)).toEqual([2, 1])
  })

  it('sorts by time then seq regardless of the order the engine returned', () => {
    const events = [
      makeAuditEvent({ seq: 1, created_at: '2026-12-26T19:00:00+08:00' }),
      makeAuditEvent({ seq: 3, created_at: '2026-12-26T19:00:00+08:00' }),
      makeAuditEvent({ seq: 2, created_at: '2026-12-26T19:00:00+08:00' }),
      makeAuditEvent({ seq: 4, created_at: '2026-12-26T19:05:00+08:00' }),
    ]
    expect(timelineOf(events).latest.map((e) => e.seq)).toEqual([4, 3, 2])
    expect(timelineOf(events).older.map((e) => e.seq)).toEqual([1])
  })

  it('returns empty halves for no events', () => {
    expect(timelineOf([])).toEqual({ latest: [], older: [] })
  })
})

describe('eventSourceOf', () => {
  it('reads run events for run items and queue events for dead-letter items', () => {
    expect(eventSourceOf(itemFor(makeOverview({ latest_run: makeAwaitingRun() }))[0])).toEqual({
      kind: 'run',
      id: 'run-awaiting-1',
    })
    expect(eventSourceOf(itemFor(makeOverview({ latest_run: makeFailedRun() }))[0])).toEqual({
      kind: 'run',
      id: 'run-failed-1',
    })
    expect(eventSourceOf(itemFor(makeOverview(), [makeQueueItem({ queue_id: 'q-9' })])[0])).toEqual({
      kind: 'queue',
      id: 'q-9',
    })
  })
})

describe('receiptsOf', () => {
  it('keeps only receipts under the sessions admitted to the run, newest first', () => {
    const failed = itemFor(makeOverview({ latest_run: makeFailedRun() }))[0]
    const outcomes = [
      makeOutcome({ outcome_id: 'o-old', session_key: 'claude-code:sess-1', created_at: '2026-12-26T18:00:00+08:00' }),
      makeOutcome({ outcome_id: 'o-other', session_key: 'other:sess-x', created_at: '2026-12-26T18:30:00+08:00' }),
      makeOutcome({ outcome_id: 'o-new', session_key: 'codex:sess-2', created_at: '2026-12-26T19:05:00+08:00' }),
    ]
    expect(receiptsOf(failed, outcomes).map((o) => o.outcome_id)).toEqual(['o-new', 'o-old'])
  })

  it('matches a dead-letter item by its own session key', () => {
    const retryable = itemFor(makeOverview(), [
      makeQueueItem({ queue_id: 'q-dead-1', session_key: 'claude-code:sess-9' }),
    ])[0]
    const outcomes = [
      makeOutcome({ outcome_id: 'o-a', session_key: 'claude-code:sess-1' }),
      makeOutcome({ outcome_id: 'o-b', session_key: 'claude-code:sess-9' }),
    ]
    expect(receiptsOf(retryable, outcomes).map((o) => o.outcome_id)).toEqual(['o-b'])
  })

  it('returns nothing when no session is known', () => {
    const empty = itemFor(makeOverview({ latest_run: makeFailedRun({ admitted_sessions: [] }) }))[0]
    expect(receiptsOf(empty, [makeOutcome()])).toEqual([])
  })
})

describe('retryPlanOf', () => {
  it('retries a failed run by starting a new round with the same phase', () => {
    expect(retryPlanOf(itemFor(makeOverview({ latest_run: makeFailedRun() }))[0])).toEqual({
      kind: 'start-run',
      phase: 'daily',
    })
    const weekly = itemFor(
      makeOverview({ latest_run: makeFailedRun({ phase: 'weekly' }) })
    )[0]
    expect(retryPlanOf(weekly)).toEqual({ kind: 'start-run', phase: 'weekly' })
    const unknown = itemFor(makeOverview({ latest_run: makeFailedRun({ phase: 'adhoc' }) }))[0]
    expect(retryPlanOf(unknown)).toEqual({ kind: 'start-run', phase: 'auto' })
  })

  it('retries a dead letter by re-queueing it', () => {
    const retryable = itemFor(makeOverview(), [
      makeQueueItem({ queue_id: 'q-dead-7' }),
    ])[0]
    expect(retryPlanOf(retryable)).toEqual({ kind: 'requeue', queueId: 'q-dead-7' })
  })

  it('has no retry plan for approvals or blocked runs', () => {
    expect(retryPlanOf(itemFor(makeOverview({ latest_run: makeAwaitingRun() }))[0])).toBeNull()
  })
})

describe('approvalIndicesOf', () => {
  it('takes every planned write index of the awaiting run', () => {
    const approval = itemFor(makeOverview({ latest_run: makeAwaitingRun() }))[0]
    expect(approvalIndicesOf(approval)).toEqual([0, 1, 2])
    expect(approvalIndicesOf(itemFor(makeOverview(), [makeQueueItem()])[0])).toEqual([])
  })
})
