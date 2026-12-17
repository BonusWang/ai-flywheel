import React, {
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
} from 'react'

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

type TokenKind = 'plain' | 'key' | 'str' | 'bool' | 'num' | 'comment' | 'punct'

interface YamlToken {
  kind: TokenKind
  text: string
}

const DEFAULT_LINE_HEIGHT = 20

/** A gutter row is exactly one line tall when unwrapped. */
const LINE = 'h-5 leading-5'

/**
 * The highlight layer and the textarea share identical font, size, line-height, and tab-size
 * so the transparent textarea caret and selection match the syntax layer pixel-for-pixel.
 */
const FONT = 'font-mono text-[12.5px] leading-5 [tab-size:2] [font-variant-ligatures:none]'

const MARK_CLASS: Record<LineMark, { bar: string; number: string; rowBg: string }> = {
  editable: { bar: 'bg-accent/80', number: 'text-ink-3', rowBg: '' },
  readonly: { bar: 'bg-line-strong/75', number: 'text-ink-4/80', rowBg: '' },
  warn: { bar: 'bg-amber', number: 'text-amber-ink font-semibold', rowBg: 'bg-amber/10' },
  error: { bar: 'bg-hot', number: 'text-hot font-semibold', rowBg: 'bg-hot/15' },
}

const TOKEN_CLASS: Record<TokenKind, string> = {
  plain: '',
  key: 'wb-yaml-key',
  str: 'wb-yaml-str',
  bool: 'wb-yaml-bool',
  num: 'wb-yaml-num',
  comment: 'wb-yaml-comment',
  punct: 'wb-yaml-punct',
}

const BOOL_OR_NULL_RE = /^(?:true|false|null|~)$/i
const NUMBER_RE = /^[+-]?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/
const BLOCK_SCALAR_RE = /^[|>][+-]?\d*$/

/** Find the closing index of a quoted YAML string starting at `start`, or `-1` if unclosed. */
function findQuoteEnd(text: string, start: number): number {
  const quote = text[start]
  if (quote === '"') {
    for (let i = start + 1; i < text.length; i++) {
      if (text[i] === '\\') {
        i += 1
        continue
      }
      if (text[i] === '"') return i
    }
    return -1
  }
  if (quote === "'") {
    for (let i = start + 1; i < text.length; i++) {
      if (text[i] === "'") {
        if (text[i + 1] === "'") {
          i += 1
          continue
        }
        return i
      }
    }
    return -1
  }
  return -1
}

function pushToken(out: YamlToken[], kind: TokenKind, text: string): void {
  if (!text) return
  const last = out[out.length - 1]
  if (last && last.kind === kind) {
    last.text += text
  } else {
    out.push({ kind, text })
  }
}

function classifyAtom(atom: string): TokenKind {
  if (BOOL_OR_NULL_RE.test(atom)) return 'bool'
  if (NUMBER_RE.test(atom)) return 'num'
  return 'plain'
}

/** Tokenize a flow sequence/mapping `[...]` or `{...}` while preserving every character verbatim. */
function tokenizeFlow(core: string, out: YamlToken[]): void {
  let i = 0
  let braceDepth = 0
  while (i < core.length) {
    const ch = core[i]
    if (ch === ' ' || ch === '\t') {
      let j = i + 1
      while (j < core.length && (core[j] === ' ' || core[j] === '\t')) j += 1
      pushToken(out, 'plain', core.slice(i, j))
      i = j
      continue
    }
    if (ch === '{' || ch === '}' || ch === '[' || ch === ']' || ch === ',' || ch === ':') {
      if (ch === '{') braceDepth += 1
      else if (ch === '}' && braceDepth > 0) braceDepth -= 1
      pushToken(out, 'punct', ch)
      i += 1
      continue
    }
    if (ch === '"' || ch === "'") {
      const end = findQuoteEnd(core, i)
      const stop = end === -1 ? core.length : end + 1
      pushToken(out, 'str', core.slice(i, stop))
      i = stop
      continue
    }
    let j = i + 1
    while (
      j < core.length &&
      core[j] !== ' ' &&
      core[j] !== '\t' &&
      core[j] !== '[' &&
      core[j] !== ']' &&
      core[j] !== '{' &&
      core[j] !== '}' &&
      core[j] !== ',' &&
      core[j] !== ':'
    ) {
      j += 1
    }
    const word = core.slice(i, j)
    let look = j
    while (look < core.length && (core[look] === ' ' || core[look] === '\t')) look += 1
    const isFlowKey = braceDepth > 0 && core[look] === ':'
    pushToken(out, isFlowKey ? 'key' : classifyAtom(word), word)
    i = j
  }
}

