import React, { useEffect, useMemo, useRef, useState } from 'react'
import { PanelRightClose, PanelRightOpen, RotateCcw, Save, WrapText } from 'lucide-react'
import { api } from '../../api'
import { errorMessage, requestFailureMessage } from '../../lib/errors'
import { POLICY_SOURCE_LABELS } from '../../lib/labels'
import type { PolicyId, PolicyItem, PolicyPreviewResponse, PolicySet } from '../../types'
import { SegmentedControl, tabId, tabPanelId } from '../PageLayout'
import { ConfirmButton } from '../ui/ConfirmButton'
import { useToast } from '../ui/Toast'
import { PolicyPreviewPane, type AntiLazinessMode } from './PolicyPreviewPane'
import { YamlEditor, type LineMark, type YamlEditorHandle } from './YamlEditor'

const POLICY_IDS: readonly PolicyId[] = ['anti_laziness', 'user_preferences', 'hard_gates']
const TAB_ORDER: readonly PolicyId[] = ['anti_laziness', 'hard_gates', 'user_preferences']
const POLICY_NAMES: Record<PolicyId, string> = {
  anti_laziness: '反偷懒',
  hard_gates: '硬门禁',
  user_preferences: '协作偏好',
}
const COMPACT_SOURCE_LABELS: Record<string, string> = {
  default: '默认',
  profile_override: '个人配置覆盖',
  ui_override: '网页覆盖',
}
const SOURCE_DOT_CLASS: Record<string, string> = {
  default: 'bg-ink-4/70',
  profile_override: 'bg-amber',
  ui_override: 'bg-accent',
}
const SOURCE_TEXT_CLASS: Record<string, string> = {
  default: 'text-ink-3',
  profile_override: 'text-amber-ink',
  ui_override: 'text-accent-ink',
}
const ISSUE_LIST_ID = 'policy-yaml-issues'
const PREVIEW_DEBOUNCE_MS = 200
const POLICY_TABS_ID = 'policy-yaml-tabs'

interface Text {
  /** What the server holds. */
  loaded: string
  /** What the editor shows. */
  draft: string
}

/** A draft with unsaved changes, kept across mounts so that leaving the page does not lose it. */
const unsaved: Partial<Record<PolicyId, Text>> = {}

const initialText = (item: PolicyItem | undefined): string =>
  item ? item.override_yaml || item.effective_yaml : ''

interface KeyStackFrame {
  indent: number
  key: string
}

interface ParsedYamlStructure {
  lineMarks: Record<number, LineMark>
  pathToLine: Map<string, number>
}

