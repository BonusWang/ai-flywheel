import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Archive, ArrowUpRight, CheckCheck, Eye, EyeOff, ShieldAlert } from 'lucide-react'
import { api } from '../../api'
import { dictLabel, useDicts } from '../../lib/DictsContext'
import { errorMessage } from '../../lib/errors'
import {
  CLIENT_LABELS,
  RETRO_KIND_LABELS,
  RULE_STATUS_LABELS,
  formatDateYMD,
  labelOf,
} from '../../lib/labels'
import type { DissentRecord, MistakeObservation, RetroItem } from '../../types'
import { ListToolbar, PaginationBar, usePagination } from '../ListControls'
import { SegmentedControl, tabId, tabPanelId } from '../PageLayout'
import { StatusBadge } from '../StatusBadge'
import { ActionMenu } from '../ui/ActionMenu'
import { useToast } from '../ui/Toast'
import { ClueDetailDrawer, getDissentTargetStatus, type ClueDetailTarget } from './ClueDetailDrawer'
import { CluesDissentsSubView } from './CluesDissentsSubView'
import { CluesObservationsSubView } from './CluesObservationsSubView'
import { CluesRetrosSubView } from './CluesRetrosSubView'
import {
  DISSENT_TARGET_LABELS,
  byCreatedDesc,
  groupRetroItems,
  type ActionItem,
  type RetroGroup,
  type SubViewKey,
} from './cluesUtils'

type UnifiedActionItem =
  | ActionItem
  | { kind: 'retro'; id: string; createdAt: string; group: RetroGroup }

const CLUES_SUB_TABS_ID = 'clues-sub-tabs'

/** Two-track mistake promotion gate: `red_silent` or >=3 recurrences (`事不过三`). */
export function isHighPriorityObservation(obs: MistakeObservation): boolean {
  return (
    obs.status === 'observing' &&
    (obs.severity_grade === 'red_silent' || obs.occurrence_count >= 3)
  )
}

/** Exact count of items requiring human decision in the unified 「待拍板」 inbox. */
export function countActionableClues(
  observations: MistakeObservation[],
  dissents: DissentRecord[],
  retros: RetroItem[]
): number {
  const highRiskMistakes = observations.filter(isHighPriorityObservation).length
  const openDissents = dissents.filter((d) => d.status === 'open').length
  const manualOpenRetros = groupRetroItems(retros, 'open', '').filter(
    (g) => !g.hasQueuedSession
  ).length
  return highRiskMistakes + openDissents + manualOpenRetros
}

