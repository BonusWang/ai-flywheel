import { useEffect, useRef } from 'react'

type EscapeEntry = {
  id: number
  /** Return `false` to pass Escape down to the next layer; otherwise layer consumes it. */
  handler: (event: KeyboardEvent) => boolean | void
}

const stack: EscapeEntry[] = []
let nextId = 1
let listenerAttached = false

function onWindowKeyDown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return
  if (event.isComposing || event.keyCode === 229) return
  for (let i = stack.length - 1; i >= 0; i -= 1) {
    const entry = stack[i]
    const handled = entry.handler(event)
    if (handled !== false) {
      event.preventDefault()
      event.stopPropagation()
      return
    }
  }
}

function syncListener(): void {
  if (typeof window === 'undefined') return
  if (stack.length > 0 && !listenerAttached) {
    window.addEventListener('keydown', onWindowKeyDown)
    listenerAttached = true
  } else if (stack.length === 0 && listenerAttached) {
    window.removeEventListener('keydown', onWindowKeyDown)
    listenerAttached = false
  }
}

/**
 * Registers an Escape handler onto a single global LIFO overlay stack.
 * The most recently activated overlay (e.g. ConfirmButton, ActionMenu, nested inline form,
 * or Modal over Drawer) always wins Escape first; IME composition is strictly ignored.
 */
export function useEscapeLayer(
  active: boolean,
  handler: (event: KeyboardEvent) => boolean | void
): void {
  const handlerRef = useRef(handler)
  handlerRef.current = handler

  useEffect(() => {
    if (!active) return
    const id = nextId++
    stack.push({ id, handler: (event) => handlerRef.current(event) })
    syncListener()
    return () => {
      const idx = stack.findIndex((entry) => entry.id === id)
      if (idx !== -1) stack.splice(idx, 1)
      syncListener()
    }
  }, [active])
}
