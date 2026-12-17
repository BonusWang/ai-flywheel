import React, { useMemo } from 'react'
import { createPortal } from 'react-dom'
import { Ban, Check, RotateCcw, UserCheck, X, Zap } from 'lucide-react'
import { useDicts } from '../../lib/DictsContext'
import { dictLabels, labelOf } from '../../lib/labels'
import type {
  DistillQueueItem,
  QueueAction,
  QueueReTriageChange,
  QueueReTriageResult,
} from '../../types'
import { Collapse } from '../ui/Collapse'

export const QueueReTriageBanner: React.FC<{
  reTriage: QueueReTriageResult | null
  busy: boolean
  items?: DistillQueueItem[]
  excludeReasonLabels?: Record<string, string>
  changeTitle?: (change: QueueReTriageChange) => string
  onApply: () => void
  onDismiss: () => void
}> = ({
  reTriage,
  busy,
  items,
  excludeReasonLabels,
  changeTitle,
  onApply,
  onDismiss,
}) => {
  const dicts = useDicts()
  const resolvedReasonLabels = useMemo(
    () => excludeReasonLabels ?? dictLabels(dicts, 'exclude_reason', {}),
    [dicts, excludeReasonLabels]
  )
  const titleById = useMemo(
    () => new Map((items ?? []).map((item) => [item.queue_id, item.title])),
    [items]
  )
  const resolveTitle = (change: QueueReTriageChange) =>
    changeTitle
      ? changeTitle(change)
      : titleById.get(change.queue_id) || change.session_key || change.queue_id

  return (
    <Collapse open={Boolean(reTriage)}>
      {reTriage && (
        <div className="space-y-2 rounded-[var(--radius-card)] border border-amber/35 bg-amber-soft px-3.5 py-3 text-[12.5px] text-ink-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium text-ink">
              重筛预览：评估 <span className="num">{reTriage.checked}</span> 段，预计调整{' '}
              <span className="num">{reTriage.changed_count}</span> 段
              <span className="ml-2 font-normal text-ink-3">
                （移出 <span className="num">{reTriage.would_exclude.length}</span> / 重新加入{' '}
                <span className="num">{reTriage.would_admit.length}</span>
                {typeof reTriage.metadata_refresh_count === 'number' &&
                  reTriage.metadata_refresh_count > 0 && (
                    <>
                      {' '}
                      · 刷新标题/工作区{' '}
                      <span className="num">{reTriage.metadata_refresh_count}</span> 项
                    </>
                  )}
                ）
              </span>
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={onApply}
                disabled={busy || reTriage.changed_count === 0}
                className="btn-primary-action h-7 px-2.5 rounded-[var(--radius-mark)] text-[12px]"
              >
                <Check className="w-3.5 h-3.5" />
                确认应用
              </button>
              <button
                type="button"
                onClick={onDismiss}
                className="pressable inline-flex h-7 items-center gap-1 rounded-[var(--radius-mark)] border border-line bg-surface px-2.5 text-[12px] text-ink-2 hover:border-line-strong"
              >
                <X className="w-3.5 h-3.5" />
                关闭
              </button>
            </div>
          </div>
          {[
            { key: 'exclude', label: '将移出', rows: reTriage.would_exclude },
            { key: 'admit', label: '将重新加入', rows: reTriage.would_admit },
          ]
            .filter((group) => group.rows.length > 0)
            .map((group) => (
              <div key={group.key} className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11.5px] text-ink-4">{group.label}：</span>
                {group.rows.slice(0, 6).map((change) => (
                  <span
                    key={change.queue_id}
                    className="chip max-w-[260px]"
                    title={change.session_key}
                  >
                    <span className="truncate">{resolveTitle(change)}</span>
                    {change.reason_code && (
                      <span className="text-ink-4">
                        · {labelOf(resolvedReasonLabels, change.reason_code, change.reason_code)}
                      </span>
                    )}
                  </span>
                ))}
                {group.rows.length > 6 && (
                  <span className="text-[11.5px] text-ink-4">等 {group.rows.length} 段</span>
                )}
              </div>
            ))}
        </div>
      )}
    </Collapse>
  )
}