/** Tokenize a YAML value segment plus any trailing `# comment`, preserving all characters verbatim. */
function tokenizeValueAndComment(raw: string, out: YamlToken[]): void {
  if (!raw) return

  // Locate inline `#` comment outside quotes; YAML requires whitespace before `#` (or start of value).
  let commentIdx = -1
  let quote: '"' | "'" | null = null
  for (let i = 0; i < raw.length; i++) {
    const ch = raw[i]
    if (quote === '"') {
      if (ch === '\\') {
        i += 1
      } else if (ch === '"') {
        quote = null
      }
      continue
    }
    if (quote === "'") {
      if (ch === "'") {
        if (raw[i + 1] === "'") i += 1
        else quote = null
      }
      continue
    }
    if (ch === '"' || ch === "'") {
      const prev = i > 0 ? raw[i - 1] : ''
      if (i === 0 || prev === ' ' || prev === '\t' || prev === '[' || prev === '{' || prev === ',' || prev === ':') {
        quote = ch
      }
      continue
    }
    if (ch === '#' && (i === 0 || raw[i - 1] === ' ' || raw[i - 1] === '\t')) {
      commentIdx = i
      break
    }
  }

  const before = commentIdx === -1 ? raw : raw.slice(0, commentIdx)
  const comment = commentIdx === -1 ? '' : raw.slice(commentIdx)

  let leadEnd = 0
  while (leadEnd < before.length && (before[leadEnd] === ' ' || before[leadEnd] === '\t')) {
    leadEnd += 1
  }
  let trailStart = before.length
  while (trailStart > leadEnd && (before[trailStart - 1] === ' ' || before[trailStart - 1] === '\t')) {
    trailStart -= 1
  }

  const leadWs = before.slice(0, leadEnd)
  const core = before.slice(leadEnd, trailStart)
  const trailWs = before.slice(trailStart)

  pushToken(out, 'plain', leadWs)

  if (core.length > 0) {
    if (core[0] === '"' || core[0] === "'") {
      const end = findQuoteEnd(core, 0)
      if (end === -1 || end === core.length - 1) {
        pushToken(out, 'str', core)
      } else {
        pushToken(out, 'str', core.slice(0, end + 1))
        pushToken(out, 'plain', core.slice(end + 1))
      }
    } else if (BLOCK_SCALAR_RE.test(core)) {
      pushToken(out, 'punct', core)
    } else if (core[0] === '[' || core[0] === '{') {
      tokenizeFlow(core, out)
    } else {
      pushToken(out, classifyAtom(core), core)
    }
  }

  pushToken(out, 'plain', trailWs)
  pushToken(out, 'comment', comment)
}

interface MappingSplit {
  key: string
  gap: string
  rest: string
}

/** Split a leading YAML mapping key (`key: ...` or `"key": ...`), or return `null` if not a mapping entry. */
function splitMappingKey(text: string): MappingSplit | null {
  if (!text) return null
  const first = text[0]
  if (first === '"' || first === "'") {
    const end = findQuoteEnd(text, 0)
    if (end === -1) return null
    let colon = end + 1
    while (colon < text.length && (text[colon] === ' ' || text[colon] === '\t')) colon += 1
    if (
      text[colon] === ':' &&
      (colon + 1 === text.length || text[colon + 1] === ' ' || text[colon + 1] === '\t')
    ) {
      return {
        key: text.slice(0, end + 1),
        gap: text.slice(end + 1, colon),
        rest: text.slice(colon + 1),
      }
    }
    return null
  }
  if (
    first === '#' ||
    first === '[' ||
    first === '{' ||
    first === '-' ||
    first === '?' ||
    first === '!' ||
    first === '&' ||
    first === '*'
  ) {
    return null
  }
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (ch === '#' && i > 0 && (text[i - 1] === ' ' || text[i - 1] === '\t')) {
      return null
    }
    if (
      ch === ':' &&
      (i + 1 === text.length || text[i + 1] === ' ' || text[i + 1] === '\t')
    ) {
      let keyEnd = i
      while (keyEnd > 0 && (text[keyEnd - 1] === ' ' || text[keyEnd - 1] === '\t')) {
        keyEnd -= 1
      }
      if (keyEnd === 0) return null
      return {
        key: text.slice(0, keyEnd),
        gap: text.slice(keyEnd, i),
        rest: text.slice(i + 1),
      }
    }
  }
  return null
}

