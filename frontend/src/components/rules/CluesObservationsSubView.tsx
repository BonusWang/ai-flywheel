import React, { useEffect, useMemo, useState } from 'react'
import { Archive, ArrowUpRight, Eye } from 'lucide-react'
import { formatDateYMD } from '../../lib/labels'
import type { MistakeObservation } from '../../types'
import { ListToolbar, PaginationBar, usePagination } from '../ListControls'
import { SegmentedFilterGroup } from '../PageLayout'
import { StatusBadge } from '../StatusBadge'
import { ActionMenu } from '../ui/ActionMenu'
import { ClueDetailDrawer } from './ClueDetailDrawer'
import { byCreatedDesc } from './cluesUtils'

interface Props {
  observations: MistakeObservation[]
  busy: boolean
  onPromote: (obsId: string) => void
  onArchive: (obsId: string) => void
  onBulkArchive: (ids: string[]) => Promise<boolean>
}

export const CluesObservationsSubView: React.FC<Props> = ({
  observations,
  busy,
  onPromote: handlePromoteObservation,
  onArchive: handleArchiveObservation,
  onBulkArchive,
}) => {
  const [query, setQuery] = useState('')
  const [obsStatus, setObsStatus] = useState<string>('observing')
  const [obsSeverity, setObsSeverity] = useState<string>('all')
  const [selectedObs, setSelectedObs] = useState<string[]>([])
  const [inspectObsId, setInspectObsId] = useState<string | null>(null)

  const statusCounts = useMemo(() => {
    const counts = { all: observations.length, observing: 0, promoted: 0, archived: 0 }
    for (const o of observations) {
      if (o.status === 'observing') counts.observing += 1
      else if (o.status === 'promoted') counts.promoted += 1
      else if (o.status === 'archived') counts.archived += 1
    }
    return counts
  }, [observations])

  const filteredObs = useMemo(() => {
    const q = query.trim().toLowerCase()
    return observations
      .filter((o) => (obsStatus === 'all' ? true : o.status === obsStatus))
      .filter((o) => (obsSeverity === 'all' ? true : o.severity_grade === obsSeverity))
      .filter((o) =>
        !q
          ? true
          : `${o.title} ${o.root_cause_key} ${o.thinking_root_cause} ${o.truth}`
              .toLowerCase()
              .includes(q)
      )
      .sort((a, b) => byCreatedDesc(a.created_at, b.created_at))
  }, [observations, obsStatus, obsSeverity, query])

  const obsPager = usePagination(filteredObs, 10)

  const observingIdSet = useMemo(
    () => new Set(observations.filter((o) => o.status === 'observing').map((o) => o.obs_id)),
    [observations]
  )

  const activeSelectedObs = useMemo(
    () => selectedObs.filter((id) => observingIdSet.has(id)),
    [selectedObs, observingIdSet]
  )

  const inspectedObs = useMemo(
    () => (inspectObsId ? observations.find((o) => o.obs_id === inspectObsId) ?? null : null),
    [observations, inspectObsId]
  )

  useEffect(() => {
    if (inspectObsId && !inspectedObs) {
      setInspectObsId(null)
    }
  }, [inspectObsId, inspectedObs])

  const activePageIndex = useMemo(
    () => (inspectObsId ? obsPager.pageItems.findIndex((o) => o.obs_id === inspectObsId) : -1),
    [obsPager.pageItems, inspectObsId]
  )

  const toggleSelect = (id: string) => {
    setSelectedObs((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const handleBulkArchiveObs = async (ids: string[]) => {
    const ok = await onBulkArchive(ids)
    if (ok) setSelectedObs([])
  }

  return (
    <section key="sub-obs" className="animate-tab-enter space-y-3">
      <p className="text-[12px] text-ink-3 px-0.5">
        <strong className="text-ink font-medium">系统自动流转（事不过三）</strong>
        ：普通失误按根因自动计数，满 3 次自动晋升规则，超 30 天未复发的低危错题由周五精简自动归档。
      </p>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <SegmentedFilterGroup
          size="sm"
          ariaLabel="错题状态筛选"
          items={[
            { key: 'observing', label: '观察中', count: statusCounts.observing },
            { key: 'all', label: '全部', count: statusCounts.all },
            { key: 'promoted', label: '已升规则', count: statusCounts.promoted },
            { key: 'archived', label: '已归档', count: statusCounts.archived },
          ]}
          active={obsStatus}
          onChange={(next) => {
            setObsStatus(next)
            setSelectedObs([])
            obsPager.resetPage()
          }}
        />
      </div>

      <ListToolbar
        query={query}
        onQueryChange={(q) => {
          setQuery(q)
          obsPager.resetPage()
        }}
        placeholder="搜索错题标题、根因或做法…"
        enableSlashShortcut
        hasActiveFilters={
          Boolean(query.trim()) || obsStatus !== 'observing' || obsSeverity !== 'all'
        }
        onResetFilters={() => {
          setQuery('')
          setObsStatus('observing')
          setObsSeverity('all')
          setSelectedObs([])
          obsPager.resetPage()
        }}
        actions={
          activeSelectedObs.length > 0 ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleBulkArchiveObs(activeSelectedObs)}
              className="btn-secondary hover:!border-accent"
            >
              <Archive className="w-3.5 h-3.5" />
              批量归档 ({activeSelectedObs.length})
            </button>
          ) : null
        }
      >
        <select
          aria-label="错题级别筛选"
          value={obsSeverity}
          onChange={(e) => {
            setObsSeverity(e.target.value)
            setSelectedObs([])
            obsPager.resetPage()
          }}
          className="field-input h-8 px-2.5 text-[12px]"
        >
          <option value="all">全部级别</option>
          <option value="red_silent">漏检失误</option>
          <option value="yellow_caught">自查拦截</option>
          <option value="green_minor">轻微</option>
        </select>
      </ListToolbar>

      {filteredObs.length === 0 ? (
        <div className="wb-list py-12 px-6 text-center text-[13px] text-ink-4">
          没有符合条件的错题记录。
        </div>
      ) : (
        <div className="wb-list divide-y divide-line-soft">
          {obsPager.pageItems.map((obs) => {
            const checked = selectedObs.includes(obs.obs_id)
            const isActive = inspectObsId === obs.obs_id
            const highPriority = obs.severity_grade === 'red_silent' || obs.occurrence_count >= 3

            return (
              <div
                key={obs.obs_id}
                data-active={isActive ? 'true' : undefined}
                data-checked={checked ? 'true' : undefined}
                onClick={() => setInspectObsId(obs.obs_id)}
                className="wb-row group flex items-center justify-between gap-3 px-4 py-2.5 cursor-pointer"
              >
                <div className="flex items-start gap-2.5 min-w-0 flex-1">
                  {obs.status === 'observing' && (
                    <input
                      type="checkbox"
                      aria-label={`选择错题：${obs.title}`}
                      checked={checked}
                      onClick={(e) => e.stopPropagation()}
                      onChange={() => toggleSelect(obs.obs_id)}
                      className="mt-1 size-3.5 accent-[var(--accent)] cursor-pointer shrink-0"
                    />
                  )}
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex items-center gap-2 min-w-0">
                      <StatusBadge status={obs.severity_grade} variant="dot" />
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          setInspectObsId(obs.obs_id)
                        }}
                        className="min-w-0 text-left text-[13.5px] font-medium text-ink truncate group-hover:text-accent-ink transition-colors duration-150"
                      >
                        {obs.title}
                      </button>
                      {obs.status !== 'observing' && (
                        <StatusBadge status={obs.status} variant="dot" className="shrink-0" />
                      )}
                    </div>
                    <div className="wb-meta">
                      <span className="num">复现 {obs.occurrence_count}/3</span>
                      <span className="wb-dot-sep mono truncate max-w-[260px]">
                        {obs.root_cause_key}
                      </span>
                      {obs.session_keys.length > 0 && (
                        <span className="wb-dot-sep num">{obs.session_keys.length} 段会话</span>
                      )}
                      <span className="wb-dot-sep num">{formatDateYMD(obs.created_at)}</span>
                    </div>
                  </div>
                </div>

                <div
                  className="flex items-center gap-1.5 shrink-0"
                  onClick={(e) => e.stopPropagation()}
                >
                  {obs.status === 'observing' && (
                    <div className="wb-row-actions flex items-center gap-1">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handlePromoteObservation(obs.obs_id)}
                        className={
                          highPriority
                            ? 'pressable inline-flex items-center gap-1 h-7 px-2.5 rounded-[var(--radius-mark)] bg-accent-soft text-accent-ink text-[11.5px] font-medium hover:bg-accent/20 disabled:opacity-50'
                            : 'pressable h-7 px-2 rounded-[var(--radius-mark)] border border-line bg-surface text-ink-3 text-[11.5px] hover:border-line-strong hover:text-ink disabled:opacity-50'
                        }
                      >
                        {highPriority && <ArrowUpRight className="w-3 h-3" />}
                        {highPriority ? '升为规则' : '提前升规则'}
                      </button>
                    </div>
                  )}

                  <ActionMenu
                    ariaLabel={`更多操作：${obs.title}`}
                    disabled={busy}
                    items={[
                      {
                        key: 'view',
                        label: '查看详情',
                        icon: <Eye className="w-3.5 h-3.5" />,
                        onSelect: () => setInspectObsId(obs.obs_id),
                      },
                      ...(obs.status === 'observing'
                        ? [
                            {
                              key: 'promote',
                              label: highPriority ? '升为规则' : '提前升规则',
                              icon: <ArrowUpRight className="w-3.5 h-3.5" />,
                              onSelect: () => handlePromoteObservation(obs.obs_id),
                            },
                            {
                              key: 'archive',
                              label: '归档',
                              icon: <Archive className="w-3.5 h-3.5" />,
                              onSelect: () => handleArchiveObservation(obs.obs_id),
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
        total={obsPager.total}
        page={obsPager.page}
        pageSize={obsPager.pageSize}
        totalPages={obsPager.totalPages}
        onPageChange={obsPager.setPage}
        onPageSizeChange={obsPager.setPageSize}
      />

      <ClueDetailDrawer
        target={inspectedObs ? { kind: 'observation', obs: inspectedObs } : null}
        open={Boolean(inspectedObs)}
        onClose={() => setInspectObsId(null)}
        busy={busy}
        nav={
          activePageIndex >= 0
            ? {
                index: activePageIndex,
                total: obsPager.pageItems.length,
                onNavigate: (nextIdx) => {
                  const next = obsPager.pageItems[nextIdx]
                  if (next) setInspectObsId(next.obs_id)
                },
              }
            : undefined
        }
        onPromoteObservation={handlePromoteObservation}
        onArchiveObservation={handleArchiveObservation}
      />
    </section>
  )
}
