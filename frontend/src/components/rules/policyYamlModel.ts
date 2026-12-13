/**
 * The web-editable contract of the three policies: which fields a saved YAML document may
 * change, and what each one accepts.
 *
 * It mirrors `EDITABLE_FIELDS` in `core/policies.py` (a test holds the two together) so the
 * editor can point at a line that will be refused before the user presses save. The server
 * stays the only judge: it validates the same rules again when the document arrives, and its
 * refusal is what the editor shows.
 */
import { sameValue, type YamlMapping } from '../../lib/yamlLite'

export const POLICY_IDS = ['anti_laziness', 'user_preferences', 'hard_gates'] as const
export type PolicyId = (typeof POLICY_IDS)[number]

const KIND_BOOL = 'bool'
const KIND_INT = 'int'
const KIND_TEXT = 'text'
const KIND_TEXT_LIST = 'text_list'
const KIND_PATTERN_LIST = 'pattern_list'
const KIND_THINKING_LIST = 'thinking_list'

export interface EditableField {
  path: string
  kind: string
  minimum?: number
  maximum?: number
  maxLength?: number
}

/** The keys a structured `thinking_framework` entry may carry, all with string values. */
export const THINKING_ENTRY_KEYS: readonly string[] = ['action', 'done_when', 'id', 'when']
/** A form of address, not a paragraph. */
export const ADDRESS_AS_MAX_LENGTH = 64
/** The alert threshold the web may set: below 2 the first repeat would already alert, far above it the alert would come later than anyone waits. */
export const ALERT_ATTEMPT_RANGE: Readonly<[number, number]> = [2, 10]

export const EDITABLE_FIELDS: Record<PolicyId, readonly EditableField[]> = {
  anti_laziness: [
    { path: 'enabled', kind: KIND_BOOL },
    { path: 'baseline.rules', kind: KIND_TEXT_LIST },
    { path: 'execution.rules', kind: KIND_TEXT_LIST },
    { path: 'execution.trigger_keywords', kind: KIND_PATTERN_LIST },
  ],
  user_preferences: [
    { path: 'address_as', kind: KIND_TEXT, maxLength: ADDRESS_AS_MAX_LENGTH },
    { path: 'expression_style', kind: KIND_TEXT_LIST },
    { path: 'thinking_framework', kind: KIND_THINKING_LIST },
    { path: 'non_negotiables', kind: KIND_TEXT_LIST },
  ],
  hard_gates: [
    { path: 'enabled', kind: KIND_BOOL },
    { path: 'retry_breaker.enabled', kind: KIND_BOOL },
    { path: 'retry_breaker.alert_at_attempt', kind: KIND_INT, minimum: ALERT_ATTEMPT_RANGE[0], maximum: ALERT_ATTEMPT_RANGE[1] },
    { path: 'outcome_gate.require_evidence_for_applied_rules', kind: KIND_BOOL },
    { path: 'high_risk_patterns', kind: KIND_PATTERN_LIST },
  ],
}

type Spec = EditableField | { [key: string]: Spec }
interface Tree {
  [key: string]: Spec
}

const isField = (spec: Spec): spec is EditableField => 'kind' in spec

function treeOf(fields: readonly EditableField[]): Tree {
  const root: Tree = {}
  for (const spec of fields) {
    const parts = spec.path.split('.')
    let node: Tree = root
    for (const part of parts.slice(0, -1)) {
      const found: Spec | undefined = node[part]
      node = found && !isField(found) ? found : (node[part] = {})
    }
    node[parts[parts.length - 1]] = spec
  }
  return root
}

export interface DraftIssue {
  /** The dotted path the issue is about (`execution.rules`, `retry_breaker.alert_at_attempt`). */
  path: string
  message: string
}

/**
 * The value's type as the server names it, so a hint reads like the refusal it prevents.
 * A number is read as an integer or a float by its value: `2.0` arrives as `2` and reads as an
 * integer here, where the server tells the two apart.
 */
function typeName(value: unknown): string {
  if (value === null) return 'NoneType'
  if (Array.isArray(value)) return 'list'
  switch (typeof value) {
    case 'boolean':
      return 'bool'
    case 'number':
      return Number.isInteger(value) ? 'int' : 'float'
    case 'string':
      return 'str'
    case 'object':
      return 'dict'
    default:
      return typeof value
  }
}

