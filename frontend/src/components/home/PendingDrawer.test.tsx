import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { NavigateFn } from '../../App'
import { api } from '../../api'
import type { AuditEventRecord, OverviewResponse } from '../../types'
import { ToastProvider } from '../ui/Toast'
import { PendingDrawer } from './PendingDrawer'
import type { PendingItem } from './deskTypes'
import { projectPendingItems } from './projectPending'
import type { AutomationsSnapshot, DistillQueueItem } from '../../types'
import {
  T_NOW,
  makeAuditEvent,
  makeAutomations,
  makeAwaitingRun,
  makeFailedRun,
  makeLock,
  makeOutcome,
  makeOverview,
  makeQueueItem,
  makeRun,
} from '../../test/fixtures'

vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>()
  return {
    ...actual,
    api: {
      ...actual.api,
      getRunEvents: vi.fn(),
      getQueueEvents: vi.fn(),
      listOutcomes: vi.fn(),
      approveRun: vi.fn(),
      rejectRun: vi.fn(),
      startRun: vi.fn(),
      queueItemAction: vi.fn(),
    },
  }
})

function buildItem(options: {
  overview?: OverviewResponse
  automations?: AutomationsSnapshot
  deadLetters?: DistillQueueItem[]
}): PendingItem {
  const deadLetters = options.deadLetters ?? []
  const items = projectPendingItems(
    {
      overview: options.overview ?? makeOverview(),
      automations: options.automations ?? makeAutomations(),
      deadLetters,
      deadLetterTotal: deadLetters.length,
    },
    T_NOW
  )
  return items[0]
}

const approvalItem = () => buildItem({ overview: makeOverview({ latest_run: makeAwaitingRun() }) })
const failedItem = () => buildItem({ overview: makeOverview({ latest_run: makeFailedRun() }) })
const deadLetterItem = (queueId = 'q-dead-9') =>
  buildItem({ deadLetters: [makeQueueItem({ queue_id: queueId })] })

function renderDrawer(item: PendingItem | null) {
  const onClose = vi.fn()
  const onNavigate = vi.fn<NavigateFn>()
  const onCompleted = vi.fn()
  const utils = render(
    <ToastProvider>
      <PendingDrawer
        item={item}
        onClose={onClose}
        onNavigate={onNavigate}
        onCompleted={onCompleted}
      />
    </ToastProvider>
  )
  return { onClose, onNavigate, onCompleted, ...utils }
}

function fiveEvents(): AuditEventRecord[] {
  return [1, 2, 3, 4, 5].map((seq) =>
    makeAuditEvent({
      seq,
      summary: `第 ${seq} 个事件`,
      event_type: `event_${seq}`,
      created_at: `2026-12-26T19:00:0${seq}+08:00`,
    })
  )
}

beforeEach(() => {
  vi.mocked(api.getRunEvents).mockResolvedValue({ events: [] })
  vi.mocked(api.getQueueEvents).mockResolvedValue({ events: [] })
  vi.mocked(api.listOutcomes).mockResolvedValue({ outcomes: [] })
  vi.mocked(api.approveRun).mockResolvedValue({ run: makeRun({ status: 'PASS' }), background: true })
  vi.mocked(api.rejectRun).mockResolvedValue({ run: makeRun({ status: 'CANCELLED' }) })
  vi.mocked(api.startRun).mockResolvedValue({ run: makeRun({ run_id: 'run-new-1' }) })
  vi.mocked(api.queueItemAction).mockResolvedValue({
    item: makeQueueItem({ status: 'queued' }),
    summary: makeOverview().queue_summary!,
  })
})

afterEach(() => {
  cleanup()
})

