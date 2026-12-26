import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { RunsPage } from './RunsPage'
import { driveTabListKeyboard, expectTabListContract } from '../test/tabAssertions'

vi.mock('../api', () => ({
  api: {
    feishuCheckStatus: vi.fn().mockResolvedValue({ enabled: false }),
    listRuns: vi.fn().mockResolvedValue({ runs: [], lock: null }),
    listSessions: vi.fn().mockResolvedValue({ sessions: [] }),
    listQueue: vi.fn().mockResolvedValue({
      summary: {
        total: 0,
        by_status: {
          queued: 0,
          processing: 0,
          processed: 0,
          excluded: 0,
          withdrawn: 0,
          dead_letter: 0,
        },
        by_client: {},
        by_channel: {
          mcp_explicit: 0,
          manual_portal: 0,
          codex_archive: 0,
          claude_exit: 0,
          legacy_scan: 0,
        },
        estimated_batches: 0,
      },
      items: [],
      total: 0,
    }),
  },
}))

afterEach(cleanup)

const KEYS = ['queue', 'pipeline']

describe('RunsPage tab list', () => {
  it('follows the WAI-ARIA tabs contract and moves focus with arrows, Home and End', async () => {
    render(
      <RunsPage refreshToken={0} onGlobalRefresh={() => {}} intent={{ runsTab: 'queue' }} />
    )
    const tablist = screen.getByRole('tablist', { name: '沉淀工作区视图' })
    expectTabListContract(tablist, { baseId: 'runs-tabs', keys: KEYS, active: 'queue' })
    await driveTabListKeyboard(tablist, { baseId: 'runs-tabs', keys: KEYS, active: 'queue' })
  })

  it('unmounts the previous panel when switching by click', async () => {
    const user = userEvent.setup()
    render(
      <RunsPage refreshToken={0} onGlobalRefresh={() => {}} intent={{ runsTab: 'queue' }} />
    )
    const tablist = screen.getByRole('tablist', { name: '沉淀工作区视图' })
    expect(document.getElementById('runs-tabs-panel-queue')).not.toBeNull()

    await user.click(within(tablist).getByRole('tab', { name: /整理批次/ }))
    expectTabListContract(tablist, { baseId: 'runs-tabs', keys: KEYS, active: 'pipeline' })
    expect(document.getElementById('runs-tabs-panel-queue')).toBeNull()
    expect(document.getElementById('runs-tabs-panel-pipeline')).not.toBeNull()

    await user.click(within(tablist).getByRole('tab', { name: /待整理对话/ }))
    expectTabListContract(tablist, { baseId: 'runs-tabs', keys: KEYS, active: 'queue' })
    expect(document.getElementById('runs-tabs-panel-pipeline')).toBeNull()
  })
})
