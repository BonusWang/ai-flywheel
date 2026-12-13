import React, { useImperativeHandle, useLayoutEffect, useRef } from 'react'

/** What the editor can be asked to do from outside. */
export interface YamlEditorHandle {
  /** Put a line in the middle of the view, with the caret on it. */
  revealLine: (line: number) => void
}

/**
 * What a line of the document is to the reader:
 *
 * - `editable`: a field the web layer may change;
 * - `readonly`: any other field, which the server lets through only unchanged;
 * - `warn`: a line the console's own check has a problem with;
 * - `error`: the line a server refusal or a syntax error points at.
 */
export type LineMark = 'editable' | 'readonly' | 'warn' | 'error'

/** A gutter row is exactly one line tall. */
const LINE = 'h-5 leading-5'
/**
 * The highlight layer and the textarea: the same font and line height, so a mark sits on the
 * line it is about. Neither fixes its height here — the layer fills the editor and follows
 * the textarea, which is the one that scrolls.
 */
const FONT = 'font-mono text-[12.5px] leading-5'

const MARK_CLASS: Record<LineMark, { bar: string; number: string }> = {
  editable: { bar: 'bg-accent/70', number: 'text-ink-3' },
  readonly: { bar: 'bg-line-strong', number: 'text-ink-4' },
  warn: { bar: 'bg-amber', number: 'bg-amber/12 text-amber-ink font-semibold' },
  error: { bar: 'bg-hot', number: 'bg-hot/15 text-hot font-semibold' },
}

/** Text the editor refuses to type for the user: these keys keep their browser behaviour. */
const isPlainKey = (event: React.KeyboardEvent) =>
  !event.ctrlKey && !event.metaKey && !event.altKey && !event.nativeEvent.isComposing

/**
 * A monospace YAML editor with a line-number gutter and whole-line highlighting.
 *
 * The highlighting is a layer of the same font under a textarea whose text is transparent,
 * so a refusal can mark the exact line it names while the text stays a plain, selectable
 * textarea. `onSave` is bound to Ctrl/Cmd+S and Ctrl/Cmd+Enter.
 */
