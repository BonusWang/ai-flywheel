/**
 * What a policy will inject into a conversation, rendered in the console.
 *
 * This mirrors `core/policies.py` (`render_anti_laziness_card`, `render_user_preferences_card`)
 * so the editor can show the text while a draft is being typed. The engine stays the only
 * authority on what is really injected: after a save the preview is rebuilt from the document
 * the server returns, never from this rendering of it.
 */
import { leafPaths, mergeDocuments, type YamlMapping } from './yamlLite'

export type AntiLazinessMode = 'baseline' | 'execution'

export interface PolicyPreview {
  title: string
  /** The injected text; empty when the current values inject nothing. */
  text: string
  /** What to say in place of the text when it is empty. */
  empty: string
  /** Read by the engine, but not injected as text. */
  readonly note?: string
}

const BASELINE_TAG = '[反偷懒·基线]'
const EXECUTION_TAG = '[反偷懒·执行]'

const isMapping = (value: unknown): value is YamlMapping =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
const own = (record: YamlMapping, key: string): boolean =>
  Object.prototype.hasOwnProperty.call(record, key)

/**
 * Whether the server treats `value` as set: there an empty list or an empty mapping counts as
 * unset, and a switch left empty (`enabled:`) is off rather than "left to the default".
 */
const pyTruthy = (value: unknown): boolean =>
  value !== null &&
  value !== undefined &&
  value !== false &&
  value !== 0 &&
  value !== '' &&
  !(Array.isArray(value) && value.length === 0) &&
  !(isMapping(value) && Object.keys(value).length === 0)

/** A value spelled the way the server spells it, for a draft that puts a list or a switch where text belongs. */
function pyStr(value: unknown): string {
  if (value === null || value === undefined) return 'None'
  if (value === true) return 'True'
  if (value === false) return 'False'
  if (typeof value === 'string') return value
  if (Array.isArray(value)) return `[${value.map(pyRepr).join(', ')}]`
  if (isMapping(value)) {
    return `{${Object.entries(value).map(([key, part]) => `${pyRepr(key)}: ${pyRepr(part)}`).join(', ')}}`
  }
  return String(value)
}
function pyRepr(value: unknown): string {
  if (typeof value !== 'string') return pyStr(value)
  const quote = value.includes("'") && !value.includes('"') ? '"' : "'"
  const escaped = value
    .replace(/\\/g, '\\\\')
    .replace(/\n/g, '\\n')
    .replace(/\t/g, '\\t')
    .replace(/\r/g, '\\r')
    .replace(new RegExp(quote, 'g'), `\\${quote}`)
  return `${quote}${escaped}${quote}`
}

/** A value a draft hands back to a layer the console cannot see (see `draftDocument`). */
class Fallback {
  constructor(readonly path: string) {}
}
const isFallback = (value: unknown): value is Fallback => value instanceof Fallback
const fallbackNote = (value: Fallback) => `[${value.path} 回退到下层配置，保存后可见]`

/** The non-empty strings of a list; anything else reads as an empty list. */
function stringList(value: unknown): string[] {
  return Array.isArray(value)
    ? value
        .filter((item): item is string => typeof item === 'string' && item.trim() !== '')
        .map((item) => item.trim())
    : []
}

const spelled = (value: unknown) => pyStr(value).trim()
/** A part of a structured entry: an unset part reads as empty, not as the word for "unset". */
const part = (value: unknown) => (pyTruthy(value) ? spelled(value) : '')

function renderThinkingEntry(entry: unknown): string {
  if (!isMapping(entry)) return spelled(entry)
  const head = [part(entry.when), part(entry.action)].filter(Boolean).join('：')
  const done = part(entry.done_when)
  return done ? `${head}（收口：${done}）` : head
}

/** A section's one line, or `''` when it is switched off or says nothing. */
function rulesLine(section: unknown, defaultTag: string): string {
  if (!isMapping(section)) return ''
  const state = isFallback(section.enabled)
    ? section.enabled
    : own(section, 'enabled')
      ? section.enabled
      : true
  if (!isFallback(state) && !pyTruthy(state)) return ''
  const rules = section.rules
  const body = isFallback(rules) ? fallbackNote(rules) : stringList(rules).join('；')
  if (!body) return ''
  const tag = own(section, 'tag') ? pyStr(section.tag) : defaultTag
  return `${tag} ${body}${isFallback(state) ? ` ${fallbackNote(state)}` : ''}`
}

/** The policy's own switch: absent (on), present, or handed back to a lower layer — which adds a note above the text. */
function switchOf(doc: YamlMapping): { on: boolean; head: string } {
  if (isFallback(doc.enabled)) return { on: true, head: `${fallbackNote(doc.enabled)}\n` }
  return { on: pyTruthy(own(doc, 'enabled') ? doc.enabled : true), head: '' }
}

/** `render_anti_laziness_card(mode)`: the baseline, plus the execution rules in execution mode. */
export function renderAntiLazinessCard(doc: unknown, mode: AntiLazinessMode): string {
  if (!isMapping(doc)) return ''
  const { on, head } = switchOf(doc)
  if (!on) return ''
  const lines = [rulesLine(doc.baseline, BASELINE_TAG)]
  if (mode === 'execution') lines.push(rulesLine(doc.execution, EXECUTION_TAG))
  return head + lines.filter(Boolean).join('\n')
}