describe('PendingDrawer viewing', () => {
  it('shows title, type tag, severity, status, time and the approval summary first without any request', async () => {
    const user = userEvent.setup()
    renderDrawer(approvalItem())
    const dialog = await screen.findByRole('dialog')

    expect(dialog).toHaveTextContent('待审批')
    expect(dialog).toHaveTextContent('待人工决定')
    expect(dialog).toHaveTextContent('待处理')
    expect(within(dialog).getByRole('heading', { name: /有 3 项计划写入等待审批/ })).toBeInTheDocument()
    expect(dialog).toHaveTextContent('本批共 3 项计划写入')
    expect(dialog).toHaveTextContent('2026-12-26 20:05:00')
    expect(dialog).toHaveTextContent('批准并写入完成后才会产生回执')

    // Viewing needs no confirmation and fires no state-changing request.
    expect(vi.mocked(api.approveRun)).not.toHaveBeenCalled()
    expect(vi.mocked(api.rejectRun)).not.toHaveBeenCalled()

    // The planned-write details expand on demand.
    await user.click(within(dialog).getByText(/计划写入明细与风险提示（3 项）/))
    expect(dialog).toHaveTextContent('计划写入数量')
    expect(dialog).toHaveTextContent('知识笔记 1 篇、避坑规则 1 条、Skill 1 个')
    expect(dialog).toHaveTextContent('敏感写入')
    expect(dialog).toHaveTextContent('风险提示')
    expect(within(dialog).getByText('1 项属于敏感写入，会改写既有内容或涉及 Skill')).toBeInTheDocument()
    expect(within(dialog).getByRole('list', { name: '计划写入逐项摘要' })).toHaveTextContent(
      '把复盘写成检查清单'
    )
  })

  it('shows run and batch ids in an expandable area with copy and navigation', async () => {
    const user = userEvent.setup()
    const { onNavigate } = renderDrawer(failedItem())
    const dialog = await screen.findByRole('dialog')

    await user.click(within(dialog).getByText('关联对象与标识'))
    expect(dialog).toHaveTextContent('run-failed-1')
    expect(dialog).toHaveTextContent('2026-12-26 #03')
    await user.click(within(dialog).getByRole('button', { name: /打开运行/ }))
    expect(onNavigate).toHaveBeenCalledWith('runs', { runsTab: 'pipeline', runId: 'run-failed-1' })
  })

  it('shows the failed run cause, time and scope, then the latest three events with older ones collapsed', async () => {
    vi.mocked(api.getRunEvents).mockResolvedValue({ events: fiveEvents() })
    const user = userEvent.setup()
    renderDrawer(failedItem())
    const dialog = await screen.findByRole('dialog')

    expect(dialog).toHaveTextContent('P03_ROUTE_PLAN · 整理建议')
    expect(dialog).toHaveTextContent('2026-12-26 19:02:00')
    expect(dialog).toHaveTextContent('2 段对话')
    expect(dialog).toHaveTextContent('模型返回超时：upstream timeout after 120s')

    expect(vi.mocked(api.getRunEvents)).toHaveBeenCalledWith('run-failed-1')
    const timeline = within(dialog).getByRole('list', { name: '事件时间线' })
    const rows = within(timeline).getAllByRole('listitem')
    expect(rows).toHaveLength(3)
    expect(rows[0]).toHaveTextContent('第 5 个事件')
    expect(rows[1]).toHaveTextContent('第 4 个事件')
    expect(rows[2]).toHaveTextContent('第 3 个事件')

    const expand = within(dialog).getByRole('button', { name: '展开更早的 2 条' })
    await user.click(expand)
    expect(within(timeline).getAllByRole('listitem')).toHaveLength(5)
    expect(within(dialog).getByRole('button', { name: '收起更早的事件' })).toBeInTheDocument()
  })

  it('lists only the receipts of admitted sessions and opens full receipts and logs in a separate modal', async () => {
    vi.mocked(api.listOutcomes).mockResolvedValue({
      outcomes: [
        makeOutcome({
          outcome_id: 'o-1',
          session_key: 'claude-code:sess-1',
          status: 'partial',
          summary: '部分核验通过',
          checks: [{ kind: 'real', name: '链接检查', result: 'fail', note: '缺少回链', required: true }],
          artifacts: ['projects/demo/notes/a.md'],
        }),
        makeOutcome({ outcome_id: 'o-other', session_key: 'other:sess-x', summary: '不相干的回执' }),
      ],
    })
    const user = userEvent.setup()
    renderDrawer(failedItem())
    const dialog = await screen.findByRole('dialog')

    await waitFor(() => expect(dialog).toHaveTextContent('部分核验通过'))
    expect(dialog).toHaveTextContent('claude-code:sess-1')
    expect(dialog).not.toHaveTextContent('不相干的回执')
    // the raw error stays out of the drawer body
    expect(dialog).not.toHaveTextContent('at stage P03')

    await user.click(within(dialog).getByRole('button', { name: /查看完整回执与日志/ }))
    const modal = await screen.findByRole('dialog', { name: '完整回执与日志' })
    expect(modal).toHaveTextContent('缺少回链')
    expect(modal).toHaveTextContent('projects/demo/notes/a.md')
    expect(modal).toHaveTextContent('at stage P03')
    expect(modal).toHaveTextContent('receipts/run-failed-1/p03-error.txt')
  })

  it('offers no retry for a blocked run and opens the full run page without confirmation', async () => {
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
    const blocked = buildItem({
      overview: makeOverview({
        latest_run: running,
        workflow_lock: makeLock('run-stuck-1', new Date(T_NOW.getTime() - 600_000).toISOString()),
      }),
    })
    const user = userEvent.setup()
    const { onNavigate, onClose } = renderDrawer(blocked)
    const dialog = await screen.findByRole('dialog')

    expect(dialog).toHaveTextContent('阻塞')
    expect(dialog).toHaveTextContent('写入核验（P04_WRITE_VERIFY）')
    expect(within(dialog).queryByRole('button', { name: '重试' })).not.toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: /打开完整运行详情/ }))
    expect(onNavigate).toHaveBeenCalledWith('runs', { runsTab: 'pipeline', runId: 'run-stuck-1' })
    expect(onClose).toHaveBeenCalled()
  })
})

