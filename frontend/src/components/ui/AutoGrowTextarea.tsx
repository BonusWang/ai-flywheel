import React, { useLayoutEffect, useRef } from 'react'

/**
 * A textarea exactly as tall as its content, re-measured synchronously.
 *
 * Rows are measured again on mount, on every content change and whenever their
 * width changes: a resized window or split pane, the 16px/13.5px font breakpoint,
 * or a panel that was `display: none` and is shown again. Measuring happens
 * before paint (`useLayoutEffect`, or inside the resize observer's own pass), so
 * a row is never painted clipped and never needs a second scroll adjustment.
 *
 * All mounted instances share one observer and one listener, and a relayout
 * resets, reads and applies in three passes, so thirty rows cost one layout
 * instead of thirty.
 */

const mounted = new Set<HTMLTextAreaElement>()
const lastWidth = new WeakMap<Element, number>()
let widthObserver: ResizeObserver | null = null
let resizeListening = false
let frame = 0

function resize(el: HTMLTextAreaElement): void {
  // A hidden row has no layout to measure; it is measured again once it is shown.
  if (el.offsetWidth === 0 && el.offsetHeight === 0) return
  el.style.height = '0px'
  el.style.height = `${el.scrollHeight}px`
}

function relayoutAll(): void {
  frame = 0
  const rows = Array.from(mounted).filter((el) => el.isConnected)
  const visible = rows.filter((el) => el.offsetWidth > 0 || el.offsetHeight > 0)
  for (const el of visible) el.style.height = '0px'
  const heights = visible.map((el) => el.scrollHeight)
  visible.forEach((el, index) => {
    el.style.height = `${heights[index]}px`
  })
}

function scheduleRelayout(): void {
  if (frame) return
  frame = window.requestAnimationFrame(relayoutAll)
}

function observe(el: HTMLTextAreaElement): void {
  if (!widthObserver && typeof ResizeObserver !== 'undefined') {
    widthObserver = new ResizeObserver((entries) => {
      let relaidOut = false
      for (const entry of entries) {
        const target = entry.target as HTMLTextAreaElement
        const width = entry.contentRect.width
        if (lastWidth.get(target) === width) continue
        lastWidth.set(target, width)
        // Only a width change matters: the heights below are this module's own writes.
        if (width > 0) relaidOut = true
      }
      if (relaidOut) relayoutAll()
    })
  }
  widthObserver?.observe(el)
  if (!resizeListening) {
    resizeListening = true
    window.addEventListener('resize', scheduleRelayout)
  }
}

export const AutoGrowTextarea: React.FC<{
  value: string
  onChange: (value: string) => void
  onKeyDown?: React.KeyboardEventHandler<HTMLTextAreaElement>
  className?: string
  placeholder?: string
  disabled?: boolean
  'aria-label'?: string
}> = ({
  value,
  onChange,
  onKeyDown,
  className = '',
  placeholder,
  disabled = false,
  'aria-label': ariaLabel,
}) => {
  const ref = useRef<HTMLTextAreaElement>(null)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    mounted.add(el)
    observe(el)
    resize(el)
    return () => {
      mounted.delete(el)
      widthObserver?.unobserve(el)
      if (mounted.size > 0) return
      // The last instance is gone: nothing is left to measure, so nothing global stays behind.
      window.removeEventListener('resize', scheduleRelayout)
      resizeListening = false
      widthObserver?.disconnect()
      widthObserver = null
      if (frame !== 0) {
        window.cancelAnimationFrame(frame)
        frame = 0
      }
    }
  }, [])

  // Synchronous, so the row grows in the same frame as the text that needs the room.
  useLayoutEffect(() => {
    const el = ref.current
    if (el) resize(el)
  }, [value])

  return (
    <textarea
      ref={ref}
      rows={1}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      onKeyDown={onKeyDown}
      placeholder={placeholder}
      aria-label={ariaLabel}
      disabled={disabled}
      className={className}
    />
  )
}
