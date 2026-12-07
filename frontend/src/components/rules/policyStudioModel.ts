import type {
  AntiLazinessPolicy,
  HardGatesPolicy,
  PolicyDocBase,
  PolicyPatch,
  PolicySet,
  PolicySource,
  ThinkingFrameworkEntry,
  UserPreferencesPolicy,
} from '../../types'
import { labelOf, POLICY_FIELD_LABELS, POLICY_SOURCE_LABELS } from '../../lib/labels'

/**
 * The pure half of the policy studio: reading policy documents into an editable
 * draft, telling a real change from a cosmetic one, building the sparse patch to
 * send, and rendering the injected text.
 *
 * Nothing here touches the DOM or the network. The rendering functions mirror
 * `PolicyEngine.render_anti_laziness_card` / `render_user_preferences_card` and
 * `retry_alert_threshold` in `core/policies.py` / `core/hooks.py` line for line,
 * so the preview is the text the model receives, not an approximation of it.
 */

export const STUDIO_POLICY_IDS = ['anti_laziness', 'user_preferences', 'hard_gates'] as const
export type StudioPolicyId = (typeof STUDIO_POLICY_IDS)[number]

/** What each policy is called in the studio; the ids stay in requests and audits. */
export const STUDIO_POLICY_NAMES: Record<StudioPolicyId, string> = {
  anti_laziness: '行为契约',
  user_preferences: '协作方式',
  hard_gates: '运行护栏',
}

export interface AntiLazinessDraft {
  enabled: boolean
  baselineRules: string[]
  executionRules: string[]
  triggerKeywords: string[]
}

/**
 * A structured `thinking_framework` entry as the document holds it, beside the sentence
 * it renders to. The row is untouched while its text still equals `text`.
 */
export interface ThinkingSource {
  /** The entry exactly as stored, so it can be sent back without losing its shape. */
  raw: Record<string, unknown>
  /** `renderThinkingEntry(raw)`. */
  text: string
}

export interface UserPreferencesDraft {
  addressAs: string
  expressionStyle: string[]
  thinkingFramework: string[]
  /** One per `thinkingFramework` row, in the same order; `null` for a row that came in as plain text. */
  thinkingSources: Array<ThinkingSource | null>
  nonNegotiables: string[]
}

export interface HardGatesDraft {
  enabled: boolean
  retryEnabled: boolean
  alertAtAttempt: number
  requireRuleEvidence: boolean
  highRiskPatterns: string[]
}

export interface StudioDraft {
  anti_laziness: AntiLazinessDraft
  user_preferences: UserPreferencesDraft
  hard_gates: HardGatesDraft
  /** The same slices again, addressable by policy id. */
  [policyId: string]: StudioSlice
}

export type StudioSlice = AntiLazinessDraft | UserPreferencesDraft | HardGatesDraft

/** Change a few fields of one policy's slice of the draft. */
export type PolicyDraftUpdater = <K extends StudioPolicyId>(
  id: K,
  partial: Partial<StudioDraft[K]>
) => void

export type AntiLazinessMode = 'baseline' | 'execution'

export interface PreviewSegment {
  tag: string
  body: string
  tone: 'accent' | 'ink' | 'hot'
}

export interface PolicyPlan {
  id: StudioPolicyId
  name: string
  patch: PolicyPatch
}

export const DEFAULT_RETRY_ALERT_AT = 3

/** The stepper's working range — matches backend `[2, 10]` contract. */
export const ALERT_ATTEMPT_RANGE: Readonly<[number, number]> = [2, 10]

/* ------------------------------------------------------------------ reading */

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

/** `x.get("enabled", True)` followed by a truth test, as the engine reads every switch. */
export function switchedOn(value: unknown): boolean {
  return value === undefined ? true : Boolean(value)
}

/** Every string item exactly as stored, so an untouched list round-trips byte for byte. */
function rawStringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

/** The string items of a list field the studio only displays (read-only name lists). */
export function storedStrings(value: unknown): string[] {
  return rawStringList(value)
}