describe('PendingDrawer actions', () => {
  it('asks for confirmation with planned-write count and target scope before approving', async () => {
    const user = userEvent.setup()
    const { onCompleted } = renderDrawer(approvalItem())
    const dialog = await screen.findByRole('dialog')

    await user.click(within(dialog).getByRole('button', { name: '批准' }))
    expect(vi.mocked(api.approveRun)).not.toHaveBeenCalled()
    const confirm = within(dialog).getByRole('group', { name: '确认批准' })
    expect(confirm).toHaveTextContent('计划写入数量：3 项')
    expect(confirm).toHaveTextContent('目标范围：知识笔记 1 篇、避坑规则 1 条、Skill 1 个')

    // cancel leaves everything untouched
    await user.click(within(confirm).getByRole('button', { name: '取消' }))
    expect(within(dialog).queryByRole('group', { name: '确认批准' })).not.toBeInTheDocument()
    expect(vi.mocked(api.approveRun)).not.toHaveBeenCalled()

    await user.click(within(dialog).getByRole('button', { name: '批准' }))
    await user.click(within(dialog).getByRole('button', { name: '确认批准' }))
    await waitFor(() =>
      expect(vi.mocked(api.approveRun)).toHaveBeenCalledWith('run-awaiting-1', [0, 1, 2], {
        background: true,
      })
    )
    expect(onCompleted).toHaveBeenCalledTimes(1)
  })

  it('refuses an empty or blank rejection reason and sends the trimmed reason', async () => {
    const user = userEvent.setup()
    const { onCompleted } = renderDrawer(approvalItem())
    const dialog = await screen.findByRole('dialog')

    await user.click(within(dialog).getByRole('button', { name: '驳回' }))
    await user.click(within(dialog).getByRole('button', { name: '确认驳回' }))
    expect(within(dialog).getByText('请填写驳回原因')).toBeInTheDocument()
    expect(vi.mocked(api.rejectRun)).not.toHaveBeenCalled()

    const textarea = within(dialog).getByLabelText(/驳回原因/)
    await user.type(textarea, '   ')
    await user.click(within(dialog).getByRole('button', { name: '确认驳回' }))
    expect(vi.mocked(api.rejectRun)).not.toHaveBeenCalled()
    expect(within(dialog).getByText('请填写驳回原因')).toBeInTheDocument()

    await user.type(textarea, '  计划里有重复写入  ')
    await user.click(within(dialog).getByRole('button', { name: '确认驳回' }))
    await waitFor(() =>
      expect(vi.mocked(api.rejectRun)).toHaveBeenCalledWith('run-awaiting-1', '计划里有重复写入')
    )
    expect(onCompleted).toHaveBeenCalledTimes(1)
  })

  it('asks for confirmation with the failed batch before retrying a run, then starts a new round', async () => {
    const user = userEvent.setup()
    const { onCompleted } = renderDrawer(failedItem())
    const dialog = await screen.findByRole('dialog')

    await user.click(within(dialog).getByRole('button', { name: '重试' }))
    expect(vi.mocked(api.startRun)).not.toHaveBeenCalled()
    const confirm = within(dialog).getByRole('group', { name: '确认重试' })
    expect(confirm).toHaveTextContent('重试对象：批次 2026-12-26 #03')
    expect(confirm).toHaveTextContent('不会重放')

    await user.click(within(confirm).getByRole('button', { name: '确认重试' }))
    await waitFor(() =>
      expect(vi.mocked(api.startRun)).toHaveBeenCalledWith(
        { phase: 'daily', auto_approve: null },
        { background: true }
      )
    )
    expect(onCompleted).toHaveBeenCalledTimes(1)
  })

  it('asks for confirmation with the dead-letter target before requeueing it', async () => {
    const user = userEvent.setup()
    const { onCompleted } = renderDrawer(deadLetterItem('q-dead-9'))
    const dialog = await screen.findByRole('dialog')

    expect(dialog).toHaveTextContent('可重试')
    expect(dialog).toHaveTextContent('失败')
    expect(vi.mocked(api.getQueueEvents)).toHaveBeenCalledWith('q-dead-9')

    await user.click(within(dialog).getByRole('button', { name: '重试' }))
    expect(vi.mocked(api.queueItemAction)).not.toHaveBeenCalled()
    const confirm = within(dialog).getByRole('group', { name: '确认重试' })
    expect(confirm).toHaveTextContent('重试对象：「排查写入失败的原因」')
    expect(confirm).toHaveTextContent('重新加入待整理队列')

    await user.click(within(confirm).getByRole('button', { name: '确认重试' }))
    await waitFor(() =>
      expect(vi.mocked(api.queueItemAction)).toHaveBeenCalledWith('q-dead-9', 'requeue')
    )
    expect(onCompleted).toHaveBeenCalledTimes(1)
  })

  it('keeps the drawer open and does not report completion when the action fails', async () => {
    vi.mocked(api.approveRun).mockRejectedValue(new Error('运行已不在待审批状态'))
    const user = userEvent.setup()
    const { onCompleted } = renderDrawer(approvalItem())
    const dialog = await screen.findByRole('dialog')

    await user.click(within(dialog).getByRole('button', { name: '批准' }))
    await user.click(within(dialog).getByRole('button', { name: '确认批准' }))
    await waitFor(() => expect(dialog).toHaveTextContent('运行已不在待审批状态'))
    expect(onCompleted).not.toHaveBeenCalled()
    expect(within(dialog).getByRole('group', { name: '确认批准' })).toBeInTheDocument()
  })

  it('keeps the raw error out of the default view for a dead-letter item too', async () => {
    const { onCompleted } = renderDrawer(deadLetterItem())
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('模型返回超时：upstream timeout after 120s')
    expect(onCompleted).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: /查看完整回执与日志/ }))
    expect(await screen.findByRole('dialog', { name: '完整回执与日志' })).toHaveTextContent(
      '原始错误'
    )
  })
})
