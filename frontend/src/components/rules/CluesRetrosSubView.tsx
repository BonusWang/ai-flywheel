import React, { useEffect, useMemo, useState } from 'react'
import { ArrowUpRight, CheckCheck, Eye, EyeOff, Radar } from 'lucide-react'
import { dictLabel, useDicts } from '../../lib/DictsContext'
import { CLIENT_LABELS, RETRO_KIND_LABELS, formatDateYMD, labelOf } from '../../lib/labels'
import type { RetroItem } from '../../types'
import { ListToolbar, PaginationBar, usePagination } from '../ListControls'
import { SegmentedFilterGroup } from '../PageLayout'
import { StatusBadge } from '../StatusBadge'
import { ActionMenu } from '../ui/ActionMenu'
import { ConfirmButton } from '../ui/ConfirmButton'
import { ClueDetailDrawer } from './ClueDetailDrawer'
import { groupRetroItems, type RetroGroup } from './cluesUtils'

interface Props {
  retros: RetroItem[]
  busy: boolean
  onPromoteGroup: (ids: string[]) => Promise<boolean>
  onBulkPromoteGroups: (groups: RetroGroup[]) => Promise<boolean>
  onGroupStatus: (ids: string[], status: RetroItem['status']) => Promise<boolean>
}

export const CluesRetrosSubView: React.FC<Props> = ({
  retros,
  busy,
  onPromoteGroup,
  onBulkPromoteGroups,
  onGroupStatus,
}) => {
  const dicts = useDicts()
  const [query, setQuery] = useState('')
  const [retroStatus, setRetroStatus] = useState<string>('open')
  const [selectedRetroKeys, setSelectedRetroKeys] = useState<string[]>([])
  const [inspectGroupKey, setInspectGroupKey] = useState<string | null>(null)

  const statusCounts = useMemo(
    () => ({
      open: groupRetroItems(retros, 'open', '').length,
      all: groupRetroItems(retros, 'all', '').length,
      resolved: groupRetroItems(retros, 'resolved', '').length,
      dismissed: groupRetroItems(retros, 'dismissed', '').length,
    }),
    [retros]
  )

  const groupedRetros = useMemo(
    () => groupRetroItems(retros, retroStatus, query),
    [retros, retroStatus, query]
  )

  const suggestedNoiseIds = useMemo(
    () =>
      groupedRetros
        .filter((g) => g.openCount > 0 && g.advisory?.verdict === 'ignore')
        .flatMap((g) => g.ids),
    [groupedRetros]
  )

  const retroPager = usePagination(groupedRetros, 10)

  const openGroupKeySet = useMemo(
    () => new Set(groupedRetros.filter((g) => g.openCount > 0).map((g) => g.key)),
    [groupedRetros]
  )

  const activeSelectedRetroKeys = useMemo(
    () => selectedRetroKeys.filter((k) => openGroupKeySet.has(k)),
    [selectedRetroKeys, openGroupKeySet]
  )

  const inspectedGroup = useMemo(
    () => (inspectGroupKey ? groupedRetros.find((g) => g.key === inspectGroupKey) ?? null : null),
    [groupedRetros, inspectGroupKey]
  )

  useEffect(() => {
    if (inspectGroupKey && !inspectedGroup) {
      setInspectGroupKey(null)
    }
  }, [inspectGroupKey, inspectedGroup])

  const activePageIndex = useMemo(
    () =>
      inspectGroupKey ? retroPager.pageItems.findIndex((g) => g.key === inspectGroupKey) : -1,
    [retroPager.pageItems, inspectGroupKey]
  )

  const toggleSelect = (key: string) => {
    setSelectedRetroKeys((prev) =>
      prev.includes(key) ? prev.filter((x) => x !== key) : [...prev, key]
    )
  }

  const handleRetroGroupStatus = async (ids: string[], status: RetroItem['status']) => {
    const ok = await onGroupStatus(ids, status)
    if (ok) setSelectedRetroKeys([])
  }

  const handlePromoteRetroGroup = async (ids: string[]) => {
    const ok = await onPromoteGroup(ids)
    if (ok) setSelectedRetroKeys([])
  }

  const handleBulkPromoteRetroGroups = async (groups: RetroGroup[]) => {
    const ok = await onBulkPromoteGroups(groups)
    if (ok) setSelectedRetroKeys([])
  }

  return (
    <section key="sub-retros" className="animate-tab-enter space-y-3">
      <div className="flex items-start gap-2 text-[12px] text-ink-3 px-0.5">
        <Radar className="w-3.5 h-3.5 text-accent shrink-0 mt-0.5" />
        <span>
          <strong className="text-ink font-medium">全部实时线索</strong>
          ：关联会话在队列中时随下次沉淀自动结算；无关联待审会话的孤立线索会同步出现在「待拍板」，可按价值「转入错题观察池」、标记「已人工处理」或「忽略」。
        </span>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <SegmentedFilterGroup
          size="sm"
          ariaLabel="线索状态筛选"
          items={[
            { key: 'open', label: '待处理', count: statusCounts.open },
            { key: 'all', label: '全部', count: statusCounts.all },
            { key: 'resolved', label: '已处理', count: statusCounts.resolved },
            { key: 'dismissed', label: '已忽略', count: statusCounts.dismissed },
          ]}
          active={retroStatus}
          onChange={(next) => {
            setRetroStatus(next)
            setSelectedRetroKeys([])
            retroPager.resetPage()
          }}
        />
      </div>

      <ListToolbar
        query={query}
        onQueryChange={(q) => {
          setQuery(q)
          retroPager.resetPage()
        }}
        placeholder="搜索异常摘要、工具名或客户端…"
        enableSlashShortcut
        hasActiveFilters={Boolean(query.trim()) || retroStatus !== 'open'}
        onResetFilters={() => {
          setQuery('')
          setRetroStatus('open')
          setSelectedRetroKeys([])
          retroPager.resetPage()
        }}
        actions={
          <div className="flex flex-wrap items-center gap-1.5">
            {activeSelectedRetroKeys.length > 0 && (
              <>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    const groups = groupedRetros.filter((g) =>
                      activeSelectedRetroKeys.includes(g.key)
                    )
                    void handleBulkPromoteRetroGroups(groups)
                  }}
                  className="btn-primary-action h-8 px-2.5 rounded-[var(--radius-control)] text-[12px]"
                >
                  <ArrowUpRight className="w-3.5 h-3.5" />
                  批量转入错题池
                </button>
                <button
                  type="button"
                  disabled={busy}
                  title="仅标记已处理并结案，不再送入下次沉淀"
                  onClick={() => {
                    const ids = groupedRetros
                      .filter((g) => activeSelectedRetroKeys.includes(g.key))
                      .flatMap((g) => g.ids)
                    void handleRetroGroupStatus(ids, 'resolved')
                  }}
                  className="pressable inline-flex items-center gap-1 h-8 px-2.5 rounded-[var(--radius-control)] bg-ok-soft text-ok-ink border border-ok/25 text-[12px] font-medium"
                >
                  <CheckCheck className="w-3.5 h-3.5" />
                  批量已处理
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    const ids = groupedRetros
                      .filter((g) => activeSelectedRetroKeys.includes(g.key))
                      .flatMap((g) => g.ids)
                    void handleRetroGroupStatus(ids, 'dismissed')
                  }}
                  className="btn-secondary"
                >
                  <EyeOff className="w-3.5 h-3.5" />
                  批量忽略
                </button>
              </>
            )}
            {retroStatus === 'open' && suggestedNoiseIds.length > 0 && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleRetroGroupStatus(suggestedNoiseIds, 'dismissed')}
                className="btn-secondary"
              >
                一键忽略建议噪音 ({suggestedNoiseIds.length})
              </button>
            )}
            {retroStatus === 'open' && groupedRetros.length > 0 && (
              <ConfirmButton
                label="忽略本页全部"
                confirmLabel={`确认忽略本页 ${retroPager.pageItems.length} 组？`}
                disabled={busy}
                onConfirm={() =>
                  handleRetroGroupStatus(
                    retroPager.pageItems.flatMap((g) => g.ids),
                    'dismissed'
                  )
                }
                className="h-8 px-2.5 rounded-[var(--radius-control)] border border-line bg-surface text-ink-3 text-[12px] hover:border-hot/50 hover:text-hot disabled:opacity-50"
                confirmClassName="h-8 px-2.5 rounded-[var(--radius-control)] border border-hot bg-hot text-hot-contrast text-[12px] font-semibold"
              />
            )}
          </div>
        }
      />

      {groupedRetros.length === 0 ? (
        <div className="wb-list py-12 px-6 text-center text-[13px] text-ink-4">
          暂无符合条件的实时异常线索。
        </div>
      ) : (
        <div className="wb-list divide-y divide-line-soft">
          {retroPager.pageItems.map((group) => {
            const item = group.latest
            const isOpen = item.status === 'open' || item.status === 'in_review'
            const checked = selectedRetroKeys.includes(group.key)
            const isActive = inspectGroupKey === group.key
            const kindLabel = dictLabel(
              dicts,
              'signal_kind',
              item.kind,
              labelOf(RETRO_KIND_LABELS, item.kind)
            )
            const clientsLabel = group.clients
              .map((c) => dictLabel(dicts, 'client_type', c, labelOf(CLIENT_LABELS, c)))
              .join('、')

            return (
              <div
                key={group.key}
                data-active={isActive ? 'true' : undefined}
                data-checked={checked ? 'true' : undefined}
                onClick={() => setInspectGroupKey(group.key)}
                className="wb-row group flex items-center justify-between gap-3 px-4 py-2.5 cursor-pointer"
              >
                <div className="flex items-start gap-2.5 min-w-0 flex-1">
                  {isOpen && (
                    <input
                      type="checkbox"
                      aria-label={`选择异常线索：${group.advisory?.normalized_summary || item.summary}`}
                      checked={checked}
                      onClick={(e) => e.stopPropagation()}
                      onChange={() => toggleSelect(group.key)}
                      className="mt-1 size-3.5 accent-[var(--accent)] cursor-pointer shrink-0"
                    />
                  )}
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex items-center gap-2 min-w-0">
                      <StatusBadge status={item.status} variant="dot" />
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          setInspectGroupKey(group.key)
                        }}
                        className="min-w-0 text-left text-[13.5px] font-medium text-ink truncate group-hover:text-accent-ink transition-colors duration-150"
                      >
                        {group.advisory?.normalized_summary || item.summary}
                      </button>

                      {isOpen &&
                        (group.hasQueuedSession ? (
                          <span
                            className="shrink-0 px-1.5 py-0.5 rounded-[var(--radius-mark)] bg-ok-soft text-ok-ink text-[10.5px] font-medium cursor-help"
                            title="关联会话当前在待提炼队列中，下次批次 P05 结算时将自动结案"
                          >
                            随下次沉淀自动结算
                          </span>
                        ) : (
                          <span
                            className="shrink-0 px-1.5 py-0.5 rounded-[var(--radius-mark)] bg-bg-sunk border border-line-soft text-ink-3 text-[10.5px] font-medium cursor-help"
                            title="关联会话不在待提炼队列中（如未归档或独立上报），不会自动结算，需人工处置"
                          >
                            无关联待审会话
                          </span>
                        ))}

                      {group.count > 1 && (
                        <span className="shrink-0 px-1.5 py-0.5 rounded-[var(--radius-mark)] bg-amber-soft text-amber-ink text-[10.5px] font-semibold num">
                          ×{group.count}
                        </span>
                      )}
                    </div>

                    <div className="wb-meta">
                      <span>{kindLabel}</span>
                      {clientsLabel && <span className="wb-dot-sep">{clientsLabel}</span>}
                      {item.tool_name && (
                        <span className="wb-dot-sep mono">{item.tool_name}</span>
                      )}
                      {group.maxAttempt > 0 && (
                        <span className="wb-dot-sep num">最高连试 {group.maxAttempt} 次</span>
                      )}
                      {group.advisory && (
                        <span
                          className={`wb-dot-sep truncate max-w-[280px] ${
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
                      <span className="wb-dot-sep num">{formatDateYMD(item.created_at)}</span>
                    </div>
                  </div>
                </div>

                <div
                  className="flex items-center gap-1.5 shrink-0"
                  onClick={(e) => e.stopPropagation()}
                >
                  {isOpen && (
                    <div className="wb-row-actions flex items-center gap-1">
                      {group.advisory?.verdict === 'keep' ? (
                        <>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handlePromoteRetroGroup(group.ids)}
                            className="pressable inline-flex items-center gap-1 h-7 px-2.5 rounded-[var(--radius-mark)] bg-accent text-accent-contrast text-[11.5px] font-medium hover:bg-accent-ink disabled:opacity-50"
                          >
                            <ArrowUpRight className="w-3 h-3" />
                            转入错题观察池
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            title="仅标记已处理并结案，不再送入下次沉淀"
                            onClick={() => void handleRetroGroupStatus(group.ids, 'resolved')}
                            className="pressable h-7 px-2 rounded-[var(--radius-mark)] border border-line bg-surface text-ink-3 text-[11.5px] hover:text-ink disabled:opacity-50"
                          >
                            已人工处理
                          </button>
                        </>
                      ) : group.advisory?.verdict === 'ignore' ? (
                        <>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleRetroGroupStatus(group.ids, 'dismissed')}
                            className="pressable h-7 px-2.5 rounded-[var(--radius-mark)] bg-bg-sunk border border-line-strong text-ink text-[11.5px] font-medium hover:bg-surface disabled:opacity-50"
                          >
                            忽略
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            title="仅标记已处理并结案，不再送入下次沉淀"
                            onClick={() => void handleRetroGroupStatus(group.ids, 'resolved')}
                            className="pressable h-7 px-2 rounded-[var(--radius-mark)] border border-line bg-surface text-ink-3 text-[11.5px] hover:text-ink disabled:opacity-50"
                          >
                            已人工处理
                          </button>
                        </>
                      ) : (
                        <>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handlePromoteRetroGroup(group.ids)}
                            className="pressable inline-flex items-center gap-1 h-7 px-2 rounded-[var(--radius-mark)] border border-line bg-surface text-ink text-[11.5px] font-medium hover:border-accent hover:text-accent disabled:opacity-50"
                          >
                            <ArrowUpRight className="w-3 h-3" />
                            转入错题观察池
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            title="仅标记已处理并结案，不再送入下次沉淀"
                            onClick={() => void handleRetroGroupStatus(group.ids, 'resolved')}
                            className="pressable h-7 px-2 rounded-[var(--radius-mark)] bg-ok-soft text-ok-ink text-[11.5px] font-medium hover:opacity-90 disabled:opacity-50"
                          >
                            已人工处理
                          </button>
                        </>
                      )}
                    </div>
                  )}

                  <ActionMenu
                    ariaLabel="线索操作菜单"
                    disabled={busy}
                    items={[
                      {
                        key: 'view',
                        label: '查看详情',
                        icon: <Eye className="w-3.5 h-3.5" />,
                        onSelect: () => setInspectGroupKey(group.key),
                      },
                      ...(isOpen
                        ? [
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
                                group.count > 1
                                  ? `整组已人工处理 (${group.count})`
                                  : '已人工处理',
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
        total={retroPager.total}
        page={retroPager.page}
        pageSize={retroPager.pageSize}
        totalPages={retroPager.totalPages}
        onPageChange={retroPager.setPage}
        onPageSizeChange={retroPager.setPageSize}
      />

      <ClueDetailDrawer
        target={inspectedGroup ? { kind: 'retro', group: inspectedGroup } : null}
        open={Boolean(inspectedGroup)}
        onClose={() => setInspectGroupKey(null)}
        busy={busy}
        nav={
          activePageIndex >= 0
            ? {
                index: activePageIndex,
                total: retroPager.pageItems.length,
                onNavigate: (nextIdx) => {
                  const next = retroPager.pageItems[nextIdx]
                  if (next) setInspectGroupKey(next.key)
                },
              }
            : undefined
        }
        onPromoteRetroGroup={(ids) => void handlePromoteRetroGroup(ids)}
        onRetroGroupStatus={(ids, st) => void handleRetroGroupStatus(ids, st)}
      />
    </section>
  )
}
