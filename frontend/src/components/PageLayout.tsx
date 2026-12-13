import React, { useCallback, useLayoutEffect, useRef, useState } from 'react'

/**
 * A segmented control whose indicator slides to the active segment.
 *
 * `offsetLeft` / `offsetTop` are measured rather than counted, so the indicator lands
 * exactly on the button even when it is redirected mid-flight by a quick second click.
 */
export function PillTabs<KEY extends string>({
  items,
  active,
  onChange,
  className = '',
}: {
  items: ReadonlyArray<{ key: KEY; label: string; count?: number }>
  active: KEY
  onChange: (key: KEY) => void
  className?: string
}) {
  const containerRef = useRef<HTMLDivElement>(null)
  const btnRefs = useRef<Map<KEY, HTMLButtonElement>>(new Map())
  const [pill, setPill] = useState<{ x: number; y: number; w: number; h: number; ready: boolean }>({
    x: 0,
    y: 0,
    w: 0,
    h: 0,
    ready: false,
  })
  const [animated, setAnimated] = useState(false)

  const itemsSignature = items.map((it) => `${it.key}:${it.label}:${it.count ?? ''}`).join('|')

  const measure = useCallback(() => {
    const btn = btnRefs.current.get(active)
    if (!btn) return
    const next = { x: btn.offsetLeft, y: btn.offsetTop, w: btn.offsetWidth, h: btn.offsetHeight, ready: true }
    setPill((prev) =>
      prev.ready && prev.x === next.x && prev.y === next.y && prev.w === next.w && prev.h === next.h
        ? prev
        : next
    )
  }, [active])

  useLayoutEffect(() => {
    measure()
    const raf = requestAnimationFrame(() => setAnimated(true))
    return () => cancelAnimationFrame(raf)
  }, [measure, itemsSignature])

  useLayoutEffect(() => {
    const el = containerRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => measure())
    ro.observe(el)
    return () => ro.disconnect()
  }, [measure])

  return (
    <div
      ref={containerRef}
      role="tablist"
      className={`relative inline-flex shrink-0 items-center rounded-[var(--radius-control)] border border-line bg-bg-sunk p-0.5 ${className}`}
    >
      {pill.ready && (
        <span
          aria-hidden="true"
          className={`pointer-events-none absolute top-0 left-0 rounded-[var(--radius-mark)] border border-line-strong bg-surface-2 ${
            animated ? 'motion-safe:transition-[transform,width,height] duration-[160ms] ease-[var(--ease-out-quint)]' : ''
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
            role="tab"
            aria-selected={isAct}
            onClick={() => onChange(it.key)}
            className={`pressable relative z-10 inline-flex h-7 items-center gap-1.5 rounded-[var(--radius-mark)] px-3 text-[12.5px] font-medium border border-transparent ${
              isAct ? 'text-ink' : 'text-ink-3 hover:text-ink'
            }`}
          >
            <span>{it.label}</span>
            {it.count !== undefined && (
              <span className={`num text-[11px] ${isAct ? 'font-semibold text-accent' : 'text-ink-4'}`}>
                {it.count}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}