export const YamlEditor: React.FC<{
  value: string
  onChange: (next: string) => void
  /** Marks by 1-based line number; a line without one is blank or a comment. */
  marks: Readonly<Record<number, LineMark>>
  onSave?: () => void
  readOnly?: boolean
  invalid?: boolean
  ariaLabel: string
  describedBy?: string
  ref?: React.Ref<YamlEditorHandle>
}> = ({ value, onChange, marks, onSave, readOnly = false, invalid = false, ariaLabel, describedBy, ref }) => {
  const areaRef = useRef<HTMLTextAreaElement | null>(null)
  const layerRef = useRef<HTMLPreElement | null>(null)
  const gutterRef = useRef<HTMLDivElement | null>(null)
  /** Where the caret goes once the edited text is in the document. */
  const caretRef = useRef<number | null>(null)
  const lines = value.split('\n')

  /** The highlight layer and the gutter follow the textarea, which is the one that scrolls. */
  const syncScroll = () => {
    const area = areaRef.current
    if (!area) return
    if (layerRef.current) {
      layerRef.current.scrollTop = area.scrollTop
      layerRef.current.scrollLeft = area.scrollLeft
    }
    if (gutterRef.current) gutterRef.current.style.transform = `translateY(${-area.scrollTop}px)`
  }

  useImperativeHandle(
    ref,
    () => ({
      revealLine: (line: number) => {
        const area = areaRef.current
        if (!area) return
        area.focus({ preventScroll: true })
        const at = lines.slice(0, Math.max(0, line - 1)).reduce((sum, text) => sum + text.length + 1, 0)
        area.setSelectionRange(at, at)
        const row = Number.parseFloat(window.getComputedStyle(area).lineHeight) || 20
        area.scrollTop = Math.max(0, (line - 1) * row - area.clientHeight / 2 + row)
        syncScroll()
      },
    }),
    [lines]
  )

  useLayoutEffect(() => {
    if (caretRef.current === null) return
    areaRef.current?.setSelectionRange(caretRef.current, caretRef.current)
    caretRef.current = null
  }, [value])

  /** Replaces `value[start:end]` with `insert` and puts the caret `caret` characters after `start`. */
  const edit = (start: number, end: number, insert: string, caret = insert.length) => {
    caretRef.current = start + caret
    onChange(value.slice(0, start) + insert + value.slice(end))
  }

  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const area = event.currentTarget
    const { selectionStart: start, selectionEnd: end } = area
    if (onSave && (event.metaKey || event.ctrlKey) && (event.key === 's' || event.key === 'Enter')) {
      event.preventDefault()
      onSave()
      return
    }
    if (event.key === 'Tab' && isPlainKey(event)) {
      event.preventDefault()
      if (event.shiftKey) {
        // Outdent every line the selection touches, by up to two spaces.
        const first = value.lastIndexOf('\n', start - 1) + 1
        let cursor = first
        let out = ''
        let removed = 0
        while (cursor <= end && cursor <= value.length) {
          const stop = value.indexOf('\n', cursor)
          const last = stop === -1 ? value.length : stop
          const line = value.slice(cursor, last)
          const cut = line.startsWith('  ') ? 2 : line.startsWith(' ') ? 1 : 0
          if (cursor === first) removed = cut
          out += line.slice(cut)
          cursor = last
          if (stop === -1) break
          out += '\n'
          cursor += 1
        }
        edit(first, cursor, out, Math.max(0, start - first - removed))
        return
      }
      edit(start, end, '  ')
      return
    }
    if (event.key === 'Enter' && isPlainKey(event)) {
      event.preventDefault()
      const lineStart = value.lastIndexOf('\n', start - 1) + 1
      const typed = value.slice(lineStart, start)
      const indent = typed.match(/^ */)?.[0] ?? ''
      const bare = typed.trim()
      // A key that opens a block indents, an item with text starts another item, an empty item closes it.
      const next = typed.endsWith(':')
        ? `${indent}  `
        : bare === '-'
          ? indent.slice(0, -2)
          : /^-\s+\S/.test(bare)
            ? `${indent}- `
            : indent
      edit(start, end, `\n${next}`)
    }
  }

  /** The highlight layer and the gutter follow the textarea, which is the one that scrolls. */
  const onScroll = syncScroll

  return (
    <div className="flex h-full min-h-0 overflow-hidden rounded-[var(--radius-control)] border border-line bg-bg-sunk focus-within:border-line-strong">
      <div className="w-14 shrink-0 overflow-hidden border-r border-line bg-bg-muted py-2">
        <div ref={gutterRef} className="will-change-transform">
          {lines.map((_, index) => {
            const mark = marks[index + 1]
            const style = mark ? MARK_CLASS[mark] : null
            return (
              <div key={index} className={`flex items-center ${LINE}`}>
                <span className={`w-0.5 self-stretch ${style?.bar ?? ''}`} />
                <span
                  className={`num ml-auto pr-2 text-[11px] ${style?.number ?? 'text-ink-4'}`}
                >
                  {index + 1}
                </span>
              </div>
            )
          })}
        </div>
      </div>
      <div className="relative min-w-0 flex-1">
        <pre
          aria-hidden="true"
          ref={layerRef}
          className={`pointer-events-none absolute inset-0 m-0 select-none overflow-hidden py-2 ${FONT}`}
        >
          <div className="w-max min-w-full">
            {lines.map((line, index) => {
              const mark = marks[index + 1]
              return (
                <span
                  key={index}
                  className={`block px-3 text-ink ${
                    mark === 'error' ? 'bg-hot/15' : mark === 'warn' ? 'bg-amber/10' : ''
                  }`}
                >
                  {line}
                  {index < lines.length - 1 ? '\n' : ''}
                </span>
              )
            })}
          </div>
        </pre>
        <textarea
          ref={areaRef}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={onKeyDown}
          onScroll={onScroll}
          readOnly={readOnly}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          wrap="off"
          data-yaml-editor=""
          aria-label={ariaLabel}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          className={`absolute inset-0 h-full w-full resize-none overflow-auto whitespace-pre bg-transparent px-3 py-2 text-transparent caret-ink outline-none ${FONT} placeholder:text-ink-4`}
        />
      </div>
    </div>
  )
}
