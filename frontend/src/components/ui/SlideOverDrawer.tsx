import React, { useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ChevronDown, ChevronUp, X } from 'lucide-react'
import { useEscapeLayer } from '../../lib/overlayEscape'
import { lockBodyScroll, unlockBodyScroll } from '../../lib/scrollLock'
import { isTextEditableTarget, useListKeyboardNav } from '../../lib/useListKeyboardNav'

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

export interface DrawerNavProps {
  /** 0-based active index within the list */
  index: number
  /** Total items available to step through */
  total: number
  onNavigate: (nextIndex: number) => void
}

/**
 * Accessible right-side SlideOverDrawer (bottom sheet on < sm screens).
 *
 * - Portaled to `document.body` so `fixed` is always viewport-anchored.
 * - Esc closes, Tab focus is trapped inside while open, and previous focus is restored on close.
 * - Optional `nav` enables Up/Down (and J/K) stepping through adjacent list items.
 * - Sticky header + scrollable body + optional sticky footer for primary/secondary actions.
 */
export const SlideOverDrawer: React.FC<{
  open: boolean
  onClose: () => void
  title: React.ReactNode
  subtitle?: React.ReactNode
  badges?: React.ReactNode
  headerActions?: React.ReactNode
  footer?: React.ReactNode
  /** Width token on sm+ viewports; e.g. `max-w-[540px]` or `max-w-[960px]` for split review */
  widthClass?: string
  /** Optional body padding override (`p-0` for full-bleed split views) */
  bodyClassName?: string
  /** Optional prev/next keyboard & button stepping through a list */
  nav?: DrawerNavProps
  children: React.ReactNode
}> = ({
  open,
  onClose,
  title,
  subtitle,
  badges,
  headerActions,
  footer,
  widthClass = 'max-w-[560px]',
  bodyClassName = 'px-6 py-5',
  nav,
  children,
}) => {
  const [mounted, setMounted] = useState(open)
  const [visible, setVisible] = useState(false)
  const titleId = useId()
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  const panelRef = useRef<HTMLDivElement>(null)
  const prevFocusRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    let raf1 = 0
    let raf2 = 0
    let exitTimer: number | null = null

    if (open) {
      setMounted(true)
      raf1 = requestAnimationFrame(() => {
        raf2 = requestAnimationFrame(() => setVisible(true))
      })
    } else {
      setVisible(false)
      exitTimer = window.setTimeout(() => setMounted(false), 220)
    }

    return () => {
      if (raf1) cancelAnimationFrame(raf1)
      if (raf2) cancelAnimationFrame(raf2)
      if (exitTimer) window.clearTimeout(exitTimer)
    }
  }, [open])

  useEffect(() => {
    if (!mounted) return
    lockBodyScroll()
    return () => unlockBodyScroll()
  }, [mounted])

  // Keyboard ↑/↓ and J/K stepping when `nav` is provided
  useListKeyboardNav({
    enabled: open && Boolean(nav && nav.total > 1),
    count: nav?.total ?? 0,
    activeIndex: nav?.index ?? -1,
    onSelectIndex: (next) => nav?.onNavigate(next),
  })

  // LIFO Escape stack (yields to nested ConfirmButton, ActionMenu, Modal, inline forms, and IME)
  useEscapeLayer(open, (e) => {
    const target = e.target as HTMLElement | null
    if (
      isTextEditableTarget(target) &&
      target &&
      (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA') &&
      Boolean((target as HTMLInputElement).value)
    ) {
      return false
    }
    onCloseRef.current()
    return true
  })

  // Tab focus trap + focus restoration
  useEffect(() => {
    if (!open) return
    prevFocusRef.current = document.activeElement as HTMLElement | null

    const focusTimer = window.setTimeout(() => {
      const container = panelRef.current
      if (!container) return
      if (!container.contains(document.activeElement)) {
        container.focus({ preventScroll: true })
      }
    }, 24)

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Tab' && panelRef.current) {
        const focusables = Array.from(
          panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
        )
        if (focusables.length === 0) {
          e.preventDefault()
          return
        }
        const first = focusables[0]!
        const last = focusables[focusables.length - 1]!
        if (e.shiftKey && (document.activeElement === first || document.activeElement === panelRef.current)) {
          e.preventDefault()
          last.focus()
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault()
          first.focus()
        }
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.clearTimeout(focusTimer)
      window.removeEventListener('keydown', onKeyDown)
      prevFocusRef.current?.focus?.({ preventScroll: true })
    }
  }, [open])

  if (!mounted || typeof document === 'undefined') return null

  const canPrev = Boolean(nav && nav.index > 0)
  const canNext = Boolean(nav && nav.index >= 0 && nav.index < nav.total - 1)

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      className="fixed inset-0 z-50 flex items-end justify-end sm:items-stretch"
    >
      {/* Backdrop */}
      <div
        aria-hidden="true"
        onClick={() => onCloseRef.current()}
        className={`fixed inset-0 bg-ink/28 backdrop-blur-[1.5px] transition-opacity duration-[200ms] ease-[var(--ease-out-quint)] ${
          visible ? 'opacity-100' : 'opacity-0'
        }`}
      />

      {/* Panel */}
      <div
        ref={panelRef}
        tabIndex={-1}
        className={`relative z-10 flex w-full ${widthClass} max-h-[90dvh] sm:max-h-none sm:h-dvh flex-col overflow-hidden bg-surface border-t sm:border-t-0 sm:border-l border-line rounded-t-[var(--radius-sheet)] sm:rounded-none shadow-[var(--shadow-sheet)] outline-none transition-[transform,opacity] duration-[220ms] ease-[var(--ease-out-quint)] ${
          visible
            ? 'translate-y-0 sm:translate-x-0 opacity-100'
            : 'translate-y-6 sm:translate-y-0 sm:translate-x-8 opacity-0'
        }`}
      >
        {/* Sticky Header */}
        <header className="shrink-0 border-b border-line bg-surface-2 px-5 sm:px-6 py-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              {badges && <div className="mb-1.5 flex flex-wrap items-center gap-1.5">{badges}</div>}
              <h2
                id={titleId}
                className="text-[15.5px] font-semibold leading-snug text-ink break-words"
              >
                {title}
              </h2>
              {subtitle && (
                <div className="mt-1 text-[12px] text-ink-3 break-words">{subtitle}</div>
              )}
            </div>

            <div className="flex shrink-0 items-center gap-1">
              {nav && nav.total > 1 && (
                <div className="mr-1 inline-flex items-center gap-0.5 rounded-[var(--radius-control)] border border-line bg-surface px-1 py-0.5">
                  <button
                    type="button"
                    disabled={!canPrev}
                    onClick={() => canPrev && nav.onNavigate(nav.index - 1)}
                    aria-label="上一条"
                    title="上一条 (↑ / K)"
                    className="icon-button !size-6 disabled:opacity-35"
                  >
                    <ChevronUp className="w-3.5 h-3.5" />
                  </button>
                  <span className="num px-1 text-[11px] text-ink-4 select-none">
                    {nav.index + 1}/{nav.total}
                  </span>
                  <button
                    type="button"
                    disabled={!canNext}
                    onClick={() => canNext && nav.onNavigate(nav.index + 1)}
                    aria-label="下一条"
                    title="下一条 (↓ / J)"
                    className="icon-button !size-6 disabled:opacity-35"
                  >
                    <ChevronDown className="w-3.5 h-3.5" />
                  </button>
                </div>
              )}
              {headerActions}
              <button
                type="button"
                onClick={() => onCloseRef.current()}
                aria-label="关闭详情抽屉"
                title="关闭 (Esc)"
                className="icon-button"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>
        </header>

        {/* Scrollable Body */}
        <div className={`min-h-0 flex-1 overflow-y-auto overscroll-contain ${bodyClassName}`}>
          {children}
        </div>

        {/* Optional Sticky Footer */}
        {footer && (
          <footer className="shrink-0 border-t border-line bg-surface-2 px-5 sm:px-6 py-3">
            {footer}
          </footer>
        )}
      </div>
    </div>,
    document.body
  )
}
