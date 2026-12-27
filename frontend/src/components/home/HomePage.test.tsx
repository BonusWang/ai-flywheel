import { useEffect } from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { NavigateFn } from '../../App'
import { api } from '../../api'
import { DictsProvider } from '../../lib/DictsContext'
import { HomePage } from '../../pages/HomePage'
import { ToastProvider } from '../ui/Toast'
import { useHomeData } from './useHomeData'
import { HOME_LOAD_TIMEOUT_MS } from './homeLoad'
import type { AutomationsSnapshot, DistillQueueItem, OverviewResponse } from '../../types'
import {
  makeAutomations,
  makeAwaitingRun,
  makeFailedRun,
  makeLock,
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
      overview: vi.fn(),
      automations: vi.fn(),
      listQueue: vi.fn(),
      listDicts: vi.fn(),
      syncQueue: vi.fn(),
      startRun: vi.fn(),
      getRunEvents: vi.fn(),
      getQueueEvents: vi.fn(),
      listOutcomes: vi.fn(),
      approveRun: vi.fn(),
      rejectRun: vi.fn(),
      queueItemAction: vi.fn(),
    },
  }
})

function DeskHarness({ onNavigate }: { onNavigate: NavigateFn }) {
  const home = useHomeData(true)
  // The app shell starts the first load on mount (its own mount effect calls refreshAll).
  useEffect(() => {
    home.reload()
  }, [home.reload])
  return <HomePage home={home} onNavigate={onNavigate} onGlobalRefresh={home.reload} />
}

function renderDesk() {
  const onNavigate = vi.fn<NavigateFn>()
  const utils = render(
    <ToastProvider>
      <DictsProvider>
        <DeskHarness onNavigate={onNavigate} />
      </DictsProvider>
    </ToastProvider>
  )
  return { onNavigate, ...utils }
}

function mockQueue(items: DistillQueueItem[] = [], total = items.length) {
  vi.mocked(api.listQueue).mockResolvedValue({
    summary: makeOverview().queue_summary!,
    items,
    total,
  })
}

function mockLoad(
  options: {
    overview?: OverviewResponse
    automations?: AutomationsSnapshot
    deadLetters?: DistillQueueItem[]
    deadLetterTotal?: number
  } = {}
) {
  vi.mocked(api.overview).mockResolvedValue(options.overview ?? makeOverview())
  vi.mocked(api.automations).mockResolvedValue(options.automations ?? makeAutomations())
  mockQueue(options.deadLetters ?? [], options.deadLetterTotal)
}

const LOADING_NAME = '正在加载今日状态'
const ERROR_NAME = '今日状态加载失败'

function leftColumn() {
  return within(screen.getByRole('region', { name: '待我处理' }))
}

function pulseColumn() {
  return within(screen.getByRole('region', { name: '运行脉搏' }))
}

