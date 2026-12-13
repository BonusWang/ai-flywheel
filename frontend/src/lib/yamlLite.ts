/**
 * A reader for the YAML subset the policy files are written in: block mappings, block
 * sequences, comments, plain / single-quoted / double-quoted scalars, and empty or simple
 * flow collections. It lets the console validate and preview a policy while it is being
 * typed, without shipping a YAML package.
 *
 * Anything outside that subset — anchors, aliases, tags, multi-line strings, several
 * documents, tab indentation — is refused with a reason. Nothing is guessed: a preview built
 * on a mis-read document looks exactly like a right one.
 */

export type YamlValue = string | number | boolean | null | YamlValue[] | { [key: string]: YamlValue }
export type YamlMapping = { [key: string]: YamlValue }

export interface YamlOk {
  ok: true
  data: YamlValue
  /** The 1-based line each key sits on, by dotted path (`execution.rules`, `baseline.rules[2]`). */
  lineOf: Record<string, number>
}

export interface YamlFailure {
  ok: false
  error: string
  /** The 1-based line the failure is on, when it is one line's fault. */
  line?: number
}

export type YamlResult = YamlOk | YamlFailure

interface Line {
  no: number
  indent: number
  text: string
}

interface Entry {
  key: string
  /** The text after `key:`, already trimmed; empty when the value is a nested block. */
  value: string
  line: number
}

/** Deeper than any policy: the server's own recursive checks give up not far above this. */
const MAX_DEPTH = 128
const ESCAPES: Record<string, string> = {
  n: '\n', t: '\t', r: '\r', b: '\b', f: '\f', v: '\v', '0': '\0', a: '\x07', e: '\x1b',
  '\\': '\\', '"': '"', '/': '/', ' ': ' ', _: '\u00a0', N: '\u0085', L: '\u2028', P: '\u2029',
}

class YamlLiteError extends Error {
  constructor(
    message: string,
    readonly line?: number
  ) {
    super(message)
  }
}

const isItem = (text: string) => text === '-' || text.startsWith('- ')

/** The text up to a comment. A `#` starts one only outside quotes and after whitespace. */
function stripComment(raw: string): string {
  let quote: '"' | "'" | null = null
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i]
    if (quote) {
      if (quote === '"' && ch === '\\') i += 1
      else if (ch === quote) {
        if (quote === "'" && raw[i + 1] === "'") i += 1
        else quote = null
      }
      continue
    }
    // A quote opens a string only where a value starts; inside a plain scalar it is a character.
    if ((ch === '"' || ch === "'") && (i === 0 || /[\s:,[{-]/.test(raw[i - 1]))) quote = ch
    else if (ch === '#' && (i === 0 || raw[i - 1] === ' ' || raw[i - 1] === '\t')) return raw.slice(0, i)
  }
  return raw
}

function readLines(text: string): Line[] {
  const lines: Line[] = []
  const raws = text.replace(/\uFEFF/, '').replace(/\r\n?/g, '\n').split('\n')
  let opened = false
  for (let i = 0; i < raws.length; i += 1) {
    const raw = raws[i]
    const no = i + 1
    const indent = raw.match(/^ */)?.[0].length ?? 0
    if (raw.slice(indent).startsWith('\t') && raw.trim() && !raw.trim().startsWith('#')) {
      throw new YamlLiteError('YAML 不能用 Tab 缩进，请改用空格', no)
    }
    const body = stripComment(raw).trim()
    if (!body) continue
    if (body === '---') {
      if (opened) throw new YamlLiteError('预览只支持单个 YAML 文档（出现了第二个 ---）', no)
      opened = true
      continue
    }
    if (body === '...') {
      if (raws.slice(i + 1).some((later) => stripComment(later).trim() !== '')) {
        throw new YamlLiteError('预览只支持单个 YAML 文档（... 之后还有内容）', no)
      }
      break
    }
    opened = true
    lines.push({ no, indent, text: body })
  }
  return lines
}

/** A quoted string that starts at `start`, with the index just past its closing quote. */
function readQuoted(text: string, start: number, line: number): { value: string; end: number } {
  const quote = text[start]
  let out = ''
  for (let i = start + 1; i < text.length; ) {
    const ch = text[i]
    if (quote === "'") {
      if (ch !== "'") {
        out += ch
        i += 1
      } else if (text[i + 1] === "'") {
        out += "'"
        i += 2
      } else return { value: out, end: i + 1 }
      continue
    }
    if (ch === '"') return { value: out, end: i + 1 }
    if (ch !== '\\') {
      out += ch
      i += 1
      continue
    }
    const esc = text[i + 1]
    const width = esc === 'x' ? 2 : esc === 'u' ? 4 : esc === 'U' ? 8 : 0
    if (width) {
      const digits = text.slice(i + 2, i + 2 + width)
      if (digits.length !== width || !/^[0-9a-fA-F]+$/.test(digits)) {
        throw new YamlLiteError(`无法识别的转义 \\${esc}`, line)
      }
      out += String.fromCodePoint(parseInt(digits, 16))
      i += 2 + width
    } else if (esc !== undefined && Object.prototype.hasOwnProperty.call(ESCAPES, esc)) {
      out += ESCAPES[esc]
      i += 2
    } else throw new YamlLiteError(`无法识别的转义 \\${esc ?? ''}`, line)
  }
  throw new YamlLiteError('引号没有闭合（预览不支持跨行的引号字符串）', line)
}