/** The backend's `_string_list`: only non-blank strings, trimmed. */
function cleanStringList(value: readonly string[]): string[] {
  return value.filter((item) => typeof item === 'string' && item.trim() !== '').map((item) => item.trim())
}

/** The thinking rows as the server would store them, each still beside the structure it came from. */
function cleanThinking(
  rows: readonly string[],
  sources: ReadonlyArray<ThinkingSource | null> | undefined,
): Pick<UserPreferencesDraft, 'thinkingFramework' | 'thinkingSources'> {
  const thinkingFramework: string[] = []
  const thinkingSources: Array<ThinkingSource | null> = []
  rows.forEach((row, index) => {
    if (typeof row !== 'string' || row.trim() === '') return
    thinkingFramework.push(row.trim())
    thinkingSources.push(sources?.[index] ?? null)
  })
  return { thinkingFramework, thinkingSources }
}

function sameList(left: readonly string[], right: readonly string[]): boolean {
  return left.length === right.length && left.every((item, index) => item === right[index])
}

/** `int(value)` as Python reads it; throws where Python would. */
function pythonInt(value: unknown): number {
  if (typeof value === 'boolean') return value ? 1 : 0
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new Error('not a finite number')
    return Math.trunc(value)
  }
  if (typeof value === 'string' && /^[+-]?\d+$/.test(value.trim())) return Number(value.trim())
  throw new Error('not an integer')
}

/** `core/hooks.py::retry_alert_threshold`: `alert_at_attempt` is the one authority. */
export function retryAlertThreshold(breaker: unknown): number {
  try {
    const config = record(breaker)
    let raw: unknown = config.alert_at_attempt
    if (raw === null || raw === undefined) {
      const legacy = config.max_same_cause_retries
      raw = legacy === null || legacy === undefined ? DEFAULT_RETRY_ALERT_AT : pythonInt(legacy) + 1
    }
    return Math.max(1, pythonInt(raw))
  } catch {
    // A threshold that cannot be read must never silence the alert: fall back to the default.
    return DEFAULT_RETRY_ALERT_AT
  }
}

/** `core/policies.py::_render_thinking_entry`: a structured entry as one readable sentence. */
export function renderThinkingEntry(entry: string | ThinkingFrameworkEntry): string {
  if (typeof entry === 'string') return entry.trim()
  if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) return String(entry).trim()
  const part = (value: unknown): string => (value ? String(value).trim() : '')
  const text = [part(entry.when), part(entry.action)].filter(Boolean).join('：')
  const done = part(entry.done_when)
  return done ? `${text}（收口：${done}）` : text
}

export function antiLazinessDraftOf(policy: AntiLazinessPolicy | undefined): AntiLazinessDraft {
  const baseline = record(policy?.baseline)
  const execution = record(policy?.execution)
  return {
    enabled: switchedOn(policy?.enabled),
    baselineRules: rawStringList(baseline.rules),
    executionRules: rawStringList(execution.rules),
    triggerKeywords: rawStringList(execution.trigger_keywords),
  }
}

/** A structured entry keeps its shape beside the sentence it is edited as; anything else has none. */
function thinkingSourceOf(entry: string | ThinkingFrameworkEntry): ThinkingSource | null {
  if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) return null
  return { raw: entry as Record<string, unknown>, text: renderThinkingEntry(entry) }
}

export function userPreferencesDraftOf(policy: UserPreferencesPolicy | undefined): UserPreferencesDraft {
  const thinking: Array<string | ThinkingFrameworkEntry> = Array.isArray(policy?.thinking_framework)
    ? policy.thinking_framework
    : []
  return {
    addressAs: typeof policy?.address_as === 'string' ? policy.address_as : '',
    expressionStyle: rawStringList(policy?.expression_style),
    // A structured entry is edited as the sentence it renders to, and saved back as that
    // sentence only once it is actually rewritten: its structure waits in `thinkingSources`.
    thinkingFramework: thinking.map(renderThinkingEntry),
    thinkingSources: thinking.map(thinkingSourceOf),
    nonNegotiables: rawStringList(policy?.non_negotiables),
  }
}

