import { describe, expect, it } from 'vitest'
import type { PendingItem, PendingKind, Severity } from './deskTypes'
import {
  CONFIRMED_ACTIONS,
  PENDING_ACTION_LABELS,
  PENDING_KINDS,
  SEVERITY_LABELS,
  SEVERITY_ORDER,
  SEVERITY_TONE,
  VIEW_ACTIONS,
  comparePendingItems,
  statusLabelOf,
  tagOf,
} from './pendingKinds'

const ALL_KINDS: PendingKind[] = [
  'approval',
  'run-failure',
  'blocked',
  'retryable',
  'awaiting-info',
]

function item(id: string, severity: Severity, occurredAt: string): PendingItem {
  return {
    id,
    kind: 'run-failure',
    severity,
    title: id,
    statusLabel: '失败',
    occurredAt,
    scope: null,
    latestEvent: null,
    actions: ['view-cause'],
    runId: null,
    batchId: null,
    approvalId: null,
    detailHref: '/runs?tab=pipeline',
    detail: { type: 'awaiting-info', note: '' },
  }
}

describe('pending kind registry', () => {
  it('has one entry for every kind with the five type tags', () => {
    expect(Object.keys(PENDING_KINDS).sort()).toEqual([...ALL_KINDS].sort())
    expect(ALL_KINDS.map((kind) => tagOf(kind))).toEqual([
      '待审批',
      '运行失败',
      '阻塞/等待人工确认',
      '可重试',
      '等待补充信息',
    ])
  })

  it('gives every kind a severity, default actions and status labels', () => {
    for (const kind of ALL_KINDS) {
      const spec = PENDING_KINDS[kind]
      expect(spec.kind).toBe(kind)
      expect(Object.keys(SEVERITY_ORDER)).toContain(spec.severity)
      expect(Object.keys(SEVERITY_LABELS)).toContain(spec.severity)
      expect(Object.keys(SEVERITY_TONE)).toContain(spec.severity)
      expect(spec.defaultActions.length).toBeGreaterThan(0)
      expect(Object.keys(spec.statusLabels).length).toBeGreaterThan(0)
      for (const action of spec.defaultActions) {
        expect(PENDING_ACTION_LABELS[action]).toBeTruthy()
      }
      // The first default action only opens or looks at the item: a row never fires a
      // state-changing action without the drawer's confirmation step.
      expect(CONFIRMED_ACTIONS.has(spec.defaultActions[0])).toBe(false)
      expect(VIEW_ACTIONS.has(spec.defaultActions[0])).toBe(true)
    }
  })

  it('keeps the type tag and the severity as separate fields', () => {
    // A retryable failure is tagged 可重试 and still ranks as a failure, never as a notice.
    expect(PENDING_KINDS.retryable.tag).toBe('可重试')
    expect(PENDING_KINDS.retryable.severity).toBe('failed')
    expect(PENDING_KINDS.retryable.severity).not.toBe('attention')
    // An approval waits for a human decision (actionable), not for a failure.
    expect(PENDING_KINDS.approval.tag).toBe('待审批')
    expect(PENDING_KINDS.approval.severity).toBe('needs-decision')
    // Severity labels are a different vocabulary from the type tags.
    for (const kind of ALL_KINDS) {
      expect(SEVERITY_LABELS[PENDING_KINDS[kind].severity]).not.toBe(tagOf(kind))
    }
  })

  it('resolves work-item status labels per kind', () => {
    expect(statusLabelOf('approval', 'awaiting')).toBe('待处理')
    expect(statusLabelOf('run-failure', 'failed')).toBe('失败')
    expect(statusLabelOf('blocked', 'blocked')).toBe('已阻塞')
    expect(statusLabelOf('retryable', 'failed')).toBe('失败')
    expect(statusLabelOf('awaiting-info', 'pending')).toBe('待处理')
  })

  it('orders severities blocked > failed > needs-decision > attention', () => {
    expect(SEVERITY_ORDER.blocked).toBeLessThan(SEVERITY_ORDER.failed)
    expect(SEVERITY_ORDER.failed).toBeLessThan(SEVERITY_ORDER['needs-decision'])
    expect(SEVERITY_ORDER['needs-decision']).toBeLessThan(SEVERITY_ORDER.attention)
  })
})

describe('comparePendingItems', () => {
  it('sorts by severity rank first', () => {
    const items = [
      item('a-attention', 'attention', '2026-12-26T01:00:00+08:00'),
      item('b-needs', 'needs-decision', '2026-12-26T02:00:00+08:00'),
      item('c-failed', 'failed', '2026-12-26T03:00:00+08:00'),
      item('d-blocked', 'blocked', '2026-12-26T04:00:00+08:00'),
    ]
    expect([...items].sort(comparePendingItems).map((i) => i.id)).toEqual([
      'd-blocked',
      'c-failed',
      'b-needs',
      'a-attention',
    ])
  })

  it('puts the oldest item first within one severity', () => {
    const items = [
      item('newer', 'failed', '2026-12-26T20:00:00+08:00'),
      item('oldest', 'failed', '2026-12-26T18:00:00+08:00'),
      item('middle', 'failed', '2026-12-26T19:00:00+08:00'),
    ]
    expect([...items].sort(comparePendingItems).map((i) => i.id)).toEqual([
      'oldest',
      'middle',
      'newer',
    ])
  })

  it('breaks a full tie by id so the order is stable', () => {
    const at = '2026-12-26T18:00:00+08:00'
    const items = [item('b', 'failed', at), item('a', 'failed', at)]
    expect([...items].sort(comparePendingItems).map((i) => i.id)).toEqual(['a', 'b'])
  })
})
