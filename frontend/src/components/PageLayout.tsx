import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { handleTabListKeyDown } from '../lib/useListKeyboardNav'

/** DOM id of a tab button; the pair with `tabPanelId` is the one place ids are derived. */
export const tabId = (baseId: string, key: string): string => `${baseId}-tab-${key}`

/** DOM id of the panel controlled by a tab. */
export const tabPanelId = (baseId: string, key: string): string => `${baseId}-panel-${key}`

/**
 * Single workbench page shell shared across all 4 top-level spaces
 * (`今日` / `沉淀` / `规则与规矩` / `设置`) so header alignment, canvas width,
 * and vertical spacing stay pixel-locked across every space transition.
 */
export const PageShell: React.FC<{
  children: React.ReactNode
  className?: string
  busy?: boolean
}> = ({ children, className = '', busy }) => (
  <div
    aria-busy={busy || undefined}
    className={`mx-auto max-w-[var(--page-max-wide)] space-y-4 pb-8 ${className}`}
  >
    {children}
  </div>
)

/**
 * Standardized workbench page header with tight vertical rhythm,
 * clean typography hierarchy, optional inline meta, and right-aligned actions.
 */
export const PageHeader: React.FC<{
  title: React.ReactNode
  subtitle?: React.ReactNode
  meta?: React.ReactNode
  actions?: React.ReactNode
  className?: string
}> = ({ title, subtitle, meta, actions, className = '' }) => (
  <header
    className={`flex flex-wrap items-end justify-between gap-x-4 gap-y-2.5 pb-3.5 border-b border-line ${className}`}
  >
    <div className="min-w-0">
      <div className="flex flex-wrap items-baseline gap-2.5">
        <h1 className="text-[22px] font-semibold leading-[1.25] tracking-[-0.015em] text-ink">
          {title}
        </h1>
        {meta}
      </div>
      {subtitle && <p className="mt-1 text-[13px] text-ink-3 leading-snug">{subtitle}</p>}
    </div>
    {actions && (
      <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2 sm:shrink-0">
        {actions}
      </div>
    )}
  </header>
)

export interface UnderlineTabItem {
  key: string
  label: string
  icon?: React.ReactNode
  count?: number
  badge?: React.ReactNode
}

/**
 * Unified Level-1 underline tabs across all console pages.
 * Uses a measured GPU-sliding bottom indicator and crisp scannable numeric badges.
 */
export const UnderlineTabs: React.FC<{
  items: UnderlineTabItem[]
  active: string
  onChange: (key: string) => void
  /** Base id shared with the controlled panels; defaults to a React-generated id. */
  idBase?: string
  ariaLabel?: string
  rightSlot?: React.ReactNode
  className?: string
}> = ({
  items,
  active,
  onChange,
  idBase,
  ariaLabel = '页面视图切换',
  rightSlot,
  className = '',
}) => {
  const generatedId = useId()
  const baseId = idBase ?? generatedId
  const containerRef = useRef<HTMLDivElement>(null)
  const btnRefs = useRef<Map<string, HTMLButtonElement>>(new Map())
  const [bar, setBar] = useState<{ x: number; w: number; ready: boolean }>({
    x: 0,
    w: 0,
    ready: false,
  })
  const [animated, setAnimated] = useState(false)

  const sig = items.map((it) => `${it.key}:${it.label}:${it.count ?? ''}`).join('|')

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    handleTabListKeyDown(e, {
      count: items.length,
      activeIndex: items.findIndex((it) => it.key === active),
      onSelectIndex: (idx) => {
        const next = items[idx]
        if (!next) return
        if (next.key !== active) onChange(next.key)
        btnRefs.current.get(next.key)?.focus()
      },
    })
  }

  const measure = useCallback(() => {
    const btn = btnRefs.current.get(active)
    if (!btn) return
    const next = { x: btn.offsetLeft, w: btn.offsetWidth, ready: true }
    setBar((prev) =>
      prev.ready && prev.x === next.x && prev.w === next.w ? prev : next
    )
  }, [active])

  useLayoutEffect(() => {
    measure()
    const raf = requestAnimationFrame(() => setAnimated(true))
    return () => cancelAnimationFrame(raf)
  }, [measure, sig])

  useEffect(() => {
    const el = containerRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => measure())
    ro.observe(el)
    return () => ro.disconnect()
  }, [measure])

  return (
    <div
      className={`flex flex-wrap items-center justify-between gap-2 border-b border-line ${className}`}
    >
      <div
        ref={containerRef}
        role="tablist"
        aria-label={ariaLabel}
        onKeyDown={handleKeyDown}
        className="relative flex items-center gap-1 overflow-x-auto no-scrollbar -mb-px"
      >
        {bar.ready && (
          <span
            aria-hidden="true"
            className={`pointer-events-none absolute bottom-0 left-0 h-[2px] rounded-full bg-accent ${
              animated
                ? 'transition-[transform,width] duration-[200ms] ease-[var(--ease-out-quint)]'
                : ''
            }`}
            style={{
              transform: `translate3d(${bar.x}px, 0, 0)`,
              width: `${bar.w}px`,
            }}
          />
        )}
        {items.map((it) => {
          const isAct = active === it.key
          return (
            <button
              key={it.key}
              ref={(node) => {
                if (node) btnRefs.current.set(it.key, node)
                else btnRefs.current.delete(it.key)
              }}
              type="button"
              id={tabId(baseId, it.key)}
              role="tab"
              aria-selected={isAct}
              aria-controls={tabPanelId(baseId, it.key)}
              tabIndex={isAct ? 0 : -1}
              onClick={() => onChange(it.key)}
              className={`pressable relative z-10 inline-flex shrink-0 items-center gap-1.5 px-3 py-2.5 text-[13px] transition-colors duration-150 ${
                isAct
                  ? 'font-semibold text-ink'
                  : 'font-medium text-ink-3 hover:text-ink'
              }`}
            >
              {it.icon && (
                <span className={isAct ? 'text-accent' : 'text-ink-4'}>{it.icon}</span>
              )}
              <span>{it.label}</span>
              {it.count !== undefined && (
                <span
                  className={`num text-[11.5px] ${
                    isAct ? 'font-semibold text-accent-ink' : 'text-ink-4'
                  }`}
                >
                  {it.count}
                </span>
              )}
              {it.badge}
            </button>
          )
        })}
      </div>
      {rightSlot && <div className="flex items-center gap-2 pb-1.5">{rightSlot}</div>}
    </div>
  )
}

