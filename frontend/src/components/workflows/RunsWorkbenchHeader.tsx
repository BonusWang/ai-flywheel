import React, { useMemo } from 'react'
import { Archive, Loader2, Play, Plus, Wand2 } from 'lucide-react'
import { formatDateYMD } from '../../lib/labels'
import type { QueueSummary, WorkflowRunRecord } from '../../types'
import { PageHeader } from '../PageLayout'
import { ActionMenu, type ActionMenuItem } from '../ui/ActionMenu'

export function formatRunsTabSummary(
  showQueueTab: boolean,
  queueSummary: QueueSummary,
  runsCount: number,
  awaitingCount: number
): string {
  if (showQueueTab) {
    const queued = queueSummary.by_status.queued ?? 0
    if (queueSummary.estimated_batches > 0) {
      return `预计约 ${queueSummary.estimated_batches} 轮 · 待整理 ${queued} / 累计 ${queueSummary.total}`
    }
    return queueSummary.total > 0
      ? `待整理已清空 · 累计 ${queueSummary.total} 段对话`
      : '暂无待整理对话'
  }
  return `共 ${runsCount} 个批次${awaitingCount > 0 ? ` · ${awaitingCount} 批待审批` : ''}`
}

/** Header actions (`···` overflow menu for rare ops) and top awaiting-approval callout for 「沉淀」. */
export const RunsWorkbenchHeader: React.FC<{
  syncing: boolean
  busy: boolean
  showNewSession: boolean
  reTriageBusy: boolean
  primaryAwaitingRun: WorkflowRunRecord | null
  awaitingCount: number
  onSyncArchives: () => void
  onToggleNewSession: () => void
  onPreviewReTriage: () => void
  onTriggerRun: () => void
  onOpenApproval: (runId: string) => void
}> = ({
  syncing,
  busy,
  showNewSession,
  reTriageBusy,
  primaryAwaitingRun,
  awaitingCount,
  onSyncArchives,
  onToggleNewSession,
  onPreviewReTriage,
  onTriggerRun,
  onOpenApproval,
}) => {
  const overflowItems = useMemo<ActionMenuItem[]>(
    () => [
      {
        key: 'manual_session',
        label: showNewSession ? '收起手工补录' : '手工补录对话',
        icon: <Plus className="w-3.5 h-3.5" />,
        onSelect: onToggleNewSession,
      },
      {
        key: 're_triage',
        label: reTriageBusy ? '正在评估重筛…' : '按最新规则重筛',
        icon: reTriageBusy ? (
          <Loader2 className="w-3.5 h-3.5 animate-spin" />
        ) : (
          <Wand2 className="w-3.5 h-3.5" />
        ),
        disabled: reTriageBusy || busy,
        onSelect: onPreviewReTriage,
      },
    ],
    [showNewSession, reTriageBusy, busy, onToggleNewSession, onPreviewReTriage]
  )

  return (
    <>
      <PageHeader
        title="沉淀"
        subtitle="汇集待整理对话、审核写入建议，并跟踪每轮沉淀批次。"
        actions={
          <>
            <button
              type="button"
              onClick={onSyncArchives}
              disabled={syncing || busy}
              className="btn-secondary"
            >
              {syncing ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Archive className="w-3.5 h-3.5" />
              )}
              <span>{syncing ? '同步中…' : '同步归档'}</span>
            </button>
            <button
              type="button"
              onClick={onTriggerRun}
              disabled={busy}
              className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12.5px]"
            >
              {busy ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Play className="w-3.5 h-3.5" />
              )}
              <span>立即整理一轮</span>
            </button>
            <ActionMenu
              items={overflowItems}
              ariaLabel="更多沉淀操作"
              triggerClassName="!size-8 !border-line bg-surface hover:!border-line-strong"
            />
          </>
        }
      />

      {primaryAwaitingRun && (
        <div
          role="region"
          aria-label="待审批提醒"
          className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-amber/40 bg-amber-soft/75 px-4 py-2.5"
        >
          <div className="flex flex-wrap items-center gap-2 text-[13px] text-ink-2 min-w-0">
            <span className="status-dot-live bg-amber shrink-0" />
            <span className="num font-medium text-amber-ink">
              {primaryAwaitingRun.batch_date || formatDateYMD(primaryAwaitingRun.started_at)}
            </span>
            <span className="text-ink-4">·</span>
            <span className="font-semibold text-ink num">
              {primaryAwaitingRun.planned_writes.length} 项待审写入建议
            </span>
            {awaitingCount > 1 && (
              <span className="text-[12px] text-amber-ink num">
                （另有 {awaitingCount - 1} 批待审）
              </span>
            )}
            <span className="hidden sm:inline text-[12px] text-ink-3">
              · 审阅勾选后才会落盘核验
            </span>
          </div>
          <button
            type="button"
            onClick={() => onOpenApproval(primaryAwaitingRun.run_id)}
            className="pressable inline-flex h-8 shrink-0 items-center gap-1.5 rounded-[var(--radius-control)] bg-amber px-3.5 text-[12.5px] font-semibold text-amber-contrast hover:opacity-90"
          >
            立即审批
          </button>
        </div>
      )}
    </>
  )
}
