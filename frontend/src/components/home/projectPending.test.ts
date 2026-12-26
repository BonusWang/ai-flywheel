import { describe, expect, it } from 'vitest'
import type { AutomationsSnapshot, DistillQueueItem, OverviewResponse } from '../../types'
import type { ApprovalDetail, BlockedRunDetail, RetryableQueueDetail, RunFailureDetail } from './deskTypes'
import {
  DEAD_LETTER_HREF,
  batchIdOf,
  projectPendingItems,
  runDetailHref,
  stepLabelOf,
} from './projectPending'
import {
  T_NOW,
  makeAutomations,
  makeAwaitingRun,
  makeFailedRun,
  makeLock,
  makeOverview,
  makeQueueItem,
  makeRun,
} from '../../test/fixtures'

function homeData(options: {
  overview?: OverviewResponse
  automations?: AutomationsSnapshot
  deadLetters?: DistillQueueItem[]
  deadLetterTotal?: number
}) {
  const deadLetters = options.deadLetters ?? []
  return {
    overview: options.overview ?? makeOverview(),
    automations: options.automations ?? makeAutomations(),
    deadLetters,
    deadLetterTotal: options.deadLetterTotal ?? deadLetters.length,
  }
}

describe('projectPendingItems', () => {
  it('projects nothing from a passing run and an empty dead-letter queue', () => {
    expect(projectPendingItems(homeData({}), T_NOW)).toEqual([])
  })

  it('projects an awaiting run as an approval item with target scope, writes and risk hints', () => {
    const data = homeData({
      overview: makeOverview({ latest_run: makeAwaitingRun() }),
    })
    const items = projectPendingItems(data, T_NOW)
    expect(items).toHaveLength(1)
    const [item] = items
    expect(item.id).toBe('approval:run-awaiting-1')
    expect(item.kind).toBe('approval')
    expect(item.severity).toBe('needs-decision')
    expect(item.title).toBe('批次 2026-12-26 #02 有 3 项计划写入等待审批')
    expect(item.statusLabel).toBe('待处理')
    expect(item.occurredAt).toBe('2026-12-26T20:05:00+08:00')
    expect(item.scope).toBe('知识笔记 1 篇、避坑规则 1 条、Skill 1 个')
    expect(item.latestEvent).toBe('已暂停等待确认（包含敏感写入）')
    expect(item.actions).toEqual(['open-approval', 'approve', 'reject', 'open-run'])
    expect(item.runId).toBe('run-awaiting-1')
    expect(item.batchId).toBe('2026-12-26 #02')
    expect(item.approvalId).toBeNull()
    expect(item.detailHref).toBe('/runs?tab=pipeline&run=run-awaiting-1')

    const detail = item.detail as ApprovalDetail
    expect(detail.type).toBe('approval')
    expect(detail.plannedWriteCount).toBe(3)
    expect(detail.targetScope).toBe('知识笔记 1 篇、避坑规则 1 条、Skill 1 个')
    expect(detail.targetPaths).toEqual([
      'projects/demo/notes/a.md',
      'skills/demo-writer/SKILL.md',
    ])
    expect(detail.writes.map((w) => w.index)).toEqual([0, 1, 2])
    expect(detail.writes.map((w) => w.targetKindLabel)).toEqual(['知识笔记', '避坑规则', 'Skill'])
    expect(detail.writes.map((w) => w.sensitive)).toEqual([false, false, true])
    expect(detail.writes[1].relativePath).toBeNull()
    expect(detail.sensitiveCount).toBe(1)
    expect(detail.riskHints).toContain('1 项属于敏感写入，会改写既有内容或涉及 Skill')
    expect(detail.riskHints).toContain('暂停原因：涉及 Skill 追加更新')
    expect(detail.summary).toContain('本批共 3 项计划写入')
    expect(detail.admittedCount).toBe(1)
    expect(detail.approvalModeLabel).toBe('智能审批')
  })

  it('projects a failed run as a run-failure item with its cause, node and scope', () => {
    const data = homeData({ overview: makeOverview({ latest_run: makeFailedRun() }) })
    const items = projectPendingItems(data, T_NOW)
    expect(items).toHaveLength(1)
    const [item] = items
    expect(item.id).toBe('run-failure:run-failed-1')
    expect(item.kind).toBe('run-failure')
    expect(item.severity).toBe('failed')
    expect(item.title).toBe('批次 2026-12-26 #03 运行失败：P03_ROUTE_PLAN · 整理建议')
    expect(item.statusLabel).toBe('失败')
    expect(item.occurredAt).toBe('2026-12-26T19:02:00+08:00')
    expect(item.scope).toBe('2 段对话')
    expect(item.latestEvent).toBe('模型返回超时：upstream timeout after 120s')
    expect(item.actions).toEqual(['view-cause', 'retry', 'open-run'])
    expect(item.detailHref).toBe('/runs?tab=pipeline&run=run-failed-1')

    const detail = item.detail as RunFailureDetail
    expect(detail.type).toBe('run-failure')
    expect(detail.failedNodeId).toBe('P03_ROUTE_PLAN')
    expect(detail.failedNodeLabel).toBe('P03_ROUTE_PLAN · 整理建议')
    expect(detail.rawError).toContain('at stage P03')
    expect(detail.artifacts).toEqual(['receipts/run-failed-1/p03-error.txt'])
    expect(detail.admittedCount).toBe(2)
    expect(detail.finishedAt).toBe('2026-12-26T19:02:00+08:00')
  })

  it('keeps a running run out of the pending list while its executor is alive', () => {
    const running = makeRun({ run_id: 'run-live-1', status: 'RUNNING', finished_at: null })
    const data = homeData({
      overview: makeOverview({
        latest_run: running,
        workflow_lock: makeLock('run-live-1', new Date(T_NOW.getTime() - 20_000).toISOString()),
      }),
    })
    expect(projectPendingItems(data, T_NOW)).toEqual([])
  })

  it('projects a stuck running run (no lock, other lock, missing or stale heartbeat) as blocked', () => {
    const running = makeRun({
      run_id: 'run-stuck-1',
      status: 'RUNNING',
      finished_at: null,
      nodes: makeRun().nodes.map((n) =>
        n.node_id === 'P04_WRITE_VERIFY'
          ? { ...n, status: 'RUNNING' as const, finished_at: null }
          : n.node_id === 'P05_SETTLE' || n.node_id === 'P06_REPORT' || n.node_id === 'P07_DELIVER'
            ? { ...n, status: 'PENDING' as const, started_at: null, finished_at: null }
            : n
      ),
    })
    const overview = makeOverview({ latest_run: running })

    const noLock = projectPendingItems(homeData({ overview: { ...overview, workflow_lock: null } }), T_NOW)
    expect(noLock).toHaveLength(1)
    expect(noLock[0].kind).toBe('blocked')
    expect(noLock[0].severity).toBe('blocked')
    expect(noLock[0].statusLabel).toBe('已阻塞')
    expect(noLock[0].actions).toEqual(['view-cause', 'open-run'])
    expect(noLock[0].title).toContain('运行卡住：执行器已失联')
    expect((noLock[0].detail as BlockedRunDetail).lockHeldByAnotherRun).toBe(false)

    const otherLock = projectPendingItems(
      homeData({
        overview: {
          ...overview,
          workflow_lock: makeLock('some-other-run', new Date(T_NOW.getTime() - 1_000).toISOString()),
        },
      }),
      T_NOW
    )
    expect(otherLock).toHaveLength(1)
    expect((otherLock[0].detail as BlockedRunDetail).lockHeldByAnotherRun).toBe(true)

    const nullHeartbeat = projectPendingItems(
      homeData({ overview: { ...overview, workflow_lock: makeLock('run-stuck-1', null) } }),
      T_NOW
    )
    expect(nullHeartbeat).toHaveLength(1)
    expect(nullHeartbeat[0].latestEvent).toContain('没有对应的锁记录或心跳')

    const stale = projectPendingItems(
      homeData({
        overview: {
          ...overview,
          workflow_lock: makeLock('run-stuck-1', new Date(T_NOW.getTime() - 301_000).toISOString()),
        },
      }),
      T_NOW
    )
    expect(stale).toHaveLength(1)
    expect(stale[0].occurredAt).toBe(
      new Date(T_NOW.getTime() - 301_000).toISOString()
    )
    const staleDetail = stale[0].detail as BlockedRunDetail
    expect(staleDetail.staleAfterSeconds).toBe(300)
    expect(staleDetail.currentStepId).toBe('P04_WRITE_VERIFY')
    expect(stale[0].latestEvent).toContain('超过 300 秒没有更新')
  })

  it('projects dead-lettered queue items as retryable failures', () => {
    const item = makeQueueItem({ queue_id: 'q-dead-9', title: '排查写入失败的原因' })
    const items = projectPendingItems(homeData({ deadLetters: [item] }), T_NOW)
    expect(items).toHaveLength(1)
    const [projected] = items
    expect(projected.id).toBe('retryable:q-dead-9')
    expect(projected.kind).toBe('retryable')
    expect(projected.severity).toBe('failed')
    expect(projected.title).toBe('「排查写入失败的原因」多次处理失败，已进入死信')
    expect(projected.statusLabel).toBe('失败')
    expect(projected.occurredAt).toBe('2026-12-26T19:30:00+08:00')
    expect(projected.scope).toBe('ai-flywheel · Claude Code · 分片 1/2')
    expect(projected.latestEvent).toBe('模型返回超时：upstream timeout after 120s')
    expect(projected.actions).toEqual(['view-cause', 'retry', 'open-batch'])
    expect(projected.runId).toBe('run-awaiting-1')
    expect(projected.batchId).toBeNull()
    expect(projected.detailHref).toBe(DEAD_LETTER_HREF)

    const detail = projected.detail as RetryableQueueDetail
    expect(detail.type).toBe('retryable')
    expect(detail.queueId).toBe('q-dead-9')
    expect(detail.retryCount).toBe(3)
    expect(detail.maxRetries).toBe(3)
    expect(detail.chunkLabel).toBe('分片 1/2')
    expect(detail.clientLabel).toBe('Claude Code')
    expect(detail.lastError).toContain('upstream timeout')
  })

  it('sorts blocked before failed before waiting-for-decision, then oldest first', () => {
    const blockedRun = makeRun({
      run_id: 'run-blocked-1',
      batch_seq: 9,
      status: 'RUNNING',
      finished_at: null,
    })
    const approval = makeAwaitingRun({ run_id: 'run-wait-1', updated_at: '2026-12-26T19:50:00+08:00' })
    const failed = makeFailedRun({ run_id: 'run-failed-2', finished_at: '2026-12-26T19:30:00+08:00' })
    const olderDead = makeQueueItem({
      queue_id: 'q-old',
      updated_at: '2026-12-26T19:10:00+08:00',
      title: '更早进入死信',
    })
    const newerDead = makeQueueItem({
      queue_id: 'q-new',
      updated_at: '2026-12-26T19:40:00+08:00',
      title: '更晚进入死信',
    })

    // blocked item comes from the latest run; check the failed + approval + dead-letter mix too
    const blockedItems = projectPendingItems(
      homeData({
        overview: makeOverview({
          latest_run: blockedRun,
          workflow_lock: makeLock('run-blocked-1', new Date(T_NOW.getTime() - 900_000).toISOString()),
        }),
        deadLetters: [newerDead, olderDead],
      }),
      T_NOW
    )
    expect(blockedItems.map((i) => i.kind)).toEqual(['blocked', 'retryable', 'retryable'])
    expect(blockedItems[1].id).toBe('retryable:q-old')
    expect(blockedItems[2].id).toBe('retryable:q-new')

    const failedItems = projectPendingItems(
      homeData({ overview: makeOverview({ latest_run: failed }), deadLetters: [newerDead, olderDead] }),
      T_NOW
    )
    expect(failedItems.map((i) => i.id)).toEqual([
      'retryable:q-old',
      'run-failure:run-failed-2',
      'retryable:q-new',
    ])

    expect(approval.run_id).toBe('run-wait-1')
    const awaitingItems = projectPendingItems(
      homeData({ overview: makeOverview({ latest_run: approval }), deadLetters: [olderDead] }),
      T_NOW
    )
    // a retryable failure outranks an approval waiting for a decision
    expect(awaitingItems.map((i) => i.kind)).toEqual(['retryable', 'approval'])
  })

  it('never produces an awaiting-info item (decision cards have no read route)', () => {
    const kinds = new Set(
      projectPendingItems(
        homeData({
          overview: makeOverview({ latest_run: makeFailedRun() }),
          deadLetters: [makeQueueItem()],
        }),
        T_NOW
      ).map((i) => i.kind)
    )
    expect(kinds.has('awaiting-info')).toBe(false)
  })
})

describe('projection helpers', () => {
  it('formats the batch id from batch_date and padded batch_seq', () => {
    expect(batchIdOf({ batch_date: '2026-12-26', batch_seq: 2 })).toBe('2026-12-26 #02')
    expect(batchIdOf({ batch_date: '2026-12-26', batch_seq: 12 })).toBe('2026-12-26 #12')
    expect(batchIdOf({})).toBeNull()
  })

  it('builds run detail links the runs space understands', () => {
    expect(runDetailHref('run-1')).toBe('/runs?tab=pipeline&run=run-1')
    expect(DEAD_LETTER_HREF).toBe('/runs?tab=queue&status=dead_letter')
  })

  it('names a stage with its plain Chinese label', () => {
    expect(stepLabelOf('P04_WRITE_VERIFY')).toBe('写入核验（P04_WRITE_VERIFY）')
    expect(stepLabelOf('P99_UNKNOWN', '未知阶段')).toBe('P99_UNKNOWN · 未知阶段')
    expect(stepLabelOf(null)).toBe('批次执行')
  })
})
