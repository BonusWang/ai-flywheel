import { expect } from 'vitest'
import { within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { tabId, tabPanelId } from '../components/PageLayout'

export interface TabListExpectation {
  baseId: string
  keys: string[]
  active: string
}

/** Assert the WAI-ARIA tab list contract and that only the active panel is mounted. */
export function expectTabListContract(
  tablist: HTMLElement,
  { baseId, keys, active }: TabListExpectation
): void {
  expect(tablist).toHaveAttribute('role', 'tablist')
  const tabs = within(tablist).getAllByRole('tab')
  expect(tabs).toHaveLength(keys.length)
  tabs.forEach((tab, idx) => {
    const key = keys[idx]
    expect(tab).toHaveAttribute('id', tabId(baseId, key))
    expect(tab).toHaveAttribute('aria-controls', tabPanelId(baseId, key))
    expect(tab).toHaveAttribute('aria-selected', key === active ? 'true' : 'false')
    expect(tab).toHaveAttribute('tabindex', key === active ? '0' : '-1')
  })
  const activeIndex = keys.indexOf(active)
  expect(activeIndex).toBeGreaterThanOrEqual(0)
  const activeTab = tabs[activeIndex]
  const panel = document.getElementById(tabPanelId(baseId, active))
  expect(panel).not.toBeNull()
  expect(panel).toHaveAttribute('role', 'tabpanel')
  expect(panel).toHaveAttribute('aria-labelledby', tabId(baseId, active))
  expect(document.getElementById(activeTab.getAttribute('aria-controls') || '')).toBe(panel)
  for (const key of keys) {
    if (key === active) continue
    expect(document.getElementById(tabPanelId(baseId, key))).toBeNull()
  }
}

/**
 * Drive the tab list with ArrowRight, ArrowLeft, End and Home and assert that focus
 * and selection move together and the controlled panels follow.
 */
export async function driveTabListKeyboard(
  tablist: HTMLElement,
  { baseId, keys, active }: TabListExpectation
): Promise<void> {
  const user = userEvent.setup()
  const tabs = within(tablist).getAllByRole('tab')
  const start = keys.indexOf(active)
  expect(start).toBeGreaterThanOrEqual(0)
  tabs[start].focus()
  expect(document.activeElement).toBe(tabs[start])

  const right = (start + 1) % keys.length
  await user.keyboard('{ArrowRight}')
  expect(document.activeElement).toBe(tabs[right])
  expectTabListContract(tablist, { baseId, keys, active: keys[right] })

  await user.keyboard('{ArrowLeft}')
  expect(document.activeElement).toBe(tabs[start])
  expectTabListContract(tablist, { baseId, keys, active: keys[start] })

  await user.keyboard('{End}')
  expect(document.activeElement).toBe(tabs[keys.length - 1])
  expectTabListContract(tablist, { baseId, keys, active: keys[keys.length - 1] })

  await user.keyboard('{Home}')
  expect(document.activeElement).toBe(tabs[0])
  expectTabListContract(tablist, { baseId, keys, active: keys[0] })
}
