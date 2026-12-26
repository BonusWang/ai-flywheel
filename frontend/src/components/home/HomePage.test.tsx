import { useEffect } from 'react'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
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
import { makeAutomations, makeOverview, makeQueueItem, makeRun } from '../../test/fixtures'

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

function mockQueue(items: DistillQueueItem[] = []) {
  vi.mocked(api.listQueue).mockResolvedValue({
    summary: makeOverview().queue_summary!,
    items,
    total: items.length,
  })
}

function mockLoad(
  options: {
    overview?: OverviewResponse
    automations?: AutomationsSnapshot
    deadLetters?: DistillQueueItem[]
  } = {}
) {
  vi.mocked(api.overview).mockResolvedValue(options.overview ?? makeOverview())
  vi.mocked(api.automations).mockResolvedValue(options.automations ?? makeAutomations())
  mockQueue(options.deadLetters ?? [])
}

const LOADING_NAME = '正在加载今日状态'
const ERROR_NAME = '今日状态加载失败'

beforeEach(() => {
  vi.mocked(api.listDicts).mockResolvedValue({ dicts: {}, items: [], total: 0 })
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('HomePage data states', () => {
  it('shows the skeleton while loading, then the ready desk', async () => {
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

    expect(await screen.findByText(/今日数据已加载/)).toBeInTheDocument()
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
    expect(screen.queryByText(/今日数据已加载/)).not.toBeInTheDocument()
  })

  it('clears old data on a failed reload, shows the error page and the last successful load time', async () => {
    mockLoad()
    vi.mocked(api.syncQueue).mockResolvedValue({
      sync: { scanned: 3, enqueued: 0, excluded: 0 },
      summary: makeOverview().queue_summary!,
    })
    const user = userEvent.setup()
    renderDesk()

    await screen.findByText(/今日数据已加载/)

    vi.mocked(api.overview).mockRejectedValue(new Error('后端暂时不可用'))
    await user.click(screen.getByRole('button', { name: /同步归档/ }))

    const alert = await screen.findByRole('alert', { name: ERROR_NAME })
    expect(alert).toBeInTheDocument()
    expect(screen.queryByText(/今日数据已加载/)).not.toBeInTheDocument()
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
    expect(screen.getByText(/今日数据已加载/)).toBeInTheDocument()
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

    await screen.findByText(/今日数据已加载/)
    expect(vi.mocked(api.listQueue)).toHaveBeenCalledWith({ status: 'dead_letter', limit: 10 })
  })
})
