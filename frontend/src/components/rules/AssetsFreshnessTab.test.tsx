import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AssetsFreshnessTab } from './AssetsFreshnessTab'
import type { KnowledgeDocSummary, SkillAssetRecord } from '../../types'

afterEach(cleanup)

const SKILL: SkillAssetRecord = {
  skill_name: 'demo-skill',
  source_dir: '/skills/demo',
  description: 'demo',
  origin: 'local_probed',
  sha256: 'abc',
  version: 1,
  invoke_count: 1,
  verified_pass_count: 1,
  fail_count: 0,
  last_used_at: null,
  health_state: 'active',
  created_at: '2026-12-01T00:00:00+08:00',
  updated_at: '2026-12-01T00:00:00+08:00',
}

const DOC: KnowledgeDocSummary = {
  doc_path: 'notes/demo.md',
  title: 'Demo',
  size_bytes: 10,
  freshness_tier: 'evolving',
  freshness_state: 'fresh',
  is_expired: false,
  surface_count: 0,
  helped_count: 0,
}

describe('AssetsFreshnessTab filter controls', () => {
  it('renders the skill and document filters as pressed-button groups, not tabs', async () => {
    const user = userEvent.setup()
    render(<AssetsFreshnessTab skills={[SKILL]} knowledgeDocs={[DOC]} />)

    const skillGroup = screen.getByRole('group', { name: 'Skill 状态筛选' })
    const docGroup = screen.getByRole('group', { name: '笔记保鲜状态筛选' })
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument()
    expect(within(skillGroup).queryAllByRole('tab')).toHaveLength(0)
    expect(within(docGroup).queryAllByRole('tab')).toHaveLength(0)

    const skillButtons = within(skillGroup).getAllByRole('button')
    expect(skillButtons[0]).toHaveAttribute('aria-pressed', 'true')
    await user.click(skillButtons[1])
    expect(skillButtons[1]).toHaveAttribute('aria-pressed', 'true')
    expect(skillButtons[0]).toHaveAttribute('aria-pressed', 'false')

    const docButtons = within(docGroup).getAllByRole('button')
    expect(docButtons[0]).toHaveAttribute('aria-pressed', 'true')
    await user.click(docButtons[1])
    expect(docButtons[1]).toHaveAttribute('aria-pressed', 'true')
  })
})