beforeEach(() => {
  vi.mocked(api.listDicts).mockResolvedValue({ dicts: {}, items: [], total: 0 })
  vi.mocked(api.getRunEvents).mockResolvedValue({ events: [] })
  vi.mocked(api.getQueueEvents).mockResolvedValue({ events: [] })
  vi.mocked(api.listOutcomes).mockResolvedValue({ outcomes: [] })
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('HomePage data states', () => {
  it('shows the skeleton while loading, then the two-column desk', async () => {
    let resolveOverview!: (value: OverviewResponse) => void
    vi.mocked(api.overview).mockReturnValue(
      new Promise<OverviewResponse>((resolve) => {
        resolveOverview = resolve
      })
    )
    vi.mocked(api.automations).mockResolvedValue(makeAutomations())
    mockQueue()

    renderDesk()
    expect(screen.getByRole('status', { name: LOADING_NAME })).toBeInTheDocument()
    expect(screen.queryByRole('alert', { name: ERROR_NAME })).not.toBeInTheDocument()

    await act(async () => {
      resolveOverview(makeOverview())
    })

    expect(await screen.findByRole('region', { name: '待我处理' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: '运行脉搏' })).toBeInTheDocument()
    expect(screen.queryByRole('status', { name: LOADING_NAME })).not.toBeInTheDocument()
  })

  it('fails the whole load when any of the three requests fails', async () => {
    vi.mocked(api.overview).mockResolvedValue(makeOverview())
    vi.mocked(api.automations).mockResolvedValue(makeAutomations())
    vi.mocked(api.listQueue).mockRejectedValue(new Error('队列读取失败'))

    renderDesk()

    const alert = await screen.findByRole('alert', { name: ERROR_NAME })
    expect(alert).toBeInTheDocument()
    expect(alert).toHaveTextContent('请求出错')
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '待我处理' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '运行脉搏' })).not.toBeInTheDocument()
  })

  it('clears old data on a failed reload, shows the error page and the last successful load time', async () => {
    mockLoad()
    vi.mocked(api.syncQueue).mockResolvedValue({
      sync: { scanned: 3, enqueued: 0, excluded: 0 },
      summary: makeOverview().queue_summary!,
    })
    const user = userEvent.setup()
    renderDesk()

    await screen.findByRole('region', { name: '待我处理' })

    vi.mocked(api.overview).mockRejectedValue(new Error('后端暂时不可用'))
    await user.click(screen.getByRole('button', { name: /同步归档/ }))

    const alert = await screen.findByRole('alert', { name: ERROR_NAME })
    expect(alert).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '待我处理' })).not.toBeInTheDocument()
    expect(screen.getByText(/上次成功加载：/)).toBeInTheDocument()
    expect(screen.getByText(/后端暂时不可用/).closest('details')?.open).toBe(false)
  })

  it('keeps the error details collapsed until expanded', async () => {
    vi.mocked(api.overview).mockRejectedValue(new Error('网关 502'))
    vi.mocked(api.automations).mockResolvedValue(makeAutomations())
    mockQueue()
    const user = userEvent.setup()
    renderDesk()

    await screen.findByRole('alert', { name: ERROR_NAME })
    const summary = screen.getByText('错误详情')
    const details = summary.closest('details')
    expect(details).not.toBeNull()
    expect(details?.open).toBe(false)

    await user.click(summary)
    expect(details?.open).toBe(true)
    expect(screen.getByText('网关 502')).toBeInTheDocument()
  })

  it('fails with the timeout reason past the single timeout constant, and retry goes back to loading', async () => {
    vi.useFakeTimers()
    vi.mocked(api.overview).mockReturnValue(new Promise<OverviewResponse>(() => {}))
    vi.mocked(api.automations).mockResolvedValue(makeAutomations())
    mockQueue()

    renderDesk()
    expect(screen.getByRole('status', { name: LOADING_NAME })).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(HOME_LOAD_TIMEOUT_MS)
    })

    const alert = screen.getByRole('alert', { name: ERROR_NAME })
    expect(alert).toBeInTheDocument()
    expect(alert).toHaveTextContent('请求超时')
    expect(screen.getByText(/本次会话还没有成功加载过/)).toBeInTheDocument()
    expect(screen.queryByRole('status', { name: LOADING_NAME })).not.toBeInTheDocument()

    let resolveRetry!: (value: OverviewResponse) => void
    vi.mocked(api.overview).mockReturnValueOnce(
      new Promise<OverviewResponse>((resolve) => {
        resolveRetry = resolve
      })
    )
    fireEvent.click(screen.getByRole('button', { name: '重试' }))

    expect(vi.mocked(api.overview)).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('status', { name: LOADING_NAME })).toBeInTheDocument()

    await act(async () => {
      resolveRetry(makeOverview())
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(screen.getByRole('region', { name: '待我处理' })).toBeInTheDocument()
    expect(screen.queryByRole('alert', { name: ERROR_NAME })).not.toBeInTheDocument()
  })

  it('offers 查看最近运行 on the error page as the secondary action', async () => {
    vi.mocked(api.overview).mockRejectedValue(new Error('boom'))
    vi.mocked(api.automations).mockResolvedValue(makeAutomations())
    mockQueue()
    const user = userEvent.setup()
    const { onNavigate } = renderDesk()

    await screen.findByRole('alert', { name: ERROR_NAME })
    await user.click(screen.getByRole('button', { name: '查看最近运行' }))
    expect(onNavigate).toHaveBeenCalledWith('runs', { runsTab: 'pipeline' })
  })

  it('shows 暂无数据 with a next-step entry when the engine has no run at all', async () => {
    mockLoad({ overview: makeOverview({ latest_run: null }) })
    const user = userEvent.setup()
    const { onNavigate } = renderDesk()

    expect(await screen.findByRole('heading', { name: '暂无数据' })).toBeInTheDocument()
    expect(screen.queryByRole('alert', { name: ERROR_NAME })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '待我处理' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '查看待整理队列' }))
    expect(onNavigate).toHaveBeenCalledWith('runs', { runsTab: 'queue' })
  })

  it('starts the first run from the empty state and follows it', async () => {
    mockLoad({ overview: makeOverview({ latest_run: null }) })
    vi.mocked(api.startRun).mockResolvedValue({ run: makeRun({ run_id: 'run-new-1' }) })
    const user = userEvent.setup()
    const { onNavigate } = renderDesk()

    await screen.findByRole('heading', { name: '暂无数据' })
    await user.click(screen.getAllByRole('button', { name: /立即整理一轮/ })[0])
    expect(vi.mocked(api.startRun)).toHaveBeenCalledWith(
      { phase: 'auto', auto_approve: null },
      { background: true }
    )
    expect(onNavigate).toHaveBeenCalledWith('runs', { runsTab: 'pipeline', runId: 'run-new-1' })
  })

  it('reads dead-lettered queue items as part of the same load', async () => {
    const dead = makeQueueItem({ queue_id: 'q-dead-1', title: '被卡住的那段对话' })
    mockLoad({ deadLetters: [dead] })
    renderDesk()

    await screen.findByRole('region', { name: '待我处理' })
    expect(vi.mocked(api.listQueue)).toHaveBeenCalledWith({ status: 'dead_letter', limit: 10 })
  })
})