export function hardGatesDraftOf(policy: HardGatesPolicy | undefined): HardGatesDraft {
  const breaker = record(policy?.retry_breaker)
  const gate = record(policy?.outcome_gate)
  return {
    enabled: switchedOn(policy?.enabled),
    retryEnabled: switchedOn(breaker.enabled),
    alertAtAttempt: retryAlertThreshold(breaker),
    requireRuleEvidence: switchedOn(gate.require_evidence_for_applied_rules),
    highRiskPatterns: rawStringList(policy?.high_risk_patterns),
  }
}

/** Two slices hold the same content; cosmetic differences are not content. */
export function sameSlice(left: StudioSlice, right: StudioSlice): boolean {
  return JSON.stringify(left) === JSON.stringify(right)
}

export function emptyDraft(): StudioDraft {
  return {
    anti_laziness: { enabled: true, baselineRules: [], executionRules: [], triggerKeywords: [] },
    user_preferences: {
      addressAs: '',
      expressionStyle: [],
      thinkingFramework: [],
      thinkingSources: [],
      nonNegotiables: [],
    },
    hard_gates: {
      enabled: true,
      retryEnabled: true,
      alertAtAttempt: DEFAULT_RETRY_ALERT_AT,
      requireRuleEvidence: true,
      highRiskPatterns: [],
    },
  }
}

/** One policy's editable fields, read from its document. */
export function sliceOfDocument(id: StudioPolicyId, doc: PolicyDocBase | undefined): StudioSlice {
  switch (id) {
    case 'anti_laziness':
      return antiLazinessDraftOf(doc)
    case 'user_preferences':
      return userPreferencesDraftOf(doc)
    case 'hard_gates':
      return hardGatesDraftOf(doc)
  }
}

export function draftFrom(policies: PolicySet): StudioDraft {
  return {
    anti_laziness: antiLazinessDraftOf(policies.anti_laziness),
    user_preferences: userPreferencesDraftOf(policies.user_preferences),
    hard_gates: hardGatesDraftOf(policies.hard_gates),
  }
}

/** The form as the server would store it: trimmed, without blank rows. */
export function normalizeDraft(draft: StudioDraft): StudioDraft {
  return {
    anti_laziness: {
      enabled: draft.anti_laziness.enabled,
      baselineRules: cleanStringList(draft.anti_laziness.baselineRules),
      executionRules: cleanStringList(draft.anti_laziness.executionRules),
      triggerKeywords: cleanStringList(draft.anti_laziness.triggerKeywords),
    },
    user_preferences: {
      addressAs: draft.user_preferences.addressAs.trim(),
      expressionStyle: cleanStringList(draft.user_preferences.expressionStyle),
      ...cleanThinking(draft.user_preferences.thinkingFramework, draft.user_preferences.thinkingSources),
      nonNegotiables: cleanStringList(draft.user_preferences.nonNegotiables),
    },
    hard_gates: {
      enabled: draft.hard_gates.enabled,
      retryEnabled: draft.hard_gates.retryEnabled,
      alertAtAttempt: draft.hard_gates.alertAtAttempt,
      requireRuleEvidence: draft.hard_gates.requireRuleEvidence,
      highRiskPatterns: cleanStringList(draft.hard_gates.highRiskPatterns),
    },
  }
}

/* -------------------------------------------------------------------- patch */

function antiLazinessPatch(next: AntiLazinessDraft, prev: AntiLazinessDraft): PolicyPatch {
  const patch: PolicyPatch = {}
  if (next.enabled !== prev.enabled) patch.enabled = next.enabled
  if (!sameList(next.baselineRules, prev.baselineRules)) {
    patch.baseline = { rules: next.baselineRules }
  }
  const execution: PolicyPatch = {}
  if (!sameList(next.executionRules, prev.executionRules)) execution.rules = next.executionRules
  if (!sameList(next.triggerKeywords, prev.triggerKeywords)) {
    execution.trigger_keywords = next.triggerKeywords
  }
  if (Object.keys(execution).length > 0) patch.execution = execution
  return patch
}

