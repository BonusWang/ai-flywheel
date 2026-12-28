import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { GovernancePage } from './GovernancePage'
import type { RouteIntent } from '../App'
import { api } from '../api'
import { driveTabListKeyboard, expectTabListContract } from '../test/tabAssertions'

vi.mock('../api', () => ({
  api: {
    growthMetrics: vi.fn().mockResolvedValue({
      live: {
        red_count: 0,
        observing_pool_count: 0,
        self_catch_rate: 0,
        active_rule_count: 1,
        dormant_rule_count: 0,
        open_dissent_count: 0,
        expired_card_count: 0,
        sample_sufficient: false,
      },
    }),
    listRules: vi.fn().mockResolvedValue({
      rules: [
        {
          rule_id: 'rule-1',
          title: '示例规则',
          domain: 'engineering',
          triggers: ['发布'],
          checklist: ['核对配置'],
          forbidden_routes: [],
          source_pointers: [],
          status: 'verified_active',
          version: 1,
          hit_count: 1,
          natural_pass_count: 1,
          created_at: '2026-12-01T00:00:00+08:00',
          updated_at: '2026-12-01T00:00:00+08:00',
        },
      ],
      dissents_by_rule: {},
    }),
    auditRules: vi.fn().mockResolvedValue(null),
    listPolicies: vi.fn().mockResolvedValue({
      policies: {
        anti_laziness: {
          policy_id: 'anti_laziness',
          effective_yaml: 'policy_id: anti_laziness\nversion: 1\n',
          override_yaml: '',
          override_path: '',
          editable_fields: [],
          _source: 'default',
          _override_fields: [],
          _has_ui_override: false,
        },
        hard_gates: {
          policy_id: 'hard_gates',
          effective_yaml: 'policy_id: hard_gates\n',
          override_yaml: '',
          override_path: '',
          editable_fields: [],
          _source: 'default',
          _override_fields: [],
          _has_ui_override: false,
        },
        user_preferences: {
          policy_id: 'user_preferences',
          effective_yaml: 'policy_id: user_preferences\n',
          override_yaml: '',
          override_path: '',
          editable_fields: [],
          _source: 'default',
          _override_fields: [],
          _has_ui_override: false,
        },
      },
    }),
    previewPolicyYaml: vi.fn().mockResolvedValue({
      ok: true,
      issues: [],
      effective_yaml: 'policy_id: anti_laziness\nversion: 1\n',
      preview_text: '预览文本',
      preview_modes: {
        execution: '执行模式文本',
        baseline: '基线模式文本',
      },
    }),
    savePolicyYaml: vi.fn(),
    resetPolicy: vi.fn(),
    listObservations: vi.fn().mockResolvedValue({ observations: [] }),
    listDissents: vi.fn().mockResolvedValue({ dissents: [] }),
    listRetro: vi.fn().mockResolvedValue({ items: [] }),
    listKnowledge: vi.fn().mockResolvedValue({ sink_type: '', root: '', documents: [] }),
  },
}))

afterEach(cleanup)

function renderPage(intent?: RouteIntent) {
  return (
    <GovernancePage
      refreshToken={0}
      onGlobalRefresh={() => {}}
      overview={null}
      intent={intent}
    />
  )
}