/** `key: value` (or `key:` alone) at the start of `text`; `null` when the text is a scalar. */
function splitEntry(text: string, line: number): Entry | null {
  let key = ''
  let colon = -1
  if (text[0] === '"' || text[0] === "'") {
    const quoted = readQuoted(text, 0, line)
    if (text[quoted.end] !== ':') return null
    key = quoted.value
    colon = quoted.end
  } else {
    colon = text.search(/:(?:[ \t]|$)/)
    if (colon < 0) return null
    key = text.slice(0, colon).trim()
    if (!key) throw new YamlLiteError('冒号前面缺少字段名', line)
  }
  return { key, value: text.slice(colon + 1).trim(), line }
}

function parsePlain(text: string): YamlValue {
  if (text === '' || text === '~' || /^null$/i.test(text)) return null
  if (/^(?:true|yes|on)$/i.test(text)) return true
  if (/^(?:false|no|off)$/i.test(text)) return false
  if (/^[+-]?\d+$/.test(text)) return Number(text)
  if (/^[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(text)) return Number(text)
  return text
}

class Reader {
  private pos = 0
  private readonly lineOf: Record<string, number> = {}

  constructor(private readonly lines: Line[]) {}

  parse(): YamlOk {
    const first = this.lines[0]
    let data: YamlValue
    if (first && (first.text[0] === '{' || first.text[0] === '[')) {
      // The whole document as one flow collection (`{}`), which is a valid empty override.
      this.pos += 1
      data = this.scalar(first.text, first.no)
    } else data = first ? this.block(first.indent, '', 0) : {}
    if (this.pos < this.lines.length) throw this.stray(this.pos)
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      throw new YamlLiteError('顶层必须是键值映射（mapping）', first?.no)
    }
    return { ok: true, data, lineOf: this.lineOf }
  }

  private stray(at: number): YamlLiteError {
    return new YamlLiteError('这一行的缩进没有对应的上级字段', this.lines[at]?.no)
  }

  /** The mapping or sequence that starts at `indent`; `null` when the block is empty. */
  private block(indent: number, path: string, depth: number): YamlValue {
    const first = this.lines[this.pos]
    if (!first || first.indent < indent) return null
    if (depth > MAX_DEPTH) throw new YamlLiteError('YAML 嵌套层级过深', first.no)
    return isItem(first.text)
      ? this.sequence(indent, path, depth)
      : this.mappingInto({}, indent, path, depth)
  }

  private sequence(indent: number, path: string, depth: number): YamlValue[] {
    const items: YamlValue[] = []
    for (let line = this.lines[this.pos]; line && line.indent === indent && isItem(line.text); line = this.lines[this.pos]) {
      const itemPath = `${path}[${items.length}]`
      const rest = line.text.replace(/^-\s*/, '').trimEnd()
      const column = line.indent + line.text.length - rest.length
      this.pos += 1
      if (!rest) {
        items.push(this.block(indent + 1, itemPath, depth + 1))
        continue
      }
      this.lineOf[itemPath] = line.no
      const entry = splitEntry(rest, line.no)
      if (!entry) {
        items.push(this.scalar(rest, line.no))
        continue
      }
      // A mapping whose first field shares the dash line; its other fields sit under that one.
      const item: YamlMapping = {}
      this.assign(item, entry, column, itemPath, depth)
      items.push(this.mappingInto(item, column, itemPath, depth))
    }
    return items
  }

  private mappingInto(target: YamlMapping, indent: number, path: string, depth: number): YamlMapping {
    let pendingKey: string | null = null
    for (let line = this.lines[this.pos]; line && line.indent >= indent; line = this.lines[this.pos]) {
      if (line.indent > indent) throw this.stray(this.pos)
      if (isItem(line.text)) {
        // A sequence may be written at the same indentation as the key it belongs to.
        if (!pendingKey) throw new YamlLiteError('列表项没有对应的字段名', line.no)
        target[pendingKey] = this.sequence(indent, join(path, pendingKey), depth)
        pendingKey = null
        continue
      }
      const entry = splitEntry(line.text, line.no)
      if (!entry) throw new YamlLiteError('应为「字段名: 值」，或以「- 」开头的列表项', line.no)
      this.pos += 1
      this.assign(target, entry, indent, path, depth)
      pendingKey = entry.value ? null : entry.key
    }
    return target
  }

  private assign(target: YamlMapping, entry: Entry, indent: number, path: string, depth: number) {
    const full = join(path, entry.key)
    this.lineOf[full] = entry.line
    if (entry.value) {
      target[entry.key] = this.scalar(entry.value, entry.line)
      return
    }
    const next = this.lines[this.pos]
    target[entry.key] = next && next.indent > indent ? this.block(next.indent, full, depth + 1) : null
  }

  private scalar(text: string, line: number): YamlValue {
    const lead = text[0]
    if (lead === '|' || lead === '>') {
      throw new YamlLiteError('预览不支持多行文本块（| 或 >），请写成带引号的一行', line)
    }
    if (lead === '!' || lead === '&' || lead === '*') {
      throw new YamlLiteError('预览不支持 YAML 标签、锚点或别名（! & *）', line)
    }
    if (lead === '[' || lead === '{') return this.flow(text, line)
    if (lead === '"' || lead === "'") {
      const { value, end } = readQuoted(text, 0, line)
      if (text.slice(end).trim()) throw new YamlLiteError('引号后面有多余内容', line)
      return value
    }
    return parsePlain(text)
  }

  /** A `[a, b]` or `{a: b}` collection whose items are scalars or nested collections. */
  private flow(text: string, line: number): YamlValue {
    let i = 0
    const skip = () => {
      while (text[i] === ' ' || text[i] === '\t') i += 1
    }
    const node = (): YamlValue => {
      skip()
      const open = text[i]
      if (open === '[' || open === '{') {
        i += 1
        const close = open === '[' ? ']' : '}'
        const list: YamlValue[] = []
        const map: YamlMapping = {}
        skip()
        if (text[i] === close) {
          i += 1
          return open === '[' ? list : map
        }
        for (;;) {
          const head = node()
          if (open === '[') list.push(head)
          else {
            skip()
            if (text[i] !== ':' || typeof head !== 'string') {
              throw new YamlLiteError('{} 里的每一项都应写成「键: 值」，键是字符串', line)
            }
            i += 1
            map[head] = node()
          }
          skip()
          if (text[i] === ',') {
            i += 1
            continue
          }
          if (text[i] === close) {
            i += 1
            return open === '[' ? list : map
          }
          throw new YamlLiteError('流式集合没有闭合，或缺少逗号', line)
        }
      }
      if (open === '"' || open === "'") {
        const quoted = readQuoted(text, i, line)
        i = quoted.end
        return quoted.value
      }
      let end = i
      while (end < text.length) {
        const ch = text[end]
        if (',]}'.includes(ch)) break
        // A colon ends a scalar only where it separates a key from its value.
        if (ch === ':' && (end + 1 >= text.length || /[\s,\]}]/.test(text[end + 1]))) break
        end += 1
      }
      const plain = text.slice(i, end).trim()
      i = end
      return parsePlain(plain)
    }
    const value = node()
    skip()
    if (i < text.length) throw new YamlLiteError('流式集合后面有多余内容', line)
    return value
  }
}

