import React from 'react'
import { ArrowUpRight } from 'lucide-react'
import type { NavigateFn } from '../../App'
import { formatShanghaiTimestamp } from '../../lib/labels'
import { navigateToHref } from './detailHref'
import type { DeskPulse, PendingItem } from './deskTypes'
import {
  PENDING_ACTION_LABELS,
  SEVERITY_LABELS,
  SEVERITY_TONE,
  tagOf,
} from './pendingKinds'
import type { SeverityTone } from './pendingKinds'
import { runDetailHref } from './projectPending'

/** At most this many pending items are listed on the home page; the rest go through 查看全部. */
export const MAX_HOME_PENDING = 5

const DOT_TONE: Record<SeverityTone, string> = {
  red: 'bg-hot',
  blue: 'bg-accent',
  amber: 'bg-amber',
}

const TEXT_TONE: Record<SeverityTone, string> = {
  red: 'text-hot',
  blue: 'text-accent-ink',
  amber: 'text-amber-ink',
}

function detailActionOf(item: PendingItem) {
  return item.actions.find((a) => a === 'open-run' || a === 'open-batch') ?? null
}

const PendingRow: React.FC<{
  item: PendingItem
  onOpenItem: (item: PendingItem) => void
  onNavigate: NavigateFn
}> = ({ item, onOpenItem, onNavigate }) => {
  const tone = SEVERITY_TONE[item.severity]
  const primary = item.actions[0]
  const detailAction = detailActionOf(item)
  return (
    <li className="wb-row" data-severity={item.severity}>
      <div className="flex items-start gap-3 px-3.5 py-3">
        <span
          className={`mt-[7px] size-2 shrink-0 rounded-full ${DOT_TONE[tone]}`}
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px]">
            <span className="chip border-line bg-surface text-ink-2">{tagOf(item.kind)}</span>
            <span className={`font-medium ${TEXT_TONE[tone]}`}>
              {SEVERITY_LABELS[item.severity]}
            </span>
            <span className="text-ink-4">{item.statusLabel}</span>
            <span className="num text-ink-4" title={item.occurredAt}>
              {formatShanghaiTimestamp(item.occurredAt)}
            </span>
          </div>
          <button
            type="button"
            onClick={() => onOpenItem(item)}
            className="mt-1.5 block w-full text-left text-[13.5px] font-medium leading-snug text-ink hover:text-accent-ink"
          >
            {item.title}
          </button>
          {item.latestEvent && (
            <p className="mt-0.5 line-clamp-2 text-[12.5px] leading-5 text-ink-3">
              {item.latestEvent}
            </p>
          )}
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px] text-ink-4">
            {item.scope && <span>影响范围：{item.scope}</span>}
            {item.batchId && <span className="num">批次 {item.batchId}</span>}
          </div>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1.5">
          {primary && (
            <button
              type="button"
              onClick={() => onOpenItem(item)}
              className="btn-secondary h-8 px-3 rounded-[var(--radius-control)] text-[12px]"
            >
              {PENDING_ACTION_LABELS[primary]}
            </button>
          )}
          {detailAction && (
            <button
              type="button"
              onClick={() => navigateToHref(item.detailHref, onNavigate)}
              className="pressable-sm inline-flex items-center gap-1 text-[11.5px] text-ink-3 hover:text-accent-ink"
            >
              <span>{PENDING_ACTION_LABELS[detailAction]}</span>
              <ArrowUpRight className="h-3 w-3" />
            </button>
          )}
        </div>
      </div>
    </li>
  )
}

