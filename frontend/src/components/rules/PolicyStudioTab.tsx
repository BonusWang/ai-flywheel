import React, { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react'
import { api } from '../../api'
import { errorMessage, requestFailureMessage } from '../../lib/errors'
import { preferredScrollBehavior } from '../../lib/labels'
import type { PolicySet } from '../../types'
import { useToast } from '../ui/Toast'
import { PolicyCollabView } from './PolicyCollabView'
import { PolicyDisciplineView } from './PolicyDisciplineView'
import { PolicyPreviewModal } from './PolicyPreviewModal'
import {
  STUDIO_POLICY_IDS,
  STUDIO_POLICY_NAMES,
  buildPlan,
  draftFrom,
  filledCount,
  isWebOverridden,
  mergeInFlightSlice,
  normalizeDraft,
  overrideFieldLabels,
  policySource,
  policySourceLabel,
  sameSlice,
  sliceOfDocument,
  type PolicyDraftUpdater,
  type StudioDraft,
  type StudioPolicyId,
} from './policyStudioModel'

export interface PolicyStudioActions {
  save: () => Promise<void>
  reset: () => Promise<void>
  discard: () => void
}

type SubView = 'discipline' | 'collab'

const SUB_VIEWS: Array<{ key: SubView; label: string; panelId: string }> = [
  { key: 'discipline', label: '执行纪律', panelId: 'studio-panel-discipline' },
  { key: 'collab', label: '协作方式', panelId: 'studio-panel-collab' },
]

const LEGACY_TITLE =
  '这份网页自定义由旧版的整份保存迁移而来，可能夹着当时的默认值。建议先「恢复配置基线」，再只修改需要的项。'

/**
 * The "执行规矩" tab: the behavior contract and the collaboration preferences,
 * each on its own sheet, saved as sparse patches.
 *
 * - The form holds a draft next to the last server snapshot; a save sends only
 *   the fields of the policies that really changed, and only those policies.
 * - A refresh that arrives while something is unsaved updates every policy that
 *   has no pending change and leaves the edited one alone.
 * - Dirty state, busy state and save failures are reported upward and on the
 *   page, never only as a toast. Cmd/Ctrl + S saves.
 * - A reset clears every stored web override and, as its confirmation says, drops
 *   every unsaved draft on the page. The form is locked while it runs, so nothing
 *   typed in the meantime can be lost to the response.
 */
export const PolicyStudioTab: React.FC<{
  policies: PolicySet
  onChanged: () => Promise<void>
  onDirtyChange?: (dirty: boolean, names: string[]) => void
  onBusyChange?: (busy: boolean) => void
  /** Called as a write goes out and again when it answers: a read still in flight from before must not land after it. */
  invalidateReads?: () => void
  actionsRef: React.RefObject<PolicyStudioActions | null>
  previewOpen: boolean
  onClosePreview: () => void
}> = ({
  policies,
  onChanged,
  onDirtyChange,
  onBusyChange,
  invalidateReads,
  actionsRef,
  previewOpen,
  onClosePreview,
}) => {
  const toast = useToast()
  const [saved, setSaved] = useState<StudioDraft>(() => draftFrom(policies))
  const [draft, setDraft] = useState<StudioDraft>(saved)
  const [subView, setSubView] = useState<SubView>('discipline')
  const [guardrailsOpen, setGuardrailsOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [addressError, setAddressError] = useState(false)
  const [focusAddressTick, setFocusAddressTick] = useState(0)
  const addressInputRef = useRef<HTMLInputElement>(null)
  const disciplineTabRef = useRef<HTMLButtonElement>(null)
  const collabTabRef = useRef<HTMLButtonElement>(null)

  const plan = useMemo(() => buildPlan(draft, saved), [draft, saved])
  const dirty = plan.length > 0
  const ready = STUDIO_POLICY_IDS.some((id) => policies[id] !== undefined)
  const missing = STUDIO_POLICY_IDS.filter((id) => policies[id] === undefined)

  const update: PolicyDraftUpdater = useCallback((id, partial) => {
    setDraft((prev) => ({ ...prev, [id]: { ...prev[id], ...partial } }))
  }, [])

  /* --------------------------------------------------- server -> form */

  /**
   * Take the server's values into the form for every policy `from` accepts.
   * A policy with a pending change is left alone unless `adoptAll` is set, so
   * a background refresh never overwrites what the user is typing.
   */
  const syncFromServer = useCallback(
    (adoptAll: boolean, pending: ReadonlySet<StudioPolicyId>) => {
      const server = draftFrom(policies)
      const take = (prev: StudioDraft): StudioDraft => {
        let next = prev
        let changed = false
        for (const id of STUDIO_POLICY_IDS) {
          if (!policies[id]) continue
          if (!(adoptAll || !pending.has(id))) continue
          if (sameSlice(next[id], server[id])) continue
          next = { ...next, [id]: server[id] }
          changed = true
        }
        return changed ? next : prev
      }
      setSaved(take)
      setDraft(take)
    },
    [policies],
  )

  const pendingRef = useRef(new Set<StudioPolicyId>())
  pendingRef.current = new Set(plan.map((item) => item.id))
  const adoptAllRef = useRef(false)

  useEffect(() => {
    const adoptAll = adoptAllRef.current
    adoptAllRef.current = false
    // `pendingRef` is read after the render that produced this snapshot, so it is current here.
    syncFromServer(adoptAll, pendingRef.current)
  }, [syncFromServer])

  /* --------------------------------------------------- form -> page */

  const dirtyKey = plan.map((item) => item.name).join('\u0000')
  const reportedKeyRef = useRef<string | null>(null)
  useEffect(() => {
    // Only cross the boundary when the set of unsaved policies really changed.
    if (reportedKeyRef.current === dirtyKey) return
    reportedKeyRef.current = dirtyKey
    onDirtyChange?.(dirtyKey !== '', dirtyKey ? dirtyKey.split('\u0000') : [])
  }, [dirtyKey, onDirtyChange])

  useEffect(() => {
    onBusyChange?.(saving || resetting)
  }, [saving, resetting, onBusyChange])

  /* --------------------------------------------------------- actions */

  const refreshQuietly = useCallback(async () => {
    try {
      await onChanged()
    } catch (error: unknown) {
      toast.push({ tone: 'warn', message: `已写入，但页面数据刷新失败：${errorMessage(error, '未知错误')}` })
    }
  }, [onChanged, toast])

  const runSave = useCallback(async () => {
    if (saving || resetting) return
    const current = buildPlan(draft, saved)
    if (current.length === 0) return

    // The address is who the preferences are written to: an empty one is a mistake, not a value.
    if (current.find((item) => item.id === 'user_preferences')?.patch.address_as === '') {
      setAddressError(true)
      setSubView('collab')
      setFocusAddressTick((tick) => tick + 1)
      setSaveError('保存已拦截：「AI 称呼我为」不能为空。填好称呼后再保存，其余修改仍在页面上。')
      return
    }

    const started = draft
    setSaving(true)
    setSaveError(null)
    // A read issued before this write must not land after it and put the old baseline back.
    invalidateReads?.()
    const written: string[] = []
    const failed: string[] = []
    try {
      for (const item of current) {
        try {
          const response = await api.updatePolicy(item.id, item.patch)
          // The server's own document is the new baseline: it merged and normalized the patch.
          const stored = response?.policy
            ? sliceOfDocument(item.id, response.policy)
            : normalizeDraft(started)[item.id]
          setSaved((prev) => ({ ...prev, [item.id]: stored }))
          // Rebase only fields edited while the request was in flight onto the new server baseline.
          setDraft((prev) => ({
            ...prev,
            [item.id]: mergeInFlightSlice(item.id, stored, started[item.id], prev[item.id]),
          }))
          written.push(item.name)
        } catch (error: unknown) {
          failed.push(`${item.name}：${requestFailureMessage(error, '保存失败')}`)
        }
      }
    } finally {
      setSaving(false)
      // The write has answered: a read that went out while it was in flight predates it too.
      invalidateReads?.()
    }

    if (written.length > 0) {
      setAddressError(false)
      await refreshQuietly()
    }
    if (failed.length === 0) {
      toast.push({ tone: 'ok', message: `已保存（仅更新：${written.join('、')}），下次对话立即生效` })
      return
    }
    const kept = written.length > 0 ? `。已写入：${written.join('、')}` : ''
    setSaveError(`未保存：${failed.join('；')}${kept}`)
    toast.push({ tone: 'error', message: `有 ${failed.length} 份修改未写入，原因见页面顶部` })
  }, [saving, resetting, draft, saved, refreshQuietly, toast, invalidateReads])

  const runReset = useCallback(async () => {
    if (saving || resetting) return
    // Only a policy that really has a stored web override has anything to restore: a row
    // whose values equal the YAML today is still stored and would come back with the next
    // YAML change, so it is a target too.
    const targets = STUDIO_POLICY_IDS.filter((id) => isWebOverridden(policies[id]))
    if (targets.length === 0) {
      toast.push({ tone: 'info', message: '当前没有网页自定义，无需恢复' })
      return
    }
    const started = draft
    let baseline = saved
    const restored: string[] = []
    const failed: string[] = []
    setResetting(true)
    // A read issued before this write must not land after it and put the cleared values back.
    invalidateReads?.()
    try {
      for (const id of targets) {
        try {
          const response = await api.resetPolicy(id)
          // Say what is in force now, as the server reports it: the layer below may itself be an override.
          restored.push(`${STUDIO_POLICY_NAMES[id]} → ${policySourceLabel(response?.policy)}`)
          if (response?.policy) {
            const stored = sliceOfDocument(id, response.policy)
            baseline = { ...baseline, [id]: stored }
            setSaved(baseline)
            // The form is locked while this runs, so this only ever replaces what was there
            // when the reset went out; anything newer would stay an unsaved draft.
            setDraft((prev) => (sameSlice(prev[id], started[id]) ? { ...prev, [id]: stored } : prev))
          }
        } catch (error: unknown) {
          failed.push(`${STUDIO_POLICY_NAMES[id]}：${errorMessage(error, '恢复失败')}`)
        }
      }
    } finally {
      setResetting(false)
      // The write has answered: a read that went out while it was in flight predates it too.
      invalidateReads?.()
    }
    setAddressError(false)
    if (failed.length > 0) {
      // The confirmation promised to drop every draft, and that did not happen: say so.
      setSaveError(`未恢复：${failed.join('；')}。未保存的修改仍保留在页面上。`)
      toast.push({ tone: 'error', message: `有 ${failed.length} 份策略未能恢复，原因见页面顶部` })
      if (restored.length > 0) await refreshQuietly()
      return
    }
    // Every override is gone, so the promise of the confirmation is kept: no unsaved draft
    // is left anywhere on the page, and the form shows the restored baseline.
    setDraft(baseline)
    setSaveError(null)
    await refreshQuietly()
    toast.push({
      tone: 'ok',
      message: `已清除网页自定义，恢复为：${restored.join('；')}。本页未保存的修改已一并放弃`,
    })
  }, [saving, resetting, policies, draft, saved, refreshQuietly, toast, invalidateReads])

  const discardChanges = useCallback(() => {
    syncFromServer(true, new Set())
    setSaveError(null)
    setAddressError(false)
    toast.push({ tone: 'info', message: '已放弃未保存的修改' })
  }, [syncFromServer, toast])

  useImperativeHandle(
    actionsRef,
    () => ({ save: runSave, reset: runReset, discard: discardChanges }),
    [runSave, runReset, discardChanges]
  )

  /** A blocked save lands the focus on the address, once the collaboration sheet is mounted. */
  useEffect(() => {
    if (focusAddressTick === 0) return
    const input = addressInputRef.current
    if (!input) return
    input.focus({ preventScroll: true })
    input.scrollIntoView({ block: 'center', behavior: preferredScrollBehavior() })
  }, [focusAddressTick, subView])

  /* ------------------------------------------------------------ view */

  const counts: Record<SubView, number> = {
    discipline:
      filledCount(draft.anti_laziness.baselineRules) + filledCount(draft.anti_laziness.executionRules),
    collab:
      filledCount(draft.user_preferences.expressionStyle) +
      filledCount(draft.user_preferences.thinkingFramework) +
      filledCount(draft.user_preferences.nonNegotiables),
  }

  const describeSource = (id: StudioPolicyId): string => {
    const doc = policies[id]
    const fields = overrideFieldLabels(doc)
    return `${policySourceLabel(doc)}${fields.length > 0 ? `（${fields.join('、')}）` : ''}`
  }

  const sourceLine = useMemo(() => {
    if (subView === 'collab') return describeSource('user_preferences')
    const parts = [describeSource('anti_laziness')]
    // The guardrails share this sheet; name their layer only when it differs.
    if (policySource(policies.hard_gates) !== policySource(policies.anti_laziness)) {
      parts.push(`护栏${describeSource('hard_gates')}`)
    }
    return parts.join(' · ')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subView, policies])

  const legacy = (subView === 'discipline' ? ['anti_laziness', 'hard_gates'] : ['user_preferences']).some(
    (id) => policies[id]?._override_legacy === true
  )

  const dirtyNames = plan.map((item) => item.name).join('、')

  const onTablistKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const keys: Record<string, SubView | undefined> = {
      ArrowRight: subView === 'discipline' ? 'collab' : 'discipline',
      ArrowLeft: subView === 'discipline' ? 'collab' : 'discipline',
      Home: 'discipline',
      End: 'collab',
    }
    const next = keys[event.key]
    if (!next) return
    event.preventDefault()
    setSubView(next)
    ;(next === 'discipline' ? disciplineTabRef : collabTabRef).current?.focus()
  }

  const onStudioKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const saveShortcut = (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's'
    if (!saveShortcut || event.nativeEvent.isComposing) return
    event.preventDefault()
    if (!previewOpen && dirty) void runSave()
  }

  return (
    <div className="space-y-4" onKeyDown={onStudioKeyDown}>
      <div className="flex flex-col gap-2 sm:flex-row sm:items-stretch sm:justify-between sm:gap-4 sm:border-b sm:border-line">
        <div
          role="tablist"
          aria-label="执行规矩分类"
          onKeyDown={onTablistKeyDown}
          className="flex items-stretch gap-6 border-b border-line sm:border-b-0"
        >
          {SUB_VIEWS.map((view) => {
            const active = view.key === subView
            return (
              <button
                key={view.key}
                ref={view.key === 'discipline' ? disciplineTabRef : collabTabRef}
                type="button"
                role="tab"
                id={`studio-tab-${view.key}`}
                aria-selected={active}
                aria-controls={view.panelId}
                tabIndex={active ? 0 : -1}
                onClick={() => setSubView(view.key)}
                className="studio-subtab"
              >
                <span>{view.label}</span>
                <span className="num text-[11.5px] font-normal text-ink-4">{counts[view.key]} 条</span>
              </button>
            )
          })}
        </div>
        <div className="min-w-0 pb-2.5 text-xs leading-relaxed sm:max-w-[62%] sm:self-center sm:pb-0 sm:text-right">
          {dirty && (
            <span className="font-medium text-amber-ink">未保存：{dirtyNames}</span>
          )}
          <span className={`text-ink-4 ${dirty ? 'sm:ml-3' : ''}${dirty ? ' block sm:inline' : ''}`}>
            来源：{sourceLine}
            {legacy && (
              <span className="ml-2 text-amber-ink" title={LEGACY_TITLE}>
                含旧版整份覆盖，建议复核
              </span>
            )}
          </span>
        </div>
      </div>

      {missing.length > 0 && (
        <p className="text-xs text-amber-ink">
          未找到策略文档：{missing.join('、')}。对应栏目按空白显示，保存前请检查配置目录。
        </p>
      )}

      {saveError && (
        <div
          role="alert"
          className="flex items-start justify-between gap-3 rounded-[var(--radius-control)] border border-hot/35 bg-hot-soft px-4 py-2.5 text-xs text-hot"
        >
          <span className="min-w-0 break-words leading-relaxed">{saveError}</span>
          <button
            type="button"
            onClick={() => setSaveError(null)}
            className="pressable-sm shrink-0 font-medium underline underline-offset-2"
          >
            知道了
          </button>
        </div>
      )}

      {!ready ? (
        <div className="card animate-tab-enter p-6 text-[13px] text-ink-3">
          策略文档尚未加载。若一直停在这里，请刷新页面重试。
        </div>
      ) : subView === 'discipline' ? (
        <PolicyDisciplineView
          key="discipline"
          draft={draft}
          update={update}
          policies={policies}
          guardrailsOpen={guardrailsOpen}
          onGuardrailsOpenChange={setGuardrailsOpen}
          locked={resetting}
        />
      ) : (
        <PolicyCollabView
          key="collab"
          draft={draft}
          update={update}
          policies={policies}
          addressInputRef={addressInputRef}
          addressError={addressError}
          onAddressEdit={() => setAddressError(false)}
          locked={resetting}
        />
      )}

      <PolicyPreviewModal open={previewOpen} onClose={onClosePreview} draft={draft} base={policies} />
    </div>
  )
}