/**
 * Pure, zero-dependency single-line YAML tokenizer.
 * Guaranteed invariant: concatenating every token's `text` equals `line` verbatim.
 */
function tokenizeYamlLine(line: string): YamlToken[] {
  if (!line) return []
  const out: YamlToken[] = []

  let lead = 0
  while (lead < line.length && (line[lead] === ' ' || line[lead] === '\t')) lead += 1
  if (lead > 0) pushToken(out, 'plain', line.slice(0, lead))

  const rest = line.slice(lead)
  if (!rest) return out

  if (rest[0] === '#') {
    pushToken(out, 'comment', rest)
    return out
  }

  if (/^(?:---|\.\.\.)(?:[ \t]|$)/.test(rest)) {
    pushToken(out, 'punct', rest.slice(0, 3))
    tokenizeValueAndComment(rest.slice(3), out)
    return out
  }

  // Sequence item (`- ...` or bare `-`)
  if (rest === '-' || (rest[0] === '-' && (rest[1] === ' ' || rest[1] === '\t'))) {
    pushToken(out, 'punct', '-')
    let wsEnd = 1
    while (wsEnd < rest.length && (rest[wsEnd] === ' ' || rest[wsEnd] === '\t')) wsEnd += 1
    if (wsEnd > 1) pushToken(out, 'plain', rest.slice(1, wsEnd))
    const afterDash = rest.slice(wsEnd)
    if (!afterDash) return out
    if (afterDash[0] === '#') {
      pushToken(out, 'comment', afterDash)
      return out
    }
    const mapped = splitMappingKey(afterDash)
    if (mapped) {
      pushToken(out, 'key', mapped.key)
      pushToken(out, 'plain', mapped.gap)
      pushToken(out, 'punct', ':')
      tokenizeValueAndComment(mapped.rest, out)
    } else {
      tokenizeValueAndComment(afterDash, out)
    }
    return out
  }

  const mapped = splitMappingKey(rest)
  if (mapped) {
    pushToken(out, 'key', mapped.key)
    pushToken(out, 'plain', mapped.gap)
    pushToken(out, 'punct', ':')
    tokenizeValueAndComment(mapped.rest, out)
    return out
  }

  tokenizeValueAndComment(rest, out)
  return out
}

/** Text the editor refuses to type for the user: these keys keep their browser behaviour. */
const isPlainKey = (event: React.KeyboardEvent) =>
  !event.ctrlKey && !event.metaKey && !event.altKey && !event.nativeEvent.isComposing

/**
 * A monospace YAML editor with syntax highlighting, soft-wrap-aware line-number gutter,
 * and editable/readonly/warn/error line marks.
 *
 * The syntax highlight layer sits underneath a transparent textarea with identical font,
 * padding, wrapping rules, and measured client width so caret and selection align pixel-for-pixel.
 * `onSave` is bound to Ctrl/Cmd+S and Ctrl/Cmd+Enter.
 */