const NoPendingPanel: React.FC<{ pulse: DeskPulse; onNavigate: NavigateFn }> = ({
  pulse,
  onNavigate,
}) => {
  const last = pulse.lastSuccessfulRun
  const sched = pulse.schedule
  const nextRunText = !sched.enabled
    ? '定时调度已暂停'
    : sched.cronError
      ? '定时计划无法解析'
      : sched.missedToday && !sched.nextRunAt
        ? '今日待补跑'
        : sched.nextRunAt
          ? formatShanghaiTimestamp(sched.nextRunAt)
          : '暂不可用'
  return (
    <div className="card space-y-3 p-4">
      <div className="flex items-center gap-2">
        <span className="size-2 shrink-0 rounded-full bg-ok" aria-hidden="true" />
        <h3 className="text-[14px] font-semibold text-ink">当前无需介入</h3>
      </div>
      <p className="text-[12.5px] leading-5 text-ink-3">
        待审批、运行失败、阻塞与可重试事项都没有需要你处理的。
      </p>
      <dl className="grid grid-cols-[88px_minmax(0,1fr)] gap-x-3 gap-y-2 text-[12.5px]">
        <dt className="text-ink-4">最近成功运行</dt>
        <dd className="min-w-0">
          {last ? (
            <button
              type="button"
              onClick={() => navigateToHref(runDetailHref(last.runId), onNavigate)}
              className="pressable-sm inline-flex items-center gap-1 text-accent-ink hover:underline"
            >
              <span className="num">{last.batchId ?? last.runId}</span>
              <span className="num text-ink-3">{formatShanghaiTimestamp(last.at)}</span>
              <ArrowUpRight className="h-3 w-3" />
            </button>
          ) : pulse.runHistorySize > 0 ? (
            <span className="text-amber-ink">最近 {pulse.runHistorySize} 轮运行都没有成功记录</span>
          ) : (
            <span className="text-ink-3">暂无成功记录</span>
          )}
        </dd>
        <dt className="text-ink-4">下次计划运行</dt>
        <dd className={sched.enabled && sched.nextRunAt ? 'num text-ink' : 'text-ink-3'}>
          {nextRunText}
        </dd>
        <dt className="text-ink-4">健康与调度</dt>
        <dd className="text-ink-2">
          系统健康：{pulse.health.label} · 调度：
          {sched.enabled ? sched.humanSchedule || '已启用' : '已暂停'}
          {sched.missedToday ? '（今日待补跑）' : ''}
        </dd>
      </dl>
      <button
        type="button"
        onClick={() => onNavigate('runs', { runsTab: 'pipeline' })}
        className="btn-secondary"
      >
        查看最近运行
      </button>
    </div>
  )
}

export const PendingList: React.FC<{
  items: PendingItem[]
  /** Full pending count, including dead-lettered items beyond the loaded page. */
  totalPending: number
  pulse: DeskPulse
  onOpenItem: (item: PendingItem) => void
  onNavigate: NavigateFn
}> = ({ items, totalPending, pulse, onOpenItem, onNavigate }) => {
  const visible = items.slice(0, MAX_HOME_PENDING)
  const hasRunItems = items.some((item) => item.kind !== 'retryable')
  const viewAll = () =>
    onNavigate(
      'runs',
      hasRunItems ? { runsTab: 'pipeline' } : { runsTab: 'queue', queueStatus: 'dead_letter' }
    )
  return (
    <section aria-label="待我处理" className="space-y-2.5">
      <div className="flex items-baseline justify-between gap-2 px-1">
        <div className="flex items-baseline gap-2">
          <h2 className="text-[13px] font-semibold text-ink">待我处理</h2>
          {totalPending > 0 && (
            <span className="num text-[12px] text-ink-4">{totalPending} 项</span>
          )}
        </div>
        {totalPending > 0 && (
          <span className="text-[11.5px] text-ink-4">按严重程度与等待时间排序</span>
        )}
      </div>
      {items.length === 0 ? (
        <NoPendingPanel pulse={pulse} onNavigate={onNavigate} />
      ) : (
        <div className="card overflow-hidden">
          <ul aria-label="待处理事项" className="divide-y divide-line-soft">
            {visible.map((item) => (
              <PendingRow
                key={item.id}
                item={item}
                onOpenItem={onOpenItem}
                onNavigate={onNavigate}
              />
            ))}
          </ul>
          {totalPending > visible.length && (
            <div className="flex items-center justify-between gap-2 border-t border-line-soft bg-panel-quiet px-3.5 py-2.5">
              <span className="text-[11.5px] text-ink-4">
                还有 {totalPending - visible.length} 项未在此展开
              </span>
              <button
                type="button"
                onClick={viewAll}
                className="pressable-sm inline-flex items-center gap-1 text-[12px] font-medium text-accent-ink hover:underline"
              >
                <span>查看全部（{totalPending}）</span>
                <ArrowUpRight className="h-3 w-3" />
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
