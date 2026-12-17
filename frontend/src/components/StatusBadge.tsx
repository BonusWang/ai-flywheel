import React from 'react'
import { dictLabel, useDicts } from '../lib/DictsContext'
import {
  DISSENT_STATUS_LABELS,
  OUTCOME_STATUS_LABELS,
  RULE_STATUS_LABELS,
} from '../lib/labels'

const STATUS_STYLES: Record<string, string> = {
  PASS: 'bg-ok-soft text-ok-ink border-ok/25',
  success: 'bg-ok-soft text-ok-ink border-ok/25',
  verified_active: 'bg-ok-soft text-ok-ink border-ok/25',
  processed: 'bg-ok-soft text-ok-ink border-ok/25',
  resolved: 'bg-ok-soft text-ok-ink border-ok/25',
  merged: 'bg-ok-soft text-ok-ink border-ok/25',

  RUNNING: 'bg-accent-soft text-accent-ink border-accent/30',
  in_progress: 'bg-accent-soft text-accent-ink border-accent/30',
  in_review: 'bg-accent-soft text-accent-ink border-accent/30',

  AWAITING_APPROVAL: 'bg-amber-soft text-amber-ink border-amber/35',
  unverified_active: 'bg-amber-soft text-amber-ink border-amber/30',
  unverified: 'bg-amber-soft text-amber-ink border-amber/30',
  PARTIAL: 'bg-amber-soft text-amber-ink border-amber/30',
  partial: 'bg-amber-soft text-amber-ink border-amber/30',
  CANCELLED: 'bg-bg-sunk text-ink-3 border-line-strong',
  pending: 'bg-amber-soft text-amber-ink border-amber/30',
  open: 'bg-amber-soft text-amber-ink border-amber/30',

  FAILED: 'bg-hot-soft text-hot border-hot/30',
  failed: 'bg-hot-soft text-hot border-hot/30',
  needs_revision: 'bg-hot-soft text-hot border-hot/30',
  high: 'bg-hot-soft text-hot border-hot/30',
  red_silent: 'bg-hot-soft text-hot border-hot/35',

  yellow_caught: 'bg-amber-soft text-amber-ink border-amber/35',
  observing: 'bg-amber-soft text-amber-ink border-amber/30',
  needs_recheck: 'bg-amber-soft text-amber-ink border-amber/35',

  green_minor: 'bg-ok-soft text-ok-ink border-ok/25',
  promoted: 'bg-ok-soft text-ok-ink border-ok/25',

  PENDING: 'bg-bg-sunk text-ink-4 border-line',
  SKIPPED: 'bg-bg-sunk text-ink-4 border-line',
  dormant: 'bg-bg-sunk text-ink-3 border-line-strong',
  parked: 'bg-amber-soft/70 text-amber-ink border-amber/30',
  retired: 'bg-bg-sunk text-ink-4 border-line',
  archived: 'bg-bg-sunk text-ink-4 border-line',
  dismissed: 'bg-bg-sunk text-ink-4 border-line',
}

const LABELS: Record<string, string> = {
  ...RULE_STATUS_LABELS,
  ...OUTCOME_STATUS_LABELS,
  ...DISSENT_STATUS_LABELS,
  red_silent: '漏检失误',
  yellow_caught: '自查拦截',
  green_minor: '轻微',
  observing: '观察中',
  promoted: '已升规则',
  archived: '已归档',
  needs_recheck: '待复核',
  AWAITING_APPROVAL: '待审批',
  PASS: '已通过',
  FAILED: '已失败',
  PARTIAL: '部分完成',
  CANCELLED: '已取消',
  RUNNING: '运行中',
  PENDING: '未开始',
  SKIPPED: '已跳过',
  pending: '待整理',
  in_progress: '整理中',
  processed: '已回顾结算',
  open: '待处理',
  in_review: '复核中',
  resolved: '已处理',
  dismissed: '已忽略',
}

const SEVERITY_DOT: Record<string, string> = {
  red_silent: 'bg-hot',
  yellow_caught: 'bg-amber',
  green_minor: 'bg-ok',
}

