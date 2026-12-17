import React, { useEffect, useMemo, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { api } from '../../api'
import { useDicts } from '../../lib/DictsContext'
import { errorMessage } from '../../lib/errors'
import {
  CLIENT_LABELS,
  INGRESS_CHANNEL_LABELS,
  QUEUE_STATUS_LABELS,
  dictLabels,
  labelOf,
} from '../../lib/labels'
import type {
  AuditEventRecord,
  DistillQueueItem,
  QueueAction,
  QueueStatus,
  QueueSummary,
  SessionRecord,
} from '../../types'
import { ListToolbar, PaginationBar, usePagination } from '../ListControls'
import { useToast } from '../ui/Toast'
import { QueueBulkIsland } from './QueueBulkControls'
import { QueueDetailDrawer } from './QueueDetailDrawer'
import { QueueGroupRow, type QueueGroup } from './QueueGroupRow'
import { ACTION_LABELS, QueueRow } from './QueueRow'

const STATUS_DOT_COLOR: Record<QueueStatus, string> = {
  queued: 'bg-accent',
  processing: 'bg-amber',
  processed: 'bg-ok',
  excluded: 'bg-ink-4',
  withdrawn: 'bg-ink-4',
  dead_letter: 'bg-hot',
}

const HISTORICAL_STATUSES = new Set(['processed', 'excluded', 'withdrawn', 'all'])

export const QueueInventoryPanel: React.FC<{
  items: DistillQueueItem[]
  total: number
  summary: QueueSummary
  loading: boolean
  sessions: SessionRecord[]
  statusFilter: string
  onStatusFilterChange: (status: string) => void
  busy: boolean
  onRefresh: () => Promise<void> | void
  onTriggerQueueIds: (queueIds: string[]) => void
  onJumpToRun: (runId: string) => void
}> = ({
  items,
  total,
  summary,
  loading,
  sessions,
  statusFilter,
  onStatusFilterChange,
  busy,
  onRefresh,
  onTriggerQueueIds,
  onJumpToRun,
}) => {
  const toast = useToast()
  const dicts = useDicts()
  const [query, setQuery] = useState('')
  const [clientFilter, setClientFilter] = useState('all')
  const [channelFilter, setChannelFilter] = useState('all')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [inspectId, setInspectId] = useState<string | null>(null)
  const [eventsByItem, setEventsByItem] = useState<Record<string, AuditEventRecord[]>>({})
  const [loadingTrailId, setLoadingTrailId] = useState<string | null>(null)
  const [actingId, setActingId] = useState<string | null>(null)
  const [bulkBusy, setBulkBusy] = useState(false)
  const [expandedGroupKeys, setExpandedGroupKeys] = useState<Set<string>>(new Set())

  const statusLabels = useMemo(
    () => dictLabels(dicts, 'queue_status', QUEUE_STATUS_LABELS),
    [dicts]
  )
  const channelLabels = useMemo(
    () => dictLabels(dicts, 'ingress_channel', INGRESS_CHANNEL_LABELS),
    [dicts]
  )
  const clientLabels = useMemo(
    () => dictLabels(dicts, 'client_type', CLIENT_LABELS),
    [dicts]
  )
  const priorityLabels = useMemo(() => dictLabels(dicts, 'priority_level', {}), [dicts])
  const excludeReasonLabels = useMemo(
    () => dictLabels(dicts, 'exclude_reason', {}),
    [dicts]
  )

  const sessionByKey = useMemo(
    () => new Map(sessions.map((s) => [s.session_key, s])),
    [sessions]
  )

  const clientOptions = useMemo(() => {
    const keys = new Set<string>(items.map((item) => item.client))
    for (const k of Object.keys(summary.by_client)) keys.add(k)
    return Array.from(keys).sort((a, b) => {
      const qa = summary.by_client[a]?.queued ?? 0
      const qb = summary.by_client[b]?.queued ?? 0
      if (qb !== qa) return qb - qa
      const ta = summary.by_client[a]?.total ?? 0
      const tb = summary.by_client[b]?.total ?? 0
      if (tb !== ta) return tb - ta
      return a.localeCompare(b)
    })
  }, [items, summary.by_client])

  const channelOptions = useMemo(
    () => Array.from(new Set(items.map((item) => item.ingress_channel))).sort(),
    [items]
  )

  const primaryStatusItems = useMemo(() => {
    const byStatus = summary.by_status
    const list: Array<{ key: string; label: string; count: number; dot: string }> = [
      {
        key: 'queued',
        label: '待整理',
        count: byStatus.queued ?? 0,
        dot: STATUS_DOT_COLOR.queued,
      },
    ]
    if ((byStatus.processing ?? 0) > 0 || statusFilter === 'processing') {
      list.push({
        key: 'processing',
        label: labelOf(statusLabels, 'processing', '处理中'),
        count: byStatus.processing ?? 0,
        dot: STATUS_DOT_COLOR.processing,
      })
    }
    if ((byStatus.dead_letter ?? 0) > 0 || statusFilter === 'dead_letter') {
      list.push({
        key: 'dead_letter',
        label: labelOf(statusLabels, 'dead_letter', '死信'),
        count: byStatus.dead_letter ?? 0,
        dot: STATUS_DOT_COLOR.dead_letter,
      })
    }
    return list
  }, [summary.by_status, statusLabels, statusFilter])

  const isHistoricalView = HISTORICAL_STATUSES.has(statusFilter)
  const historyTotal =
    (summary.by_status.processed ?? 0) +
    (summary.by_status.excluded ?? 0) +
    (summary.by_status.withdrawn ?? 0)

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return items.filter((item) => {
      if (statusFilter && statusFilter !== 'all' && item.status !== statusFilter) return false
      if (clientFilter !== 'all' && item.client !== clientFilter) return false
      if (channelFilter !== 'all' && item.ingress_channel !== channelFilter) return false
      if (!needle) return true
      const haystack = [
        item.title,
        item.session_key,
        item.project,
        item.workspace,
        item.exclude_reason_detail,
        item.focus_note,
        item.run_id ?? '',
      ]
        .join(' ')
        .toLowerCase()
      return haystack.includes(needle)
    })
  }, [items, statusFilter, clientFilter, channelFilter, query])

  const itemById = useMemo(
    () => new Map(items.map((item) => [item.queue_id, item])),
    [items]
  )

  const toggleGroupExpand = (rootKey: string) => {
    setExpandedGroupKeys((prev) => {
      const next = new Set(prev)
      if (next.has(rootKey)) next.delete(rootKey)
      else next.add(rootKey)
      return next
    })
  }

  const groups = useMemo(() => {
    const map = new Map<string, DistillQueueItem[]>()
    for (const item of filtered) {
      const rootKey = item.parent_session_key || item.session_key
      const existing = map.get(rootKey)
      if (existing) existing.push(item)
      else map.set(rootKey, [item])
    }
    const result: QueueGroup[] = []
    for (const [rootKey, groupItems] of map.entries()) {
      const chunks = groupItems
        .filter((i) => !i.is_subagent)
        .sort((a, b) => a.chunk_index - b.chunk_index)
      const subagents = groupItems.filter((i) => i.is_subagent)
      const primaryItem = chunks[0] || groupItems[0]
      result.push({ rootKey, primaryItem, items: groupItems, chunks, subagents })
    }
    return result
  }, [filtered])

  const pager = usePagination(groups, 10)
  const hasSecondaryFilters =
    Boolean(query.trim()) || clientFilter !== 'all' || channelFilter !== 'all'
  const hasFilters = hasSecondaryFilters || statusFilter !== 'queued'

  // Flatten visible page rows for ↑/↓ & J/K drawer navigation
  const navigableItems = useMemo(() => {
    const list: DistillQueueItem[] = []
    for (const group of pager.pageItems) {
      const isGroup =
        group.items.length > 1 || group.subagents.length > 0 || group.chunks.length > 1
      if (isGroup && expandedGroupKeys.has(group.rootKey)) {
        list.push(...group.items)
      } else {
        list.push(group.primaryItem)
      }
    }
    return list
  }, [pager.pageItems, expandedGroupKeys])

  const inspectedItem = inspectId ? itemById.get(inspectId) ?? null : null
  const inspectIndex = inspectId
    ? navigableItems.findIndex((i) => i.queue_id === inspectId)
    : -1

  useEffect(() => {
    pager.resetPage()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, statusFilter, clientFilter, channelFilter])

  useEffect(() => {
    if (inspectId && !itemById.has(inspectId)) {
      setInspectId(null)
    }
  }, [inspectId, itemById])

  useEffect(() => {
    if (!inspectId || eventsByItem[inspectId]) return
    let cancelled = false
    setLoadingTrailId(inspectId)
    api
      .getQueueEvents(inspectId)
      .then((res) => {
        if (!cancelled) {
          setEventsByItem((prev) => ({ ...prev, [inspectId]: res.events }))
        }
      })
      .catch((e: unknown) => {
        if (!cancelled) {
          toast.push({ tone: 'error', message: errorMessage(e, '读取轨迹失败') })
          setEventsByItem((prev) => ({ ...prev, [inspectId]: [] }))
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingTrailId((cur) => (cur === inspectId ? null : cur))
        }
      })
    return () => {
      cancelled = true
    }
  }, [inspectId, eventsByItem, toast])

  useEffect(() => {
    setSelected((prev) => {
      if (prev.size === 0) return prev
      const alive = new Set(
        items
          .filter((i) => i.status !== 'processed' && i.status !== 'processing')
          .map((item) => item.queue_id)
      )
      const next = new Set(Array.from(prev).filter((id) => alive.has(id)))
      return next.size === prev.size ? prev : next
    })
  }, [items])

  const toggleChecked = (queueId: string) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(queueId)) next.delete(queueId)
      else next.add(queueId)
      return next
    })
  }

  const runItemAction = async (item: DistillQueueItem, action: QueueAction) => {
    setActingId(item.queue_id)
    try {
      if (action === 'clear_opt_out') {
        await api.queueItemAction(item.queue_id, 'clear_opt_out')
        await api.queueItemAction(item.queue_id, 'requeue')
        toast.push('已恢复整理并重新加入队列')
      } else {
        await api.queueItemAction(item.queue_id, action)
        const undoAction =
          action === 'exclude' || action === 'withdraw'
            ? async () => {
                await api.queueItemAction(item.queue_id, 'requeue')
                await onRefresh()
                toast.push('已撤销，重新放回待整理队列')
              }
            : action === 'opt_out'
              ? async () => {
                  await api.queueItemAction(item.queue_id, 'clear_opt_out')
                  await api.queueItemAction(item.queue_id, 'requeue')
                  await onRefresh()
                  toast.push('已撤销「不再整理」')
                }
              : undefined
        toast.push({
          message: `已${ACTION_LABELS[action]}：「${item.title || item.session_key}」`,
          onUndo: undoAction,
        })
      }
      setEventsByItem((prev) => {
        const next = { ...prev }
        delete next[item.queue_id]
        return next
      })
      await onRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '操作失败') })
    } finally {
      setActingId(null)
    }
  }

  const runBulkAction = async (action: QueueAction, targetIds?: string[]) => {
    const ids = targetIds ?? Array.from(selected)
    if (ids.length === 0) return
    setBulkBusy(true)
    try {
      const res = await api.queueBulkAction(ids, action)
      setSelected(new Set())
      const undo =
        action === 'exclude'
          ? async () => {
              await api.queueBulkAction(ids, 'requeue')
              await onRefresh()
              toast.push(`已撤销，重新加入 ${ids.length} 段对话`)
            }
          : undefined
      toast.push({
        message: `已批量${ACTION_LABELS[action]} ${res.updated} 段对话`,
        onUndo: undo,
      })
      await onRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '批量操作失败') })
    } finally {
      setBulkBusy(false)
    }
  }

  const runBulkRestoreOptOut = async (ids: string[]) => {
    if (ids.length === 0) return
    setBulkBusy(true)
    try {
      await api.queueBulkAction(ids, 'clear_opt_out')
      const res = await api.queueBulkAction(ids, 'requeue')
      setSelected(new Set())
      toast.push(`已恢复整理并重新加入 ${res.updated} 段对话`)
      await onRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '恢复整理失败') })
    } finally {
      setBulkBusy(false)
    }
  }

  const triggerSelected = () => {
    const ids = Array.from(selected)
    if (ids.length === 0) return
    onTriggerQueueIds(ids)
    setSelected(new Set())
  }

  const resetAllFilters = () => {
    setQuery('')
    onStatusFilterChange('queued')
    setClientFilter('all')
    setChannelFilter('all')
  }

  const selectedItems = Array.from(selected)
    .map((id) => itemById.get(id))
    .filter((x): x is DistillQueueItem => Boolean(x))
  const queuedSelectedIds = selectedItems
    .filter((i) => i.status === 'queued')
    .map((i) => i.queue_id)
  const requeueableSelectedIds = selectedItems
    .filter(
      (i) =>
        (i.status === 'excluded' || i.status === 'withdrawn' || i.status === 'dead_letter') &&
        i.exclude_reason_code !== 'USER_OPT_OUT'
    )
    .map((i) => i.queue_id)
  const optOutSelectedIds = selectedItems
    .filter((i) => i.exclude_reason_code === 'USER_OPT_OUT')
    .map((i) => i.queue_id)

  const formatClientOption = (client: string) => {
    const name = labelOf(clientLabels, client, client)
    const bucket = summary.by_client[client]
    const queued =
      bucket?.queued ??
      items.filter((i) => i.client === client && i.status === 'queued').length
    const processed =
      bucket?.processed ??
      items.filter((i) => i.client === client && i.status === 'processed').length
    return `${name} (${queued} 待整理 / ${processed} 已结)`
  }

  const showControls = summary.total > 0 || items.length > 0 || statusFilter !== 'queued'
  const showToolbar = items.length > 0 || hasSecondaryFilters

  return (
    <div className="space-y-3">
      {/* Compact actionable-first status bar + secondary historical dropdown */}
      {showControls && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <div
              role="group"
              aria-label="按队列状态筛选"
              className="flex flex-wrap items-center gap-1"
            >
              {primaryStatusItems.map((st) => {
                const isActive = statusFilter === st.key
                return (
                  <button
                    key={st.key}
                    type="button"
                    aria-pressed={isActive}
                    onClick={() => onStatusFilterChange(st.key)}
                    className={`pressable inline-flex h-7 items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 text-[12px] transition-colors ${
                      isActive
                        ? 'bg-accent-soft font-semibold text-accent-ink'
                        : 'text-ink-3 hover:bg-bg-sunk hover:text-ink'
                    }`}
                  >
                    <span className={`size-1.5 rounded-full shrink-0 ${st.dot}`} />
                    <span>{st.label}</span>
                    <span
                      className={`num text-[11px] ${isActive ? 'text-accent-ink' : 'text-ink-4'}`}
                    >
                      {st.count}
                    </span>
                  </button>
                )
              })}
            </div>

            <span className="h-4 w-px bg-line mx-0.5" aria-hidden="true" />

            <select
              aria-label="历史记录"
              value={isHistoricalView ? statusFilter : ''}
              onChange={(e) => {
                const next = e.target.value
                onStatusFilterChange(next || 'queued')
              }}
              className={`field-input h-7 px-2.5 text-[12px] ${
                isHistoricalView
                  ? 'border-accent/45 bg-accent-soft/70 font-medium text-accent-ink'
                  : 'text-ink-3'
              }`}
            >
              <option value="" disabled>
                历史记录 ({historyTotal})
              </option>
              <option value="processed">
                {labelOf(statusLabels, 'processed', '已回顾结算')} (
                {summary.by_status.processed ?? 0})
              </option>
              <option value="excluded">
                {labelOf(statusLabels, 'excluded', '已排除')} ({summary.by_status.excluded ?? 0})
              </option>
              <option value="withdrawn">
                {labelOf(statusLabels, 'withdrawn', '已撤回')} ({summary.by_status.withdrawn ?? 0})
              </option>
              <option value="all">全部历史 ({summary.total})</option>
            </select>
          </div>

          <div className="flex items-center gap-2 text-[11.5px] text-ink-4 num">
            {loading ? (
              <span className="inline-flex items-center gap-1.5 text-ink-3">
                <Loader2 className="w-3 h-3 animate-spin" />
                <span>加载中…</span>
              </span>
            ) : (
              <>
                {statusFilter === 'queued' && summary.estimated_batches > 0 && (
                  <span>预计约 {summary.estimated_batches} 轮</span>
                )}
                {total > items.length && (
                  <span>
                    已展示最新 {items.length} / 共 {total} 条
                  </span>
                )}
              </>
            )}
          </div>
        </div>
      )}

      {showToolbar && (
        <ListToolbar
          query={query}
          onQueryChange={setQuery}
          placeholder="搜索对话标题、项目、工作区或批次号…"
          enableSlashShortcut
          hasActiveFilters={hasFilters}
          onResetFilters={resetAllFilters}
        >
          {clientOptions.length > 0 && (
            <select
              aria-label="来源工具筛选"
              value={clientFilter}
              onChange={(e) => setClientFilter(e.target.value)}
              className="field-input h-8 px-2.5 text-[12px]"
            >
              <option value="all">全部工具 ({summary.total || items.length})</option>
              {clientOptions.map((client) => (
                <option key={client} value={client}>
                  {formatClientOption(client)}
                </option>
              ))}
            </select>
          )}
          {channelOptions.length > 1 && (
            <select
              aria-label="入队方式筛选"
              value={channelFilter}
              onChange={(e) => setChannelFilter(e.target.value)}
              className="field-input h-8 px-2.5 text-[12px]"
            >
              <option value="all">全部方式</option>
              {channelOptions.map((channel) => (
                <option key={channel} value={channel}>
                  {labelOf(channelLabels, channel, channel)}
                </option>
              ))}
            </select>
          )}
        </ListToolbar>
      )}

      {loading && items.length === 0 ? (
        <div className="wb-list p-5 space-y-2.5" aria-busy="true">
          {[0, 1, 2].map((i) => (
            <div key={i} className="skeleton-block h-12 w-full" />
          ))}
        </div>
      ) : filtered.length === 0 ? (
        <div className="wb-list p-10 text-center space-y-3">
          <p className="text-[13px] text-ink-4">
            {summary.total === 0
              ? '目前还没有待整理对话，同步归档或从右上角「···」手工补录后会出现在这里。'
              : statusFilter === 'queued' && !hasSecondaryFilters
                ? '当前待整理队列已清空。可点击「同步归档」拉取新对话，或通过上方「历史记录」查看过往记录。'
                : '没有符合当前筛选条件的对话记录。'}
          </p>
          <div className="flex flex-wrap items-center justify-center gap-2">
            {statusFilter === 'queued' && !hasSecondaryFilters && historyTotal > 0 && (
              <button
                type="button"
                onClick={() => onStatusFilterChange('processed')}
                className="btn-secondary"
              >
                查看已回顾结算 ({summary.by_status.processed ?? 0})
              </button>
            )}
            {hasFilters && (
              <button type="button" onClick={resetAllFilters} className="btn-secondary">
                返回待整理视图
              </button>
            )}
          </div>
        </div>
      ) : (
        <div className={`wb-list transition-opacity duration-150 ${loading ? 'opacity-65' : ''}`}>
          <div className="divide-y divide-line">
            {pager.pageItems.map((group) => {
              const isGroup =
                group.items.length > 1 ||
                group.subagents.length > 0 ||
                group.chunks.length > 1
              if (isGroup) {
                return (
                  <QueueGroupRow
                    key={group.rootKey}
                    group={group}
                    expanded={expandedGroupKeys.has(group.rootKey)}
                    clientLabels={clientLabels}
                    channelLabels={channelLabels}
                    excludeReasonLabels={excludeReasonLabels}
                    selected={selected}
                    activeInspectId={inspectId}
                    actingId={actingId}
                    triggerBusy={busy}
                    bulkBusy={bulkBusy}
                    onToggleGroupExpand={() => toggleGroupExpand(group.rootKey)}
                    onToggleChecked={toggleChecked}
                    onInspect={(item) => setInspectId(item.queue_id)}
                    onAction={runItemAction}
                    onTriggerQueueIds={onTriggerQueueIds}
                    onBulkAction={runBulkAction}
                    onJumpToRun={onJumpToRun}
                  />
                )
              }
              const item = group.primaryItem
              return (
                <QueueRow
                  key={item.queue_id}
                  item={item}
                  clientLabel={labelOf(clientLabels, item.client, item.client)}
                  channelLabel={labelOf(channelLabels, item.ingress_channel, item.ingress_channel)}
                  excludeReasonLabel={labelOf(
                    excludeReasonLabels,
                    item.exclude_reason_code,
                    item.exclude_reason_code || '规则筛选'
                  )}
                  checked={selected.has(item.queue_id)}
                  active={inspectId === item.queue_id}
                  acting={actingId === item.queue_id}
                  triggerBusy={busy}
                  onToggleChecked={() => toggleChecked(item.queue_id)}
                  onInspect={() => setInspectId(item.queue_id)}
                  onAction={(action) => runItemAction(item, action)}
                  onTrigger={() => onTriggerQueueIds([item.queue_id])}
                  onJumpToRun={onJumpToRun}
                />
              )
            })}
          </div>
          <div className="px-4 pb-3">
            <PaginationBar
              total={pager.total}
              page={pager.page}
              pageSize={pager.pageSize}
              totalPages={pager.totalPages}
              onPageChange={pager.setPage}
              onPageSizeChange={pager.setPageSize}
            />
          </div>
        </div>
      )}

      <QueueDetailDrawer
        item={inspectedItem}
        session={inspectedItem ? sessionByKey.get(inspectedItem.session_key) ?? null : null}
        open={Boolean(inspectedItem)}
        nav={
          inspectIndex >= 0 && navigableItems.length > 1
            ? {
                index: inspectIndex,
                total: navigableItems.length,
                onNavigate: (nextIdx) => {
                  const target = navigableItems[nextIdx]
                  if (target) setInspectId(target.queue_id)
                },
              }
            : undefined
        }
        events={inspectedItem ? eventsByItem[inspectedItem.queue_id] ?? [] : []}
        eventsLoading={Boolean(inspectedItem && loadingTrailId === inspectedItem.queue_id)}
        clientLabel={
          inspectedItem ? labelOf(clientLabels, inspectedItem.client, inspectedItem.client) : ''
        }
        channelLabel={
          inspectedItem
            ? labelOf(channelLabels, inspectedItem.ingress_channel, inspectedItem.ingress_channel)
            : ''
        }
        priorityLabel={
          inspectedItem ? labelOf(priorityLabels, inspectedItem.priority, '') : ''
        }
        excludeReasonLabel={
          inspectedItem
            ? labelOf(
                excludeReasonLabels,
                inspectedItem.exclude_reason_code,
                inspectedItem.exclude_reason_code || '规则筛选'
              )
            : ''
        }
        statusLabels={statusLabels}
        excludeReasonLabels={excludeReasonLabels}
        acting={Boolean(inspectedItem && actingId === inspectedItem.queue_id)}
        triggerBusy={busy}
        onClose={() => setInspectId(null)}
        onAction={(action) => {
          if (inspectedItem) runItemAction(inspectedItem, action)
        }}
        onTrigger={() => {
          if (inspectedItem) {
            onTriggerQueueIds([inspectedItem.queue_id])
            setInspectId(null)
          }
        }}
        onJumpToRun={onJumpToRun}
      />

      <QueueBulkIsland
        selectedCount={selected.size}
        queuedSelectedIds={queuedSelectedIds}
        requeueableSelectedIds={requeueableSelectedIds}
        optOutSelectedIds={optOutSelectedIds}
        busy={busy}
        bulkBusy={bulkBusy}
        onTriggerSelected={triggerSelected}
        onBulkAction={runBulkAction}
        onRestoreOptOut={runBulkRestoreOptOut}
        onClearSelection={() => setSelected(new Set())}
      />
    </div>
  )
}
