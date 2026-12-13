import React, { useEffect, useMemo, useRef, useState } from 'react'
import { CornerDownLeft, Search } from 'lucide-react'

/** One thing the palette can do: go somewhere, or change one setting. */
export interface Command {
  id: string
  group: string
  label: string
  /** Words a search may match besides the group and the label. */
  keywords?: string
  run: () => void
}

/**
 * The console's one global command palette (Ctrl/Cmd+K): every space, page and setting
 * change is reachable from the keyboard without looking for its button.
 *
 * It is a dialog with a single text field: Arrow keys move, Enter runs, Escape closes,
 * and a click on the backdrop closes too. Focus goes back to where it came from.
 */
export const CommandPalette: React.FC<{
  open: boolean
  onClose: () => void
  commands: ReadonlyArray<Command>
}> = ({ open, onClose, commands }) => {
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  useEffect(() => {
    if (!open) return
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    setQuery('')
    setActive(0)
    const frame = requestAnimationFrame(() => inputRef.current?.focus())
    return () => {
      cancelAnimationFrame(frame)
      previous?.focus()
    }
  }, [open])

  const matches = useMemo(() => {
    const words = query
      .trim()
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean)
    return commands.filter((command) => {
      const haystack = `${command.group} ${command.label} ${command.keywords ?? ''}`.toLowerCase()
      return words.every((word) => haystack.includes(word))
    })
  }, [commands, query])

  if (!open) return null
  const cursor = Math.min(active, Math.max(0, matches.length - 1))
  const pick = (command: Command | undefined) => {
    if (!command) return
    onCloseRef.current()
    command.run()
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-ink/40 pt-[12vh]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onCloseRef.current()
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="命令面板"
        className="animate-fade-up w-[560px] max-w-[calc(100vw-32px)] overflow-hidden rounded-[var(--radius-sheet)] border border-line-strong bg-surface"
      >
        <div className="flex h-11 items-center gap-2 border-b border-line px-3">
          <Search className="size-4 shrink-0 text-ink-4" />
          <input
            ref={inputRef}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
              setActive(0)
            }}
            onKeyDown={(event) => {
              if (event.key === 'ArrowDown') {
                event.preventDefault()
                setActive((index) => Math.min(index + 1, matches.length - 1))
              } else if (event.key === 'ArrowUp') {
                event.preventDefault()
                setActive((index) => Math.max(index - 1, 0))
              } else if (event.key === 'Enter') {
                event.preventDefault()
                pick(matches[cursor])
              } else if (event.key === 'Escape') {
                event.preventDefault()
                onCloseRef.current()
              }
            }}
            placeholder="搜索空间、页面或操作…"
            aria-label="搜索命令"
            className="h-full min-w-0 flex-1 bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-4"
          />
          <kbd className="rounded-[3px] border border-line bg-bg-muted px-1.5 py-px font-sans text-[11px] text-ink-3">Esc</kbd>
        </div>
        <div className="max-h-[360px] overflow-y-auto p-1.5">
          {matches.length === 0 && (
            <div className="px-3 py-6 text-center text-[12.5px] text-ink-4">没有匹配的命令</div>
          )}
          {matches.map((command, index) => (
            <button
              key={command.id}
              type="button"
              onMouseEnter={() => setActive(index)}
              onClick={() => pick(command)}
              className={`flex h-9 w-full items-center gap-3 rounded-[var(--radius-mark)] px-3 text-left text-[12.5px] ${
                index === cursor ? 'bg-accent-soft text-ink' : 'text-ink-2'
              }`}
            >
              <span className="w-14 shrink-0 text-[11.5px] text-ink-4">{command.group}</span>
              <span className="min-w-0 flex-1 truncate">{command.label}</span>
              {index === cursor && <CornerDownLeft className="size-3.5 shrink-0 text-ink-4" />}
            </button>
          ))}
        </div>
        <div className="flex h-8 items-center gap-3 border-t border-line px-3 text-[11.5px] text-ink-4">
          <span>↑ ↓ 选择</span>
          <span>Enter 执行</span>
          <span>Esc 关闭</span>
        </div>
      </div>
    </div>
  )
}