export const CluesObservationsTab: React.FC<{
  observations: MistakeObservation[]
  dissents: DissentRecord[]
  retros: RetroItem[]
  initialSubView?: SubViewKey
  intentNonce?: number
  onChanged: () => Promise<void>
}> = ({ observations, dissents, retros, initialSubView, intentNonce, onChanged }) => {
  const toast = useToast()
  const dicts = useDicts()
  const [subView, setSubView] = useState<SubViewKey>(initialSubView || 'action')
  const [busy, setBusy] = useState(false)
  const [query, setQuery] = useState('')
  const [selectedActionId, setSelectedActionId] = useState<string | null>(null)
  const prevIntentNonceRef = useRef(intentNonce)

  useEffect(() => {
    if (!intentNonce || intentNonce === prevIntentNonceRef.current) return
    prevIntentNonceRef.current = intentNonce
    setSubView(initialSubView || 'action')
    setQuery('')
    setSelectedActionId(null)
  }, [intentNonce, initialSubView])

  const switchSubView = (next: SubViewKey) => {
    setSubView(next)
    setQuery('')
    setSelectedActionId(null)
  }

  const highPriorityObs = useMemo(
    () =>
      observations
        .filter(isHighPriorityObservation)
        .sort((a, b) => byCreatedDesc(a.created_at, b.created_at)),
    [observations]
  )

  const openDissents = useMemo(
    () =>
      dissents
        .filter((d) => d.status === 'open')
        .sort((a, b) => byCreatedDesc(a.created_at, b.created_at)),
    [dissents]
  )

  const openRetroGroups = useMemo(() => groupRetroItems(retros, 'open', ''), [retros])

  const manualOpenRetroGroups = useMemo(
    () => openRetroGroups.filter((g) => !g.hasQueuedSession),
    [openRetroGroups]
  )

  const observingCount = useMemo(
    () => observations.filter((o) => o.status === 'observing').length,
    [observations]
  )

  const actionItems = useMemo<UnifiedActionItem[]>(() => {
    const q = query.trim().toLowerCase()
    const list: UnifiedActionItem[] = [
      ...highPriorityObs.map((obs) => ({
        kind: 'mistake' as const,
        id: `m:${obs.obs_id}`,
        createdAt: obs.created_at || obs.updated_at,
        obs,
      })),
      ...openDissents.map((dissent) => ({
        kind: 'dissent' as const,
        id: `d:${dissent.dissent_id}`,
        createdAt: dissent.created_at || dissent.updated_at,
        dissent,
      })),
      ...manualOpenRetroGroups.map((group) => ({
        kind: 'retro' as const,
        id: `r:${group.key}`,
        createdAt: group.latest.created_at || group.latest.updated_at,
        group,
      })),
    ].sort((a, b) => byCreatedDesc(a.createdAt, b.createdAt))

    if (!q) return list
    return list.filter((item) => {
      if (item.kind === 'mistake') {
        const o = item.obs
        return `${o.title} ${o.root_cause_key} ${o.thinking_root_cause} ${o.truth}`
          .toLowerCase()
          .includes(q)
      }
      if (item.kind === 'dissent') {
        const d = item.dissent
        return `${d.counter_claim} ${d.condition_scope} ${d.target_title || ''} ${d.target_id}`
          .toLowerCase()
          .includes(q)
      }
      const g = item.group
      return `${g.advisory?.normalized_summary || ''} ${g.latest.summary} ${g.latest.kind} ${g.latest.tool_name || ''} ${g.clients.join(' ')}`
        .toLowerCase()
        .includes(q)
    })
  }, [highPriorityObs, openDissents, manualOpenRetroGroups, query])

  const actionPager = usePagination(actionItems, 10)

  const selectedActionItem = useMemo(
    () => (selectedActionId ? actionItems.find((it) => it.id === selectedActionId) ?? null : null),
    [actionItems, selectedActionId]
  )

  useEffect(() => {
    if (selectedActionId && !selectedActionItem) {
      setSelectedActionId(null)
    }
  }, [selectedActionId, selectedActionItem])

  const activeActionPageIndex = useMemo(
    () =>
      selectedActionId ? actionPager.pageItems.findIndex((it) => it.id === selectedActionId) : -1,
    [actionPager.pageItems, selectedActionId]
  )

  const selectedDrawerTarget: ClueDetailTarget | null = useMemo(() => {
    if (!selectedActionItem) return null
    if (selectedActionItem.kind === 'mistake') {
      return { kind: 'observation', obs: selectedActionItem.obs }
    }
    if (selectedActionItem.kind === 'dissent') {
      return { kind: 'dissent', dissent: selectedActionItem.dissent }
    }
    return { kind: 'retro', group: selectedActionItem.group }
  }, [selectedActionItem])

  const runAction = async (fn: () => Promise<void>): Promise<boolean> => {
    setBusy(true)
    try {
      await fn()
      return true
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '操作失败，请稍后重试') })
      return false
    } finally {
      setBusy(false)
    }
  }

  const handlePromoteObservation = (obsId: string) =>
    runAction(async () => {
      const res = await api.promoteObservation(obsId)
      await onChanged()
      toast.push(`已升级为试运行规则：${res.rule.title}`)
    })

  const handleArchiveObservation = (obsId: string) =>
    runAction(async () => {
      await api.archiveObservation(obsId)
      await onChanged()
      toast.push({
        message: '已归档该观察错题',
        onUndo: async () => {
          await api.restoreObservation(obsId)
          await onChanged()
          toast.push('已撤销归档，放回错题观察池')
        },
      })
    })

  const handleBulkArchiveObs = (ids: string[]) =>
    runAction(async () => {
      if (ids.length === 0) return
      const res = await api.bulkArchiveObservations(ids)
      await onChanged()
      toast.push({
        message: `已批量归档 ${res.updated} 条观察错题`,
        onUndo: async () => {
          await api.bulkRestoreObservations(ids)
          await onChanged()
          toast.push(`已撤销，恢复 ${ids.length} 条错题`)
        },
      })
    })

  const handleDissentStatus = (dissentId: string, status: 'merged' | 'dismissed') =>
    runAction(async () => {
      await api.updateDissentStatus(dissentId, status)
      await onChanged()
      toast.push({
        message: status === 'merged' ? '已标记为纳入规则' : '已忽略该规则分歧',
        onUndo: async () => {
          await api.updateDissentStatus(dissentId, 'open')
          await onChanged()
          toast.push('已撤销，恢复为待处理分歧')
        },
      })
    })

  const handleBulkDissents = (ids: string[], status: 'merged' | 'dismissed') =>
    runAction(async () => {
      if (ids.length === 0) return
      const res = await api.bulkUpdateDissents(ids, status)
      await onChanged()
      toast.push({
        message: `已批量${status === 'merged' ? '纳入规则' : '忽略'} ${res.updated} 条分歧`,
        onUndo: async () => {
          await api.bulkUpdateDissents(ids, 'open')
          await onChanged()
          toast.push(`已撤销，恢复 ${ids.length} 条分歧`)
        },
      })
    })

  const handleRetroGroupStatus = (ids: string[], status: RetroItem['status']) =>
    runAction(async () => {
      if (ids.length === 0) return
      const res = await api.bulkUpdateRetro(ids, status)
      await onChanged()
      toast.push({
        message: `已标记 ${res.updated} 条线索为${status === 'resolved' ? '已处理' : '已忽略'}`,
        onUndo: async () => {
          await api.bulkUpdateRetro(ids, 'open')
          await onChanged()
          toast.push(`已撤销，恢复 ${ids.length} 条线索`)
        },
      })
    })

  const handlePromoteRetroGroup = (ids: string[]) =>
    runAction(async () => {
      if (ids.length === 0) return
      const res = await api.promoteRetros(ids)
      await onChanged()
      toast.push(`已将 ${res.resolved_count} 条线索转入错题观察池并结案`)
    })

  const handleBulkPromoteRetroGroups = (groups: RetroGroup[]) =>
    runAction(async () => {
      const targets = groups.filter((g) => g.ids.length > 0)
      if (targets.length === 0) return
      let resolvedTotal = 0
      for (const group of targets) {
        const res = await api.promoteRetros(group.ids)
        resolvedTotal += res.resolved_count
      }
      await onChanged()
      toast.push(`已将 ${targets.length} 组（共 ${resolvedTotal} 条）线索转入错题观察池并结案`)
    })

  const totalActionCount =
    highPriorityObs.length + openDissents.length + manualOpenRetroGroups.length

  return (
    <div className="space-y-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <SegmentedControl
          ariaLabel="待拍板与线索子视图"
          idBase={CLUES_SUB_TABS_ID}
          items={[
            { key: 'action', label: '待拍板', count: totalActionCount },
            { key: 'observations', label: '错题观察池', count: observingCount },
            { key: 'dissents', label: '规则分歧', count: openDissents.length },
            { key: 'retros', label: '全部实时线索', count: openRetroGroups.length },
          ]}
          active={subView}
          onChange={(k) => switchSubView(k as SubViewKey)}
        />
      </div>

      {/* ==================== 1. 待拍板 ==================== */}
      {subView === 'action' && (
        <section
          key="sub-action"
          role="tabpanel"
          id={tabPanelId(CLUES_SUB_TABS_ID, 'action')}
          aria-labelledby={tabId(CLUES_SUB_TABS_ID, 'action')}
          className="animate-tab-enter space-y-3"
        >
          <div className="flex flex-wrap items-center gap-2 text-[12px] text-ink-3 px-0.5">
            <ShieldAlert className="w-3.5 h-3.5 text-accent shrink-0" />
            <span>
              仅汇总需人工拍板项：
              <strong className="text-ink font-medium num">
                漏检/达标错题 {highPriorityObs.length}
              </strong>{' '}
              ·{' '}
              <strong className="text-ink font-medium num">待处理分歧 {openDissents.length}</strong>{' '}
              ·{' '}
              <strong className="text-ink font-medium num">
                孤立异常线索 {manualOpenRetroGroups.length}
              </strong>
              ；普通观察错题与关联队列线索随沉淀自动流转。
            </span>
          </div>

          {(totalActionCount > 0 || query) && (
            <ListToolbar
              query={query}
              onQueryChange={(q) => {
                setQuery(q)
                actionPager.resetPage()
              }}
              placeholder="搜索高优错题、规则分歧或孤立线索…"
              enableSlashShortcut
              hasActiveFilters={Boolean(query.trim())}
              onResetFilters={() => {
                setQuery('')
                actionPager.resetPage()
              }}
            />
          )}

          {actionItems.length === 0 ? (
            <div className="wb-list py-12 px-6 text-center text-[13px] text-ink-4">
              {totalActionCount === 0
                ? '当前没有需要人工拍板的错题、分歧或孤立线索，其余信号正在后台自动观察与流转。'
                : '没有匹配当前关键词的待拍板项。'}
            </div>
          ) : (
            <div className="wb-list divide-y divide-line-soft">
              {actionPager.pageItems.map((item) => {
                const isActive = selectedActionId === item.id
                if (item.kind === 'mistake') {
                  const obs = item.obs
                  return (
                    <div
                      key={item.id}
                      data-active={isActive ? 'true' : undefined}
                      onClick={() => setSelectedActionId(item.id)}
                      className="wb-row group flex items-center justify-between gap-3 px-4 py-2.5 cursor-pointer"
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex items-center gap-2 min-w-0">
                          <StatusBadge status={obs.severity_grade} variant="dot" />
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              setSelectedActionId(item.id)
                            }}
                            className="min-w-0 text-left text-[13.5px] font-medium text-ink truncate group-hover:text-accent-ink transition-colors duration-150"
                          >
                            {obs.title}
                          </button>
                          <span className="shrink-0 px-1.5 py-0.5 rounded-[var(--radius-mark)] bg-hot-soft text-hot text-[10.5px] font-medium">
                            错题
                          </span>
                        </div>
                        <div className="wb-meta">
                          <span className="num">复现 {obs.occurrence_count}/3</span>
                          <span className="wb-dot-sep mono truncate max-w-[260px]">
                            {obs.root_cause_key}
                          </span>
                          <span className="wb-dot-sep num">{formatDateYMD(obs.created_at)}</span>
                        </div>
                      </div>

                      <div
                        className="flex items-center gap-1.5 shrink-0"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="wb-row-actions flex items-center gap-1">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handlePromoteObservation(obs.obs_id)}
                            title="升级为试运行避坑规则"
                            className="pressable inline-flex items-center gap-1 h-7 px-2.5 rounded-[var(--radius-mark)] bg-accent-soft text-accent-ink text-[11.5px] font-medium hover:bg-accent/20 disabled:opacity-50"
                          >
                            <ArrowUpRight className="w-3 h-3" />
                            升为规则
                          </button>
                        </div>
                        <ActionMenu
                          ariaLabel={`更多操作：${obs.title}`}
                          disabled={busy}
                          items={[
                            {
                              key: 'view',
                              label: '查看详情',
                              icon: <Eye className="w-3.5 h-3.5" />,
                              onSelect: () => setSelectedActionId(item.id),
                            },
                            {
                              key: 'promote',
                              label: '升为规则',
                              icon: <ArrowUpRight className="w-3.5 h-3.5" />,
                              onSelect: () => void handlePromoteObservation(obs.obs_id),
                            },
                            {
                              key: 'archive',
                              label: '归档',
                              icon: <Archive className="w-3.5 h-3.5" />,
                              onSelect: () => void handleArchiveObservation(obs.obs_id),
                            },
                          ]}
                        />
                      </div>
                    </div>
                  )
                }

                if (item.kind === 'dissent') {
                  const d = item.dissent
                  const targetTypeLabel = dictLabel(
                    dicts,
                    'entity_type',
                    d.target_type,
                    DISSENT_TARGET_LABELS[d.target_type] || d.target_type
                  )
                  const targetStatus = getDissentTargetStatus(d)
                  const targetStatusLabel = targetStatus
                    ? dictLabel(
                        dicts,
                        'rule_status',
                        targetStatus,
                        RULE_STATUS_LABELS[targetStatus] || targetStatus
                      )
                    : ''

                  return (
                    <div
                      key={item.id}
                      data-active={isActive ? 'true' : undefined}
                      onClick={() => setSelectedActionId(item.id)}
                      className="wb-row group flex items-center justify-between gap-3 px-4 py-2.5 cursor-pointer"
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex items-center gap-2 min-w-0">
                          <StatusBadge status="open" variant="dot" />
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              setSelectedActionId(item.id)
                            }}
                            className="min-w-0 text-left text-[13.5px] font-medium text-ink truncate group-hover:text-accent-ink transition-colors duration-150"
                          >
                            {d.counter_claim}
                          </button>
                          <span className="shrink-0 px-1.5 py-0.5 rounded-[var(--radius-mark)] bg-amber-soft text-amber-ink text-[10.5px] font-medium">
                            分歧
                          </span>
                        </div>
                        <div className="wb-meta">
                          <span className="truncate max-w-[320px]">
                            {targetTypeLabel}：{d.target_title || d.target_id}
                            {targetStatusLabel ? `（${targetStatusLabel}）` : ''}
                          </span>
                          {d.condition_scope && (
                            <span className="wb-dot-sep truncate max-w-[200px]">
                              边界：{d.condition_scope}
                            </span>
                          )}
                          <span className="wb-dot-sep num">{formatDateYMD(d.created_at)}</span>
                        </div>
                      </div>

                      <div
                        className="flex items-center gap-1.5 shrink-0"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="wb-row-actions flex items-center gap-1">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleDissentStatus(d.dissent_id, 'merged')}
                            className="pressable h-7 px-2.5 rounded-[var(--radius-mark)] bg-ok-soft text-ok-ink text-[11.5px] font-medium hover:opacity-90 disabled:opacity-50"
                          >
                            已纳入规则
                          </button>
                        </div>
                        <ActionMenu
                          ariaLabel={`更多操作：${d.counter_claim}`}
                          disabled={busy}
                          items={[
                            {
                              key: 'view',
                              label: '查看详情',
                              icon: <Eye className="w-3.5 h-3.5" />,
                              onSelect: () => setSelectedActionId(item.id),
                            },
                            {
                              key: 'merged',
                              label: '已纳入规则',
                              icon: <CheckCheck className="w-3.5 h-3.5" />,
                              onSelect: () => void handleDissentStatus(d.dissent_id, 'merged'),
                            },
                            {
                              key: 'dismissed',
                              label: '忽略',
                              icon: <EyeOff className="w-3.5 h-3.5" />,
                              onSelect: () => void handleDissentStatus(d.dissent_id, 'dismissed'),
                            },
                          ]}
                        />
                      </div>
                    </div>
                  )
                }

                // Manual-only open retro group (no queued session -> won't auto-settle)
                const group = item.group
                const retro = group.latest
                const title = group.advisory?.normalized_summary || retro.summary
                const kindLabel = dictLabel(
                  dicts,
                  'signal_kind',
                  retro.kind,
                  labelOf(RETRO_KIND_LABELS, retro.kind)
                )
                const clientsLabel = group.clients
                  .map((c) => dictLabel(dicts, 'client_type', c, labelOf(CLIENT_LABELS, c)))
                  .join('、')

                return (
                  <div
                    key={item.id}
                    data-active={isActive ? 'true' : undefined}
                    onClick={() => setSelectedActionId(item.id)}
                    className="wb-row group flex items-center justify-between gap-3 px-4 py-2.5 cursor-pointer"
                  >
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="flex items-center gap-2 min-w-0">
                        <StatusBadge status={retro.status} variant="dot" />
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            setSelectedActionId(item.id)
                          }}
                          className="min-w-0 text-left text-[13.5px] font-medium text-ink truncate group-hover:text-accent-ink transition-colors duration-150"
                        >
                          {title}
                        </button>
                        <span
                          className="shrink-0 px-1.5 py-0.5 rounded-[var(--radius-mark)] bg-bg-sunk border border-line-soft text-ink-3 text-[10.5px] font-medium cursor-help"
                          title="无关联待审会话，不会随下次沉淀自动结算，需人工拍板"
                        >
                          孤立线索
                        </span>
                        {group.count > 1 && (
                          <span className="shrink-0 px-1.5 py-0.5 rounded-[var(--radius-mark)] bg-amber-soft text-amber-ink text-[10.5px] font-semibold num">
                            ×{group.count}
                          </span>
                        )}
                      </div>
                      <div className="wb-meta">
                        <span>{kindLabel}</span>
                        {clientsLabel && <span className="wb-dot-sep">{clientsLabel}</span>}
                        {retro.tool_name && (
                          <span className="wb-dot-sep mono">{retro.tool_name}</span>
                        )}
                        {group.maxAttempt > 0 && (
                          <span className="wb-dot-sep num">最高连试 {group.maxAttempt} 次</span>
                        )}
                        {group.advisory && (
                          <span
                            className={`wb-dot-sep truncate max-w-[240px] ${
                              group.advisory.verdict === 'keep'
                                ? 'text-accent-ink'
                                : group.advisory.verdict === 'ignore'
                                  ? 'text-ink-4'
                                  : 'text-amber-ink'
                            }`}
                            title={group.advisory.reason}
                          >
                            {group.advisory.verdict_label}：{group.advisory.reason}
                          </span>
                        )}
                        <span className="wb-dot-sep num">{formatDateYMD(retro.created_at)}</span>
                      </div>
                    </div>

                    <div
                      className="flex items-center gap-1.5 shrink-0"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="wb-row-actions flex items-center gap-1">
                        {group.advisory?.verdict === 'ignore' ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleRetroGroupStatus(group.ids, 'dismissed')}
                            className="pressable h-7 px-2.5 rounded-[var(--radius-mark)] bg-bg-sunk border border-line-strong text-ink text-[11.5px] font-medium hover:bg-surface disabled:opacity-50"
                          >
                            忽略
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handlePromoteRetroGroup(group.ids)}
                            className="pressable inline-flex items-center gap-1 h-7 px-2.5 rounded-[var(--radius-mark)] bg-accent-soft text-accent-ink text-[11.5px] font-medium hover:bg-accent/20 disabled:opacity-50"
                          >
                            <ArrowUpRight className="w-3 h-3" />
                            转入错题池
                          </button>
                        )}
                      </div>
                      <ActionMenu
                        ariaLabel={`更多操作：${title}`}
                        disabled={busy}
                        items={[
                          {
                            key: 'view',
                            label: '查看详情',
                            icon: <Eye className="w-3.5 h-3.5" />,
                            onSelect: () => setSelectedActionId(item.id),
                          },
                          {
                            key: 'promote',
                            label:
                              group.count > 1
                                ? `整组转入错题观察池 (${group.count})`
                                : '转入错题观察池',
                            icon: <ArrowUpRight className="w-3.5 h-3.5" />,
                            onSelect: () => void handlePromoteRetroGroup(group.ids),
                          },
                          {
                            key: 'resolved',
                            label:
                              group.count > 1 ? `整组已人工处理 (${group.count})` : '已人工处理',
                            icon: <CheckCheck className="w-3.5 h-3.5" />,
                            title: '仅标记已处理并结案，不再送入下次沉淀',
                            onSelect: () => void handleRetroGroupStatus(group.ids, 'resolved'),
                          },
                          {
                            key: 'dismissed',
                            label: group.count > 1 ? `整组忽略 (${group.count})` : '忽略',
                            icon: <EyeOff className="w-3.5 h-3.5" />,
                            onSelect: () => void handleRetroGroupStatus(group.ids, 'dismissed'),
                          },
                        ]}
                      />
                    </div>
                  </div>
                )
              })}
            </div>
          )}

          <PaginationBar
            total={actionPager.total}
            page={actionPager.page}
            pageSize={actionPager.pageSize}
            totalPages={actionPager.totalPages}
            onPageChange={actionPager.setPage}
            onPageSizeChange={actionPager.setPageSize}
          />

          <ClueDetailDrawer
            target={selectedDrawerTarget}
            open={Boolean(selectedDrawerTarget)}
            onClose={() => setSelectedActionId(null)}
            busy={busy}
            nav={
              activeActionPageIndex >= 0
                ? {
                    index: activeActionPageIndex,
                    total: actionPager.pageItems.length,
                    onNavigate: (nextIdx) => {
                      const next = actionPager.pageItems[nextIdx]
                      if (next) setSelectedActionId(next.id)
                    },
                  }
                : undefined
            }
            onPromoteObservation={(obsId) => void handlePromoteObservation(obsId)}
            onArchiveObservation={(obsId) => void handleArchiveObservation(obsId)}
            onDissentStatus={(id, st) => void handleDissentStatus(id, st)}
            onPromoteRetroGroup={(ids) => void handlePromoteRetroGroup(ids)}
            onRetroGroupStatus={(ids, st) => void handleRetroGroupStatus(ids, st)}
          />
        </section>
      )}

      {subView === 'observations' && (
        <div
          role="tabpanel"
          id={tabPanelId(CLUES_SUB_TABS_ID, 'observations')}
          aria-labelledby={tabId(CLUES_SUB_TABS_ID, 'observations')}
          className="animate-tab-enter"
        >
          <CluesObservationsSubView
            observations={observations}
            busy={busy}
            onPromote={handlePromoteObservation}
            onArchive={handleArchiveObservation}
            onBulkArchive={handleBulkArchiveObs}
          />
        </div>
      )}

      {subView === 'dissents' && (
        <div
          role="tabpanel"
          id={tabPanelId(CLUES_SUB_TABS_ID, 'dissents')}
          aria-labelledby={tabId(CLUES_SUB_TABS_ID, 'dissents')}
          className="animate-tab-enter"
        >
          <CluesDissentsSubView
            dissents={dissents}
            busy={busy}
            onDissentStatus={handleDissentStatus}
            onBulkDissents={handleBulkDissents}
          />
        </div>
      )}

      {subView === 'retros' && (
        <div
          role="tabpanel"
          id={tabPanelId(CLUES_SUB_TABS_ID, 'retros')}
          aria-labelledby={tabId(CLUES_SUB_TABS_ID, 'retros')}
          className="animate-tab-enter"
        >
          <CluesRetrosSubView
            retros={retros}
            busy={busy}
            onPromoteGroup={handlePromoteRetroGroup}
            onBulkPromoteGroups={handleBulkPromoteRetroGroups}
            onGroupStatus={handleRetroGroupStatus}
          />
        </div>
      )}
    </div>
  )
}
