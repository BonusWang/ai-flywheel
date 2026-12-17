import { useEffect } from 'react'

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
