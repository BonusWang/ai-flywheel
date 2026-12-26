import React from 'react'
import { RefreshCw } from 'lucide-react'
import type { NavigateFn } from '../../App'
import { formatShanghaiTimestamp } from '../../lib/labels'
import { StatusBadge } from '../StatusBadge'
import { navigateToHref } from './detailHref'
import type { DeskPulse, HealthLevel } from './deskTypes'
import {
  RUN_PIPELINE_HREF,
  RUN_QUEUE_HREF,
  SCHEDULE_SETTINGS_HREF,
  pulseDetailHref,
} from './pulseModel'
import { DEAD_LETTER_HREF, runDetailHref } from './projectPending'

const HEALTH_TONE: Record<HealthLevel, { dot: string; text: string; soft: string }> = {
  ok: { dot: 'bg-ok', text: 'text-ok-ink', soft: 'bg-ok-soft' },
  attention: { dot: 'bg-amber', text: 'text-amber-ink', soft: 'bg-amber-soft' },
  failed: { dot: 'bg-hot', text: 'text-hot', soft: 'bg-hot-soft' },
}

const PulseCell: React.FC<{
  label: string
  onClick: () => void
  children: React.ReactNode
  detail?: React.ReactNode
}> = ({ label, onClick, children, detail }) => (
  <div className="rounded-[var(--radius-tile)] border border-line-soft bg-surface-2/60">
    <button
      type="button"
      onClick={onClick}
      className="pressable-sm block w-full rounded-[var(--radius-tile)] px-3 py-2.5 text-left hover:bg-bg-sunk/60"
    >
      <span className="block text-[11.5px] text-ink-4">{label}</span>
      <span className="mt-0.5 block text-[13px] font-medium leading-snug text-ink">{children}</span>
      {detail && <span className="mt-0.5 block text-[11.5px] text-ink-4">{detail}</span>}
    </button>
  </div>
)

/**
 * The right column: answers "is the engine healthy" without any full logs.
 * Every cell links to its own detail; the numbers come from the pure `DeskPulse`.
 */