/** The keys a structured `thinking_framework` entry may carry, as the server's contract lists them. */
const THINKING_ENTRY_KEYS = ['id', 'when', 'action', 'done_when']

/**
 * One row of `thinking_framework` as it goes back to the server. A row nobody rewrote goes
 * back as the object it came in as, so editing or moving one row never flattens the others
 * into plain sentences. The server takes an object only when its keys are these four with
 * string values; a row that does not fit is sent as the sentence it renders to.
 */
function storedThinkingEntry(text: string, source: ThinkingSource | null): string | Record<string, unknown> {
  if (!source || source.text.trim() !== text) return text
  const keys = Object.keys(source.raw)
  const fits =
    keys.length > 0 &&
    keys.every((key) => THINKING_ENTRY_KEYS.includes(key) && typeof source.raw[key] === 'string')
  return fits ? source.raw : text
}

function serializedThinking(draft: UserPreferencesDraft): Array<string | Record<string, unknown>> {
  return draft.thinkingFramework.map((text, index) =>
    storedThinkingEntry(text, draft.thinkingSources[index] ?? null)
  )
}

function sameSerializedEntry(
  left: string | Record<string, unknown>,
  right: string | Record<string, unknown>
): boolean {
  if (typeof left === 'string' || typeof right === 'string') return left === right
  const lKeys = Object.keys(left).sort()
  const rKeys = Object.keys(right).sort()
  if (lKeys.length !== rKeys.length) return false
  return lKeys.every((key, idx) => key === rKeys[idx] && left[key] === right[key])
}

function sameThinkingList(next: UserPreferencesDraft, prev: UserPreferencesDraft): boolean {
  const a = serializedThinking(next)
  const b = serializedThinking(prev)
  return a.length === b.length && a.every((entry, index) => sameSerializedEntry(entry, b[index]))
}

/**
 * Rebase in-flight edits onto a fresh server response field by field:
 * only fields actually changed after `started` are kept from `current`, while
 * every untouched field adopts the server's `stored` baseline (e.g. concurrent
 * edits saved from another tab/client).
 */
export function mergeInFlightSlice<K extends StudioPolicyId>(
  id: K,
  stored: StudioDraft[K],
  started: StudioDraft[K],
  current: StudioDraft[K]
): StudioDraft[K] {
  if (id === 'anti_laziness') {
    const s = stored as AntiLazinessDraft
    const b = started as AntiLazinessDraft
    const c = current as AntiLazinessDraft
    return {
      enabled: c.enabled !== b.enabled ? c.enabled : s.enabled,
      baselineRules: !sameList(c.baselineRules, b.baselineRules) ? c.baselineRules : s.baselineRules,
      executionRules: !sameList(c.executionRules, b.executionRules) ? c.executionRules : s.executionRules,
      triggerKeywords: !sameList(c.triggerKeywords, b.triggerKeywords) ? c.triggerKeywords : s.triggerKeywords,
    } as StudioDraft[K]
  }
  if (id === 'user_preferences') {
    const s = stored as UserPreferencesDraft
    const b = started as UserPreferencesDraft
    const c = current as UserPreferencesDraft
    const thinkingChanged = !sameList(c.thinkingFramework, b.thinkingFramework) || !sameThinkingList(c, b)
    return {
      addressAs: c.addressAs !== b.addressAs ? c.addressAs : s.addressAs,
      expressionStyle: !sameList(c.expressionStyle, b.expressionStyle) ? c.expressionStyle : s.expressionStyle,
      thinkingFramework: thinkingChanged ? c.thinkingFramework : s.thinkingFramework,
      thinkingSources: thinkingChanged ? c.thinkingSources : s.thinkingSources,
      nonNegotiables: !sameList(c.nonNegotiables, b.nonNegotiables) ? c.nonNegotiables : s.nonNegotiables,
    } as StudioDraft[K]
  }
  const s = stored as HardGatesDraft
  const b = started as HardGatesDraft
  const c = current as HardGatesDraft
  return {
    enabled: c.enabled !== b.enabled ? c.enabled : s.enabled,
    retryEnabled: c.retryEnabled !== b.retryEnabled ? c.retryEnabled : s.retryEnabled,
    alertAtAttempt: c.alertAtAttempt !== b.alertAtAttempt ? c.alertAtAttempt : s.alertAtAttempt,
    requireRuleEvidence:
      c.requireRuleEvidence !== b.requireRuleEvidence ? c.requireRuleEvidence : s.requireRuleEvidence,
    highRiskPatterns: !sameList(c.highRiskPatterns, b.highRiskPatterns)
      ? c.highRiskPatterns
      : s.highRiskPatterns,
  } as StudioDraft[K]
}

