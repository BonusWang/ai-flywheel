import {
  APPROVAL_MODE_LABELS,
  RUN_STATUS_LABELS,
  TRIGGER_LABELS,
  formatRunnerMode,
  formatShanghaiTimestamp,
  labelOf,
} from '../../lib/labels'
import type {
  DeskPulse,
  HealthFactor,
  HealthLevel,
  HomeData,
  PulseLatestRun,
  PulseRecentRun,
  PulseRunning,
  PulseSchedule,
  SystemHealth,
} from './deskTypes'
import { DEAD_LETTER_HREF, activeStepOf, batchIdOf, runDetailHref, staleRunInfo } from './projectPending'

const HEALTH_RANK: Record<HealthLevel, number> = { ok: 0, attention: 1, failed: 2 }

const HEALTH_LABELS: Record<HealthLevel, string> = {
  ok: '运行正常',
  attention: '需要关注',
  failed: '存在异常',
}

function worstLevel(factors: HealthFactor[]): HealthLevel {
  return factors.reduce<HealthLevel>(
    (worst, f) => (HEALTH_RANK[f.level] > HEALTH_RANK[worst] ? f.level : worst),
    'ok'
  )
}

function firstLine(text: string, max = 90): string {
  const line = text.split(/\r?\n/).map((p) => p.trim()).find(Boolean) ?? ''
  return line.length > max ? `${line.slice(0, max - 1)}…` : line
}

/**
 * System health is its own dimension: schedule, queue, failures and runtime
 * environment. It is derived from data, never from the data-load state and never
 * from a pending item's severity. A failed run does not make the engine "broken";
 * a failed load never reaches this function at all.
 */
export function deriveSystemHealth(data: HomeData, now: Date = new Date()): SystemHealth {
  const { overview, automations } = data
  const nowMs = now.getTime()
  const latest = overview.latest_run
  const lock = overview.workflow_lock ?? automations.lock ?? null
  const staleAfter = automations.daemons?.recovery?.stale_after_seconds ?? 300
  const sched = automations.scheduler
  const policy = automations.policy
  const factors: HealthFactor[] = []

  if (latest) {
    const batchId = batchIdOf(latest)
    const runName = batchId ? `批次 ${batchId}` : `运行 ${latest.run_id}`
    if (latest.status === 'FAILED') {
      factors.push({
        id: 'latest-run',
        level: 'failed',
        label: '最近一轮运行失败',
        detail: `${runName} 没有完成，等待重试或查看原因`,
      })
    } else if (latest.status === 'RUNNING') {
      const stale = staleRunInfo(latest, lock, nowMs, staleAfter).stalled
      if (stale) {
        factors.push({
          id: 'stuck-run',
          level: 'failed',
          label: '运行卡住：执行器已失联',
          detail: `${runName} 标记为进行中，但执行器的心跳已超过 ${staleAfter} 秒没有更新`,
        })
      } else {
        factors.push({
          id: 'latest-run',
          level: 'ok',
          label: '正在整理中',
          detail: `${runName} 正在执行`,
        })
      }
    } else if (latest.status === 'PARTIAL') {
      factors.push({
        id: 'latest-run',
        level: 'attention',
        label: '最近一轮部分完成',
        detail: `${runName} 只有部分环节完成`,
      })
    } else if (latest.status === 'AWAITING_APPROVAL') {
      factors.push({
        id: 'latest-run',
        level: 'ok',
        label: '等待你的审批',
        detail: `${runName} 已暂停在写入前，属于正常流程`,
      })
    } else if (latest.status === 'CANCELLED') {
      factors.push({
        id: 'latest-run',
        level: 'ok',
        label: '最近一轮已取消',
        detail: `${runName} 被驳回，没有写入任何内容`,
      })
    } else {
      factors.push({
        id: 'latest-run',
        level: 'ok',
        label: '最近一轮运行通过',
        detail: `${runName} 已完成`,
      })
    }
  }

  if (data.deadLetterTotal > 0) {
    factors.push({
      id: 'dead-letters',
      level: 'attention',
      label: `${data.deadLetterTotal} 段对话进入死信`,
      detail: '多次处理失败，等待重试或排除',
    })
  }

  if (sched.cron_error) {
    factors.push({
      id: 'schedule',
      level: 'failed',
      label: '定时计划无法解析',
      detail: firstLine(sched.cron_error),
    })
  } else if (!sched.enabled) {
    factors.push({
      id: 'schedule',
      level: 'attention',
      label: '定时调度已暂停',
      detail: '只在你手动发起时整理',
    })
  } else if (sched.missed_today) {
    factors.push({
      id: 'schedule',
      level: 'attention',
      label: '今日计划运行待补跑',
      detail: sched.scheduled_today
        ? `计划时间 ${formatShanghaiTimestamp(sched.scheduled_today)}，到点后还没有运行`
        : '今天的计划时间已过，还没有运行',
    })
  } else if (!sched.running) {
    factors.push({
      id: 'schedule',
      level: 'attention',
      label: '定时调度未在当前进程启用',
      detail: '当前进程不是 serve 角色，计划运行不会从这里触发',
    })
  } else {
    factors.push({
      id: 'schedule',
      level: 'ok',
      label: '定时调度按计划运行',
      detail: (sched.human_schedule || '').replace('（上海时间）', ''),
    })
  }

  if (policy.workflow_enabled === false) {
    factors.push({
      id: 'workflow-valve',
      level: 'attention',
      label: '自动整理已关闭（安全阀）',
      detail: '在设置里打开安全阀后才会自动整理',
    })
  }

  const recoveryError = automations.daemons?.recovery?.last_error
  if (recoveryError) {
    factors.push({
      id: 'recovery',
      level: 'attention',
      label: '恢复线程最近一次运行报错',
      detail: firstLine(recoveryError),
    })
  }

  const runnerMode = policy.runner_mode || ''
  if (runnerMode === 'dry_run' || runnerMode.startsWith('dry_run')) {
    factors.push({
      id: 'runner',
      level: 'attention',
      label: '运行环境为演练模式（dry_run）',
      detail: '整理只演练，不产生真实写入',
    })
  }

  const level = worstLevel(factors)
  return { level, label: HEALTH_LABELS[level], factors }
}

