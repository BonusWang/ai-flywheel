import React, { useLayoutEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowUp, Plus, X } from 'lucide-react'
import { preferredScrollBehavior } from '../../lib/labels'
import { AutoGrowTextarea } from '../ui/AutoGrowTextarea'

const ROW_BUTTON =
  'pressable-sm inline-flex items-center justify-center w-7 h-7 sm:w-6 sm:h-6 rounded-[var(--radius-mark)] text-ink-3 hover:text-ink hover:bg-bg-muted disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-ink-3'

const TEXTAREA = 'textarea'
/** `-1` names the "add" link below the rows. */
const ADD_ROW = -1

interface FocusRequest {
  row: number
  /** The control that should keep the user's place after the edit. */
  selector: string
  fallback: string
  nonce: number
}

/** The payload of a row that was added here and has none yet. */
const noPayload = <T,>(): T => null as unknown as T

/**
 * A ruled list of single-paragraph entries, edited in place on the sheet:
 * numbered rows, one textarea each, with move / delete revealed on hover or
 * keyboard focus. Every structural edit puts the focus back where the edit
 * happened, before paint, so the row is scrolled into view once, at its final
 * height.
 *
 * `trail` carries one opaque payload per row — the structure a row came in as, for
 * one list — through every edit, move and delete, so a row's payload always stays
 * with the row it belongs to. `disabled` makes every control inert while a write
 * that replaces the whole form is in flight.
 */