describe('GovernancePage tab list', () => {
  it('follows the WAI-ARIA tabs contract and switches with the keyboard', async () => {
    render(renderPage())
    const tablist = screen.getByRole('tablist', { name: '规则与规矩视图切换' })
    const keys = ['rules', 'guidelines', 'action', 'assets']
    expectTabListContract(tablist, { baseId: 'governance-tabs', keys, active: 'rules' })

    await driveTabListKeyboard(tablist, { baseId: 'governance-tabs', keys, active: 'rules' })
  })

  it('unmounts the previous panel on click and renders only the selected one', async () => {
    const user = userEvent.setup()
    render(renderPage())
    const tablist = screen.getByRole('tablist', { name: '规则与规矩视图切换' })
    expect(document.getElementById('governance-tabs-panel-rules')).not.toBeNull()

    await user.click(within(tablist).getByRole('tab', { name: /执行规矩/ }))
    expectTabListContract(tablist, {
      baseId: 'governance-tabs',
      keys: ['rules', 'guidelines', 'action', 'assets'],
      active: 'guidelines',
    })
    expect(document.getElementById('governance-tabs-panel-rules')).toBeNull()
    expect(screen.queryByText('活跃规则')).not.toBeInTheDocument()

    await user.click(within(tablist).getByRole('tab', { name: /避坑规则/ }))
    expectTabListContract(tablist, {
      baseId: 'governance-tabs',
      keys: ['rules', 'guidelines', 'action', 'assets'],
      active: 'rules',
    })
    expect(document.getElementById('governance-tabs-panel-guidelines')).toBeNull()

    // The rules status filter is a button group, not a tab list.
    const group = await screen.findByRole('group', { name: '按规则状态筛选' })
    expect(within(group).queryAllByRole('tab')).toHaveLength(0)
    expect(within(group).getAllByRole('button')[0]).toHaveAttribute('aria-pressed', 'true')
  })

  it('names the fourth tab 知识保鲜 and renders only the knowledge freshness column', async () => {
    const user = userEvent.setup()
    render(renderPage())
    const tablist = screen.getByRole('tablist', { name: '规则与规矩视图切换' })
    expect(within(tablist).queryByRole('tab', { name: /资产保鲜/ })).not.toBeInTheDocument()

    await user.click(within(tablist).getByRole('tab', { name: /知识保鲜/ }))
    expect(await screen.findByRole('heading', { name: '知识笔记保鲜期' })).toBeInTheDocument()
    expect(screen.queryByText(/Skill 使用效果/)).not.toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Skill 状态筛选' })).not.toBeInTheDocument()
    expect(screen.queryByText(/资产保鲜/)).not.toBeInTheDocument()
  })

  it('counts only pending knowledge notes on the 知识保鲜 tab', async () => {
    const user = userEvent.setup()
    vi.mocked(api.listKnowledge).mockResolvedValueOnce({
      sink_type: '',
      root: '',
      documents: [
        { doc_path: 'notes/pending-a.md', title: '待复核甲', size_bytes: 1, is_expired: true },
        { doc_path: 'notes/pending-b.md', title: '待复核乙', size_bytes: 1, is_expired: true },
        { doc_path: 'notes/fresh.md', title: '有效笔记', size_bytes: 1, is_expired: false },
        {
          doc_path: 'notes/gone.md',
          title: '已过期但已归档',
          size_bytes: 1,
          is_expired: true,
          freshness_state: 'archived',
        },
      ],
    })
    render(renderPage())
    const tablist = screen.getByRole('tablist', { name: '规则与规矩视图切换' })
    const tab = within(tablist).getByRole('tab', { name: /知识保鲜/ })
    // Unloaded: no number and no alert dot (no expired card, no Skill ledger).
    expect(tab).not.toHaveTextContent(/\d/)
    expect(within(tab).queryByTitle(/Skill/)).not.toBeInTheDocument()

    await user.click(tab)
    expect(await screen.findByRole('heading', { name: '知识笔记保鲜期' })).toBeInTheDocument()
    // Two pending notes: the archived one is expired but no longer pending.
    expect(tab).toHaveTextContent('知识保鲜2')
    expect(api.listKnowledge).toHaveBeenCalledTimes(1)
    expect(screen.getByText(/待复核笔记\s*2/)).toBeInTheDocument()
  })

  it('ignores legacy Skill ledger counts in the 知识保鲜 tab count and alert dot', async () => {
    const user = userEvent.setup()
    // A growth payload cached from before the retirement can still carry the Skill count.
    const legacyLive = {
      red_count: 0,
      observing_pool_count: 0,
      self_catch_rate: 0,
      active_rule_count: 0,
      dormant_rule_count: 0,
      open_dissent_count: 1,
      expired_card_count: 0,
      sample_sufficient: false,
      stale_skill_count: 3,
    }
    vi.mocked(api.growthMetrics).mockResolvedValueOnce({ live: legacyLive })
    vi.mocked(api.listKnowledge).mockResolvedValueOnce({
      sink_type: '',
      root: '',
      documents: [{ doc_path: 'notes/fresh.md', title: '有效笔记', size_bytes: 1, is_expired: false }],
    })
    render(renderPage())
    const tablist = screen.getByRole('tablist', { name: '规则与规矩视图切换' })
    // The 待拍板 hint dot proves the growth payload has already been applied.
    expect(await screen.findByTitle('有待拍板')).toBeInTheDocument()
    const tab = within(tablist).getByRole('tab', { name: /知识保鲜/ })
    // No pending note: no alert dot for the legacy Skill count, and no number before loading.
    expect(within(tab).queryByTitle(/Skill|待复核/)).not.toBeInTheDocument()
    expect(tab).not.toHaveTextContent(/\d/)

    await user.click(tab)
    expect(await screen.findByText(/所有知识笔记状态良好/)).toBeInTheDocument()
    expect(tab).toHaveTextContent('知识保鲜0')
  })

  it('titles the 知识保鲜 alert dot 待复核笔记 and keeps the retired Skill repair wording out', async () => {
    const user = userEvent.setup()
    // An expired core card raises the hint dot before the tab has loaded.
    vi.mocked(api.growthMetrics).mockResolvedValueOnce({
      live: {
        red_count: 0,
        observing_pool_count: 0,
        self_catch_rate: 0,
        active_rule_count: 0,
        dormant_rule_count: 0,
        open_dissent_count: 0,
        expired_card_count: 1,
        sample_sufficient: false,
      },
    })
    render(renderPage())
    const tablist = screen.getByRole('tablist', { name: '规则与规矩视图切换' })
    const tab = within(tablist).getByRole('tab', { name: /知识保鲜/ })
    const dot = await within(tab).findByTitle('待复核笔记')
    expect(dot).toHaveClass('bg-amber')

    await user.click(tab)
    expect(await screen.findByRole('heading', { name: '知识笔记保鲜期' })).toBeInTheDocument()
    expect(document.body.textContent).not.toContain('待检修')
  })

  it('opens 知识保鲜 from the doc deep link with that filter pressed', async () => {
    // `/rules?tab=assets&doc=expired` resolves to this intent; a stale `skill=` adds nothing to it.
    const intent: RouteIntent = { rulesTab: 'assets', assetsDocFilter: 'expired', nonce: 1 }
    vi.mocked(api.listKnowledge).mockResolvedValueOnce({
      sink_type: '',
      root: '',
      documents: [
        { doc_path: 'notes/pending-a.md', title: '待复核甲', size_bytes: 1, is_expired: true },
        { doc_path: 'notes/fresh.md', title: '有效笔记', size_bytes: 1, is_expired: false },
      ],
    })
    render(renderPage(intent))
    expect(await screen.findByRole('heading', { name: '知识笔记保鲜期' })).toBeInTheDocument()
    const group = screen.getByRole('group', { name: '笔记保鲜状态筛选' })
    expect(within(group).getByRole('button', { name: /待复核/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('notes/pending-a.md')).toBeInTheDocument()
    expect(screen.queryByText('notes/fresh.md')).not.toBeInTheDocument()
  })

  it('keeps a half-filled new-rule form across a tab switch', async () => {
    const user = userEvent.setup()
    render(renderPage())
    const tablist = screen.getByRole('tablist', { name: '规则与规矩视图切换' })

    await user.click(screen.getByRole('button', { name: /新增规则/ }))
    const titleInput = await screen.findByPlaceholderText('一句话规则（例如：发布前先核对环境配置）')
    await user.type(titleInput, '未保存的规则草稿')

    await user.click(within(tablist).getByRole('tab', { name: /执行规矩/ }))
    expect(document.getElementById('governance-tabs-panel-rules')).toBeNull()

    await user.click(within(tablist).getByRole('tab', { name: /避坑规则/ }))
    const restored = await screen.findByPlaceholderText('一句话规则（例如：发布前先核对环境配置）')
    expect(restored).toHaveValue('未保存的规则草稿')
  })

  it('drives nested clue sub-views as tabs and their filters as button groups', async () => {
    const user = userEvent.setup()
    render(renderPage())
    const tablist = screen.getByRole('tablist', { name: '规则与规矩视图切换' })

    await user.click(within(tablist).getByRole('tab', { name: /待拍板/ }))
    const subTabs = await screen.findByRole('tablist', { name: '待拍板与线索子视图' })
    const keys = ['action', 'observations', 'dissents', 'retros']
    expectTabListContract(subTabs, { baseId: 'clues-sub-tabs', keys, active: 'action' })
    await driveTabListKeyboard(subTabs, { baseId: 'clues-sub-tabs', keys, active: 'action' })

    await user.click(within(subTabs).getByRole('tab', { name: /错题观察池/ }))
    expect(document.getElementById('clues-sub-tabs-panel-action')).toBeNull()
    expect(document.getElementById('clues-sub-tabs-panel-observations')).not.toBeNull()
    const obsGroup = await screen.findByRole('group', { name: '错题状态筛选' })
    expect(within(obsGroup).queryAllByRole('tab')).toHaveLength(0)
    expect(within(obsGroup).getAllByRole('button')[0]).toHaveAttribute('aria-pressed', 'true')

    await user.click(within(subTabs).getByRole('tab', { name: /规则分歧/ }))
    expect(document.getElementById('clues-sub-tabs-panel-observations')).toBeNull()
    expect(await screen.findByRole('group', { name: '分歧状态筛选' })).toBeInTheDocument()

    await user.click(within(subTabs).getByRole('tab', { name: /全部实时线索/ }))
    expect(await screen.findByRole('group', { name: '线索状态筛选' })).toBeInTheDocument()
  })

  it('keeps policy YAML tabs and unsaved draft across switches and drives preview modes as tabs', async () => {
    const user = userEvent.setup()
    render(renderPage())
    const tablist = screen.getByRole('tablist', { name: '规则与规矩视图切换' })

    await user.click(within(tablist).getByRole('tab', { name: /执行规矩/ }))
    const policyTabs = await screen.findByRole('tablist', { name: '切换执行规矩策略' })
    const keys = ['anti_laziness', 'hard_gates', 'user_preferences']
    expectTabListContract(policyTabs, { baseId: 'policy-yaml-tabs', keys, active: 'anti_laziness' })
    await driveTabListKeyboard(policyTabs, {
      baseId: 'policy-yaml-tabs',
      keys,
      active: 'anti_laziness',
    })

    const editor = await screen.findByLabelText('反偷懒策略 YAML')
    await user.clear(editor)
    await user.type(editor, 'draft: 1')
    expect(editor).toHaveValue('draft: 1')

    // Preview mode selector is a real tab list once the preview arrives.
    const modeTabs = await screen.findByRole(
      'tablist',
      { name: '反偷懒注入模式' },
      { timeout: 3000 }
    )
    expectTabListContract(modeTabs, {
      baseId: 'policy-preview-mode-tabs',
      keys: ['execution', 'baseline'],
      active: 'execution',
    })
    expect(await screen.findByText('执行模式文本', {}, { timeout: 3000 })).toBeInTheDocument()
    await user.click(within(modeTabs).getByRole('tab', { name: '仅基线' }))
    expectTabListContract(modeTabs, {
      baseId: 'policy-preview-mode-tabs',
      keys: ['execution', 'baseline'],
      active: 'baseline',
    })
    expect(await screen.findByText('基线模式文本', {}, { timeout: 3000 })).toBeInTheDocument()
    expect(screen.queryByText('执行模式文本')).not.toBeInTheDocument()

    // Leave the guidelines tab; the whole panel unmounts.
    await user.click(within(tablist).getByRole('tab', { name: /避坑规则/ }))
    expect(document.getElementById('governance-tabs-panel-guidelines')).toBeNull()
    expect(screen.queryByLabelText('反偷懒策略 YAML')).not.toBeInTheDocument()

    // Returning restores the unsaved YAML draft and the policy tabs.
    await user.click(within(tablist).getByRole('tab', { name: /执行规矩/ }))
    const restoredEditor = await screen.findByLabelText('反偷懒策略 YAML')
    await waitFor(() => expect(restoredEditor).toHaveValue('draft: 1'))

    // Discard so the module-level draft cache does not leak into another test.
    await user.click(screen.getByRole('button', { name: /放弃修改/ }))
    await waitFor(() => expect(screen.getByLabelText('反偷懒策略 YAML')).toHaveValue('policy_id: anti_laziness\nversion: 1\n'))

    // The preview toggle keeps 预览 in its title so the narrow-screen name still names the object.
    await user.click(screen.getByTitle('收起预览'))
    expect(screen.getByTitle('显示预览')).toHaveAttribute('aria-pressed', 'false')
  })
})
