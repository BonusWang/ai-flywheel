import React from 'react'
import { CheckCircle2, Loader2, Minus, XCircle } from 'lucide-react'
import { dictLabel, useDicts } from '../../lib/DictsContext'
import type { WorkflowRunRecord } from '../../types'

/** The batch's overall status pill at the head of its pipeline row. */
export const RunStatusPill: React.FC<{ status: WorkflowRunRecord['status'] }> = ({ status }) => {
  const dicts = useDicts()
  switch (status) {
    case 'PASS':
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[var(--radius-mark)] border border-ok/35 bg-ok-soft text-ok-ink text-[12px] font-semibold min-w-[78px] justify-center transition-colors duration-200">
          <CheckCircle2 className="w-3.5 h-3.5" />
          {dictLabel(dicts, 'run_status', 'PASS', '已通过')}
        </span>
      )
    case 'AWAITING_APPROVAL':
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[var(--radius-mark)] border border-amber/45 bg-amber-soft text-amber-ink text-[12px] font-semibold min-w-[78px] justify-center transition-colors duration-200">
          <span className="status-dot-live bg-amber" />
          {dictLabel(dicts, 'run_status', 'AWAITING_APPROVAL', '待审批')}
        </span>
      )
    case 'RUNNING':
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[var(--radius-mark)] border border-accent/40 bg-accent-soft text-accent-ink text-[12px] font-semibold min-w-[78px] justify-center transition-colors duration-200">
          <Loader2 className="w-3.5 h-3.5 animate-spin" />
          {dictLabel(dicts, 'run_status', 'RUNNING', '运行中')}
        </span>
      )
    case 'FAILED':
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[var(--radius-mark)] border border-hot/40 bg-hot-soft text-hot text-[12px] font-semibold min-w-[78px] justify-center transition-colors duration-200">
          <XCircle className="w-3.5 h-3.5" />
          {dictLabel(dicts, 'run_status', 'FAILED', '已失败')}
        </span>
      )
    case 'CANCELLED':
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[var(--radius-mark)] border border-line-strong bg-bg-sunk text-ink-3 text-[12px] font-semibold min-w-[78px] justify-center transition-colors duration-200">
          <XCircle className="w-3.5 h-3.5" />
          {dictLabel(dicts, 'run_status', 'CANCELLED', '已取消')}
        </span>
      )
    case 'PARTIAL':
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[var(--radius-mark)] border border-amber/40 bg-amber-soft text-amber-ink text-[12px] font-semibold min-w-[78px] justify-center transition-colors duration-200">
          <Minus className="w-3.5 h-3.5" />
          {dictLabel(dicts, 'run_status', 'PARTIAL', '部分完成')}
        </span>
      )
    default:
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[var(--radius-mark)] border border-line-strong bg-bg-sunk text-ink-3 text-[12px] font-semibold min-w-[78px] justify-center transition-colors duration-200">
          <Minus className="w-3.5 h-3.5" />
          {dictLabel(dicts, 'run_status', status, '未开始')}
        </span>
      )
  }
}