export const PolicyEditableList = <T,>({
  items,
  onChange,
  trail,
  ariaLabel,
  addLabel,
  placeholder,
  redline = false,
  disabled = false,
}: {
  items: string[]
  /** One payload per row, in the same order; omitted by a list whose rows carry nothing. */
  trail?: ReadonlyArray<T>
  onChange: (next: string[], nextTrail: T[]) => void
  /** Names the list for assistive technology; a row is announced as "{ariaLabel}第 3 条". */
  ariaLabel: string
  addLabel: string
  placeholder: string
  /** Each row gets a 2px warm-red rule on its left edge. */
  redline?: boolean
  disabled?: boolean
}) => {
  const rowsRef = useRef<HTMLDivElement>(null)
  const addRef = useRef<HTMLButtonElement>(null)
  const [focusRequest, setFocusRequest] = useState<FocusRequest | null>(null)
  const nonceRef = useRef(0)

  const payloads: ReadonlyArray<T> = trail ?? []

  const requestFocus = (row: number, selector: string = TEXTAREA, fallback: string = TEXTAREA) => {
    nonceRef.current += 1
    setFocusRequest({ row, selector, fallback, nonce: nonceRef.current })
  }

  useLayoutEffect(() => {
    if (!focusRequest) return
    const row =
      focusRequest.row >= 0
        ? (rowsRef.current?.children[focusRequest.row] as HTMLElement | undefined)
        : undefined
    const preferred =
      row && focusRequest.selector ? row.querySelector<HTMLElement>(focusRequest.selector) : null
    const wanted =
      preferred && !(preferred as HTMLButtonElement).disabled
        ? preferred
        : row?.querySelector<HTMLElement>(focusRequest.fallback)
    // Position-based lookup, never `:last-of-type`: every row is its own parent's
    // first textarea of its type, so that selector would always answer with row one.
    const target = row ? wanted : addRef.current
    if (!target) return
    target.focus({ preventScroll: true })
    target.scrollIntoView({ block: 'center', behavior: preferredScrollBehavior() })
  }, [focusRequest])

  const setRow = (index: number, value: string) => {
    if (!value.includes('\n')) {
      const next = items.slice()
      next[index] = value
      // The text changed, the row did not: its payload stays where it is.
      onChange(next, payloads.slice() as T[])
      return
    }
    // Pasted text with line breaks becomes one row per line, as "one entry per row" promises.
    // The first line is still the row that was pasted into, so it keeps that row's payload.
    const lines = value.split(/\r?\n/)
    onChange(
      [...items.slice(0, index), ...lines, ...items.slice(index + 1)],
      [
        ...payloads.slice(0, index),
        payloads[index] as T,
        ...lines.slice(1).map(() => noPayload<T>()),
        ...payloads.slice(index + 1),
      ]
    )
  }

  /** A blank row right below `index`, with the focus already in it. */
  const addRow = (index: number) => {
    if (disabled) return
    const at = Math.max(index, -1)
    onChange(
      [...items.slice(0, at + 1), '', ...items.slice(at + 1)],
      [...payloads.slice(0, at + 1), noPayload<T>(), ...payloads.slice(at + 1)]
    )
    requestFocus(at + 1)
  }

  const moveRow = (index: number, step: -1 | 1) => {
    const target = index + step
    if (disabled || target < 0 || target >= items.length) return
    const next = items.slice()
    next[index] = items[target]
    next[target] = items[index]
    const nextTrail = payloads.slice() as T[]
    nextTrail[index] = payloads[target] as T
    nextTrail[target] = payloads[index] as T
    onChange(next, nextTrail)
    // The same arrow, in the row the entry moved to, so Enter keeps it moving.
    requestFocus(target, step === -1 ? '[data-act="up"]' : '[data-act="down"]')
  }

  const removeRow = (index: number) => {
    if (disabled) return
    const next = items.filter((_, position) => position !== index)
    onChange(
      next,
      payloads.filter((_, position) => position !== index) as T[]
    )
    if (next.length === 0) requestFocus(ADD_ROW, '', '')
    else requestFocus(Math.min(index, next.length - 1))
  }

  const handleKeyDown = (
    event: React.KeyboardEvent<HTMLTextAreaElement>,
    index: number
  ): void => {
    // Enter starts the next entry; an IME uses Enter to confirm a candidate, which is not it.
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) {
      return
    }
    event.preventDefault()
    addRow(index)
  }

  return (
    <div>
      <div ref={rowsRef} role="group" aria-label={ariaLabel}>
        {items.length === 0 && <p className="px-2 py-2.5 text-xs text-ink-4">还没有条目，用下方的链接添加一条。</p>}
        {items.map((item, index) => {
          const position = `${ariaLabel}第 ${index + 1} 条`
          return (
            <div
              key={index}
              className={`studio-rule-row ${redline ? 'studio-rule-row-redline' : ''}`}
            >
              <span className="studio-rule-num mono" aria-hidden="true">
                {String(index + 1).padStart(2, '0')}
              </span>
              <AutoGrowTextarea
                value={item}
                onChange={(value) => setRow(index, value)}
                onKeyDown={(event) => handleKeyDown(event, index)}
                className="studio-rule-textarea"
                placeholder={placeholder}
                aria-label={position}
                disabled={disabled}
              />
              <div className="studio-row-actions">
                <button
                  type="button"
                  data-act="up"
                  disabled={disabled || index === 0}
                  aria-label={`上移${position}`}
                  title="上移"
                  onClick={() => moveRow(index, -1)}
                  className={ROW_BUTTON}
                >
                  <ArrowUp className="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  data-act="down"
                  disabled={disabled || index === items.length - 1}
                  aria-label={`下移${position}`}
                  title="下移"
                  onClick={() => moveRow(index, 1)}
                  className={ROW_BUTTON}
                >
                  <ArrowDown className="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  data-act="delete"
                  disabled={disabled}
                  aria-label={`删除${position}`}
                  title="删除"
                  onClick={() => removeRow(index)}
                  className={`${ROW_BUTTON} studio-row-delete`}
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          )
        })}
      </div>
      <button
        ref={addRef}
        type="button"
        disabled={disabled}
        onClick={() => addRow(items.length - 1)}
        className={`pressable mt-1 inline-flex items-center gap-1.5 rounded-[var(--radius-mark)] py-1.5 text-xs font-medium disabled:opacity-40 ${
          redline ? 'pl-0 pr-2 text-hot hover:bg-hot-soft' : 'px-2 text-accent-ink hover:bg-accent-soft'
        }`}
      >
        <Plus className="w-3.5 h-3.5" />
        {addLabel}
      </button>
    </div>
  )
}
