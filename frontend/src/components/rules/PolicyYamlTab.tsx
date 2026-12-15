import React, { useEffect, useMemo, useRef, useState } from 'react'
import { RotateCcw, Save } from 'lucide-react'
import { api } from '../../api'
import { errorMessage, requestFailureMessage } from '../../lib/errors'
import { POLICY_SOURCE_LABELS } from '../../lib/labels'
import type { PolicyId, PolicyItem, PolicyPreviewResponse, PolicySet } from '../../types'
import { PillTabs } from '../PageLayout'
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
const ISSUE_LIST_ID = 'policy-yaml-issues'
const PREVIEW_DEBOUNCE_MS = 200
const SOURCE_CLASS: Record<string, string> = {
  default: 'text-ink-3 border-line',
  profile_override: 'text-amber-ink border-amber/40',
  ui_override: 'text-accent border-accent/40',
}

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

/**
 * Best-effort 1-based line lookup for a backend validation/syntax message:
 * checks explicit `第 N 行` marks first, then scans the draft for the named leaf YAML key.
 */
function locateIssueLine(message: string, draft: string): number | undefined {
  const position = message.match(/第\s*(\d+)\s*行/)
  if (position) return Number(position[1])
  const named = message.match(/[A-Za-z_]\w*(?:\.\w+)+/)?.[0] ?? ''
  if (!named) return undefined
  const parts = named.split('.')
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
 * The single-layer YAML editor for the three policies.
 *
 * The left column is the local override file when one exists and the effective document
 * otherwise; the right column is the real text the engine will inject, validated and rendered
 * server-side via debounced `POST /api/site/policies/{policy_id}/preview`.
 */
export const PolicyYamlTab: React.FC<{
  policies: PolicySet | null
  error: string | null
  /** How many policies carry a local override file; shown next to the source chip. */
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
  const otherDirty = TAB_ORDER.some((id) => {
    const other = texts[id]
    return id !== policyId && other !== undefined && other.draft !== other.loaded
  })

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
    previewState && previewState.policyId === policyId && previewState.draft === draft && previewState.data
      ? previewState.data.issues
      : []

  const refusalShown = refusal && refusal.draft === draft ? refusal : null
  const problemCount = currentIssues.length + (refusalShown ? 1 : 0)

  const marks = useMemo(() => {
    const out: Record<number, LineMark> = {}
    for (const issue of currentIssues) {
      const line = locateIssueLine(issue, draft)
      if (line !== undefined) out[line] = 'warn'
    }
    if (refusalShown) {
      const line = locateIssueLine(refusalShown.message, draft)
      if (line !== undefined) out[line] = 'error'
    }
    return out
  }, [currentIssues, draft, refusalShown])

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

  const editableFields = item?.editable_fields ?? []
  const hasFile = Boolean(item?._has_ui_override || item?._override_error)
  const stateText = busy
    ? '正在保存…'
    : problemCount
      ? `${problemCount} 处问题`
      : previewLoading && dirty
        ? '校验中…'
        : dirty
          ? '有未保存的修改'
          : '与服务器一致'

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

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      {/* One row when everything fits; wraps instead of clipping or squeezing the policy tabs into two rows. */}
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-line pb-2">
        <PillTabs
          className="shrink-0"
          items={TAB_ORDER.map((id) => ({ key: id, label: POLICY_NAMES[id] }))}
          active={policyId}
          onChange={(key) => {
            const next = TAB_ORDER.find((id) => id === key)
            if (next) setPolicyId(next)
          }}
        />
        <div className="flex min-w-0 items-center gap-2 text-[12px]">
          <span className={`chip shrink-0 ${SOURCE_CLASS[item._source ?? 'default'] ?? SOURCE_CLASS.default}`}>
            来源：{POLICY_SOURCE_LABELS[item._source ?? 'default'] ?? item._source}
          </span>
          <span className="hidden min-w-0 truncate font-mono text-ink-3 sm:inline" title={item.override_path}>
            {item.override_path}
          </span>
          {item._override_fields?.length ? (
            <span className="shrink-0 text-ink-3">本机决定 {item._override_fields.length} 个字段</span>
          ) : null}
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {overrideCount > 0 && (
            <span className="chip shrink-0 border-accent/40 text-accent-ink">
              本机覆盖 {overrideCount} 个策略
            </span>
          )}
          {hasFile ? (
            <ConfirmButton
              label="恢复默认"
              confirmLabel="删除本机覆盖文件？"
              title={item._override_error ? '删除这个无法读取的覆盖文件' : '删除本机覆盖文件，回到下层配置'}
              onConfirm={reset}
              disabled={busy}
              className="btn-secondary"
              confirmClassName="h-8 px-3 rounded-[var(--radius-control)] border border-hot bg-hot text-hot-contrast text-[12.5px] font-semibold"
            />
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
            className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12.5px]"
          >
            <Save className="size-3.5" />
            {busy ? '保存中…' : '保存'}
            <kbd className="ml-1 hidden text-[10.5px] font-normal opacity-70 sm:inline">Ctrl+S</kbd>
          </button>
        </div>
      </div>

      <div className="flex h-6 shrink-0 items-center gap-3 text-[12px]">
        {editableFields.length > 0 && (
          <span className="truncate text-ink-3" title={editableFields.join(', ')}>
            网页可改：{editableFields.join(' · ')}
          </span>
        )}
        {otherDirty && <span className="shrink-0 text-amber-ink">另一个策略还有未保存的修改</span>}
        <span
          className={`ml-auto shrink-0 font-medium ${problemCount ? 'text-hot' : dirty ? 'text-amber-ink' : 'text-ink-3'}`}
        >
          {stateText}
        </span>
      </div>

      {/* Stacked panes on small screens, each a viewport tall so that it scrolls inside itself; side by side from `md` up. */}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-2 md:grid-cols-2">
        <section className="flex h-[60vh] min-h-0 flex-col gap-2 md:h-auto" aria-label="策略 YAML">
          <YamlEditor
            ref={editorRef}
            value={draft}
            onChange={edit}
            marks={marks}
            onSave={dirty && !busy ? save : undefined}
            readOnly={busy}
            invalid={problemCount > 0}
            ariaLabel={`${POLICY_NAMES[policyId]}策略 YAML`}
            describedBy={ISSUE_LIST_ID}
          />
          <ul id={ISSUE_LIST_ID} className="max-h-[34%] shrink-0 overflow-auto text-[12px]">
            {currentIssues.map((issue, index) => {
              const line = locateIssueLine(issue, draft)
              return (
                <li key={`${index}-${issue.slice(0, 32)}`} className="text-amber-ink">
                  <button
                    type="button"
                    disabled={line === undefined}
                    onClick={() => line !== undefined && editorRef.current?.revealLine(line)}
                    className="text-left disabled:cursor-default"
                  >
                    {line ? `第 ${line} 行 · ` : ''}
                    {issue}
                  </button>
                </li>
              )
            })}
            {refusalShown && (
              <li className="whitespace-pre-wrap text-hot">后端未写入：{refusalShown.message}</li>
            )}
            {item._override_error && (
              <li className="text-amber-ink">本机覆盖文件没有生效：{item._override_error}</li>
            )}
            {item._has_ui_override && !item._override_fields?.length && (
              <li className="text-ink-3">本机覆盖文件与下层配置相同，现在不改变任何值。</li>
            )}
          </ul>
        </section>

        <PolicyPreviewPane
          policyId={policyId}
          preview={activePreview}
          loading={previewLoading}
          error={previewError}
          mode={mode}
          onModeChange={setMode}
        />
      </div>
    </div>
  )
}