/** Portaled floating multi-select Bulk Action Island (zero table layout shift). */
export const QueueBulkIsland: React.FC<{
  selectedCount: number
  queuedSelectedIds: string[]
  requeueableSelectedIds: string[]
  optOutSelectedIds: string[]
  busy: boolean
  bulkBusy: boolean
  onTriggerSelected: () => void
  onBulkAction: (action: QueueAction, ids: string[]) => void
  onRestoreOptOut: (ids: string[]) => void
  onClearSelection: () => void
}> = ({
  selectedCount,
  queuedSelectedIds,
  requeueableSelectedIds,
  optOutSelectedIds,
  busy,
  bulkBusy,
  onTriggerSelected,
  onBulkAction,
  onRestoreOptOut,
  onClearSelection,
}) => {
  if (typeof document === 'undefined' || selectedCount === 0) return null
  return createPortal(
    <div
      aria-live="polite"
      className="fixed left-1/2 bottom-[72px] lg:bottom-6 z-40 -translate-x-1/2 animate-fade-up"
    >
      <div className="flex flex-wrap items-center gap-2 rounded-full border border-line-strong bg-surface/95 backdrop-blur-md px-3.5 py-2 shadow-[var(--shadow-sheet)]">
        <span className="text-[12.5px] font-medium text-ink px-1">
          已选 <span className="num font-semibold text-accent">{selectedCount}</span> 段
        </span>
        <span className="h-4 w-px bg-line" />
        {queuedSelectedIds.length > 0 && (
          <button
            type="button"
            onClick={onTriggerSelected}
            disabled={busy || bulkBusy}
            className="pressable inline-flex h-7 items-center gap-1 rounded-full bg-accent px-3 text-[12px] font-medium text-accent-contrast hover:bg-accent-ink disabled:opacity-50"
          >
            <Zap className="w-3.5 h-3.5" />
            插队整理
          </button>
        )}
        {requeueableSelectedIds.length > 0 && (
          <button
            type="button"
            onClick={() => onBulkAction('requeue', requeueableSelectedIds)}
            disabled={bulkBusy}
            className="pressable inline-flex h-7 items-center gap-1 rounded-full border border-line bg-bg-sunk px-2.5 text-[12px] text-ink-2 hover:border-line-strong hover:text-ink disabled:opacity-50"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            重新加入
          </button>
        )}
        {optOutSelectedIds.length > 0 && (
          <button
            type="button"
            onClick={() => onRestoreOptOut(optOutSelectedIds)}
            disabled={bulkBusy}
            className="pressable inline-flex h-7 items-center gap-1 rounded-full border border-line bg-bg-sunk px-2.5 text-[12px] text-ink-2 hover:border-line-strong hover:text-ink disabled:opacity-50"
          >
            <UserCheck className="w-3.5 h-3.5" />
            恢复整理
          </button>
        )}
        {queuedSelectedIds.length > 0 && (
          <button
            type="button"
            onClick={() => onBulkAction('exclude', queuedSelectedIds)}
            disabled={bulkBusy}
            className="pressable inline-flex h-7 items-center gap-1 rounded-full border border-line bg-bg-sunk px-2.5 text-[12px] text-ink-2 hover:border-line-strong hover:text-ink disabled:opacity-50"
          >
            <Ban className="w-3.5 h-3.5" />
            移出队列
          </button>
        )}
        <button
          type="button"
          onClick={onClearSelection}
          aria-label="取消选择"
          className="pressable-sm inline-flex size-7 items-center justify-center rounded-full text-ink-4 hover:bg-bg-sunk hover:text-ink"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>,
    document.body
  )
}