/** `render_user_preferences_card()`: address, expression, thinking and red lines. */
export function renderUserPreferencesCard(doc: unknown): string {
  if (!isMapping(doc)) return ''
  const { on, head } = switchOf(doc)
  if (!on) return ''
  const parts: string[] = []
  if (isFallback(doc.address_as)) parts.push(`[协作对象] 称呼：${fallbackNote(doc.address_as)}`)
  else if (typeof doc.address_as === 'string' && doc.address_as.trim()) {
    parts.push(`[协作对象] 称呼：${doc.address_as.trim()}`)
  }
  const list = (value: unknown, label: string, render?: (item: unknown) => string) => {
    const lines = isFallback(value)
      ? [fallbackNote(value)]
      : render
        ? (Array.isArray(value) ? value : []).map(render).filter(Boolean)
        : stringList(value)
    if (lines.length) parts.push(`${label} ${lines.join('；')}`)
  }
  list(doc.expression_style, '[表达偏好]')
  list(doc.thinking_framework, '[思考判断]', renderThinkingEntry)
  list(doc.non_negotiables, '[协作红线]')
  return head + parts.join('\n')
}

/** Hard gates are never injected: what they say, as five readings. */
function hardGatesSummary(doc: unknown): string {
  const policy: YamlMapping = isMapping(doc) ? doc : {}
  const breaker: YamlMapping = isMapping(policy.retry_breaker) ? policy.retry_breaker : {}
  const gate: YamlMapping = isMapping(policy.outcome_gate) ? policy.outcome_gate : {}
  return [
    `总开关：${policy.enabled ?? true ? '开' : '关'}`,
    `重试提醒：${
      breaker.enabled ?? true
        ? `同一工具第 ${spelled(breaker.alert_at_attempt) || '—'} 次相同失败起提醒`
        : '已关闭'
    }`,
    `高危操作观察：${Array.isArray(policy.high_risk_patterns) ? policy.high_risk_patterns.length : 0} 条模式`,
    `命令工具范围：${Array.isArray(policy.command_tool_patterns) ? policy.command_tool_patterns.length : 0} 条模式`,
    `回执证据门禁：${
      gate.require_evidence_for_applied_rules ? '已应用的规则必须附检查项与证据' : '未开启'
    }`,
  ].join('\n')
}

export function policyPreview(policyId: string, doc: unknown, mode: AntiLazinessMode): PolicyPreview {
  switch (policyId) {
    case 'anti_laziness':
      return {
        title: mode === 'execution' ? '注入文本 · 执行模式（基线 + 执行）' : '注入文本 · 基线模式（仅基线）',
        text: renderAntiLazinessCard(doc, mode),
        empty: '当前设置下不注入文本：总开关或对应分段已关闭，或规则列表为空。',
        note: '开局按任务二选一注入：未命中触发词走基线模式，命中走执行模式。',
      }
    case 'user_preferences':
      return {
        title: '注入文本 · 个人协作偏好',
        text: renderUserPreferencesCard(doc),
        empty: '当前设置下不注入文本：总开关已关闭，或四个维度都为空。',
      }
    default:
      return {
        title: '不注入提示词 · 执行时直接读取',
        text: hardGatesSummary(doc),
        empty: '没有可读的硬门禁设置。',
        note: '由 Hook、回执校验与复盘建议直接读取，不进入提示词。',
      }
  }
}

const stepsOf = (path: string) => path.match(/[^.[\]]+/g) ?? []

function hasLeaf(root: unknown, path: string): boolean {
  let node: unknown = root
  for (const step of stepsOf(path)) {
    if (!isMapping(node) || !own(node, step)) return false
    node = node[step]
  }
  return true
}

function withLeaf(root: unknown, path: string, value: unknown): unknown {
  const [head, ...tail] = stepsOf(path)
  if (head === undefined || !isMapping(root)) return root
  return tail.length === 0
    ? { ...root, [head]: value }
    : { ...root, [head]: withLeaf(root[head], tail.join('.'), value) }
}

/**
 * The document a draft will produce.
 *
 * The draft is merged over the document in force. With a stored override that parses, the
 * draft is a sparse override and a leaf the stored one held but the draft no longer has falls
 * back to a layer the console never sees: its place is marked, and `fallbackPaths` names those
 * leaves so the editor can say that the final text is the one after saving.
 */
export function draftDocument(
  effective: YamlMapping | null,
  stored: YamlMapping | null,
  draft: YamlMapping | null
): { doc: YamlMapping | null; fallbackPaths: string[] } {
  if (!draft) return { doc: null, fallbackPaths: [] }
  if (!stored) return { doc: mergeDocuments(effective, draft) as YamlMapping | null, fallbackPaths: [] }
  const fallbackPaths = leafPaths(stored).filter((path) => !hasLeaf(draft, path))
  const base = fallbackPaths.reduce(
    (node, path) => withLeaf(node, path, new Fallback(path)),
    effective as unknown
  )
  return { doc: mergeDocuments(base, draft) as YamlMapping, fallbackPaths }
}