/** Extract a leading YAML mapping key name and remainder from a trimmed line fragment. */
function extractMappingEntry(fragment: string): { key: string; rest: string } | null {
  if (!fragment) return null
  const first = fragment[0]
  if (first === '"' || first === "'") {
    let i = 1
    while (i < fragment.length) {
      if (first === '"' && fragment[i] === '\\') {
        i += 2
        continue
      }
      if (first === "'" && fragment[i] === "'" && fragment[i + 1] === "'") {
        i += 2
        continue
      }
      if (fragment[i] === first) break
      i += 1
    }
    if (i >= fragment.length) return null
    let colon = i + 1
    while (colon < fragment.length && (fragment[colon] === ' ' || fragment[colon] === '\t')) {
      colon += 1
    }
    if (
      fragment[colon] === ':' &&
      (colon + 1 === fragment.length || fragment[colon + 1] === ' ' || fragment[colon + 1] === '\t')
    ) {
      return {
        key: fragment.slice(1, i),
        rest: fragment.slice(colon + 1).trim(),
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
    first === '!'
  ) {
    return null
  }
  for (let i = 0; i < fragment.length; i++) {
    const ch = fragment[i]
    if (ch === '#' && i > 0 && (fragment[i - 1] === ' ' || fragment[i - 1] === '\t')) {
      return null
    }
    if (
      ch === ':' &&
      (i + 1 === fragment.length || fragment[i + 1] === ' ' || fragment[i + 1] === '\t')
    ) {
      const key = fragment.slice(0, i).trim()
      if (!key) return null
      return { key, rest: fragment.slice(i + 1).trim() }
    }
  }
  return null
}

function isEditablePath(dottedPath: string, editableFields: readonly string[]): boolean {
  if (!dottedPath) return false
  for (const field of editableFields) {
    if (dottedPath === field || dottedPath.startsWith(`${field}.`)) {
      return true
    }
  }
  return false
}

/**
 * Walk YAML lines with an indentation-based key stack to mark editable vs readonly lines
 * and index dotted paths for accurate issue line jumping.
 * Handles both 2-space-indented lists and PyYAML zero-indent sequences cleanly.
 */
function analyzeYamlLines(draft: string, editableFields: readonly string[]): ParsedYamlStructure {
  const lineMarks: Record<number, LineMark> = {}
  const pathToLine = new Map<string, number>()
  const stack: KeyStackFrame[] = []
  let blockScalarIndent: number | null = null

  const lines = draft.split('\n')
  for (let i = 0; i < lines.length; i++) {
    const lineNum = i + 1
    const raw = lines[i]
    let indent = 0
    while (indent < raw.length && raw[indent] === ' ') indent += 1
    const trimmed = raw.slice(indent)

    if (!trimmed || trimmed.startsWith('#') || /^(?:---|\.\.\.)(?:\s|$)/.test(trimmed)) {
      continue
    }

    if (blockScalarIndent !== null) {
      if (indent > blockScalarIndent) {
        const currentPath = stack.map((f) => f.key).join('.')
        lineMarks[lineNum] = isEditablePath(currentPath, editableFields) ? 'editable' : 'readonly'
        continue
      }
      blockScalarIndent = null
    }

    const isListItem = trimmed === '-' || (trimmed[0] === '-' && (trimmed[1] === ' ' || trimmed[1] === '\t'))
    if (isListItem) {
      // Keep a parent mapping key at the same indent (PyYAML `safe_dump` zero-indent sequences).
      while (stack.length > 0 && stack[stack.length - 1].indent > indent) {
        stack.pop()
      }
      const afterDash = trimmed.slice(1)
      let extraSpaces = 0
      while (extraSpaces < afterDash.length && afterDash[extraSpaces] === ' ') extraSpaces += 1
      const itemContent = afterDash.slice(extraSpaces)
      const itemEntry = extractMappingEntry(itemContent)
      if (itemEntry) {
        stack.push({ indent: indent + 1 + extraSpaces, key: itemEntry.key })
        if (/^[|>][+-]?\d*(?:\s+#.*)?$/.test(itemEntry.rest)) {
          blockScalarIndent = indent
        }
      } else if (/^[|>][+-]?\d*(?:\s+#.*)?$/.test(itemContent.trim())) {
        blockScalarIndent = indent
      }
      const currentPath = stack.map((f) => f.key).join('.')
      if (currentPath && !pathToLine.has(currentPath)) {
        pathToLine.set(currentPath, lineNum)
      }
      lineMarks[lineNum] = isEditablePath(currentPath, editableFields) ? 'editable' : 'readonly'
      continue
    }

    const entry = extractMappingEntry(trimmed)
    if (entry) {
      while (stack.length > 0 && stack[stack.length - 1].indent >= indent) {
        stack.pop()
      }
      stack.push({ indent, key: entry.key })
      const currentPath = stack.map((f) => f.key).join('.')
      if (currentPath && !pathToLine.has(currentPath)) {
        pathToLine.set(currentPath, lineNum)
      }
      lineMarks[lineNum] = isEditablePath(currentPath, editableFields) ? 'editable' : 'readonly'
      if (/^[|>][+-]?\d*(?:\s+#.*)?$/.test(entry.rest)) {
        blockScalarIndent = indent
      }
      continue
    }

    // Continuation line of a wrapped plain scalar or unparsed line
    while (stack.length > 0 && stack[stack.length - 1].indent >= indent) {
      stack.pop()
    }
    const currentPath = stack.map((f) => f.key).join('.')
    lineMarks[lineNum] = isEditablePath(currentPath, editableFields) ? 'editable' : 'readonly'
  }

  return { lineMarks, pathToLine }
}

/**
 * Best-effort 1-based line lookup for a backend validation/syntax message:
 * checks explicit `第 N 行` marks first, then exact dotted path from the YAML key stack,
 * then falls back to scanning the draft for the named leaf YAML key.
 */
function locateIssueLine(
  message: string,
  draft: string,
  pathToLine: ReadonlyMap<string, number>
): number | undefined {
  const position = message.match(/第\s*(\d+)\s*行/)
  if (position) return Number(position[1])
  const named = message.match(/[A-Za-z_]\w*(?:\.\w+)+/)?.[0] ?? ''
  if (!named) return undefined
  const parts = named.split('.')
  const withoutPolicy = parts.slice(1).join('.')
  if (withoutPolicy) {
    const exact = pathToLine.get(withoutPolicy)
    if (exact !== undefined) return exact
  }
  const fullExact = pathToLine.get(named)
  if (fullExact !== undefined) return fullExact
  const candidates = parts.slice(1).reverse()
  const lines = draft.split('\n')
  for (const key of candidates) {
    const pattern = new RegExp(`^\\s*${key.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\s*:`)
    const idx = lines.findIndex((line) => pattern.test(line))
    if (idx !== -1) return idx + 1
  }
  return undefined
}

const isAbortError = (err: unknown): boolean =>
  err instanceof DOMException
    ? err.name === 'AbortError'
    : typeof err === 'object' &&
      err !== null &&
      'name' in err &&
      (err as { name?: unknown }).name === 'AbortError'

/**
 * The single-layer YAML workbench for the three policies.
 *
 * The left column is the local override file when one exists and the effective document
 * otherwise; the collapsible right column is the real text the engine will inject,
 * validated and rendered server-side via debounced `POST /api/site/policies/{policy_id}/preview`.
 */
export const PolicyYamlTab: React.FC<{
  policies: PolicySet | null
  error: string | null
  /** How many policies carry a local override file; shown quietly in the toolbar when non-zero. */
  overrideCount?: number
  onRetry: () => void
  /** One policy as the server holds it now, after a save or a reset. */
  onPolicySaved: (policy: PolicyItem) => void
}> = ({ policies, error, overrideCount = 0, onRetry, onPolicySaved }) => {
  const toast = useToast()
  const editorRef = useRef<YamlEditorHandle | null>(null)
  const requestSeqRef = useRef(0)
  const [policyId, setPolicyId] = useState<PolicyId>('anti_laziness')
  const [mode, setMode] = useState<AntiLazinessMode>('execution')
  const [softWrap, setSoftWrap] = useState(true)
  const [showPreview, setShowPreview] = useState(true)
  const [texts, setTexts] = useState<Partial<Record<PolicyId, Text>>>({})
  const [busy, setBusy] = useState(false)
  /** The last refusal, kept with the text it was about so that it is not shown over a newer draft. */
  const [refusal, setRefusal] = useState<{ message: string; draft: string } | null>(null)
  const [previewState, setPreviewState] = useState<{
    policyId: PolicyId
    draft: string
    data: PolicyPreviewResponse | null
    error: string | null
  } | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)

  // Take the server's text for every policy without unsaved changes; a draft with changes is never replaced.
  useEffect(() => {
    if (!policies) return
    setTexts((prev) => {
      const next: Partial<Record<PolicyId, Text>> = {}
      for (const id of POLICY_IDS) {
        const initial = initialText(policies[id])
        const kept = prev[id] ?? unsaved[id]
        next[id] =
          !kept || kept.draft === kept.loaded
            ? { loaded: initial, draft: initial }
            : { loaded: initial, draft: kept.draft }
      }
      const same = POLICY_IDS.every(
        (id) => prev[id]?.draft === next[id]?.draft && prev[id]?.loaded === next[id]?.loaded
      )
      return same ? prev : next
    })
  }, [policies])

  const item = policies?.[policyId]
  const text = texts[policyId] ?? { loaded: initialText(item), draft: initialText(item) }
  const { loaded, draft } = text
  const dirty = draft !== loaded

  const dirtyByPolicy = useMemo<Record<PolicyId, boolean>>(() => {
    const out: Record<PolicyId, boolean> = {
      anti_laziness: false,
      hard_gates: false,
      user_preferences: false,
    }
    for (const id of TAB_ORDER) {
      const entry = texts[id] ?? unsaved[id]
      out[id] = Boolean(entry && entry.draft !== entry.loaded)
    }
    return out
  }, [texts])

  const otherDirtyIds = useMemo(
    () => TAB_ORDER.filter((id) => id !== policyId && dirtyByPolicy[id]),
    [policyId, dirtyByPolicy]
  )

  // Debounced server-side YAML validation and preview with AbortController + sequence guard.
  useEffect(() => {
    if (!item) return
    const currentPolicy = policyId
    const currentDraft = draft
    const controller = new AbortController()
    const seq = ++requestSeqRef.current
    setPreviewLoading(true)

    const timer = window.setTimeout(() => {
      api
        .previewPolicyYaml(currentPolicy, currentDraft, controller.signal)
        .then((data) => {
          if (controller.signal.aborted || seq !== requestSeqRef.current) return
          setPreviewState({ policyId: currentPolicy, draft: currentDraft, data, error: null })
          setPreviewLoading(false)
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted || isAbortError(err) || seq !== requestSeqRef.current) {
            return
          }
          setPreviewState({
            policyId: currentPolicy,
            draft: currentDraft,
            data: null,
            error: requestFailureMessage(err, '无法连接后端预览接口'),
          })
          setPreviewLoading(false)
        })
    }, PREVIEW_DEBOUNCE_MS)

    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [policyId, draft, item])

  const edit = (next: string) => {
    setTexts((prev) => ({ ...prev, [policyId]: { loaded, draft: next } }))
    if (next === loaded) delete unsaved[policyId]
    else unsaved[policyId] = { loaded, draft: next }
  }

  const activePreview =
    previewState && previewState.policyId === policyId ? previewState.data : null
  const previewError =
    previewState && previewState.policyId === policyId ? previewState.error : null
  const currentIssues =
    previewState &&
    previewState.policyId === policyId &&
    previewState.draft === draft &&
    previewState.data
      ? previewState.data.issues
      : []

  const refusalShown = refusal && refusal.draft === draft ? refusal : null
  const problemCount = currentIssues.length + (refusalShown ? 1 : 0)
  const editableFields = useMemo(() => item?.editable_fields ?? [], [item?.editable_fields])

  const { lineMarks: baseLineMarks, pathToLine } = useMemo(
    () => analyzeYamlLines(draft, editableFields),
    [draft, editableFields]
  )

  const marks = useMemo(() => {
    const out: Record<number, LineMark> = { ...baseLineMarks }
    for (const issue of currentIssues) {
      const line = locateIssueLine(issue, draft, pathToLine)
      if (line !== undefined) out[line] = 'warn'
    }
    if (refusalShown) {
      const line = locateIssueLine(refusalShown.message, draft, pathToLine)
      if (line !== undefined) out[line] = 'error'
    }
    return out
  }, [baseLineMarks, currentIssues, draft, pathToLine, refusalShown])

  const save = async () => {
    const about = policyId
    const sent = draft
    setBusy(true)
    try {
      const result = await api.savePolicyYaml(about, sent)
      const storedText = initialText(result.policy)
      delete unsaved[about]
      setTexts((prev) => ({ ...prev, [about]: { loaded: storedText, draft: storedText } }))
      setRefusal(null)
      onPolicySaved(result.policy)
      toast.push('策略已保存')
    } catch (err: unknown) {
      setRefusal({
        message: requestFailureMessage(err, '保存失败，后端没有确认这次写入'),
        draft: sent,
      })
      toast.push({ message: errorMessage(err, '保存失败'), tone: 'error' })
    } finally {
      setBusy(false)
    }
  }

  const reset = async () => {
    setBusy(true)
    try {
      const result = await api.resetPolicy(policyId)
      const storedText = initialText(result.policy)
      delete unsaved[policyId]
      setTexts((prev) => ({ ...prev, [policyId]: { loaded: storedText, draft: storedText } }))
      setRefusal(null)
      onPolicySaved(result.policy)
      toast.push('已恢复默认：本机覆盖文件已删除')
    } catch (err: unknown) {
      toast.push({ message: errorMessage(err, '恢复默认失败'), tone: 'error' })
    } finally {
      setBusy(false)
    }
  }

  const discard = () => {
    delete unsaved[policyId]
    setTexts((prev) => ({ ...prev, [policyId]: { loaded, draft: loaded } }))
    setRefusal(null)
  }

  const hasFile = Boolean(item?._has_ui_override || item?._override_error)
  const sourceKey = item?._source ?? 'default'
  const sourceLabel =
    COMPACT_SOURCE_LABELS[sourceKey] ?? POLICY_SOURCE_LABELS[sourceKey] ?? sourceKey
  const sourceDotClass = SOURCE_DOT_CLASS[sourceKey] ?? SOURCE_DOT_CLASS.default
  const sourceTextClass = SOURCE_TEXT_CLASS[sourceKey] ?? SOURCE_TEXT_CLASS.default

  const stateText = busy
    ? '正在保存…'
    : problemCount
      ? `${problemCount} 处问题`
      : previewLoading && dirty
        ? '校验中…'
        : dirty
          ? '有未保存修改'
          : '与服务器一致'

  const stateDotClass = busy
    ? 'bg-ink-4'
    : problemCount
      ? 'bg-hot'
      : previewLoading && dirty
        ? 'bg-amber status-dot-live'
        : dirty
          ? 'bg-amber'
          : 'bg-ok'

  const stateTextClass = problemCount
    ? 'text-hot font-medium'
    : dirty
      ? 'text-amber-ink font-medium'
      : 'text-ink-3'

  const hasNotices = Boolean(
    currentIssues.length > 0 ||
      refusalShown ||
      item?._override_error ||
      (item?._has_ui_override && !item?._override_fields?.length)
  )

  if (!item) {
    return (
      <div className="flex h-full items-center justify-center text-[13px] text-ink-3">
        {error ? (
          <div className="text-center">
            <p className="text-hot">{error}</p>
            <button type="button" onClick={onRetry} className="btn-secondary mt-3">
              重试
            </button>
          </div>
        ) : (
          <span>{policies ? '服务器没有返回这个策略' : '正在加载策略…'}</span>
        )}
      </div>
    )
  }

  const editableTooltip =
    editableFields.length > 0
      ? `网页可改字段：${editableFields.join(', ')}`
      : '当前策略没有网页可改字段'

  const refusalLine = refusalShown ? locateIssueLine(refusalShown.message, draft, pathToLine) : undefined

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      {/* Clean single-row workbench toolbar */}
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-line pb-2.5">
        <SegmentedControl
          ariaLabel="切换执行规矩策略"
          idBase={POLICY_TABS_ID}
          className="shrink-0"
          items={TAB_ORDER.map((id) => ({
            key: id,
            label: dirtyByPolicy[id] ? `${POLICY_NAMES[id]} •` : POLICY_NAMES[id],
          }))}
          active={policyId}
          onChange={(key) => {
            const next = TAB_ORDER.find((id) => id === key)
            if (next) setPolicyId(next)
          }}
        />

        {/* Quiet inline metadata: compact source, mono path tooltip, and override counts */}
        <div className="wb-meta min-w-0">
          <span
            className={`inline-flex shrink-0 items-center gap-1.5 font-medium ${sourceTextClass}`}
            title={item.override_path ? `本机覆盖路径：${item.override_path}` : undefined}
          >
            <span aria-hidden="true" className={`size-1.5 rounded-full ${sourceDotClass}`} />
            <span>{sourceLabel}</span>
          </span>
          {item.override_path && (
            <span
              className="wb-dot-sep hidden max-w-[200px] truncate font-mono text-[11px] text-ink-4 xl:inline"
              title={item.override_path}
            >
              {item.override_path}
            </span>
          )}
          {item._override_fields && item._override_fields.length > 0 && (
            <span
              className="wb-dot-sep shrink-0 text-[11.5px] text-ink-3"
              title={`本机覆盖字段：${item._override_fields.join(', ')}`}
            >
              覆写 {item._override_fields.length} 项
            </span>
          )}
          {overrideCount > 0 && (
            <span className="wb-dot-sep shrink-0 text-[11.5px] text-ink-3">
              共 {overrideCount} 个网页覆盖
            </span>
          )}
        </div>

        {/* Right workbench controls */}
        <div className="ml-auto flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            onClick={() => setSoftWrap((v) => !v)}
            aria-pressed={softWrap}
            title={softWrap ? '关闭自动换行（横向滚动）' : '开启自动换行'}
            className={`pressable inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-control)] border px-2.5 text-[12px] font-medium ${
              softWrap
                ? 'border-accent/35 bg-accent-softer text-accent-ink'
                : 'border-line bg-surface text-ink-3 hover:border-line-strong hover:text-ink'
            }`}
          >
            <WrapText className="size-3.5 shrink-0" />
            <span className="hidden sm:inline">自动换行</span>
          </button>

          <button
            type="button"
            onClick={() => setShowPreview((v) => !v)}
            aria-pressed={showPreview}
            title={showPreview ? '收起右侧预览，扩大编辑器宽度' : '展开右侧注入预览'}
            className={`pressable inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-control)] border px-2.5 text-[12px] font-medium ${
              showPreview
                ? 'border-accent/35 bg-accent-softer text-accent-ink'
                : 'border-line bg-surface text-ink-3 hover:border-line-strong hover:text-ink'
            }`}
          >
            {showPreview ? (
              <PanelRightClose className="size-3.5 shrink-0" />
            ) : (
              <PanelRightOpen className="size-3.5 shrink-0" />
            )}
            <span className="hidden sm:inline">{showPreview ? '收起预览' : '显示预览'}</span>
          </button>

          <span aria-hidden="true" className="mx-0.5 hidden h-4 w-px bg-line sm:inline-block" />

          {hasFile ? (
            <>
              {dirty && (
                <button
                  type="button"
                  onClick={discard}
                  disabled={busy}
                  className="btn-secondary"
                  title="放弃本次未保存的修改"
                >
                  <RotateCcw className="size-3.5" />
                  放弃
                </button>
              )}
              <ConfirmButton
                label="恢复默认"
                confirmLabel="删除本机覆盖文件？"
                title={
                  item._override_error
                    ? '删除这个无法读取的覆盖文件'
                    : '删除本机覆盖文件，回到下层配置'
                }
                onConfirm={reset}
                disabled={busy}
                className="btn-secondary"
                confirmClassName="h-8 px-3 rounded-[var(--radius-control)] border border-hot bg-hot text-hot-contrast text-[12.5px] font-semibold"
              />
            </>
          ) : (
            <button
              type="button"
              onClick={discard}
              disabled={!dirty || busy}
              className="btn-secondary"
              title="放弃还没有保存的修改"
            >
              <RotateCcw className="size-3.5" />
              放弃修改
            </button>
          )}

          <button
            type="button"
            onClick={save}
            disabled={!dirty || busy}
            title="保存到本机覆盖文件（Ctrl/Cmd+S）"
            className="btn-primary-action h-8 rounded-[var(--radius-control)] px-3.5 text-[12.5px]"
          >
            <Save className="size-3.5" />
            <span>{busy ? '保存中…' : '保存'}</span>
            <kbd className="ml-0.5 hidden text-[10.5px] font-normal opacity-75 sm:inline">
              Ctrl+S
            </kbd>
          </button>
        </div>
      </div>

      {/* Quiet status & gutter legend strip */}
      <div
        role="tabpanel"
        id={tabPanelId(POLICY_TABS_ID, policyId)}
        aria-labelledby={tabId(POLICY_TABS_ID, policyId)}
        className="flex min-h-0 flex-1 flex-col gap-2"
      >
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px]">
        {editableFields.length > 0 && (
          <span
            className="inline-flex cursor-help items-center gap-1.5 rounded-[var(--radius-mark)] border border-line-soft bg-bg-sunk px-2 py-0.5 text-ink-3"
            title={editableTooltip}
          >
            <span aria-hidden="true" className="h-2.5 w-[2.5px] rounded-full bg-accent/80" />
            <span>可改行青色标示</span>
          </span>
        )}

        {otherDirtyIds.length > 0 && (
          <span className="inline-flex items-center gap-1.5 text-amber-ink">
            <span aria-hidden="true" className="size-1.5 rounded-full bg-amber" />
            <span>未保存：</span>
            {otherDirtyIds.map((id, idx) => (
              <React.Fragment key={id}>
                {idx > 0 && <span className="text-ink-4">、</span>}
                <button
                  type="button"
                  onClick={() => setPolicyId(id)}
                  className="underline decoration-amber/50 underline-offset-2 hover:text-ink"
                >
                  {POLICY_NAMES[id]}
                </button>
              </React.Fragment>
            ))}
          </span>
        )}

        <span className={`ml-auto inline-flex shrink-0 items-center gap-1.5 ${stateTextClass}`}>
          <span aria-hidden="true" className={`size-1.5 rounded-full ${stateDotClass}`} />
          <span>{stateText}</span>
        </span>
      </div>

      {/* 60/40 collapsible workbench split on md+; stacked full-height panes on narrow viewports */}
      <div
        className={`grid min-h-0 flex-1 grid-cols-1 gap-3 ${
          showPreview ? 'md:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]' : ''
        }`}
      >
        <section className="flex h-[58vh] min-h-0 flex-col md:h-auto" aria-label="策略 YAML">
          <div className="min-h-0 flex-1">
            <YamlEditor
              ref={editorRef}
              value={draft}
              onChange={edit}
              marks={marks}
              softWrap={softWrap}
              layoutKey={showPreview ? 'split' : 'full'}
              onSave={dirty && !busy ? save : undefined}
              readOnly={busy}
              invalid={problemCount > 0}
              ariaLabel={`${POLICY_NAMES[policyId]}策略 YAML`}
              describedBy={ISSUE_LIST_ID}
            />
          </div>

          <ul
            id={ISSUE_LIST_ID}
            className={
              hasNotices
                ? 'mt-2 max-h-[34%] shrink-0 space-y-1 overflow-auto rounded-[var(--radius-control)] border border-line bg-surface px-3 py-2 text-[12px]'
                : 'sr-only'
            }
          >
            {currentIssues.map((issue, index) => {
              const line = locateIssueLine(issue, draft, pathToLine)
              return (
                <li key={`${index}-${issue.slice(0, 32)}`} className="text-amber-ink">
                  <button
                    type="button"
                    disabled={line === undefined}
                    onClick={() => line !== undefined && editorRef.current?.revealLine(line)}
                    className="text-left hover:underline disabled:cursor-default disabled:no-underline"
                  >
                    {line !== undefined ? `第 ${line} 行 · ` : ''}
                    {issue}
                  </button>
                </li>
              )
            })}
            {refusalShown && (
              <li className="whitespace-pre-wrap text-hot">
                {refusalLine !== undefined ? (
                  <button
                    type="button"
                    onClick={() => editorRef.current?.revealLine(refusalLine)}
                    className="text-left hover:underline"
                  >
                    第 {refusalLine} 行 · 后端未写入：{refusalShown.message}
                  </button>
                ) : (
                  <>后端未写入：{refusalShown.message}</>
                )}
              </li>
            )}
            {item._override_error && (
              <li className="text-amber-ink">本机覆盖文件没有生效：{item._override_error}</li>
            )}
            {item._has_ui_override && !item._override_fields?.length && (
              <li className="text-ink-3">本机覆盖文件与下层配置相同，现在不改变任何值。</li>
            )}
          </ul>
        </section>

        {showPreview && (
          <PolicyPreviewPane
            policyId={policyId}
            preview={activePreview}
            loading={previewLoading}
            error={previewError}
            mode={mode}
            onModeChange={setMode}
          />
        )}
      </div>
      </div>
    </div>
  )
}