function checkLeaf(spec: EditableField, value: unknown, at: string): string | null {
  if (spec.kind === KIND_BOOL) {
    return typeof value === 'boolean' ? null : `${at} 必须是布尔值（true / false），收到 ${typeName(value)}`
  }
  if (spec.kind === KIND_INT) {
    if (typeof value !== 'number' || !Number.isInteger(value)) return `${at} 必须是整数，收到 ${typeName(value)}`
    return value >= (spec.minimum ?? -Infinity) && value <= (spec.maximum ?? Infinity)
      ? null
      : `${at} 必须是 ${spec.minimum} 到 ${spec.maximum} 之间的整数，收到 ${value}`
  }
  if (spec.kind === KIND_TEXT) {
    if (typeof value !== 'string') return `${at} 必须是字符串，收到 ${typeName(value)}`
    if (!value.trim()) return `${at} 不能为空`
    return value.trim().length <= (spec.maxLength ?? Infinity)
      ? null
      : `${at} 不能超过 ${spec.maxLength} 个字符，收到 ${value.trim().length} 个`
  }
  if (!Array.isArray(value)) return `${at} 必须是列表，收到 ${typeName(value)}`
  const thinking = spec.kind === KIND_THINKING_LIST
  const allowed = thinking ? `字符串，或只含 ${THINKING_ENTRY_KEYS.join(', ')} 字符串字段的对象` : '字符串'
  for (const [index, item] of value.entries()) {
    if (typeof item === 'string') {
      if (spec.kind === KIND_PATTERN_LIST && !item.trim()) {
        return `${at}[${index}] 不能为空白匹配模式（空串会匹配所有输入）`
      }
      continue
    }
    const record: YamlMapping | null =
      typeof item === 'object' && item !== null && !Array.isArray(item) ? item : null
    const entryOk =
      thinking &&
      record !== null &&
      Object.keys(record).length > 0 &&
      Object.keys(record).every(
        (key) => THINKING_ENTRY_KEYS.includes(key) && typeof record[key] === 'string'
      )
    if (!entryOk) return `${at}[${index}] 必须是${allowed}，收到 ${typeName(item)}`
  }
  return null
}

/**
 * What the server would refuse in a draft, by the same rules and in the same words.
 *
 * `original` is the document in force before the edit. A read-only field may stay in the
 * document as long as it still says what it said there: saving an edited effective document
 * carries those fields along, and the server drops them.
 */
export function validatePolicyDraft(policyId: PolicyId, draft: unknown, original: unknown): DraftIssue[] {
  const issues: DraftIssue[] = []
  const editable = EDITABLE_FIELDS[policyId].map((spec) => spec.path).join(', ')
  const isMapping = (value: unknown): value is YamlMapping =>
    typeof value === 'object' && value !== null && !Array.isArray(value)
  if (!isMapping(draft)) return [{ path: policyId, message: `${policyId} 顶层必须是键值映射（mapping）` }]

  const walk = (tree: Tree, node: YamlMapping, base: unknown, where: string) => {
    for (const key of Object.keys(node)) {
      const value = node[key]
      const at = where ? `${where}.${key}` : key
      const spec: Spec | undefined = tree[key]
      if (key.startsWith('_') || spec === undefined) {
        const prior = isMapping(base) ? base[key] : undefined
        const refusal = key.startsWith('_')
          ? '是内部只读字段，不能写入覆盖文件'
          : prior === undefined
            ? '是未知字段'
            : sameValue(value, prior)
              ? null
              : '是只读字段，只能在策略文件里修改'
        if (refusal) issues.push({ path: at, message: `${at} ${refusal}；${policyId} 网页可改的字段只有：${editable}` })
        continue
      }
      if (isField(spec)) {
        const problem = checkLeaf(spec, value, at)
        if (problem) issues.push({ path: at, message: problem })
        continue
      }
      if (!isMapping(value)) {
        issues.push({ path: at, message: `${at} 必须是对象，收到 ${typeName(value)}` })
        continue
      }
      walk(spec, value, isMapping(base) ? base[key] : undefined, at)
    }
  }
  walk(treeOf(EDITABLE_FIELDS[policyId]), draft, original, policyId)
  return issues
}

/** A path and its parents, longest first (`a.b.c`, `a.b`, `a`). */
function withParents(path: string): string[] {
  return path ? [path, ...withParents(path.includes('.') ? path.slice(0, path.lastIndexOf('.')) : '')] : []
}

/**
 * The line a server refusal points at: the "第 N 行" of a syntax error, or the first line of
 * the field it names — a list item (`execution.rules[2]`) by its own line, then by the line of
 * its key.
 *
 * A refusal names a field as `anti_laziness.execution.rules`; the editor's lines are keyed
 * without the policy (`execution.rules`), and a field the draft no longer shows falls back to
 * the nearest group above it that does. `undefined` when the refusal names neither.
 */
export function refusalLine(message: string, lineOf: Record<string, number>): number | undefined {
  const position = message.match(/第\s*(\d+)\s*行/)
  if (position) return Number(position[1])
  const named = message.match(/[A-Za-z_]\w*(?:\.\w+)*(?:\[\d+\])?/)?.[0] ?? ''
  const bare = named.replace(/\[\d+\]$/, '')
  const stripped = (path: string) => (path.includes('.') ? path.slice(path.indexOf('.') + 1) : '')
  const spellings = bare === named ? [named] : [named, bare]
  for (const path of [...spellings, ...spellings.map(stripped)].flatMap(withParents)) {
    const line = lineOf[path]
    if (line !== undefined) return line
  }
  return undefined
}
