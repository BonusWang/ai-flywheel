import React, { useEffect, useMemo, useState } from 'react'
import { CheckCheck, Eye, EyeOff, GitBranch } from 'lucide-react'
import { dictLabel, useDicts } from '../../lib/DictsContext'
import { RULE_STATUS_LABELS, formatDateYMD } from '../../lib/labels'
import type { DissentRecord } from '../../types'
import { ListToolbar, PaginationBar, usePagination } from '../ListControls'
import { SegmentedFilterGroup } from '../PageLayout'
import { StatusBadge } from '../StatusBadge'
import { ActionMenu } from '../ui/ActionMenu'
import { ClueDetailDrawer, getDissentTargetStatus } from './ClueDetailDrawer'
import { DISSENT_TARGET_LABELS, byCreatedDesc } from './cluesUtils'

interface Props {
  dissents: DissentRecord[]
  busy: boolean
  onDissentStatus: (dissentId: string, status: 'merged' | 'dismissed') => void
  onBulkDissents: (ids: string[], status: 'merged' | 'dismissed') => Promise<boolean>
}

export const CluesDissentsSubView: React.FC<Props> = ({
  dissents,
  busy,
  onDissentStatus: handleDissentStatus,
  onBulkDissents: onBulkDissentsProp,
}) => {
  const dicts = useDicts()
  const [query, setQuery] = useState('')
  const [dissentStatus, setDissentStatus] = useState<string>('open')
  const [selectedDissents, setSelectedDissents] = useState<string[]>([])
  const [inspectDissentId, setInspectDissentId] = useState<string | null>(null)

  const statusCounts = useMemo(() => {
    const counts = { all: dissents.length, open: 0, merged: 0, dismissed: 0 }
    for (const d of dissents) {
      if (d.status === 'open') counts.open += 1
      else if (d.status === 'merged') counts.merged += 1
      else if (d.status === 'dismissed') counts.dismissed += 1
    }
    return counts
  }, [dissents])

  const filteredDissents = useMemo(() => {
    const q = query.trim().toLowerCase()
    return dissents
      .filter((d) => (dissentStatus === 'all' ? true : d.status === dissentStatus))
      .filter((d) =>
        !q
          ? true
          : `${d.counter_claim} ${d.condition_scope} ${d.target_title || ''} ${d.target_id} ${d.evidence_pointer}`
              .toLowerCase()
              .includes(q)
      )
      .sort((a, b) => byCreatedDesc(a.created_at, b.created_at))
  }, [dissents, dissentStatus, query])

  const dissentPager = usePagination(filteredDissents, 10)

  const openDissentIdSet = useMemo(
    () => new Set(dissents.filter((d) => d.status === 'open').map((d) => d.dissent_id)),
    [dissents]
  )

  const activeSelectedDissents = useMemo(
    () => selectedDissents.filter((id) => openDissentIdSet.has(id)),
    [selectedDissents, openDissentIdSet]
  )

  const inspectedDissent = useMemo(
    () =>
      inspectDissentId ? dissents.find((d) => d.dissent_id === inspectDissentId) ?? null : null,
    [dissents, inspectDissentId]
  )

  useEffect(() => {
    if (inspectDissentId && !inspectedDissent) {
      setInspectDissentId(null)
    }
  }, [inspectDissentId, inspectedDissent])

  const activePageIndex = useMemo(
    () =>
      inspectDissentId
        ? dissentPager.pageItems.findIndex((d) => d.dissent_id === inspectDissentId)
        : -1,
    [dissentPager.pageItems, inspectDissentId]
  )

  const toggleSelect = (id: string) => {
    setSelectedDissents((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    )
  }

  const handleBulkDissents = async (ids: string[], status: 'merged' | 'dismissed') => {
    const ok = await onBulkDissentsProp(ids, status)
    if (ok) setSelectedDissents([])
  }

  return (
    <section key="sub-dissents" className="animate-tab-enter space-y-3">
      <div className="flex items-center gap-2 text-[12px] text-ink-3 px-0.5">
        <GitBranch className="w-3.5 h-3.5 text-amber-ink shrink-0" />
        <span>
          <strong className="text-ink font-medium">规则分歧与反例</strong>
          ：既有规则在特定场景不适用时保留反例不直接覆盖。已补充进规则请标「已纳入规则」，无效反例可「忽略」。
        </span>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <SegmentedFilterGroup
          size="sm"
          ariaLabel="分歧状态筛选"
          items={[
            { key: 'open', label: '待处理', count: statusCounts.open },
            { key: 'all', label: '全部', count: statusCounts.all },
            { key: 'merged', label: '已纳入规则', count: statusCounts.merged },
            { key: 'dismissed', label: '已忽略', count: statusCounts.dismissed },
          ]}
          active={dissentStatus}
          onChange={(next) => {
            setDissentStatus(next)
            setSelectedDissents([])
            dissentPager.resetPage()
          }}
        />
      </div>

      <ListToolbar
        query={query}
        onQueryChange={(q) => {
          setQuery(q)
          dissentPager.resetPage()
        }}
        placeholder="搜索反例内容、适用边界或关联规则…"
        enableSlashShortcut
        hasActiveFilters={Boolean(query.trim()) || dissentStatus !== 'open'}
        onResetFilters={() => {
          setQuery('')
          setDissentStatus('open')
          setSelectedDissents([])
          dissentPager.resetPage()
        }}
        actions={
          activeSelectedDissents.length > 0 ? (
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleBulkDissents(activeSelectedDissents, 'merged')}
                className="pressable h-8 px-2.5 rounded-[var(--radius-control)] bg-ok-soft text-ok-ink border border-ok/25 text-[12px] font-medium disabled:opacity-50"
              >
                批量纳入规则 ({activeSelectedDissents.length})
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleBulkDissents(activeSelectedDissents, 'dismissed')}
                className="btn-secondary"
              >
                批量忽略
              </button>
            </div>
          ) : null
        }
      />

      {filteredDissents.length === 0 ? (
        <div className="wb-list py-12 px-6 text-center text-[13px] text-ink-4">
          当前没有符合条件的规则分歧记录。
        </div>
      ) : (
        <div className="wb-list divide-y divide-line-soft">
          {dissentPager.pageItems.map((d) => {
            const checked = selectedDissents.includes(d.dissent_id)
            const isActive = inspectDissentId === d.dissent_id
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
                key={d.dissent_id}
                data-active={isActive ? 'true' : undefined}
                data-checked={checked ? 'true' : undefined}
                onClick={() => setInspectDissentId(d.dissent_id)}
                className="wb-row group flex items-center justify-between gap-3 px-4 py-2.5 cursor-pointer"
              >
                <div className="flex items-start gap-2.5 min-w-0 flex-1">
                  {d.status === 'open' && (
                    <input
                      type="checkbox"
                      aria-label={`选择分歧：${d.counter_claim}`}
                      checked={checked}
                      onClick={(e) => e.stopPropagation()}
                      onChange={() => toggleSelect(d.dissent_id)}
                      className="mt-1 size-3.5 accent-[var(--accent)] cursor-pointer shrink-0"
                    />
                  )}
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex items-center gap-2 min-w-0">
                      <StatusBadge status={d.status} variant="dot" />
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          setInspectDissentId(d.dissent_id)
                        }}
                        className="min-w-0 text-left text-[13.5px] font-medium text-ink truncate group-hover:text-accent-ink transition-colors duration-150"
                      >
                        {d.counter_claim}
                      </button>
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
                </div>

                <div
                  className="flex items-center gap-1.5 shrink-0"
                  onClick={(e) => e.stopPropagation()}
                >
                  {d.status === 'open' && (
                    <div className="wb-row-actions flex items-center gap-1">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleDissentStatus(d.dissent_id, 'merged')}
                        className="pressable h-7 px-2.5 rounded-[var(--radius-mark)] bg-ok-soft text-ok-ink text-[11.5px] font-medium hover:opacity-90 disabled:opacity-50"
                      >
                        已纳入规则
                      </button>
                    </div>
                  )}

                  <ActionMenu
                    ariaLabel={`更多操作：${d.counter_claim}`}
                    disabled={busy}
                    items={[
                      {
                        key: 'view',
                        label: '查看详情',
                        icon: <Eye className="w-3.5 h-3.5" />,
                        onSelect: () => setInspectDissentId(d.dissent_id),
                      },
                      ...(d.status === 'open'
                        ? [
                            {
                              key: 'merged',
                              label: '已纳入规则',
                              icon: <CheckCheck className="w-3.5 h-3.5" />,
                              onSelect: () => handleDissentStatus(d.dissent_id, 'merged'),
                            },
                            {
                              key: 'dismissed',
                              label: '忽略',
                              icon: <EyeOff className="w-3.5 h-3.5" />,
                              onSelect: () => handleDissentStatus(d.dissent_id, 'dismissed'),
                            },
                          ]
                        : []),
                    ]}
                  />
                </div>
              </div>
            )
          })}
        </div>
      )}

      <PaginationBar
        total={dissentPager.total}
        page={dissentPager.page}
        pageSize={dissentPager.pageSize}
        totalPages={dissentPager.totalPages}
        onPageChange={dissentPager.setPage}
        onPageSizeChange={dissentPager.setPageSize}
      />

      <ClueDetailDrawer
        target={inspectedDissent ? { kind: 'dissent', dissent: inspectedDissent } : null}
        open={Boolean(inspectedDissent)}
        onClose={() => setInspectDissentId(null)}
        busy={busy}
        nav={
          activePageIndex >= 0
            ? {
                index: activePageIndex,
                total: dissentPager.pageItems.length,
                onNavigate: (nextIdx) => {
                  const next = dissentPager.pageItems[nextIdx]
                  if (next) setInspectDissentId(next.dissent_id)
                },
              }
            : undefined
        }
        onDissentStatus={handleDissentStatus}
      />
    </section>
  )
}
