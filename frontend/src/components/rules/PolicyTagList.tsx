import React, { useState } from 'react'
import { X } from 'lucide-react'

/**
 * A list of short values shown as neutral pills: removable with `onChange`,
 * otherwise read-only. An input below adds one on Enter or on the button.
 *
 * Used for trigger keywords and high-risk command patterns, where every value
 * is a word or a short command fragment rather than a sentence.
 */
export const PolicyTagList: React.FC<{
  items: string[]
  /** Absent for a read-only list: no remove buttons and no way to add. */
  onChange?: (next: string[]) => void
  ariaLabel: string
  addPlaceholder?: string
  addLabel?: string
  /** Values are code: shown in the monospace face. */
  mono?: boolean
  /** The pills sit on a sunk panel, so they are drawn as plain text on white. */
  onSunken?: boolean
  emptyHint?: string
  /** Every control is inert: a write that replaces the whole form is in flight. */
  disabled?: boolean
}> = ({
  items,
  onChange,
  ariaLabel,
  addPlaceholder = '输入后回车添加',
  addLabel = '添加',
  mono = false,
  onSunken = false,
  emptyHint = '暂无',
  disabled = false,
}) => {
  const [draft, setDraft] = useState('')
  const [rejected, setRejected] = useState(false)

  const addable = draft.trim()
  const duplicate =
    addable.length > 0 &&
    items.some((item) => item.trim().toLowerCase() === addable.toLowerCase())

  const add = () => {
    if (!onChange || disabled || !addable) return
    if (duplicate) {
      // Say "already there" instead of quietly doing nothing.
      setRejected(true)
      return
    }
    onChange([...items, addable])
    setDraft('')
  }

  const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== 'Enter' || event.nativeEvent.isComposing || event.keyCode === 229) return
    event.preventDefault()
    add()
  }

  const pill = `inline-flex max-w-full items-center gap-1 rounded-full px-2.5 py-[3px] text-xs ${
    onSunken ? 'border border-line-soft bg-surface text-ink-3' : 'bg-bg-sunk text-ink-2'
  }`

  return (
    <div role="group" aria-label={ariaLabel} className="min-w-0">
      <div className="flex flex-wrap items-center gap-1.5">
        {items.length === 0 && <span className="text-xs text-ink-4">{emptyHint}</span>}
        {items.map((item, index) => (
          <span key={`${index}:${item}`} className={pill}>
            <span className={`min-w-0 truncate ${mono ? 'mono' : ''}`} title={item}>
              {item}
            </span>
            {onChange && (
              <button
                type="button"
                disabled={disabled}
                aria-label={`移除${ariaLabel}：${item}`}
                title="移除"
                onClick={() => onChange(items.filter((_, position) => position !== index))}
                className="pressable-sm -mr-1 shrink-0 rounded-full p-0.5 text-ink-4 hover:bg-hot-soft hover:text-hot disabled:opacity-40"
              >
                <X className="w-3 h-3" />
              </button>
            )}
          </span>
        ))}
      </div>
      {onChange && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={draft}
            disabled={disabled}
            onChange={(event) => {
              setDraft(event.target.value)
              setRejected(false)
            }}
            onKeyDown={handleKeyDown}
            placeholder={addPlaceholder}
            aria-label={`${ariaLabel}：新值`}
            aria-invalid={rejected || undefined}
            className={`field-input h-8 w-full max-w-[280px] px-2.5 text-[13px] disabled:opacity-60 ${mono ? 'mono' : ''} ${
              rejected ? 'animate-shake' : ''
            }`}
            onAnimationEnd={() => setRejected(false)}
          />
          <button
            type="button"
            onClick={add}
            disabled={disabled || !addable}
            className="pressable h-8 shrink-0 rounded-[var(--radius-control)] border border-line bg-surface px-3 text-[12.5px] font-medium text-ink-2 hover:border-line-strong hover:text-ink disabled:opacity-50"
          >
            {addLabel}
          </button>
        </div>
      )}
    </div>
  )
}
