import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { KnowledgeFreshnessTab } from './KnowledgeFreshnessTab'
import { api } from '../../api'
import type { KnowledgeDocSummary } from '../../types'

vi.mock('../../api', () => ({
  api: {
    readKnowledgeDoc: vi.fn(),
  },
}))

afterEach(cleanup)

const DOCS: KnowledgeDocSummary[] = [
  {
    doc_path: 'notes/expired.md',
    title: 'Expired Note',
    size_bytes: 10,
    freshness_tier: 'evolving',
    freshness_state: 'fresh',
    is_expired: true,
    surface_count: 1,
    helped_count: 0,
  },
  {
    doc_path: 'notes/fresh.md',
    title: 'Fresh Note',
    size_bytes: 10,
    freshness_tier: 'evolving',
    freshness_state: 'fresh',
    is_expired: false,
    surface_count: 0,
    helped_count: 0,
  },
]

describe('KnowledgeFreshnessTab', () => {
  it('renders only the knowledge freshness column with pressed-button filters, not tabs', async () => {
    const user = userEvent.setup()
    render(<KnowledgeFreshnessTab knowledgeDocs={DOCS} />)

    expect(screen.getByRole('heading', { name: '知识笔记保鲜期' })).toBeInTheDocument()
    expect(screen.queryByText(/Skill 使用效果/)).not.toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Skill 状态筛选' })).not.toBeInTheDocument()
    expect(screen.queryByText(/成功回执/)).not.toBeInTheDocument()
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument()

    const docGroup = screen.getByRole('group', { name: '笔记保鲜状态筛选' })
    expect(within(docGroup).queryAllByRole('tab')).toHaveLength(0)
    const docButtons = within(docGroup).getAllByRole('button')
    // 待复核 is the default focus when an expired note exists.
    expect(docButtons[0]).toHaveAttribute('aria-pressed', 'true')
    expect(docButtons[0]).toHaveTextContent('待复核')
    expect(docButtons[0]).toHaveTextContent('1')

    await user.click(docButtons[1])
    expect(docButtons[1]).toHaveAttribute('aria-pressed', 'true')
    expect(docButtons[0]).toHaveAttribute('aria-pressed', 'false')
    // Switching to 全部 reveals the fresh note.
    expect(await screen.findByText('Fresh Note')).toBeInTheDocument()
  })

  it('keeps the summary focused on pending notes when none are pending', () => {
    render(<KnowledgeFreshnessTab knowledgeDocs={[DOCS[1]]} />)
    expect(screen.getByText(/所有知识笔记状态良好/)).toBeInTheDocument()
    expect(screen.queryByText(/Skill/)).not.toBeInTheDocument()
  })

  it('opens a note in a reading dialog and closes it with Escape', async () => {
    const user = userEvent.setup()
    vi.mocked(api.readKnowledgeDoc).mockResolvedValueOnce({
      doc_path: 'notes/expired.md',
      content: '# Expired Note\n\n这是笔记全文。',
      sha256: 'abc',
    })
    render(<KnowledgeFreshnessTab knowledgeDocs={DOCS} />)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Expired Note' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('notes/expired.md')).toBeInTheDocument()
    expect(await within(dialog).findByText('这是笔记全文。')).toBeInTheDocument()
    expect(document.body.style.overflow).toBe('hidden')

    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument(), { timeout: 1500 })
    expect(document.body.style.overflow).not.toBe('hidden')
  })
})
