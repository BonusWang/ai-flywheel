import React from 'react'
import { ChevronDown, Clock } from 'lucide-react'
import {
  PHASE_LABELS,
  STAGE_PLAIN_NAMES,
  TRIGGER_LABELS,
  formatDateYMD,
  formatDuration,
  formatRelativeTime,
  formatShanghaiTimestamp,
  labelOf,
} from '../../lib/labels'
import type { AuditEventRecord, SessionRecord, WorkflowRunRecord } from '../../types'
import { Collapse } from '../ui/Collapse'
import { RunDetailPanel } from './RunDetailPanel'
import { RunStatusPill } from './RunStatusPill'

function firstLine(raw: string | null | undefined): string {
  if (!raw) return ''
  return (
    raw
      .split(/\r?\n/)
      .map((line) => line.trim())
      .find(Boolean) || ''
  )
}

function summarizeRun(run: WorkflowRunRecord): { text: string; toneClass: string } {
  if (run.status === 'AWAITING_APPROVAL') {
    return {
      text: `等待审批 ${run.planned_writes.length} 项`,
      toneClass: 'font-medium text-amber-ink',
    }
  }
  if (run.status === 'FAILED') {
    const failedNode = run.nodes.find((n) => n.status === 'FAILED')
    const detail = firstLine(run.error || failedNode?.error)
    const prefix = failedNode ? `${failedNode.node_id.split('_')[0]} 失败：` : ''
    return {
      text: detail ? `${prefix}${detail}` : '批次执行失败，展开查看诊断',
      toneClass: 'text-hot',
    }
  }
  if (run.status === 'RUNNING') {
    const runningNode = run.nodes.find((n) => n.status === 'RUNNING')
    const stage = runningNode
      ? `${runningNode.node_id.split('_')[0]} ${STAGE_PLAIN_NAMES[runningNode.node_id] || runningNode.name}`
      : '整理流程'
    return {
      text: `正在执行 ${stage}…`,
      toneClass: 'text-accent-ink',
    }
  }
  if (run.status === 'CANCELLED') {
    return {
      text: firstLine(run.error) || '已放弃写入，对话已退回队列',
      toneClass: 'text-ink-4',
    }
  }
  if (run.status === 'PASS' || run.status === 'PARTIAL') {
    const p04 = run.nodes.find((n) => n.node_id === 'P04_WRITE_VERIFY')
    const writtenCount = p04?.artifacts?.length ?? 0
    if (writtenCount > 0) {
      return {
        text: run.status === 'PARTIAL' ? `部分写入 ${writtenCount} 项` : `已写入 ${writtenCount} 项`,
        toneClass: run.status === 'PARTIAL' ? 'text-amber-ink' : 'text-ink-2',
      }
    }
    const p04Summary = firstLine(p04?.summary)
    if (run.planned_writes.length === 0) {
      return {
        text: '本轮无新增写入',
        toneClass: 'text-ink-3',
      }
    }
    return {
      text: p04Summary || '已完成本轮整理',
      toneClass: 'text-ink-2',
    }
  }
  return {
    text: '等待启动',
    toneClass: 'text-ink-4',
  }
}

/**
 * One scannable single-row batch summary with conclusion-first expandable detail.
 * Direct approval CTA surfaces immediately when `AWAITING_APPROVAL`.
 */