const DOT_COLOR_MAP: Record<string, { dot: string; text: string }> = {
  PASS: { dot: 'bg-ok', text: 'text-ok-ink' },
  success: { dot: 'bg-ok', text: 'text-ok-ink' },
  verified_active: { dot: 'bg-ok', text: 'text-ok-ink' },
  processed: { dot: 'bg-ok', text: 'text-ok-ink' },
  resolved: { dot: 'bg-ok', text: 'text-ok-ink' },
  merged: { dot: 'bg-ok', text: 'text-ok-ink' },
  green_minor: { dot: 'bg-ok', text: 'text-ok-ink' },
  promoted: { dot: 'bg-ok', text: 'text-ok-ink' },

  RUNNING: { dot: 'bg-accent', text: 'text-accent-ink' },
  in_progress: { dot: 'bg-accent', text: 'text-accent-ink' },
  in_review: { dot: 'bg-accent', text: 'text-accent-ink' },
  queued: { dot: 'bg-accent', text: 'text-accent-ink' },

  AWAITING_APPROVAL: { dot: 'bg-amber', text: 'text-amber-ink' },
  unverified_active: { dot: 'bg-amber', text: 'text-amber-ink' },
  unverified: { dot: 'bg-amber', text: 'text-amber-ink' },
  PARTIAL: { dot: 'bg-amber', text: 'text-amber-ink' },
  partial: { dot: 'bg-amber', text: 'text-amber-ink' },
  pending: { dot: 'bg-amber', text: 'text-amber-ink' },
  open: { dot: 'bg-amber', text: 'text-amber-ink' },
  yellow_caught: { dot: 'bg-amber', text: 'text-amber-ink' },
  observing: { dot: 'bg-amber', text: 'text-amber-ink' },
  needs_recheck: { dot: 'bg-amber', text: 'text-amber-ink' },
  parked: { dot: 'bg-amber', text: 'text-amber-ink' },

  FAILED: { dot: 'bg-hot', text: 'text-hot' },
  failed: { dot: 'bg-hot', text: 'text-hot' },
  needs_revision: { dot: 'bg-hot', text: 'text-hot' },
  high: { dot: 'bg-hot', text: 'text-hot' },
  red_silent: { dot: 'bg-hot', text: 'text-hot' },
  dead_letter: { dot: 'bg-hot', text: 'text-hot' },

  CANCELLED: { dot: 'bg-ink-4', text: 'text-ink-3' },
  PENDING: { dot: 'bg-ink-4', text: 'text-ink-4' },
  SKIPPED: { dot: 'bg-ink-4', text: 'text-ink-4' },
  dormant: { dot: 'bg-ink-4', text: 'text-ink-3' },
  retired: { dot: 'bg-ink-4', text: 'text-ink-4' },
  archived: { dot: 'bg-ink-4', text: 'text-ink-4' },
  dismissed: { dot: 'bg-ink-4', text: 'text-ink-4' },
  excluded: { dot: 'bg-ink-4', text: 'text-ink-4' },
  withdrawn: { dot: 'bg-ink-4', text: 'text-ink-4' },
}

export const StatusBadge: React.FC<{
  status: string
  dictType?: string
  variant?: 'pill' | 'dot'
  className?: string
}> = ({ status, dictType, variant = 'pill', className = '' }) => {
  const dicts = useDicts()
  const style = STATUS_STYLES[status] || 'bg-bg-sunk text-ink-3 border-line'
  const fallback = LABELS[status] || status
  const label = dictType
    ? dictLabel(dicts, dictType, status, fallback)
    : dictLabel(
        dicts,
        'rule_status',
        status,
        dictLabel(
          dicts,
          'run_status',
          status,
          dictLabel(dicts, 'queue_status', status, fallback)
        )
      )
  const dotColor = SEVERITY_DOT[status]
  const isLive = status === 'RUNNING' || status === 'in_progress'

  if (variant === 'dot') {
    const tone = DOT_COLOR_MAP[status] || { dot: 'bg-ink-4', text: 'text-ink-3' }
    return (
      <span
        className={`inline-flex shrink-0 items-center gap-1.5 text-[12px] font-medium ${tone.text} ${className}`}
      >
        <span
          className={`${isLive ? 'status-dot-live' : 'size-1.5 rounded-full'} shrink-0 ${tone.dot}`}
        />
        <span>{label}</span>
      </span>
    )
  }

  return (
    <span
      className={`inline-flex items-center gap-1.5 px-2 py-0.5 text-[11.5px] font-medium rounded-full border transition-colors duration-[150ms] ${style} ${className}`}
    >
      {isLive && <span className="status-dot-live bg-accent shrink-0" />}
      {!isLive && dotColor && (
        <span className={`size-1.5 rounded-full shrink-0 ${dotColor}`} />
      )}
      <span>{label}</span>
    </span>
  )
}