const join = (path: string, key: string) => (path ? `${path}.${key}` : key)

/** Read the document in `text`; a refusal says which line and why. */
export function parseYamlLite(text: string): YamlResult {
  try {
    return new Reader(readLines(text)).parse()
  } catch (error: unknown) {
    if (error instanceof YamlLiteError) return { ok: false, error: error.message, line: error.line }
    return { ok: false, error: 'YAML 无法解析' }
  }
}

/**
 * Whether two parsed values are the same, the way the server compares them: key order does
 * not matter, list order does, and `1` is not `true`.
 */
export function sameValue(left: unknown, right: unknown): boolean {
  const isRecord = (value: unknown): value is Record<string, unknown> =>
    typeof value === 'object' && value !== null
  if (isRecord(left) || isRecord(right)) {
    if (!isRecord(left) || !isRecord(right)) return false
    if (Array.isArray(left) || Array.isArray(right)) {
      return (
        Array.isArray(left) &&
        Array.isArray(right) &&
        left.length === right.length &&
        left.every((item, index) => sameValue(item, right[index]))
      )
    }
    const keys = Object.keys(left)
    return (
      keys.length === Object.keys(right).length &&
      keys.every(
        (key) => Object.prototype.hasOwnProperty.call(right, key) && sameValue(left[key], right[key])
      )
    )
  }
  return left === right
}

const isMapping = (value: unknown): value is YamlMapping =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

/**
 * The dotted paths of every leaf below `root` (`baseline.rules`, `execution.enabled`), in the
 * order the document states them. An empty mapping is itself a leaf — an empty document has none.
 */
export function leafPaths(root: unknown, prefix = ''): string[] {
  if (!isMapping(root)) return [prefix]
  const keys = Object.keys(root)
  if (keys.length === 0) return prefix ? [prefix] : []
  return keys.flatMap((key) => leafPaths(root[key], prefix ? `${prefix}.${key}` : key))
}

/** `base` with `override` merged over it: mappings merge key by key, anything else replaces. */
export function mergeDocuments(base: unknown, override: unknown): unknown {
  if (!isMapping(override)) return override
  const merged: YamlMapping = isMapping(base) ? { ...base } : {}
  for (const key of Object.keys(override)) merged[key] = mergeDocuments(merged[key], override[key]) as YamlValue
  return merged
}
