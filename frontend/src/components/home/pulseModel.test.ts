import { describe, expect, it } from 'vitest'
import type { AutomationsSnapshot, DistillQueueItem, OverviewResponse } from '../../types'
import type { HomeData, HomeLoadState } from './deskTypes'
import { deriveDeskPulse, deriveSystemHealth, pulseDetailHref } from './pulseModel'
import { projectPendingItems } from './projectPending'
import {
  T_NOW,
  makeAutomations,
  makeAwaitingRun,
  makeFailedRun,
  makeLock,
  makeOverview,
  makeQueueItem,
  makeRun,
} from '../../test/fixtures'

function homeData(options: {
  overview?: OverviewResponse
  automations?: AutomationsSnapshot
  deadLetters?: DistillQueueItem[]
}): HomeData {
  const deadLetters = options.deadLetters ?? []
  return {
    overview: options.overview ?? makeOverview(),
    automations: options.automations ?? makeAutomations(),
    deadLetters,
    deadLetterTotal: deadLetters.length,
  }
}

function withScheduler(patch: Partial<AutomationsSnapshot['scheduler']>): AutomationsSnapshot {
  const base = makeAutomations()
  return { ...base, scheduler: { ...base.scheduler, ...patch } }
}

function withPolicy(patch: Partial<AutomationsSnapshot['policy']>): AutomationsSnapshot {
  const base = makeAutomations()
  return { ...base, policy: { ...base.policy, ...patch } }
}

function factorIds(data: HomeData) {
  return deriveSystemHealth(data, T_NOW).factors.map((f) => `${f.id}:${f.level}`)
}

