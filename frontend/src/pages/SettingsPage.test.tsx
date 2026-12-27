import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { SettingsPage } from './SettingsPage'
import { driveTabListKeyboard, expectTabListContract } from '../test/tabAssertions'

vi.mock('../api', () => {
  const client = (id: string, name: string) => ({
    id,
    name,
    loop_guarantee: 'loop guarantee',
    mcp_label: 'MCP',
    mcp_config: 'mcp config',
    hook_label: 'Hook',
    hook_config: 'hook config',
    notes: 'notes',
  })
  return {
  api: {
    connectInfo: vi.fn().mockResolvedValue({
      guides: {
        endpoints: {
          mcp_http_url: 'http://127.0.0.1:8765/mcp',
          mcp_stdio_cmd: 'flywheel mcp-stdio',
        },
        clients: [client('codex', 'Codex'), client('claude', 'Claude Code')],
      },
      config: {},
      mcp_tools: [],
    }),
    feishuCheckStatus: vi.fn().mockResolvedValue({ enabled: false, running: false }),
    automations: vi.fn().mockResolvedValue({
      scheduler: {
        enabled: true,
        running: true,
        role_active: true,
        timezone: 'Asia/Shanghai',
        cron: '0 20 * * *',
        human_schedule: '每天 20:00',
        friday_weekly_enabled: true,
        next_run_at: null,
        preview_next_run_at: null,
        last_scheduled_run_at: null,
        last_run_at: null,
        last_run_status: null,
        last_run_trigger: null,
        missed_today: false,
      },
      metrics: {
        today_date: '2026-12-26',
        today_runs_count: 0,
        today_passed_count: 0,
        today_awaiting_count: 0,
        today_failed_count: 0,
        total_scheduled_runs: 0,
        total_scheduled_passed: 0,
        total_runs: 0,
        pending_sessions: 0,
      },
      policy: {
        workflow_enabled: true,
        approval_mode: 'smart',
        effective_approval_mode: 'smart',
        runner_mode: 'dry_run',
        high_write_count_threshold: 6,
        smart_auto_approve_incidents: false,
        smart_auto_approve_project_config: false,
        split_routine_and_sensitive: false,
      },
      daemons: {
        recovery: {
          role_active: true,
          interval_seconds: 60,
          stale_after_seconds: 300,
          last_pass_at: null,
          total_reaped_count: 0,
          last_error: null,
        },
        feishu: {
          enabled: false,
          interactive: false,
          availability: 'none',
          listener_state: 'stopped',
          check_valid: false,
        },
      },
      lock: null,
      recent_runs: [],
    }),
    getDream: vi.fn().mockResolvedValue(null),
  },
  }
})

afterEach(cleanup)

const KEYS = ['schedule', 'storage', 'connect']

describe('SettingsPage tab list', () => {
  it('follows the WAI-ARIA tabs contract and moves focus with arrows, Home and End', async () => {
    render(<SettingsPage />)
    const tablist = screen.getByRole('tablist', { name: '设置视图切换' })
    expectTabListContract(tablist, { baseId: 'settings-tabs', keys: KEYS, active: 'schedule' })
    await driveTabListKeyboard(tablist, { baseId: 'settings-tabs', keys: KEYS, active: 'schedule' })
  })

  it('unmounts hidden tabs, keeps drafts, and drives client guides as tabs', async () => {
    const user = userEvent.setup()
    render(<SettingsPage />)
    const tablist = screen.getByRole('tablist', { name: '设置视图切换' })

    // Schedule draft survives leaving and returning to the tab.
    const threshold = await screen.findByRole('spinbutton', { name: '自动放行条数阈值' })
    await user.clear(threshold)
    await user.type(threshold, '9')
    expect(threshold).toHaveValue(9)

    await user.click(within(tablist).getByRole('tab', { name: /目录、模型与通道/ }))
    expectTabListContract(tablist, { baseId: 'settings-tabs', keys: KEYS, active: 'storage' })
    expect(document.getElementById('settings-tabs-panel-schedule')).toBeNull()
    expect(screen.queryByRole('spinbutton', { name: '自动放行条数阈值' })).not.toBeInTheDocument()

    // Storage draft survives leaving and returning to the tab.
    const overrideDir = await screen.findByPlaceholderText(
      '例如：/path/to/your-home-repo/flywheel-profile'
    )
    await user.type(overrideDir, '/tmp/profile')
    expect(overrideDir).toHaveValue('/tmp/profile')

    await user.click(within(tablist).getByRole('tab', { name: /客户端接入/ }))
    expectTabListContract(tablist, { baseId: 'settings-tabs', keys: KEYS, active: 'connect' })
    expect(document.getElementById('settings-tabs-panel-storage')).toBeNull()
    expect(screen.queryByPlaceholderText('例如：/path/to/your-home-repo/flywheel-profile')).not.toBeInTheDocument()

    // Client guide selector is a real tab list and unmounts the previous guide.
    const clientTabs = await screen.findByRole('tablist', { name: '选择 AI 客户端' })
    expectTabListContract(clientTabs, {
      baseId: 'connect-client-tabs',
      keys: ['codex', 'claude'],
      active: 'codex',
    })
    await driveTabListKeyboard(clientTabs, {
      baseId: 'connect-client-tabs',
      keys: ['codex', 'claude'],
      active: 'codex',
    })
    await user.click(within(clientTabs).getByRole('tab', { name: 'Claude Code' }))
    expectTabListContract(clientTabs, {
      baseId: 'connect-client-tabs',
      keys: ['codex', 'claude'],
      active: 'claude',
    })
    await user.click(within(clientTabs).getByRole('tab', { name: 'Codex' }))

    await user.click(within(tablist).getByRole('tab', { name: /目录、模型与通道/ }))
    const restoredOverride = await screen.findByPlaceholderText(
      '例如：/path/to/your-home-repo/flywheel-profile'
    )
    await waitFor(() => expect(restoredOverride).toHaveValue('/tmp/profile'))

    await user.click(within(tablist).getByRole('tab', { name: /调度与审批/ }))
    const restoredThreshold = await screen.findByRole('spinbutton', { name: '自动放行条数阈值' })
    await waitFor(() => expect(restoredThreshold).toHaveValue(9))
  })
})