function scheduleOf(data: HomeData): PulseSchedule {
  const sched = data.automations.scheduler
  const healthyCron = !sched.cron_error
  return {
    enabled: Boolean(sched.enabled),
    humanSchedule: (sched.human_schedule || '').replace('（上海时间）', ''),
    nextRunAt:
      sched.enabled && healthyCron ? sched.next_run_at ?? sched.preview_next_run_at ?? null : null,
    missedToday: Boolean(sched.missed_today),
    cronError: sched.cron_error ?? null,
  }
}

function runningOf(data: HomeData, nowMs: number): PulseRunning | null {
  const latest = data.overview.latest_run
  if (!latest || latest.status !== 'RUNNING') return null
  const lock = data.overview.workflow_lock ?? data.automations.lock ?? null
  const staleAfter = data.automations.daemons?.recovery?.stale_after_seconds ?? 300
  return {
    runId: latest.run_id,
    batchId: batchIdOf(latest),
    stepLabel: activeStepOf(latest)?.label ?? '批次执行',
    stalled: staleRunInfo(latest, lock, nowMs, staleAfter).stalled,
  }
}

function latestRunOf(data: HomeData): PulseLatestRun | null {
  const latest = data.overview.latest_run
  if (!latest) return null
  return {
    runId: latest.run_id,
    status: latest.status,
    statusLabel: labelOf(RUN_STATUS_LABELS, latest.status, latest.status),
    batchId: batchIdOf(latest),
    at: latest.finished_at ?? latest.started_at ?? null,
    triggerLabel: labelOf(TRIGGER_LABELS, latest.trigger, latest.trigger),
  }
}

function lastSuccessfulRunOf(data: HomeData): PulseRecentRun | null {
  const passed = data.automations.recent_runs.find((r) => r.status === 'PASS')
  if (!passed) return null
  return {
    runId: passed.run_id,
    batchId: batchIdOf(passed),
    at: passed.finished_at ?? passed.started_at ?? passed.created_at ?? null,
  }
}

/** The pure run pulse: overall health, schedule, live running, queue level, latest result. */
export function deriveDeskPulse(data: HomeData, now: Date = new Date()): DeskPulse {
  const overview = data.overview
  const byStatus = overview.queue_summary?.by_status
  const policy = data.automations.policy
  return {
    health: deriveSystemHealth(data, now),
    schedule: scheduleOf(data),
    running: runningOf(data, now.getTime()),
    queue: {
      queued: byStatus?.queued ?? overview.metrics.sessions_pending ?? 0,
      processing: byStatus?.processing ?? 0,
      deadLetter: Math.max(byStatus?.dead_letter ?? 0, data.deadLetterTotal),
      estimatedBatches: overview.queue_summary?.estimated_batches ?? 0,
    },
    latestRun: latestRunOf(data),
    lastSuccessfulRun: lastSuccessfulRunOf(data),
    runHistorySize: data.automations.recent_runs.length,
    runnerModeLabel: formatRunnerMode(policy.runner_mode || ''),
    approvalModeLabel: policy.workflow_enabled === false
      ? '自动整理已关闭'
      : labelOf(APPROVAL_MODE_LABELS, policy.effective_approval_mode, policy.effective_approval_mode),
  }
}

/**
 * Where the overall-status pulse row leads: the detail of the first factor that keeps
 * the system from being fully healthy, or the run list when everything is fine.
 */
export function pulseDetailHref(pulse: DeskPulse): string {
  const worst =
    pulse.health.factors.find((f) => f.level === 'failed') ??
    pulse.health.factors.find((f) => f.level === 'attention')
  if (!worst) return '/runs?tab=pipeline'
  switch (worst.id) {
    case 'dead-letters':
      return DEAD_LETTER_HREF
    case 'schedule':
    case 'workflow-valve':
    case 'recovery':
      return '/settings?tab=schedule'
    case 'runner':
      return '/settings?tab=storage'
    default:
      return pulse.latestRun ? runDetailHref(pulse.latestRun.runId) : '/runs?tab=pipeline'
  }
}

export const RUN_PIPELINE_HREF = '/runs?tab=pipeline'
export const RUN_QUEUE_HREF = '/runs?tab=queue'
export const SCHEDULE_SETTINGS_HREF = '/settings?tab=schedule'