describe('deriveDeskPulse', () => {
  it('reads a healthy passing day as ok with the schedule, queue and latest result', () => {
    const pulse = deriveDeskPulse(homeData({}), T_NOW)
    expect(pulse.health.level).toBe('ok')
    expect(pulse.health.label).toBe('运行正常')
    expect(pulse.schedule.enabled).toBe(true)
    expect(pulse.schedule.humanSchedule).toBe('每天 20:00')
    expect(pulse.schedule.nextRunAt).toBe('2026-12-27T20:00:00+08:00')
    expect(pulse.running).toBeNull()
    expect(pulse.queue).toEqual({ queued: 3, processing: 0, deadLetter: 0, estimatedBatches: 1 })
    expect(pulse.latestRun).toMatchObject({
      runId: 'run-pass-1',
      status: 'PASS',
      statusLabel: '已通过',
      batchId: '2026-12-26 #01',
      at: '2026-12-26T20:03:00+08:00',
      triggerLabel: '定时调度',
    })
    expect(pulse.lastSuccessfulRun).toEqual({
      runId: 'run-pass-1',
      batchId: '2026-12-26 #01',
      at: '2026-12-26T20:03:00+08:00',
    })
    expect(pulse.runHistorySize).toBe(1)
    expect(pulse.runnerModeLabel).toBe('API 模型 · test-model')
    expect(pulse.approvalModeLabel).toBe('智能审批')
  })

  it('falls back to the cron preview when the live next run is unavailable', () => {
    const pulse = deriveDeskPulse(
      homeData({
        automations: withScheduler({
          running: false,
          next_run_at: null,
          preview_next_run_at: '2026-12-28T20:00:00+08:00',
        }),
      }),
      T_NOW
    )
    expect(pulse.schedule.nextRunAt).toBe('2026-12-28T20:00:00+08:00')
  })

  it('marks a failed latest run as unhealthy but keeps awaiting approval as a healthy pause', () => {
    const failed = deriveDeskPulse(homeData({ overview: makeOverview({ latest_run: makeFailedRun() }) }), T_NOW)
    expect(failed.health.level).toBe('failed')
    expect(failed.health.label).toBe('存在异常')
    expect(factorIds(homeData({ overview: makeOverview({ latest_run: makeFailedRun() }) }))).toContain(
      'latest-run:failed'
    )

    const awaitingData = homeData({ overview: makeOverview({ latest_run: makeAwaitingRun() }) })
    const awaiting = deriveDeskPulse(awaitingData, T_NOW)
    expect(awaiting.health.level).toBe('ok')
    expect(factorIds(awaitingData)).toContain('latest-run:ok')
  })

  it('reports a live running run as ok and a stale-heartbeat run as a stuck failure', () => {
    const running = makeRun({ run_id: 'run-live-1', status: 'RUNNING', finished_at: null })
    const live = homeData({
      overview: makeOverview({
        latest_run: running,
        workflow_lock: makeLock('run-live-1', new Date(T_NOW.getTime() - 10_000).toISOString()),
      }),
    })
    const livePulse = deriveDeskPulse(live, T_NOW)
    expect(livePulse.running).toMatchObject({ runId: 'run-live-1', stalled: false })
    expect(livePulse.health.level).toBe('ok')

    const stuck = homeData({
      overview: makeOverview({
        latest_run: running,
        workflow_lock: makeLock('run-live-1', new Date(T_NOW.getTime() - 400_000).toISOString()),
      }),
    })
    const stuckPulse = deriveDeskPulse(stuck, T_NOW)
    expect(stuckPulse.running).toMatchObject({ runId: 'run-live-1', stalled: true })
    expect(stuckPulse.health.level).toBe('failed')
    expect(factorIds(stuck)).toContain('stuck-run:failed')
  })

  it('flags dead-lettered conversations as an attention factor', () => {
    const dead = makeQueueItem({ queue_id: 'q-dead-1' })
    const data = homeData({ deadLetters: [dead] })
    const pulse = deriveDeskPulse(data, T_NOW)
    expect(pulse.health.level).toBe('attention')
    expect(pulse.health.label).toBe('需要关注')
    expect(factorIds(data)).toContain('dead-letters:attention')
    expect(pulse.queue.deadLetter).toBe(1)
  })

  it('flags schedule problems: paused, missed today, unparsable cron, not running here', () => {
    const paused = homeData({ automations: withScheduler({ enabled: false, running: false }) })
    expect(deriveDeskPulse(paused, T_NOW).health.level).toBe('attention')
    expect(deriveDeskPulse(paused, T_NOW).schedule.nextRunAt).toBeNull()
    expect(factorIds(paused)).toContain('schedule:attention')
    expect(deriveSystemHealth(paused, T_NOW).factors.find((f) => f.id === 'schedule')?.label).toBe(
      '定时调度已暂停'
    )

    const missed = homeData({ automations: withScheduler({ missed_today: true }) })
    expect(deriveSystemHealth(missed, T_NOW).factors.find((f) => f.id === 'schedule')?.label).toBe(
      '今日计划运行待补跑'
    )

    const badCron = homeData({
      automations: withScheduler({ cron_error: 'invalid minute field' }),
    })
    expect(deriveDeskPulse(badCron, T_NOW).health.level).toBe('failed')
    expect(deriveDeskPulse(badCron, T_NOW).schedule.cronError).toBe('invalid minute field')

    const notRunning = homeData({ automations: withScheduler({ running: false }) })
    expect(
      deriveSystemHealth(notRunning, T_NOW).factors.find((f) => f.id === 'schedule')?.label
    ).toBe('定时调度未在当前进程启用')
  })

  it('flags the runtime environment: closed valve, dry-run runner and recovery error', () => {
    const closed = homeData({ automations: withPolicy({ workflow_enabled: false }) })
    expect(factorIds(closed)).toContain('workflow-valve:attention')
    expect(deriveDeskPulse(closed, T_NOW).approvalModeLabel).toBe('自动整理已关闭')

    const dryRun = homeData({ automations: withPolicy({ runner_mode: 'dry_run' }) })
    expect(factorIds(dryRun)).toContain('runner:attention')
    expect(deriveDeskPulse(dryRun, T_NOW).runnerModeLabel).toBe('本地快速演练')

    const base = makeAutomations()
    const recoveryError = homeData({
      automations: {
        ...base,
        daemons: {
          ...base.daemons,
          recovery: { ...base.daemons.recovery, last_error: 'database is locked' },
        },
      },
    })
    expect(factorIds(recoveryError)).toContain('recovery:attention')
  })

  it('counts processing and dead-letter items from the queue summary', () => {
    const overview = makeOverview({
      queue_summary: {
        total: 12,
        by_status: {
          queued: 4,
          processing: 2,
          processed: 3,
          excluded: 1,
          withdrawn: 0,
          dead_letter: 2,
        },
        by_client: {},
        by_channel: {
          mcp_explicit: 0,
          manual_portal: 0,
          codex_archive: 0,
          claude_exit: 0,
          legacy_scan: 0,
        },
        estimated_batches: 2,
      },
    })
    const pulse = deriveDeskPulse(homeData({ overview }), T_NOW)
    expect(pulse.queue).toEqual({ queued: 4, processing: 2, deadLetter: 2, estimatedBatches: 2 })
  })

  it('maps the overall-status row to the detail of its worst factor', () => {
    expect(pulseDetailHref(deriveDeskPulse(homeData({}), T_NOW))).toBe('/runs?tab=pipeline')
    expect(
      pulseDetailHref(
        deriveDeskPulse(homeData({ overview: makeOverview({ latest_run: makeFailedRun() }) }), T_NOW)
      )
    ).toBe('/runs?tab=pipeline&run=run-failed-1')
    expect(
      pulseDetailHref(deriveDeskPulse(homeData({ deadLetters: [makeQueueItem()] }), T_NOW))
    ).toBe('/runs?tab=queue&status=dead_letter')
    expect(
      pulseDetailHref(deriveDeskPulse(homeData({ automations: withScheduler({ enabled: false }) }), T_NOW))
    ).toBe('/settings?tab=schedule')
    expect(
      pulseDetailHref(
        deriveDeskPulse(homeData({ automations: withPolicy({ runner_mode: 'dry_run' }) }), T_NOW)
      )
    ).toBe('/settings?tab=storage')
  })
})

describe('system health, work-item status and data state stay three separate dimensions', () => {
  it('an approval waiting for a human is a needs-decision work item on a healthy, ready system', () => {
    const data = homeData({ overview: makeOverview({ latest_run: makeAwaitingRun() }) })
    const dataState: HomeLoadState = {
      status: 'ready',
      data,
      loadedAt: '2026-12-26T20:10:00+08:00',
    }
    const items = projectPendingItems(data, T_NOW)
    const pulse = deriveDeskPulse(data, T_NOW)

    expect(dataState.status).toBe('ready')
    expect(items[0].severity).toBe('needs-decision')
    expect(pulse.health.level).toBe('ok')
    expect(pulse.running).toBeNull()
  })

  it('a dead-lettered conversation is a failed work item without making the system failed', () => {
    const data = homeData({ deadLetters: [makeQueueItem()] })
    const items = projectPendingItems(data, T_NOW)
    const pulse = deriveDeskPulse(data, T_NOW)

    expect(items[0].severity).toBe('failed')
    expect(pulse.health.level).toBe('attention')
    expect(pulse.health.level).not.toBe('failed')
  })

  it('a failed load carries neither health nor pending items: the failed state has no data at all', () => {
    const failed: HomeLoadState = {
      status: 'failed',
      reason: 'timeout',
      message: '请求超过 10 秒仍未完成',
      failedAt: '2026-12-26T20:10:00+08:00',
    }
    expect(failed.status).toBe('failed')
    expect('data' in failed).toBe(false)
  })
})
