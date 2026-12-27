import { useState } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  SegmentedControl,
  SegmentedFilterGroup,
  UnderlineTabs,
  tabId,
  tabPanelId,
} from './PageLayout'
import { driveTabListKeyboard, expectTabListContract } from '../test/tabAssertions'

afterEach(cleanup)

const ITEMS = [
  { key: 'alpha', label: 'Alpha' },
  { key: 'beta', label: 'Beta' },
  { key: 'gamma', label: 'Gamma' },
]

function UnderlineHarness() {
  const [active, setActive] = useState('alpha')
  return (
    <div>
      <UnderlineTabs items={ITEMS} active={active} onChange={setActive} idBase="demo-underline" />
      {ITEMS.filter((it) => it.key === active).map((it) => (
        <section
          key={it.key}
          role="tabpanel"
          id={tabPanelId('demo-underline', it.key)}
          aria-labelledby={tabId('demo-underline', it.key)}
        >
          panel-{it.key}
        </section>
      ))}
    </div>
  )
}

function SegmentedTabsHarness() {
  const [active, setActive] = useState('alpha')
  return (
    <div>
      <SegmentedControl items={ITEMS} active={active} onChange={setActive} idBase="demo-seg" ariaLabel="demo" />
      {ITEMS.filter((it) => it.key === active).map((it) => (
        <section
          key={it.key}
          role="tabpanel"
          id={tabPanelId('demo-seg', it.key)}
          aria-labelledby={tabId('demo-seg', it.key)}
        >
          panel-{it.key}
        </section>
      ))}
    </div>
  )
}

describe('UnderlineTabs', () => {
  it('exposes the tab list contract and unmounts the previous panel', async () => {
    const user = userEvent.setup()
    render(<UnderlineHarness />)
    const tablist = screen.getByRole('tablist')
    expectTabListContract(tablist, {
      baseId: 'demo-underline',
      keys: ['alpha', 'beta', 'gamma'],
      active: 'alpha',
    })
    expect(screen.getByText('panel-alpha')).toBeInTheDocument()

    await user.click(within(tablist).getByRole('tab', { name: 'Beta' }))
    expectTabListContract(tablist, {
      baseId: 'demo-underline',
      keys: ['alpha', 'beta', 'gamma'],
      active: 'beta',
    })
    expect(screen.queryByText('panel-alpha')).not.toBeInTheDocument()
    expect(screen.getByText('panel-beta')).toBeInTheDocument()
  })

  it('moves focus and selection with arrows, Home and End', async () => {
    render(<UnderlineHarness />)
    await driveTabListKeyboard(screen.getByRole('tablist'), {
      baseId: 'demo-underline',
      keys: ['alpha', 'beta', 'gamma'],
      active: 'alpha',
    })
  })
})

describe('SegmentedControl (tabs)', () => {
  it('exposes the tab list contract and unmounts the previous panel', async () => {
    const user = userEvent.setup()
    render(<SegmentedTabsHarness />)
    const tablist = screen.getByRole('tablist', { name: 'demo' })
    expectTabListContract(tablist, {
      baseId: 'demo-seg',
      keys: ['alpha', 'beta', 'gamma'],
      active: 'alpha',
    })

    await user.click(within(tablist).getByRole('tab', { name: 'Gamma' }))
    expectTabListContract(tablist, {
      baseId: 'demo-seg',
      keys: ['alpha', 'beta', 'gamma'],
      active: 'gamma',
    })
    expect(screen.queryByText('panel-alpha')).not.toBeInTheDocument()
    expect(screen.getByText('panel-gamma')).toBeInTheDocument()
  })

  it('moves focus and selection with arrows, Home and End', async () => {
    render(<SegmentedTabsHarness />)
    await driveTabListKeyboard(screen.getByRole('tablist', { name: 'demo' }), {
      baseId: 'demo-seg',
      keys: ['alpha', 'beta', 'gamma'],
      active: 'alpha',
    })
  })
})

describe('SegmentedFilterGroup', () => {
  it('is a group of toggle buttons with aria-pressed, not a tab list', async () => {
    const user = userEvent.setup()
    function FilterHarness() {
      const [active, setActive] = useState('alpha')
      return <SegmentedFilterGroup items={ITEMS} active={active} onChange={setActive} ariaLabel="filter" />
    }
    render(<FilterHarness />)
    const group = screen.getByRole('group', { name: 'filter' })
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument()
    expect(within(group).queryAllByRole('tab')).toHaveLength(0)
    const buttons = within(group).getAllByRole('button')
    expect(buttons).toHaveLength(3)
    expect(buttons[0]).toHaveAttribute('aria-pressed', 'true')
    expect(buttons[1]).toHaveAttribute('aria-pressed', 'false')
    expect(buttons[0]).not.toHaveAttribute('aria-controls')

    await user.click(buttons[1])
    expect(buttons[1]).toHaveAttribute('aria-pressed', 'true')
    expect(buttons[0]).toHaveAttribute('aria-pressed', 'false')
  })
})
