import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { RunDetailPanel } from './RunDetailPanel'
import { driveTabListKeyboard, expectTabListContract } from '../../test/tabAssertions'
import type { WorkflowRunRecord } from '../../types'

afterEach(cleanup)

const RUN: WorkflowRunRecord = {
  run_id: 'run-1',
  trigger: 'manual',
  phase: 'auto',
  runner_mode: 'dry_run',
  status: 'FAILED',
  admitted_sessions: [],
  nodes: [
    {
      node_id: 'P02_REVIEW',
      name: '全文审查',
      status: 'FAILED',
      started_at: null,
      finished_at: null,
      duration_ms: 12,
      internal_checks: [],
      artifacts: [],
      summary: 'review failed',
      error: 'boom',
      payload: {},
    },
  ],
  planned_writes: [],
  digest_markdown: '',
  error: 'boom',
  started_at: '2026-12-26T00:00:00+08:00',
  finished_at: '2026-12-26T00:01:00+08:00',
}

function renderPanel() {
  return render(
    <RunDetailPanel
      run={RUN}
      sessions={[]}
      events={[]}
      approvedIndices={[]}
      busy={false}
      feishuLabel="未配置"
      onToggleIndex={() => {}}
      onSelectAll={() => {}}
      onApprove={() => {}}
      onReject={() => {}}
    />
  )
}

const KEYS = ['stages', 'events']

describe('RunDetailPanel diagnostics tab list', () => {
  it('follows the WAI-ARIA tabs contract and switches between panels', async () => {
    const user = userEvent.setup()
    renderPanel()
    const tablist = screen.getByRole('tablist', { name: '技术诊断视图' })
    expectTabListContract(tablist, {
      baseId: 'run-detail-diag-tabs',
      keys: KEYS,
      active: 'stages',
    })

    await user.click(within(tablist).getByRole('tab', { name: /审计轨迹/ }))
    expectTabListContract(tablist, {
      baseId: 'run-detail-diag-tabs',
      keys: KEYS,
      active: 'events',
    })
    expect(document.getElementById('run-detail-diag-tabs-panel-stages')).toBeNull()
    expect(screen.getByText('暂无操作审计记录。')).toBeInTheDocument()
  })

  it('moves focus and selection with arrows, Home and End', async () => {
    renderPanel()
    await driveTabListKeyboard(screen.getByRole('tablist', { name: '技术诊断视图' }), {
      baseId: 'run-detail-diag-tabs',
      keys: KEYS,
      active: 'stages',
    })
  })
})