export const RunPulse: React.FC<{
  pulse: DeskPulse
  loadedAt: string
  onNavigate: NavigateFn
  onReload: () => void
}> = ({ pulse, loadedAt, onNavigate, onReload }) => {
  const health = pulse.health
  const tone = HEALTH_TONE[health.level]
  const nonOkFactors = health.factors.filter((f) => f.level !== 'ok')
  const worst = health.factors.find((f) => f.level === 'failed') ?? nonOkFactors[0] ?? null
  const sched = pulse.schedule
  const running = pulse.running
  const latest = pulse.latestRun
  const queue = pulse.queue

  const scheduleText = !sched.enabled
    ? '定时调度已暂停'
    : sched.humanSchedule || '已启用'
  const scheduleDetail = sched.cronError
    ? `定时计划无法解析：${sched.cronError}`
    : sched.missedToday
      ? '今日待补跑'
      : sched.enabled && sched.nextRunAt
        ? `下次 ${formatShanghaiTimestamp(sched.nextRunAt)}`
        : sched.enabled
          ? '下次运行时间暂不可用'
          : '只在你手动发起时整理'

  return (
    <section aria-label="运行脉搏" className="card space-y-3 p-4">
      <header className="flex items-center justify-between gap-2">
        <h2 className="text-[13px] font-semibold text-ink">运行脉搏</h2>
        <button
          type="button"
          onClick={onReload}
          className="icon-button"
          aria-label="刷新今日状态"
          title="刷新今日状态"
        >
          <RefreshCw className="h-3.5 w-3.5" />
        </button>
      </header>

      <div className={`rounded-[var(--radius-tile)] px-3.5 py-3 ${tone.soft}`}>
        <button
          type="button"
          onClick={() => navigateToHref(pulseDetailHref(pulse), onNavigate)}
          className="pressable-sm block w-full text-left"
        >
          <span className="flex items-center gap-2">
            <span className={`size-2.5 shrink-0 rounded-full ${tone.dot}`} aria-hidden="true" />
            <span className={`text-[10.5px] font-medium ${tone.text}`}>总体状态</span>
            <span className={`text-[15px] font-semibold ${tone.text}`}>{health.label}</span>
          </span>
          <span className="mt-1 block text-[12.5px] leading-5 text-ink-2">
            {worst ? `${worst.label}：${worst.detail}` : '调度、队列与运行环境没有异常。'}
          </span>
        </button>
        {health.level !== 'ok' && nonOkFactors.length > 1 && (
          <ul className="mt-2 space-y-1 border-t border-line-soft pt-2">
            {nonOkFactors.slice(1).map((f) => (
              <li key={f.id} className="text-[11.5px] leading-4 text-ink-3">
                <span className={f.level === 'failed' ? 'text-hot' : 'text-amber-ink'}>
                  {f.label}
                </span>
                <span className="text-ink-4">：{f.detail}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <PulseCell
          label="定时调度"
          onClick={() => navigateToHref(SCHEDULE_SETTINGS_HREF, onNavigate)}
          detail={scheduleDetail}
        >
          <span className="inline-flex items-center gap-1.5">
            <span
              className={`size-1.5 shrink-0 rounded-full ${
                sched.cronError
                  ? 'bg-hot'
                  : !sched.enabled
                    ? 'bg-ink-4/50'
                    : sched.missedToday
                      ? 'bg-amber'
                      : 'bg-ok'
              }`}
              aria-hidden="true"
            />
            {scheduleText}
          </span>
        </PulseCell>

        <PulseCell
          label="当前运行"
          onClick={() =>
            navigateToHref(running ? runDetailHref(running.runId) : RUN_PIPELINE_HREF, onNavigate)
          }
          detail={running ? running.stepLabel : undefined}
        >
          {running
            ? `${running.stalled ? '卡住 1 个' : '运行中 1 个'}${running.batchId ? ` · ${running.batchId}` : ''}`
            : '空闲，没有运行中的批次'}
        </PulseCell>

        <PulseCell
          label="队列水位"
          onClick={() => navigateToHref(RUN_QUEUE_HREF, onNavigate)}
          detail={
            queue.deadLetter > 0
              ? `其中死信 ${queue.deadLetter} 段，等待重试或排除`
              : queue.estimatedBatches > 0
                ? `约 ${queue.estimatedBatches} 轮可整理完`
                : '队列为空'
          }
        >
          <span className="num">排队 {queue.queued} 段</span>
          {queue.processing > 0 && <span className="num"> · 处理中 {queue.processing}</span>}
          {queue.deadLetter > 0 && (
            <span className="num text-hot"> · 死信 {queue.deadLetter}</span>
          )}
        </PulseCell>

        <PulseCell
          label="最近一次运行"
          onClick={() =>
            navigateToHref(latest ? runDetailHref(latest.runId) : RUN_PIPELINE_HREF, onNavigate)
          }
          detail={
            latest
              ? `${latest.at ? formatShanghaiTimestamp(latest.at) : '时间未知'} · ${latest.triggerLabel}`
              : '还没有运行记录'
          }
        >
          {latest ? (
            <span className="inline-flex flex-wrap items-center gap-1.5">
              <StatusBadge status={latest.status} variant="dot" />
              {latest.batchId && <span className="num text-[12px] text-ink-3">{latest.batchId}</span>}
            </span>
          ) : (
            '暂无'
          )}
        </PulseCell>
      </div>

      {queue.deadLetter > 0 && (
        <button
          type="button"
          onClick={() => navigateToHref(DEAD_LETTER_HREF, onNavigate)}
          className="pressable-sm block w-full text-left text-[11.5px] text-ink-3 hover:text-accent-ink"
        >
          查看死信队列 →
        </button>
      )}

      <footer className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 border-t border-line-soft pt-2.5 text-[11.5px] text-ink-4">
        <span className="num">数据更新于 {formatShanghaiTimestamp(loadedAt)}</span>
        <span aria-hidden="true">·</span>
        <span>{pulse.runnerModeLabel}</span>
        <span aria-hidden="true">·</span>
        <span>{pulse.approvalModeLabel}</span>
      </footer>
    </section>
  )
}
