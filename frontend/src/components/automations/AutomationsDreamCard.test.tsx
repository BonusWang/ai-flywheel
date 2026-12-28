import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { AutomationsDreamCard } from './AutomationsDreamCard'
import type { DreamResult } from '../../types'

afterEach(cleanup)

const PREVIEW: DreamResult = {
  dry_run: true,
  period_key: '2026-W52',
  auto_dormant_rules: [{ rule_id: 'rule-trial', title: '试运行规则' }],
  expired_cards: [{ doc_path: 'notes/old.md' }, { doc_path: 'notes/older.md' }],
  merge_candidates: [],
  open_dissents_count: 1,
  proposals: [],
}

function renderCard(dreamResult: DreamResult) {
  render(
    <AutomationsDreamCard
      dreamStatus={null}
      dreamResult={dreamResult}
      dreamBusy={false}
      onDreamAction={vi.fn()}
    />
  )
}

describe('AutomationsDreamCard', () => {
  it('summarizes the weekly dream without Skill alerts or Skill wording', () => {
    renderCard(PREVIEW)

    expect(screen.getByRole('heading', { name: '周五定期精简（Dream）' })).toBeInTheDocument()
    expect(screen.getByText('待复核笔记 2 篇')).toBeInTheDocument()
    expect(screen.getByText('重复规则候选 0 对')).toBeInTheDocument()
    expect(screen.getByText('待处理分歧 1 条')).toBeInTheDocument()
    expect(screen.queryByText(/Skill/)).not.toBeInTheDocument()
    expect(screen.queryByText(/疑似闲置|连续失败/)).not.toBeInTheDocument()
  })

  it('ignores a legacy payload that still carries Skill alerts', () => {
    // A response cached from before the retirement can still hold `skill_alerts`.
    const legacy = {
      ...PREVIEW,
      skill_alerts: [{ skill_name: 'old-skill', reason: '疑似闲置', kind: 'stale' }],
    }

    renderCard(legacy)

    expect(screen.getByText('待复核笔记 2 篇')).toBeInTheDocument()
    expect(screen.queryByText(/Skill/)).not.toBeInTheDocument()
  })
})