describe('HomePage action desk', () => {
  it('answers a healthy day with 当前无需介入, the last successful run, the next run and recent runs', async () => {
    mockLoad()
    renderDesk()

    await screen.findByRole('region', { name: '待我处理' })
    const left = leftColumn()
    expect(left.getByRole('heading', { name: '当前无需介入' })).toBeInTheDocument()
    expect(left.getByText('最近成功运行')).toBeInTheDocument()
    expect(left.getByRole('button', { name: /2026-12-26 #01/ })).toBeInTheDocument()
    expect(left.getByText('下次计划运行')).toBeInTheDocument()
    expect(left.getByText(/系统健康：运行正常/)).toBeInTheDocument()
    expect(left.getByRole('button', { name: '查看最近运行' })).toBeInTheDocument()
    expect(left.queryByRole('list', { name: '待处理事项' })).not.toBeInTheDocument()
    expect(left.queryByRole('button', { name: /查看全部/ })).not.toBeInTheDocument()
  })

  it('lists an awaiting approval with its type tag, severity, scope and primary action', async () => {
    mockLoad({ overview: makeOverview({ latest_run: makeAwaitingRun() }) })
    const user = userEvent.setup()
    const { onNavigate } = renderDesk()

    await screen.findByRole('region', { name: '待我处理' })
    const left = leftColumn()
    const list = left.getByRole('list', { name: '待处理事项' })
    const row = within(list).getByRole('listitem')
    expect(row).toHaveTextContent('待审批')
    expect(row).toHaveTextContent('待人工决定')
    expect(row).toHaveTextContent('待处理')
    expect(row).toHaveTextContent('有 3 项计划写入等待审批')
    expect(row).toHaveTextContent('影响范围：知识笔记 1 篇、避坑规则 1 条、Skill 1 个')
    expect(within(row).getByRole('button', { name: '查看审批详情' })).toBeInTheDocument()

    // the full detail page entry stays reachable from the row
    await user.click(within(row).getByRole('button', { name: /打开完整运行详情/ }))
    expect(onNavigate).toHaveBeenCalledWith('runs', {
      runsTab: 'pipeline',
      runId: 'run-awaiting-1',
    })
  })

  it('shows running items only in the pulse, never in the pending list', async () => {
    const running = makeRun({
      run_id: 'run-running-1',
      batch_seq: 4,
      status: 'RUNNING',
      finished_at: null,
      nodes: makeRun().nodes.map((n) =>
        n.node_id === 'P02_REVIEW'
          ? { ...n, status: 'RUNNING' as const, finished_at: null }
          : n.node_id === 'P03_ROUTE_PLAN' ||
              n.node_id === 'P04_WRITE_VERIFY' ||
              n.node_id === 'P05_SETTLE' ||
              n.node_id === 'P06_REPORT' ||
              n.node_id === 'P07_DELIVER'
            ? { ...n, status: 'PENDING' as const, started_at: null, finished_at: null }
            : n
      ),
    })
    mockLoad({
      overview: makeOverview({
        latest_run: running,
        workflow_lock: makeLock('run-running-1', new Date(Date.now() - 5_000).toISOString()),
      }),
    })
    renderDesk()

    await screen.findByRole('region', { name: '待我处理' })
    expect(leftColumn().getByRole('heading', { name: '当前无需介入' })).toBeInTheDocument()
    expect(leftColumn().queryByRole('list', { name: '待处理事项' })).not.toBeInTheDocument()
    const pulse = pulseColumn()
    expect(pulse.getByText(/运行中 1 个 · 2026-12-26 #04/)).toBeInTheDocument()
    expect(pulse.getByText(/回顾对话（P02_REVIEW）/)).toBeInTheDocument()
  })

  it('files a failed run as a run-failure item and reports the system as unhealthy without failing the load', async () => {
    mockLoad({ overview: makeOverview({ latest_run: makeFailedRun() }) })
    renderDesk()

    await screen.findByRole('region', { name: '待我处理' })
    expect(screen.queryByRole('alert', { name: ERROR_NAME })).not.toBeInTheDocument()
    const left = leftColumn()
    const row = within(left.getByRole('list', { name: '待处理事项' })).getByRole('listitem')
    expect(row).toHaveTextContent('运行失败')
    expect(row).toHaveTextContent('失败')
    expect(row).toHaveTextContent('批次 2026-12-26 #03 运行失败：P03_ROUTE_PLAN · 整理建议')
    expect(row).toHaveTextContent('影响范围：2 段对话')
    expect(within(row).getByRole('button', { name: '查看失败原因' })).toBeInTheDocument()

    const pulse = pulseColumn()
    expect(pulse.getByText('存在异常')).toBeInTheDocument()
    expect(pulse.getByText(/最近一轮运行失败/)).toBeInTheDocument()
  })

  it('files a stuck run as blocked and says so in the pulse', async () => {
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
    mockLoad({
      overview: makeOverview({
        latest_run: running,
        workflow_lock: makeLock('run-stuck-1', new Date(Date.now() - 600_000).toISOString()),
      }),
    })
    renderDesk()

    await screen.findByRole('region', { name: '待我处理' })
    const row = within(leftColumn().getByRole('list', { name: '待处理事项' })).getByRole('listitem')
    expect(row).toHaveTextContent('阻塞/等待人工确认')
    expect(row).toHaveTextContent('阻塞')
    expect(row).toHaveTextContent('运行卡住：执行器已失联')
    expect(within(row).getByRole('button', { name: '查看失败原因' })).toBeInTheDocument()
    expect(pulseColumn().getByText(/卡住 1 个/)).toBeInTheDocument()
  })

  it('lists dead letters as retryable failures ranked with the failed run, oldest first', async () => {
    const older = makeQueueItem({
      queue_id: 'q-older',
      title: '较早失败的那段对话',
      updated_at: '2026-12-26T18:30:00+08:00',
    })
    const newer = makeQueueItem({
      queue_id: 'q-newer',
      title: '较晚失败的那段对话',
      updated_at: '2026-12-26T19:30:00+08:00',
    })
    mockLoad({
      overview: makeOverview({ latest_run: makeFailedRun() }),
      deadLetters: [newer, older],
    })
    renderDesk()

    await screen.findByRole('region', { name: '待我处理' })
    const rows = leftColumn().getAllByRole('listitem')
    expect(rows).toHaveLength(3)
    // Same severity as the failed run: the older dead letter comes first.
    expect(rows[0]).toHaveTextContent('可重试')
    expect(rows[0]).toHaveTextContent('失败')
    expect(rows[0]).toHaveTextContent('较早失败的那段对话')
    expect(rows[1]).toHaveTextContent('运行失败')
    expect(rows[2]).toHaveTextContent('较晚失败的那段对话')
  })

  it('shows at most five items and routes the rest through 查看全部', async () => {
    const dead = Array.from({ length: 7 }, (_, i) =>
      makeQueueItem({
        queue_id: `q-${i}`,
        title: `死信对话 ${i}`,
        updated_at: `2026-12-26T1${i}:00:00+08:00`,
      })
    )
    mockLoad({ deadLetters: dead, deadLetterTotal: 9 })
    const user = userEvent.setup()
    const { onNavigate } = renderDesk()

    await screen.findByRole('region', { name: '待我处理' })
    const left = leftColumn()
    expect(left.getAllByRole('listitem')).toHaveLength(5)
    expect(left.getByText('9 项')).toBeInTheDocument()
    expect(left.getByText('还有 4 项未在此展开')).toBeInTheDocument()
    await user.click(left.getByRole('button', { name: /查看全部（9）/ }))
    expect(onNavigate).toHaveBeenCalledWith('runs', { runsTab: 'queue', queueStatus: 'dead_letter' })
  })

  it('links every pulse cell to its own detail', async () => {
    const failing = makeFailedRun()
    mockLoad({ overview: makeOverview({ latest_run: failing }), deadLetters: [] })
    const user = userEvent.setup()
    const { onNavigate } = renderDesk()

    await screen.findByRole('region', { name: '运行脉搏' })
    const pulse = pulseColumn()
    expect(pulse.getByText('总体状态')).toBeInTheDocument()

    await user.click(pulse.getByRole('button', { name: /^定时调度/ }))
    expect(onNavigate).toHaveBeenLastCalledWith('settings', { settingsTab: 'schedule' })
    await user.click(pulse.getByRole('button', { name: /队列水位/ }))
    expect(onNavigate).toHaveBeenLastCalledWith('runs', { runsTab: 'queue' })
    await user.click(pulse.getByRole('button', { name: /最近一次运行/ }))
    expect(onNavigate).toHaveBeenLastCalledWith('runs', {
      runsTab: 'pipeline',
      runId: 'run-failed-1',
    })
    await user.click(pulse.getByRole('button', { name: /总体状态/ }))
    expect(onNavigate).toHaveBeenLastCalledWith('runs', {
      runsTab: 'pipeline',
      runId: 'run-failed-1',
    })
  })

  it('refreshes the desk from the pulse refresh button', async () => {
    mockLoad()
    const user = userEvent.setup()
    renderDesk()

    await screen.findByRole('region', { name: '运行脉搏' })
    expect(vi.mocked(api.overview)).toHaveBeenCalledTimes(1)
    await user.click(screen.getByRole('button', { name: '刷新今日状态' }))
    expect(vi.mocked(api.overview)).toHaveBeenCalledTimes(2)
  })

  it('handles a simple approval in the drawer without leaving the page and refreshes the list', async () => {
    vi.mocked(api.overview)
      .mockResolvedValueOnce(makeOverview({ latest_run: makeAwaitingRun() }))
      .mockResolvedValue(makeOverview())
    vi.mocked(api.automations).mockResolvedValue(makeAutomations())
    mockQueue()
    vi.mocked(api.approveRun).mockResolvedValue({ run: makeRun({ status: 'PASS' }), background: true })
    const user = userEvent.setup()
    const { onNavigate } = renderDesk()

    await screen.findByRole('region', { name: '待我处理' })
    const row = within(leftColumn().getByRole('list', { name: '待处理事项' })).getByRole('listitem')
    await user.click(within(row).getByRole('button', { name: '查看审批详情' }))

    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('本批共 3 项计划写入')
    expect(onNavigate).not.toHaveBeenCalled()

    await user.click(within(dialog).getByRole('button', { name: '批准' }))
    expect(vi.mocked(api.approveRun)).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: '确认批准' }))

    expect(vi.mocked(api.approveRun)).toHaveBeenCalledWith('run-awaiting-1', [0, 1, 2], {
      background: true,
    })
    // The list reloads and the handled item leaves it.
    expect(
      await leftColumn().findByRole('heading', { name: '当前无需介入' })
    ).toBeInTheDocument()
    expect(vi.mocked(api.overview)).toHaveBeenCalledTimes(2)
    expect(leftColumn().queryByRole('list', { name: '待处理事项' })).not.toBeInTheDocument()
    await waitFor(() =>
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    )
    expect(onNavigate).not.toHaveBeenCalled()
  })

  it('requeues a dead letter from the drawer and refreshes the list', async () => {
    const dead = makeQueueItem({ queue_id: 'q-dead-1', title: '被卡住的那段对话' })
    vi.mocked(api.overview).mockResolvedValue(makeOverview())
    vi.mocked(api.automations).mockResolvedValue(makeAutomations())
    vi.mocked(api.listQueue)
      .mockResolvedValueOnce({ summary: makeOverview().queue_summary!, items: [dead], total: 1 })
      .mockResolvedValue({ summary: makeOverview().queue_summary!, items: [], total: 0 })
    vi.mocked(api.queueItemAction).mockResolvedValue({
      item: makeQueueItem({ queue_id: 'q-dead-1', status: 'queued' }),
      summary: makeOverview().queue_summary!,
    })
    const user = userEvent.setup()
    renderDesk()

    await screen.findByRole('region', { name: '待我处理' })
    const row = within(leftColumn().getByRole('list', { name: '待处理事项' })).getByRole('listitem')
    await user.click(within(row).getByRole('button', { name: '查看失败原因' }))

    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: '重试' }))
    await user.click(within(dialog).getByRole('button', { name: '确认重试' }))

    expect(vi.mocked(api.queueItemAction)).toHaveBeenCalledWith('q-dead-1', 'requeue')
    expect(
      await leftColumn().findByRole('heading', { name: '当前无需介入' })
    ).toBeInTheDocument()
  })
})