export const YamlEditor: React.FC<{
  value: string
  onChange: (next: string) => void
  /** Marks by 1-based line number; a line without one is blank or a comment. */
  marks: Readonly<Record<number, LineMark>>
  softWrap?: boolean
  /** Changes whenever external split/container layout toggles so gutter re-measures synchronously. */
  layoutKey?: string | number | boolean
  onSave?: () => void
  readOnly?: boolean
  invalid?: boolean
  ariaLabel: string
  describedBy?: string
  ref?: React.Ref<YamlEditorHandle>
}> = ({
  value,
  onChange,
  marks,
  softWrap = true,
  layoutKey,
  onSave,
  readOnly = false,
  invalid = false,
  ariaLabel,
  describedBy,
  ref,
}) => {
  const editorWrapRef = useRef<HTMLDivElement | null>(null)
  const areaRef = useRef<HTMLTextAreaElement | null>(null)
  const layerRef = useRef<HTMLPreElement | null>(null)
  const layerInnerRef = useRef<HTMLDivElement | null>(null)
  const gutterRef = useRef<HTMLDivElement | null>(null)
  /** Where the caret goes once the edited text is in the document. */
  const caretRef = useRef<number | null>(null)
  const lineHeightsRef = useRef<number[]>([])

  const lines = useMemo(() => value.split('\n'), [value])
  const tokenizedLines = useMemo(() => lines.map(tokenizeYamlLine), [lines])

  /** The highlight layer and the gutter follow the textarea, which is the one that scrolls. */
  const syncScroll = useCallback(() => {
    const area = areaRef.current
    if (!area) return
    if (layerRef.current) {
      layerRef.current.scrollTop = area.scrollTop
      layerRef.current.scrollLeft = softWrap ? 0 : area.scrollLeft
    }
    if (gutterRef.current) {
      gutterRef.current.style.transform = `translateY(${-area.scrollTop}px)`
    }
  }, [softWrap])

  /**
   * Synchronize `<pre>` inner content width with `<textarea>.clientWidth` (excluding any
   * vertical scrollbar) and immediately sync each gutter row's DOM height in the same
   * layout pass so line numbers never lag behind width/wrap transitions.
   */
  const measureLayout = useCallback(() => {
    const area = areaRef.current
    const layerInner = layerInnerRef.current
    const gutter = gutterRef.current
    if (!area || !layerInner) return

    if (!softWrap) {
      layerInner.style.width = ''
      lineHeightsRef.current = []
      if (gutter) {
        const gRows = gutter.children
        for (let i = 0; i < gRows.length; i++) {
          ;(gRows[i] as HTMLElement).style.height = ''
        }
      }
      syncScroll()
      return
    }

    if (area.scrollLeft !== 0) {
      area.scrollLeft = 0
    }
    const clientWidth = area.clientWidth
    if (clientWidth <= 0) return

    layerInner.style.width = `${clientWidth}px`
    const children = layerInner.children
    const gRows = gutter?.children
    const next: number[] = new Array(children.length)
    for (let i = 0; i < children.length; i++) {
      const h = children[i].getBoundingClientRect().height
      const safeH = h > 0 ? h : DEFAULT_LINE_HEIGHT
      next[i] = safeH
      if (gRows && i < gRows.length) {
        ;(gRows[i] as HTMLElement).style.height = `${safeH}px`
      }
    }
    lineHeightsRef.current = next
    syncScroll()
  }, [softWrap, syncScroll])

  useLayoutEffect(() => {
    if (caretRef.current !== null) {
      areaRef.current?.setSelectionRange(caretRef.current, caretRef.current)
      caretRef.current = null
    }
    measureLayout()
    const raf = requestAnimationFrame(() => measureLayout())
    return () => cancelAnimationFrame(raf)
  }, [value, softWrap, layoutKey, measureLayout])

  useEffect(() => {
    const area = areaRef.current
    const wrap = editorWrapRef.current
    if (!area || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => {
      measureLayout()
    })
    ro.observe(area)
    if (wrap) ro.observe(wrap)
    return () => ro.disconnect()
  }, [measureLayout])

  useImperativeHandle(
    ref,
    () => ({
      revealLine: (line: number) => {
        const area = areaRef.current
        if (!area) return
        const target = Math.max(1, Math.min(lines.length, line))
        area.focus({ preventScroll: true })
        const at = lines.slice(0, target - 1).reduce((sum, text) => sum + text.length + 1, 0)
        area.setSelectionRange(at, at)
        const row = Number.parseFloat(window.getComputedStyle(area).lineHeight) || DEFAULT_LINE_HEIGHT

        let topOffset = (target - 1) * row
        let targetHeight = row
        if (softWrap && layerInnerRef.current) {
          const children = layerInnerRef.current.children
          let sum = 0
          for (let i = 0; i < target - 1 && i < children.length; i++) {
            sum += children[i].getBoundingClientRect().height || row
          }
          topOffset = sum
          targetHeight = children[target - 1]?.getBoundingClientRect().height || row
        }

        area.scrollTop = Math.max(0, topOffset - area.clientHeight / 2 + targetHeight / 2)
        syncScroll()
      },
    }),
    [lines, softWrap, syncScroll]
  )

  /** Replaces `value[start:end]` with `insert` and puts the caret `caret` characters after `start`. */
  const edit = (start: number, end: number, insert: string, caret = insert.length) => {
    caretRef.current = start + caret
    onChange(value.slice(0, start) + insert + value.slice(end))
  }

  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const area = event.currentTarget
    const { selectionStart: start, selectionEnd: end } = area
    if (
      onSave &&
      (event.metaKey || event.ctrlKey) &&
      (event.key.toLowerCase() === 's' || event.key === 'Enter')
    ) {
      event.preventDefault()
      onSave()
      return
    }
    if (readOnly) return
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

  return (
    <div className="flex h-full min-h-0 overflow-hidden rounded-[var(--radius-control)] border border-line bg-bg-sunk transition-colors duration-150 focus-within:border-line-strong">
      <div
        aria-hidden="true"
        className="w-12 shrink-0 select-none overflow-hidden border-r border-line bg-bg-muted/75 pt-2 pb-6"
      >
        <div ref={gutterRef} className="will-change-transform">
          {lines.map((_, index) => {
            const mark = marks[index + 1]
            const style = mark ? MARK_CLASS[mark] : null
            return (
              <div
                key={index}
                className={`flex items-stretch ${softWrap ? 'min-h-5' : LINE} ${style?.rowBg ?? ''}`}
              >
                <span className={`w-[2.5px] shrink-0 ${style?.bar ?? ''}`} />
                <span
                  className={`num ml-auto pr-2 text-[11px] leading-5 ${style?.number ?? 'text-ink-4/70'}`}
                >
                  {index + 1}
                </span>
              </div>
            )
          })}
        </div>
      </div>

      <div ref={editorWrapRef} className="relative min-w-0 flex-1">
        <pre
          aria-hidden="true"
          ref={layerRef}
          className={`pointer-events-none absolute inset-0 m-0 select-none overflow-hidden pt-2 ${FONT} ${
            softWrap
              ? 'pb-6 whitespace-pre-wrap [overflow-wrap:break-word]'
              : 'pb-10 whitespace-pre'
          }`}
        >
          <div ref={layerInnerRef} className={softWrap ? 'min-w-0' : 'w-max min-w-full'}>
            {tokenizedLines.map((tokens, index) => {
              const mark = marks[index + 1]
              const bgClass =
                mark === 'error' ? 'bg-hot/15' : mark === 'warn' ? 'bg-amber/10' : ''
              return (
                <span
                  key={index}
                  className={`block min-h-5 px-3 text-ink ${
                    softWrap ? 'whitespace-pre-wrap [overflow-wrap:break-word]' : 'whitespace-pre'
                  } ${bgClass}`}
                >
                  {tokens.length === 0
                    ? '\u200b'
                    : tokens.map((token, tIdx) =>
                        token.kind === 'plain' ? (
                          <React.Fragment key={tIdx}>{token.text}</React.Fragment>
                        ) : (
                          <span key={tIdx} className={TOKEN_CLASS[token.kind]}>
                            {token.text}
                          </span>
                        )
                      )}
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
          onScroll={syncScroll}
          readOnly={readOnly}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          wrap={softWrap ? 'soft' : 'off'}
          data-yaml-editor=""
          aria-label={ariaLabel}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          className={`absolute inset-0 m-0 h-full w-full resize-none border-0 bg-transparent px-3 pt-2 pb-6 text-transparent caret-ink outline-none ${FONT} ${
            softWrap
              ? 'overflow-y-auto overflow-x-hidden whitespace-pre-wrap [overflow-wrap:break-word]'
              : 'overflow-auto whitespace-pre'
          } placeholder:text-ink-4`}
        />
      </div>
    </div>
  )
}