function userPreferencesPatch(next: UserPreferencesDraft, prev: UserPreferencesDraft): PolicyPatch {
  const patch: PolicyPatch = {}
  if (next.addressAs !== prev.addressAs) patch.address_as = next.addressAs
  if (!sameList(next.expressionStyle, prev.expressionStyle)) {
    patch.expression_style = next.expressionStyle
  }
  if (!sameThinkingList(next, prev)) {
    patch.thinking_framework = serializedThinking(next)
  }
  if (!sameList(next.nonNegotiables, prev.nonNegotiables)) patch.non_negotiables = next.nonNegotiables
  return patch
}

function hardGatesPatch(next: HardGatesDraft, prev: HardGatesDraft): PolicyPatch {
  const patch: PolicyPatch = {}
  if (next.enabled !== prev.enabled) patch.enabled = next.enabled
  const breaker: PolicyPatch = {}
  if (next.retryEnabled !== prev.retryEnabled) breaker.enabled = next.retryEnabled
  if (next.alertAtAttempt !== prev.alertAtAttempt) breaker.alert_at_attempt = next.alertAtAttempt
  if (Object.keys(breaker).length > 0) patch.retry_breaker = breaker
  if (next.requireRuleEvidence !== prev.requireRuleEvidence) {
    patch.outcome_gate = { require_evidence_for_applied_rules: next.requireRuleEvidence }
  }
  if (!sameList(next.highRiskPatterns, prev.highRiskPatterns)) patch.high_risk_patterns = next.highRiskPatterns
  return patch
}

/**
 * One sparse patch per policy that really changed, and nothing for the others:
 * editing the form of address sends `{"address_as": ...}` alone, so every other
 * field keeps following the YAML layers below the web layer.
 *
 * A blank row or a trailing space is not a change, so it is neither sent nor held
 * against the user as "unsaved".
 */
export function buildPlan(draft: StudioDraft, saved: StudioDraft): PolicyPlan[] {
  const next = normalizeDraft(draft)
  const prev = normalizeDraft(saved)
  const plans: PolicyPlan[] = []
  for (const id of STUDIO_POLICY_IDS) {
    let patch: PolicyPatch
    switch (id) {
      case 'anti_laziness':
        patch = antiLazinessPatch(next.anti_laziness, prev.anti_laziness)
        break
      case 'user_preferences':
        patch = userPreferencesPatch(next.user_preferences, prev.user_preferences)
        break
      case 'hard_gates':
        patch = hardGatesPatch(next.hard_gates, prev.hard_gates)
        break
    }
    if (Object.keys(patch).length > 0) plans.push({ id, name: STUDIO_POLICY_NAMES[id], patch })
  }
  return plans
}

/* ------------------------------------------------------------------ source */

