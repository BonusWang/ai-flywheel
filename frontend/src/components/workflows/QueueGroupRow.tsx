import React, { useMemo } from 'react'
import { Ban, ChevronDown, Eye, Layers, Zap } from 'lucide-react'
import {
  formatRelativeTime,
  formatShanghaiTimestamp,
  labelOf,
} from '../../lib/labels'
import type { DistillQueueItem, QueueAction } from '../../types'
import { StatusBadge } from '../StatusBadge'
import { ActionMenu, type ActionMenuItem } from '../ui/ActionMenu'
import { Collapse } from '../ui/Collapse'
import { QueueRow, workspaceShortName } from './QueueRow'

export interface QueueGroup {
  rootKey: string
  primaryItem: DistillQueueItem
  items: DistillQueueItem[]
  chunks: DistillQueueItem[]
  subagents: DistillQueueItem[]
}

export const QueueGroupRow: React.FC<{
  group: QueueGroup
  expanded: boolean
  clientLabels: Record<string, string>
  channelLabels: Record<string, string>
  excludeReasonLabels: Record<string, string>
  selected: Set<string>
  activeInspectId: string | null
  actingId: string | null
  triggerBusy: boolean
  bulkBusy: boolean
  onToggleGroupExpand: () => void
  onToggleChecked: (queueId: string) => void
  onInspect: (item: DistillQueueItem) => void
  onAction: (item: DistillQueueItem, action: QueueAction) => void
  onTriggerQueueIds: (queueIds: string[]) => void
  onBulkAction: (action: QueueAction, ids: string[]) => void
  onJumpToRun: (runId: string) => void
}> = ({
  group,
  expanded,
  clientLabels,
  channelLabels,
  excludeReasonLabels,
  selected,
  activeInspectId,
  actingId,
  triggerBusy,
  bulkBusy,
  onToggleGroupExpand,
  onToggleChecked,
  onInspect,
  onAction,
  onTriggerQueueIds,
  onBulkAction,
  onJumpToRun,
}) => {
  const { primaryItem, items, chunks, subagents } = group
  const selectableItems = items.filter(
    (i) => i.status !== 'processed' && i.status !== 'processing'
  )
  const allChecked =
    selectableItems.length > 0 && selectableItems.every((i) => selected.has(i.queue_id))
  const someChecked =
    selectableItems.some((i) => selected.has(i.queue_id)) && !allChecked

  const toggleAllInGroup = () => {
    for (const item of selectableItems) {
      if (allChecked) {
        if (selected.has(item.queue_id)) onToggleChecked(item.queue_id)
      } else {
        if (!selected.has(item.queue_id)) onToggleChecked(item.queue_id)
      }
    }
  }

  const queuedIds = items.filter((i) => i.status === 'queued').map((i) => i.queue_id)
  const canTriggerGroup = queuedIds.length > 0
  const isPrimaryActive = activeInspectId === primaryItem.queue_id

  const fullWs = primaryItem.workspace || items.find((i) => i.workspace)?.workspace || ''
  const wsShort = useMemo(() => workspaceShortName(fullWs), [fullWs])
  const groupTitle = primaryItem.title || primaryItem.session_key
  const clientLabel = labelOf(clientLabels, primaryItem.client, primaryItem.client)
  const channelLabel = labelOf(
    channelLabels,
    primaryItem.ingress_channel,
    primaryItem.ingress_channel
  )

  const menuItems = useMemo<ActionMenuItem[]>(() => {
    const list: ActionMenuItem[] = [
      {
        key: 'inspect_primary',
        label: '查看主对话详情',
        icon: <Eye className="w-3.5 h-3.5" />,
        onSelect: () => onInspect(primaryItem),
      },
      {
        key: 'toggle_expand',
        label: expanded ? '收起分组明细' : `展开全部 (${items.length})`,
        icon: <Layers className="w-3.5 h-3.5" />,
        onSelect: onToggleGroupExpand,
      },
    ]
    if (queuedIds.length > 0) {
      list.push({
        key: 'exclude_group',
        label: `整组移出 (${queuedIds.length})`,
        icon: <Ban className="w-3.5 h-3.5" />,
        disabled: bulkBusy,
        onSelect: () => onBulkAction('exclude', queuedIds),
      })
    }
    return list
  }, [
    bulkBusy,
    expanded,
    items.length,
    onBulkAction,
    onInspect,
    onToggleGroupExpand,
    primaryItem,
    queuedIds,
  ])

  const metaSegments: Array<{ key: string; node: React.ReactNode }> = []
  if (wsShort) {
    metaSegments.push({
      key: 'ws',
      node: (
        <span className="max-w-[180px] truncate text-ink-3" title={fullWs}>
          {wsShort}
        </span>
      ),
    })
  }
  metaSegments.push({ key: 'client', node: <span>{clientLabel}</span> })
  metaSegments.push({ key: 'channel', node: <span>{channelLabel}</span> })
  metaSegments.push({
    key: 'time',
    node: (
      <span className="num" title={formatShanghaiTimestamp(primaryItem.created_at)}>
        {formatRelativeTime(primaryItem.created_at)}
      </span>
    ),
  })

  return (
    <div>
      <div
        data-active={isPrimaryActive ? 'true' : undefined}
        data-checked={allChecked ? 'true' : undefined}
        onClick={onToggleGroupExpand}
        className="wb-row px-4 py-3 cursor-pointer"
      >
        <div className="flex items-start gap-3">
          {selectableItems.length > 0 ? (
            <input
              type="checkbox"
              aria-label={`选择整组 ${groupTitle}`}
              checked={allChecked}
              ref={(el) => {
                if (el) el.indeterminate = someChecked
              }}
              onClick={(e) => e.stopPropagation()}
              onChange={toggleAllInGroup}
              className="mt-1 size-3.5 shrink-0 accent-accent cursor-pointer"
            />
          ) : (
            <span className="mt-1 size-3.5 shrink-0" />
          )}

          <div className="min-w-0 flex-1">
            {/* Line 1: status dot + title + P0 marker + compact inline chunk/subagent counts */}
            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 min-w-0">
              <StatusBadge status={primaryItem.status} dictType="queue_status" variant="dot" />
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  onToggleGroupExpand()
                }}
                title={`${groupTitle} (${primaryItem.session_key})`}
                className="min-w-0 truncate text-left text-[13.5px] font-medium leading-snug text-ink hover:text-accent focus-visible:outline-none"
              >
                {groupTitle}
              </button>
              {primaryItem.priority === 'P0_CORE' && (
                <span className="shrink-0 rounded-[var(--radius-mark)] bg-hot-soft px-1.5 py-0.5 text-[10.5px] font-semibold leading-none text-hot">
                  P0
                </span>
              )}
              {chunks.length > 1 && (
                <span className="num shrink-0 text-[11.5px] text-accent-ink">
                  {chunks.length} 分片
                </span>
              )}
              {subagents.length > 0 && (
                <span className="num shrink-0 text-[11.5px] text-amber-ink">
                  {subagents.length} 子代理
                </span>
              )}
            </div>

            {/* Line 2: quiet inline metadata */}
            <div className="wb-meta mt-1">
              {metaSegments.map((seg, idx) => (
                <span
                  key={seg.key}
                  className={`inline-flex items-center ${idx > 0 ? 'wb-dot-sep' : ''}`}
                >
                  {seg.node}
                </span>
              ))}
            </div>
          </div>

          <div
            className="ml-auto flex shrink-0 items-center gap-1"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="wb-row-actions flex items-center gap-1">
              {canTriggerGroup && (
                <button
                  type="button"
                  onClick={() => onTriggerQueueIds(queuedIds)}
                  disabled={triggerBusy}
                  title="将整组排队对话送入整理"
                  className="pressable inline-flex h-7 items-center gap-1 rounded-[var(--radius-mark)] bg-accent-soft px-2.5 text-[11.5px] font-medium text-accent-ink hover:bg-accent/18 disabled:opacity-40"
                >
                  <Zap className="w-3.5 h-3.5" />
                  整组插队 ({queuedIds.length})
                </button>
              )}
              <ActionMenu items={menuItems} ariaLabel={`更多操作：${groupTitle}`} />
            </div>

            <button
              type="button"
              onClick={onToggleGroupExpand}
              aria-expanded={expanded}
              title={expanded ? '收起明细' : `展开 ${items.length} 条明细`}
              className="pressable inline-flex h-7 items-center gap-1 rounded-[var(--radius-mark)] border border-line bg-surface px-2 text-[11.5px] text-ink-3 hover:border-line-strong hover:text-ink"
            >
              <span className="num">{items.length}</span>
              <ChevronDown
                className={`w-3.5 h-3.5 transition-transform duration-200 ease-[var(--ease-out-quint)] ${
                  expanded ? 'rotate-180 text-accent' : ''
                }`}
              />
            </button>
          </div>
        </div>
      </div>

      <Collapse open={expanded}>
        <div className="border-t border-line-soft bg-bg-sunk/25 pl-6 divide-y divide-line-soft">
          {items.map((childItem) => (
            <QueueRow
              key={childItem.queue_id}
              item={childItem}
              clientLabel={labelOf(clientLabels, childItem.client, childItem.client)}
              channelLabel={labelOf(
                channelLabels,
                childItem.ingress_channel,
                childItem.ingress_channel
              )}
              excludeReasonLabel={labelOf(
                excludeReasonLabels,
                childItem.exclude_reason_code,
                childItem.exclude_reason_code || '规则筛选'
              )}
              checked={selected.has(childItem.queue_id)}
              active={activeInspectId === childItem.queue_id}
              acting={actingId === childItem.queue_id}
              triggerBusy={triggerBusy}
              isChild={true}
              onToggleChecked={() => onToggleChecked(childItem.queue_id)}
              onInspect={() => onInspect(childItem)}
              onAction={(action) => onAction(childItem, action)}
              onTrigger={() => onTriggerQueueIds([childItem.queue_id])}
              onJumpToRun={onJumpToRun}
            />
          ))}
        </div>
      </Collapse>
    </div>
  )
}