/**
 * Compact Level-2 inline segmented control (quiet recessed track, subtle square radius).
 * Visually distinct from Level-1 `UnderlineTabs` so nested sub-views never feel like pill soup.
 */
export const SegmentedControl: React.FC<{
  items: Array<{ key: string; label: string; count?: number }>
  active: string
  onChange: (key: string) => void
  /** Base id shared with the controlled panel; defaults to a React-generated id. */
  idBase?: string
  ariaLabel?: string
  size?: 'sm' | 'md'
  className?: string
}> = ({ items, active, onChange, idBase, ariaLabel, size = 'md', className = '' }) => {
  const generatedId = useId()
  const baseId = idBase ?? generatedId
  const containerRef = useRef<HTMLDivElement>(null)
  const btnRefs = useRef<Map<string, HTMLButtonElement>>(new Map())
  const [pill, setPill] = useState<{
    x: number
    y: number
    w: number
    h: number
    ready: boolean
  }>({ x: 0, y: 0, w: 0, h: 0, ready: false })
  const [animated, setAnimated] = useState(false)

  const itemsSignature = items.map((it) => `${it.key}:${it.label}:${it.count ?? ''}`).join('|')

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    handleTabListKeyDown(e, {
      count: items.length,
      activeIndex: items.findIndex((it) => it.key === active),
      onSelectIndex: (idx) => {
        const next = items[idx]
        if (!next) return
        if (next.key !== active) onChange(next.key)
        btnRefs.current.get(next.key)?.focus()
      },
    })
  }

  const measure = useCallback(() => {
    const btn = btnRefs.current.get(active)
    if (!btn) return
    const next = {
      x: btn.offsetLeft,
      y: btn.offsetTop,
      w: btn.offsetWidth,
      h: btn.offsetHeight,
      ready: true,
    }
    setPill((prev) =>
      prev.ready &&
      prev.x === next.x &&
      prev.y === next.y &&
      prev.w === next.w &&
      prev.h === next.h
        ? prev
        : next
    )
  }, [active])

  useLayoutEffect(() => {
    measure()
    const raf = requestAnimationFrame(() => setAnimated(true))
    return () => cancelAnimationFrame(raf)
  }, [measure, itemsSignature])

  useEffect(() => {
    const el = containerRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => measure())
    ro.observe(el)
    return () => ro.disconnect()
  }, [measure])

  const padClass = size === 'sm' ? 'px-2.5 py-0.5 text-[11.5px]' : 'px-3 py-1 text-[12px]'

  return (
    <div
      ref={containerRef}
      role="tablist"
      aria-label={ariaLabel}
      onKeyDown={handleKeyDown}
      className={`relative inline-flex flex-wrap items-center gap-0.5 rounded-[var(--radius-control)] border border-line-soft bg-bg-sunk p-0.5 ${className}`}
    >
      {pill.ready && (
        <span
          aria-hidden="true"
          className={`pointer-events-none absolute top-0 left-0 rounded-[calc(var(--radius-control)-2px)] bg-surface shadow-[var(--shadow-card)] ring-1 ring-line/80 ${
            animated
              ? 'transition-[transform,width,height] duration-[190ms] ease-[var(--ease-out-quint)]'
              : ''
          }`}
          style={{
            transform: `translate3d(${pill.x}px, ${pill.y}px, 0)`,
            width: `${pill.w}px`,
            height: `${pill.h}px`,
          }}
        />
      )}
      {items.map((it) => {
        const isAct = active === it.key
        return (
          <button
            key={it.key}
            ref={(node) => {
              if (node) btnRefs.current.set(it.key, node)
              else btnRefs.current.delete(it.key)
            }}
            type="button"
            id={tabId(baseId, it.key)}
            role="tab"
            aria-selected={isAct}
            aria-controls={tabPanelId(baseId, it.key)}
            tabIndex={isAct ? 0 : -1}
            onClick={() => onChange(it.key)}
            className={`pressable relative z-10 inline-flex items-center gap-1.5 rounded-[calc(var(--radius-control)-2px)] font-medium ${padClass} ${
              isAct ? 'text-ink' : 'text-ink-3 hover:text-ink'
            }`}
          >
            <span>{it.label}</span>
            {it.count !== undefined && (
              <span
                className={`num text-[11px] ${
                  isAct ? 'text-accent-ink font-semibold' : 'text-ink-4'
                }`}
              >
                {it.count}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}

/**
 * Compact Level-2 filter group: looks like `SegmentedControl` but only narrows a list,
 * so it is a labelled group of toggle buttons (`aria-pressed`) and never a tab list.
 */
export const SegmentedFilterGroup: React.FC<{
  items: Array<{ key: string; label: string; count?: number }>
  active: string
  onChange: (key: string) => void
  ariaLabel?: string
  size?: 'sm' | 'md'
  className?: string
}> = ({ items, active, onChange, ariaLabel, size = 'md', className = '' }) => {
  const containerRef = useRef<HTMLDivElement>(null)
  const btnRefs = useRef<Map<string, HTMLButtonElement>>(new Map())
  const [pill, setPill] = useState<{
    x: number
    y: number
    w: number
    h: number
    ready: boolean
  }>({ x: 0, y: 0, w: 0, h: 0, ready: false })
  const [animated, setAnimated] = useState(false)

  const itemsSignature = items.map((it) => `${it.key}:${it.label}:${it.count ?? ''}`).join('|')

  const measure = useCallback(() => {
    const btn = btnRefs.current.get(active)
    if (!btn) return
    const next = {
      x: btn.offsetLeft,
      y: btn.offsetTop,
      w: btn.offsetWidth,
      h: btn.offsetHeight,
      ready: true,
    }
    setPill((prev) =>
      prev.ready &&
      prev.x === next.x &&
      prev.y === next.y &&
      prev.w === next.w &&
      prev.h === next.h
        ? prev
        : next
    )
  }, [active])

  useLayoutEffect(() => {
    measure()
    const raf = requestAnimationFrame(() => setAnimated(true))
    return () => cancelAnimationFrame(raf)
  }, [measure, itemsSignature])

  useEffect(() => {
    const el = containerRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => measure())
    ro.observe(el)
    return () => ro.disconnect()
  }, [measure])

  const padClass = size === 'sm' ? 'px-2.5 py-0.5 text-[11.5px]' : 'px-3 py-1 text-[12px]'

  return (
    <div
      ref={containerRef}
      role="group"
      aria-label={ariaLabel}
      className={`relative inline-flex flex-wrap items-center gap-0.5 rounded-[var(--radius-control)] border border-line-soft bg-bg-sunk p-0.5 ${className}`}
    >
      {pill.ready && (
        <span
          aria-hidden="true"
          className={`pointer-events-none absolute top-0 left-0 rounded-[calc(var(--radius-control)-2px)] bg-surface shadow-[var(--shadow-card)] ring-1 ring-line/80 ${
            animated
              ? 'transition-[transform,width,height] duration-[190ms] ease-[var(--ease-out-quint)]'
              : ''
          }`}
          style={{
            transform: `translate3d(${pill.x}px, ${pill.y}px, 0)`,
            width: `${pill.w}px`,
            height: `${pill.h}px`,
          }}
        />
      )}
      {items.map((it) => {
        const isAct = active === it.key
        return (
          <button
            key={it.key}
            ref={(node) => {
              if (node) btnRefs.current.set(it.key, node)
              else btnRefs.current.delete(it.key)
            }}
            type="button"
            aria-pressed={isAct}
            onClick={() => onChange(it.key)}
            className={`pressable relative z-10 inline-flex items-center gap-1.5 rounded-[calc(var(--radius-control)-2px)] font-medium ${padClass} ${
              isAct ? 'text-ink' : 'text-ink-3 hover:text-ink'
            }`}
          >
            <span>{it.label}</span>
            {it.count !== undefined && (
              <span
                className={`num text-[11px] ${
                  isAct ? 'text-accent-ink font-semibold' : 'text-ink-4'
                }`}
              >
                {it.count}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}