export function policySource(doc: PolicyDocBase | undefined): PolicySource {
  const source = doc?._source
  return source === 'profile_override' || source === 'ui_override' ? source : 'default'
}

export function policySourceLabel(doc: PolicyDocBase | undefined): string {
  return labelOf(POLICY_SOURCE_LABELS, policySource(doc), '系统默认')
}

/**
 * Whether a web override is stored for this policy. The stored row decides, not the layer
 * in force: a row whose values happen to equal the YAML today is stored all the same, and
 * takes effect again the moment the YAML moves — so only clearing it ends the override.
 */
export function isWebOverridden(doc: PolicyDocBase | undefined): boolean {
  return doc?._has_ui_override === true || doc?._source === 'ui_override'
}

/** The top-level fields the web layer still decides, named for people. */
export function overrideFieldLabels(doc: PolicyDocBase | undefined): string[] {
  return (doc?._override_fields ?? []).map((field) => POLICY_FIELD_LABELS[field] ?? field)
}

/** What the web layer holds for one top-level field of a policy. */
export type FieldOverride = 'none' | 'stored' | 'effective'

/**
 * `effective`: the field's value in force differs from the YAML layers below, so the web
 * layer is deciding it. `stored`: the stored override holds the field but its value equals
 * the YAML today, so it will decide again as soon as the YAML moves.
 */
export function fieldOverride(doc: PolicyDocBase | undefined, field: string): FieldOverride {
  if ((doc?._override_fields ?? []).includes(field)) return 'effective'
  if ((doc?._ui_override_fields ?? []).includes(field)) return 'stored'
  return 'none'
}

/** The mark shown beside a section whose content the web layer holds. */
export const WEB_OVERRIDE_LABEL = '网页自定义'

/** What that mark says when it is pointed at. */
export function fieldOverrideHint(state: FieldOverride, subject = '这一栏', block = false): string {
  const parts = block ? '展开可逐项查看。' : ''
  return state === 'stored'
    ? `${subject}存有网页自定义，当前取值与配置基线相同；配置文件改动后网页的取值会重新生效。${parts}「恢复配置基线」可清除。`
    : `${subject}的取值来自网页自定义，覆盖了配置基线。${parts}「恢复配置基线」可清除。`
}

/* ----------------------------------------------------------------- preview */

export interface PreviewCard {
  segments: PreviewSegment[]
  /** Exactly what the engine injects for this mode: every segment on its own line. */
  text: string
}

/** The draft laid back over the read-only parts of the policy, in document shape. */
export function draftAsPolicies(
  draft: StudioDraft,
  base: PolicySet
): { anti_laziness: AntiLazinessPolicy; user_preferences: UserPreferencesPolicy } {
  return {
    anti_laziness: {
      ...base.anti_laziness,
      enabled: draft.anti_laziness.enabled,
      baseline: { ...base.anti_laziness?.baseline, rules: draft.anti_laziness.baselineRules },
      execution: {
        ...base.anti_laziness?.execution,
        rules: draft.anti_laziness.executionRules,
        trigger_keywords: draft.anti_laziness.triggerKeywords,
      },
    },
    user_preferences: {
      ...base.user_preferences,
      address_as: draft.user_preferences.addressAs,
      expression_style: draft.user_preferences.expressionStyle,
      thinking_framework: draft.user_preferences.thinkingFramework,
      non_negotiables: draft.user_preferences.nonNegotiables,
    },
  }
}

function ruleSegment(tag: unknown, defaultTag: string, rules: unknown, tone: PreviewSegment['tone']): PreviewSegment | null {
  const body = cleanStringList(rawStringList(rules)).join('；')
  if (!body) return null
  return { tag: String(tag === undefined ? defaultTag : tag), body, tone }
}

