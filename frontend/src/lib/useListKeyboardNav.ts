import { useEffect } from 'react'

/** The subset of a keyboard event the horizontal tab-list handler reads. */
export interface TabListKeyEvent {
  key: string
  metaKey: boolean
  ctrlKey: boolean
  altKey: boolean
  isComposing?: boolean
  keyCode?: number
  target: EventTarget | null
  preventDefault: () => void
}

/**
 * WAI-ARIA Tabs keyboard navigation for a horizontal tab list:
 * ArrowRight / ArrowLeft move to the next / previous tab (wrapping), Home / End jump
 * to the first / last tab. The caller receives the target index and moves focus.
 */
export function handleTabListKeyDown(
  event: TabListKeyEvent,
  options: {
    count: number
    activeIndex: number
    onSelectIndex: (nextIndex: number) => void
  }
): void {
  const { count, activeIndex, onSelectIndex } = options
  if (count <= 0) return
  if (event.metaKey || event.ctrlKey || event.altKey) return
  if (event.isComposing || event.keyCode === 229) return
  if (isTextEditableTarget(event.target)) return

  let next = -1
  switch (event.key) {
    case 'ArrowRight':
      next = activeIndex < 0 ? 0 : (activeIndex + 1) % count
      break
    case 'ArrowLeft':
      next = activeIndex < 0 ? count - 1 : (activeIndex - 1 + count) % count
      break
    case 'Home':
      next = 0
      break
    case 'End':
      next = count - 1
      break
    default:
      return
  }

  event.preventDefault()
  onSelectIndex(next)
}

const NON_TEXT_INPUT_TYPES = new Set([
  'checkbox',
  'radio',
  'button',
  'submit',
  'reset',
  'file',
  'image',
  'range',
  'color',
])

/**
 * True only when the target is an element where typing text (or opening a select dropdown)
 * should intercept keyboard shortcuts. Explicitly excludes non-text `<input>` types like
 * `checkbox` / `radio` (whose HTML5 `.value` defaults to `"on"` even when unchecked).
 */
export function isTextEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true
  if (tag === 'INPUT') {
    const type = ((target as HTMLInputElement).type || 'text').toLowerCase()
    return !NON_TEXT_INPUT_TYPES.has(type)
  }
  if (target.isContentEditable) return true
  return Boolean(target.closest('[contenteditable="true"]'))
}

/**
 * Restrained keyboard navigation for master-detail lists & drawers:
 * - ArrowDown / j -> next item
 * - ArrowUp / k -> previous item
 * - Escape -> close / clear selection (optional)
 *
 * Strictly ignores modifier combos, IME composition, and editable fields,
 * and never binds destructive single-letter shortcuts.
 */
export function useListKeyboardNav(options: {
  enabled: boolean
  count: number
  activeIndex: number
  onSelectIndex: (nextIndex: number) => void
  onClose?: () => void
  wrap?: boolean
}): void {
  const { enabled, count, activeIndex, onSelectIndex, onClose, wrap = false } = options

  useEffect(() => {
    if (!enabled) return

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return
      if (e.isComposing || e.keyCode === 229) return

      if (e.key === 'Escape' && onClose) {
        if (isTextEditableTarget(e.target)) return
        e.preventDefault()
        e.stopPropagation()
        onClose()
        return
      }

      if (count <= 0) return
      if (isTextEditableTarget(e.target)) return

      const isNext = e.key === 'ArrowDown' || e.key === 'j' || e.key === 'J'
      const isPrev = e.key === 'ArrowUp' || e.key === 'k' || e.key === 'K'
      if (!isNext && !isPrev) return

      e.preventDefault()
      if (activeIndex < 0) {
        onSelectIndex(isNext ? 0 : count - 1)
        return
      }

      if (isNext) {
        const next = activeIndex + 1
        if (next < count) onSelectIndex(next)
        else if (wrap) onSelectIndex(0)
      } else {
        const prev = activeIndex - 1
        if (prev >= 0) onSelectIndex(prev)
        else if (wrap) onSelectIndex(count - 1)
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [enabled, count, activeIndex, onSelectIndex, onClose, wrap])
}