export const RunPipelineRow: React.FC<{
  run: WorkflowRunRecord
  isLatest: boolean
  isExpanded: boolean
  isApprovalDrawerOpen?: boolean
  batchNo: number
  sessions: SessionRecord[]
  events: AuditEventRecord[]
  approvedIndices: number[]
  busy: boolean
  feishuLabel: string
  onToggleRow: (run: WorkflowRunRecord) => void
  onOpenApproval: (run: WorkflowRunRecord) => void
  onToggleIndex: (idx: number) => void
  onSelectAll: (selectAll: boolean) => void
  onApprove: () => void
  onReject: () => void
}> = ({
  run,
  isLatest,
  isExpanded,
  isApprovalDrawerOpen = false,
  batchNo,
  sessions,
  events,
  approvedIndices,
  busy,
  feishuLabel,
  onToggleRow,
  onOpenApproval,
  onToggleIndex,
  onSelectAll,
  onApprove,
  onReject,
}) => {
  const isAwaiting = run.status === 'AWAITING_APPROVAL'
  const batchDate = run.batch_date || formatDateYMD(run.started_at)
  const shortBatchLabel = `#${String(batchNo).padStart(2, '0')}`
  const phaseLabel = labelOf(PHASE_LABELS, run.phase, '每日整理')
  const triggerLabel = labelOf(TRIGGER_LABELS, run.trigger)
  const summary = summarizeRun(run)

  return (
    <div
      className={`transition-colors duration-200 ${
        isAwaiting ? 'bg-amber-soft/20' : 'bg-surface'
      }`}
    >
      <div
        onClick={() => onToggleRow(run)}
        className="wb-row cursor-pointer px-4 py-3 flex flex-wrap lg:flex-nowrap items-center gap-x-3 gap-y-2"
      >
        {/* 1. Status Pill */}
        <div className="shrink-0">
          <RunStatusPill status={run.status} />
        </div>

        {/* 2. Batch Date / Short ID + Phase/Trigger Pill + Admitted Session Count */}
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 shrink-0">
          <span className="num text-[13.5px] font-semibold text-ink">{batchDate}</span>
          <span className="mono text-[12px] text-ink-4" title={run.run_id}>
            {shortBatchLabel}
          </span>
          {isLatest && (
            <span className="chip !h-5 !px-1.5 text-[10.5px] font-medium text-ink-3">最新</span>
          )}
          <span className="chip !h-5 !px-2 text-[11px]">
            {phaseLabel} · {triggerLabel}
          </span>
          <span className="num text-[12px] text-ink-3">
            {run.admitted_sessions.length} 段对话
          </span>
        </div>

        {/* 3. Concise 1-Line Summary */}
        <div className="min-w-0 flex-1 basis-full lg:basis-auto">
          <p
            title={summary.text}
            className={`truncate text-[12.5px] leading-snug ${summary.toneClass}`}
          >
            {summary.text}
          </p>
        </div>

        {/* 4. Duration & Relative Timestamp */}
        <div className="hidden sm:flex items-center gap-2.5 text-[11.5px] text-ink-4 shrink-0">
          <span className="mono inline-flex items-center gap-1 text-ink-3">
            <Clock className="w-3 h-3" />
            {formatDuration(run.started_at, run.finished_at, run.nodes)}
          </span>
          <span className="num" title={formatShanghaiTimestamp(run.started_at)}>
            {formatRelativeTime(run.started_at)}
          </span>
        </div>

        {/* 5. Direct Action */}
        <div
          className="shrink-0 ml-auto lg:ml-0 flex items-center gap-1.5"
          onClick={(e) => e.stopPropagation()}
        >
          {isAwaiting && (
            <button
              type="button"
              onClick={() => onOpenApproval(run)}
              className="pressable inline-flex items-center gap-1.5 h-8 px-3 rounded-[var(--radius-control)] bg-amber text-amber-contrast text-[12px] font-semibold hover:opacity-90"
            >
              <span>审批本批 ({run.planned_writes.length})</span>
            </button>
          )}
          <button
            type="button"
            aria-expanded={isExpanded}
            aria-label={isExpanded ? '收起批次详情' : '展开批次详情'}
            title={isExpanded ? '收起详情' : '查看本批结论与诊断'}
            onClick={() => onToggleRow(run)}
            className="icon-button !size-8 border !border-line bg-surface hover:!border-line-strong"
          >
            <ChevronDown
              className={`w-4 h-4 transition-transform duration-200 ease-[var(--ease-out-quint)] ${
                isExpanded ? 'rotate-180 text-accent' : ''
              }`}
            />
          </button>
        </div>
      </div>

      {/* Smooth interruptible conclusion-first detail & collapsible diagnostics */}
      <Collapse open={isExpanded} lazy>
        <RunDetailPanel
          run={run}
          isExpanded={isExpanded}
          isApprovalDrawerOpen={isApprovalDrawerOpen}
          sessions={sessions}
          events={events}
          approvedIndices={approvedIndices}
          busy={busy}
          feishuLabel={feishuLabel}
          onToggleIndex={onToggleIndex}
          onSelectAll={onSelectAll}
          onOpenApproval={() => onOpenApproval(run)}
          onApprove={onApprove}
          onReject={onReject}
        />
      </Collapse>
    </div>
  )
}