/** `render_anti_laziness_card`: the baseline rule line, plus the execution one in execution mode. */
export function antiLazinessCard(policy: AntiLazinessPolicy | undefined, mode: AntiLazinessMode): PreviewCard {
  const segments: PreviewSegment[] = []
  if (switchedOn(policy?.enabled)) {
    const baseline = record(policy?.baseline)
    if (switchedOn(baseline.enabled)) {
      const segment = ruleSegment(baseline.tag, '[反偷懒·基线]', baseline.rules, 'accent')
      if (segment) segments.push(segment)
    }
    if (mode === 'execution') {
      const execution = record(policy?.execution)
      if (switchedOn(execution.enabled)) {
        const segment = ruleSegment(execution.tag, '[反偷懒·执行]', execution.rules, 'ink')
        if (segment) segments.push(segment)
      }
    }
  }
  return { segments, text: segments.map((s) => `${s.tag} ${s.body}`).join('\n') }
}

/** `render_user_preferences_card`: address, expression, thinking, red lines, in that order. */
export function userPreferencesCard(policy: UserPreferencesPolicy | undefined): PreviewCard {
  const segments: PreviewSegment[] = []
  if (switchedOn(policy?.enabled)) {
    const address = policy?.address_as
    if (typeof address === 'string' && address.trim()) {
      segments.push({ tag: '[协作对象]', body: `称呼：${address.trim()}`, tone: 'ink' })
    }
    const styles = cleanStringList(rawStringList(policy?.expression_style))
    if (styles.length > 0) segments.push({ tag: '[表达偏好]', body: styles.join('；'), tone: 'ink' })
    const thinking: Array<string | ThinkingFrameworkEntry> = Array.isArray(policy?.thinking_framework)
      ? policy.thinking_framework
      : []
    const lines = thinking.map(renderThinkingEntry).filter(Boolean)
    if (lines.length > 0) segments.push({ tag: '[思考判断]', body: lines.join('；'), tone: 'ink' })
    const redlines = cleanStringList(rawStringList(policy?.non_negotiables))
    if (redlines.length > 0) segments.push({ tag: '[协作红线]', body: redlines.join('；'), tone: 'hot' })
  }
  return { segments, text: segments.map((s) => `${s.tag} ${s.body}`).join('\n') }
}

/** The whole injection for one mode: the anti-laziness card, then the preferences card. */
export function buildPreview(draft: StudioDraft, base: PolicySet, mode: AntiLazinessMode): PreviewCard {
  const docs = draftAsPolicies(normalizeDraft(draft), base)
  const behavior = antiLazinessCard(docs.anti_laziness, mode)
  const prefs = userPreferencesCard(docs.user_preferences)
  const segments = [...behavior.segments, ...prefs.segments]
  return { segments, text: [behavior.text, prefs.text].filter(Boolean).join('\n') }
}

/** Characters a reader would count, newlines excluded. */
export function countCharacters(text: string): number {
  return Array.from(text.replace(/\n/g, '')).length
}

/* --------------------------------------------------------------- summaries */

/** Rows that carry text; a blank row someone just added is not one of them. */
export function filledCount(list: readonly string[]): number {
  return cleanStringList(list).length
}

export interface GuardrailFact {
  text: string
  /** The setting is switched off, directly or through the master switch. */
  off: boolean
}

/** The one-line state of the guardrails, each item saying whether it is in force. */
export function guardrailFacts(draft: StudioDraft): GuardrailFact[] {
  const gates = draft.hard_gates
  const masterOn = gates.enabled
  return [
    { text: `触发词 ${filledCount(draft.anti_laziness.triggerKeywords)} 个`, off: false },
    {
      text: masterOn && gates.retryEnabled ? `重复提醒第 ${gates.alertAtAttempt} 次` : '重复提醒已关',
      off: !(masterOn && gates.retryEnabled),
    },
    {
      text: masterOn ? `高危观察 ${filledCount(gates.highRiskPatterns)} 项` : '高危观察已关',
      off: !masterOn,
    },
    {
      text: masterOn && gates.requireRuleEvidence ? '规则证据门禁已开' : '规则证据门禁已关',
      off: !(masterOn && gates.requireRuleEvidence),
    },
  ]
}
