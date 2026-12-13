import React, { useCallback, useEffect, useRef, useState } from 'react'
import { AlertTriangle, Check, ChevronDown, Clock, Loader2, Play, Sparkles } from 'lucide-react'
import { api } from '../../api'
import type { NavigateFn } from '../../App'
import { errorMessage } from '../../lib/errors'
import {
  HOURS,
  MINUTES,
  buildCronFromVisual,
  formatCatchupWindow,
  humanPreview,
  parseCronToVisual,
  type CronPreset,
} from '../../lib/cronVisual'
import { APPROVAL_MODE_LABELS, PHASE_LABELS, formatRunnerMode, formatShanghaiTimestamp, labelOf } from '../../lib/labels'
import type { AutomationsSnapshot, DreamResult, DreamStatusPayload } from '../../types'
import { AutomationsHistorySection } from '../automations/AutomationsHistorySection'
import { AutomationsWatchdogsSection } from '../automations/AutomationsWatchdogsSection'
import { Collapse } from '../ui/Collapse'
import { ConfirmButton } from '../ui/ConfirmButton'
import { Switch } from '../ui/Switch'
import { useToast } from '../ui/Toast'

const plainSchedule = (text: string | undefined | null): string => (text || '').replace('（上海时间）', '')

/**
 * The schedule of the Runs space: one bar that always shows whether the scheduler is
 * on, when it fires next and whether a fire was missed, and a panel that holds the
 * cron editor, the catch-up run, the Friday review and the background daemons.
 */
export const SchedulePanel: React.FC<{
  refreshToken: number
  onNavigate: NavigateFn
  onGlobalRefresh: () => void
  /** A batch started from this panel; the page jumps to its row. */
  onStarted: (runId: string) => void
}> = ({ refreshToken, onNavigate, onGlobalRefresh, onStarted }) => {
  const toast = useToast()
  const [data, setData] = useState<AutomationsSnapshot | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [cronDraft, setCronDraft] = useState('0 20 * * *')
  const [preset, setPreset] = useState<CronPreset>('daily')
  const [hour, setHour] = useState('20')
  const [minute, setMinute] = useState('00')
  const [savingSchedule, setSavingSchedule] = useState(false)
  const [runningPhase, setRunningPhase] = useState<string | null>(null)
  const [recovering, setRecovering] = useState(false)
  const [dreamStatus, setDreamStatus] = useState<DreamStatusPayload | null>(null)
  const [dreamResult, setDreamResult] = useState<DreamResult | null>(null)
  const [dreamBusy, setDreamBusy] = useState(false)
  // When the snapshot on screen was read. The catch-up deadline is compared with it.
  const [fetchedAt, setFetchedAt] = useState(0)

  const sched = data?.scheduler
  const cronDirty = Boolean(data) && cronDraft.trim() !== (sched?.cron || '').trim()
  const cronDirtyRef = useRef(cronDirty)
  cronDirtyRef.current = cronDirty

  const syncEditor = useCallback((snap: AutomationsSnapshot) => {
    const expr = snap.scheduler.cron || '0 20 * * *'
    const parsed = parseCronToVisual(expr)
    setCronDraft(expr)
    setPreset(parsed.preset)
    setHour(parsed.hour)
    setMinute(parsed.minute)
  }, [])

  const load = useCallback(
    async (syncTheEditor: boolean) => {
      try {
        const [snap, dream] = await Promise.all([api.automations(), api.getDream().catch(() => null)])
        setData(snap)
        setFetchedAt(Date.now())
        if (dream) setDreamStatus(dream)
        // A schedule being edited is never replaced from under the person editing it.
        if (syncTheEditor && !cronDirtyRef.current) syncEditor(snap)
        setError(null)
      } catch (e: unknown) {
        setError(errorMessage(e, '加载调度状态失败'))
      }
    },
    [syncEditor]
  )

  useEffect(() => {
    load(true)
  }, [load])

  useEffect(() => {
    if (refreshToken > 0) load(true)
  }, [refreshToken, load])

  const patchSchedule = async (
    body: Parameters<typeof api.updateAutomationSchedule>[0],
    done: (snap: AutomationsSnapshot) => string,
    failure: string
  ) => {
    setSavingSchedule(true)
    try {
      const res = await api.updateAutomationSchedule(body)
      setData(res.automations)
      syncEditor(res.automations)
      toast.push(done(res.automations))
      onGlobalRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, failure) })
    } finally {
      setSavingSchedule(false)
    }
  }

  const handlePresetChange = (nextPreset: CronPreset) => {
    setPreset(nextPreset)
    if (nextPreset !== 'custom') setCronDraft(buildCronFromVisual(nextPreset, hour, minute, cronDraft))
  }
  const handleHourChange = (nextHour: string) => {
    const nextPreset = preset === 'custom' ? 'daily' : preset
    setPreset(nextPreset)
    setHour(nextHour)
    setCronDraft(buildCronFromVisual(nextPreset, nextHour, minute, cronDraft))
  }
  const handleMinuteChange = (nextMinute: string) => {
    const nextPreset = preset === 'custom' ? 'daily' : preset
    setPreset(nextPreset)
    setMinute(nextMinute)
    setCronDraft(buildCronFromVisual(nextPreset, hour, nextMinute, cronDraft))
  }
  const handleCronInput = (val: string) => {
    setCronDraft(val)
    const parsed = parseCronToVisual(val)
    if (parsed.preset !== 'custom') {
      setHour(parsed.hour)
      setMinute(parsed.minute)
    }
  }

  const handleManualRun = async (phase: 'auto' | 'weekly') => {
    if (runningPhase) return
    setRunningPhase(phase)
    try {
      const res = await api.startRun({ phase }, { background: true })
      const rid = res.run_id || res.run?.run_id || ''
      toast.push({ tone: 'info', message: `已启动「${labelOf(PHASE_LABELS, phase)}」任务，后台整理中` })
      onGlobalRefresh()
      await load(true)
      if (rid) onStarted(rid)
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '启动整理任务失败') })
    } finally {
      setRunningPhase(null)
    }
  }

  const handleRecoveryNow = async () => {
    if (recovering) return
    setRecovering(true)
    try {
      const res = await api.triggerAutomationRecovery()
      setData(res.automations)
      toast.push(
        res.reaped_count > 0
          ? `巡检完成：已自动恢复 ${res.reaped_count} 个卡住的批次并释放锁`
          : '巡检完成：没有卡住的批次，运行状态正常'
      )
      onGlobalRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '执行巡检失败') })
    } finally {
      setRecovering(false)
    }
  }

  const handleDreamAction = async (dryRun: boolean) => {
    if (dreamBusy) return
    setDreamBusy(true)
    try {
      const res = await api.runDream(dryRun)
      setDreamResult(res.result)
      const archived = res.result.auto_archived_cards?.length || 0
      toast.push(
        dryRun
          ? `预览完成：待休眠 ${res.result.auto_dormant_rules.length} 条零命中规则，${archived > 0 ? `待自动退场 ${archived} 篇超期零助益笔记，` : ''}待复核 ${res.result.expired_cards.length} 篇笔记（未改动数据）`
          : `精简完成：已休眠 ${res.result.auto_dormant_rules.length} 条零命中规则，${archived > 0 ? `已自动归档 ${archived} 篇超期零助益笔记，` : ''}标记 ${res.result.expired_cards.length} 篇待复核笔记`
      )
      await load(true)
      if (!dryRun) onGlobalRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '执行周五精简失败') })
    } finally {
      setDreamBusy(false)
    }
  }

  // ---- What the bar says ----------------------------------------------------------
  const metrics = data?.metrics
  const policy = data?.policy
  const isRunning = Boolean(sched?.running)
  const isLocked = Boolean(data?.lock)
  const approvalMode = labelOf(APPROVAL_MODE_LABELS, policy?.effective_approval_mode || 'smart')

  // How a scheduled fire this process was not awake for is handled.
  const catchupEnabled = sched?.catchup_missed_schedule === true
  const catchupStateLabel = catchupEnabled ? '已开启' : sched?.catchup_missed_schedule === false ? '已关闭' : '未知'
  const catchupWindow = formatCatchupWindow(sched?.misfire_grace_seconds)
  const catchupWindowKnown = sched?.misfire_grace_seconds != null
  const missedToday = Boolean(sched?.missed_today)
  // The fire still counts as missed after a person ran a batch by hand — only a
  // scheduled one clears it — unless that attempt failed or was cancelled.
  const lastRunStatus = sched?.last_run_status ?? null
  const manualRunSinceFire =
    missedToday &&
    Boolean(sched?.scheduled_today) &&
    Boolean(sched?.last_run_at) &&
    sched?.last_run_trigger !== 'scheduled' &&
    Date.parse(String(sched?.last_run_at)) >= Date.parse(String(sched?.scheduled_today))
  const missedFireHandledByHand =
    manualRunSinceFire && lastRunStatus !== 'FAILED' && lastRunStatus !== 'CANCELLED'
  const manualRunInProgress =
    missedFireHandledByHand && (lastRunStatus === 'PENDING' || lastRunStatus === 'RUNNING')
  // The recovery loop catches a lost fire up only until the grace window closes.
  // The backend states that as a deadline, so compare it with the clock at the
  // moment the snapshot was read.
  const catchupWindowClosed =
    Boolean(sched?.catchup_window_until) && fetchedAt > Date.parse(String(sched?.catchup_window_until))
  const missedSchedule = plainSchedule(sched?.human_schedule)
  const missedLead = `${missedSchedule} 的定时批次今天没有运行。`
  const missedGrace = catchupWindowKnown ? `，补跑宽限 ${catchupWindow}` : ''
  const missedFire = !missedToday
    ? null
    : missedFireHandledByHand
      ? {
          headline: manualRunInProgress ? '今日定时已错过 · 手动补跑进行中' : '今日定时已错过 · 已手动补跑',
          title: manualRunInProgress ? '当日定时已错过，手动补跑进行中' : '当日定时已错过，已手动补跑',
          detail: manualRunInProgress
            ? `${missedLead}已在 ${formatShanghaiTimestamp(sched?.last_run_at)} 手动发起整理，正在运行。`
            : `${missedLead}已在 ${formatShanghaiTimestamp(sched?.last_run_at)} 手动整理。`,
          actionable: false,
        }
      : policy && !policy.workflow_enabled
        ? {
            headline: '今日定时已错过 · 自动整理已暂停',
            title: '当日定时已错过，自动整理已暂停',
            detail: `${missedLead}后台自动整理总开关已关闭，定时与补跑都已暂停；开启后再手动执行一轮。`,
            actionable: false,
          }
        : !catchupEnabled
          ? {
              headline: '今日定时已错过 · 待手动执行',
              title: '当日定时已错过，自动补跑已关闭',
              detail: `${missedLead}自动补跑已关闭${missedGrace}，后台巡检不会补跑这一轮，请手动执行一轮。`,
              actionable: true,
            }
          : !sched?.role_active
            ? {
                headline: '今日定时已错过 · 待手动执行',
                title: '当日定时已错过，当前进程不会自动补跑',
                detail: `${missedLead}自动补跑已开启，但当前进程不常驻后台，不会自动补跑；请手动执行一轮。`,
                actionable: true,
              }
            : catchupWindowClosed
              ? {
                  headline: '今日定时已错过 · 待手动执行',
                  title: '当日定时已错过，补跑窗口已结束',
                  detail: `${missedLead}自动补跑已开启${missedGrace}，但补跑窗口已结束，后台巡检不会再补跑这一轮；请手动执行一轮。`,
                  actionable: true,
                }
              : {
                  headline: '今日定时已错过 · 等待补跑',
                  title: '当日定时已错过，等待补跑或手动执行',
                  detail: `${missedLead}自动补跑已开启${missedGrace}${
                    sched?.catchup_window_until
                      ? `，补跑窗口至 ${formatShanghaiTimestamp(sched.catchup_window_until)}`
                      : ''
                  }：如仍有待整理内容，后台巡检会补跑一次，也可以现在手动执行。`,
                  actionable: true,
                }

  const todayHeadline = (() => {
    if (!metrics) return '—'
    if (metrics.today_awaiting_count > 0) return `待审批 ${metrics.today_awaiting_count} 批`
    if (missedFire) return missedFire.headline
    if (metrics.today_passed_count > 0) return `今日已整理 ${metrics.today_passed_count}/${metrics.today_runs_count}`
    if (metrics.today_failed_count > 0) return `今日异常 ${metrics.today_failed_count} 批`
    return sched?.enabled ? `今日待触发 · ${plainSchedule(sched.human_schedule)}` : '今日未执行（自动已暂停）'
  })()

  const nextRun = sched?.next_run_at
    ? formatShanghaiTimestamp(sched.next_run_at)
    : sched?.preview_next_run_at
      ? `暂停中（开启后 ${formatShanghaiTimestamp(sched.preview_next_run_at)}）`
      : '未排程'
  const runBlocked = Boolean(runningPhase) || isLocked
  const activeDream = dreamResult || dreamStatus?.preview
  const latestDreamEvent = dreamStatus?.latest_event

  return (
    <section className="card" aria-label="调度">
      {/* The bar: on or off, when it fires next, and a missed fire when there is one. */}
      <div className="flex h-10 items-center gap-3 px-3 text-[12.5px]">
        <div className="flex shrink-0 items-center gap-2.5">
          <Switch
            checked={Boolean(sched?.enabled)}
            onChange={(next) =>
              patchSchedule(
                { schedule_enabled: next },
                (snap) =>
                  next
                    ? `自动调度已开启（${snap.scheduler.human_schedule}），立即生效`
                    : '自动调度已暂停，手动整理仍随时可用',
                '切换自动调度失败'
              )
            }
            ariaLabel="自动执行总开关"
          />
          <span className={`font-medium ${isRunning ? 'text-ink' : sched?.enabled ? 'text-ink-2' : 'text-ink-3'}`}>
            {isRunning ? '按排程自动运行' : sched?.enabled ? (sched?.role_active ? '调度已开启' : '后台服务未常驻') : '调度已暂停'}
          </span>
        </div>
        <span className="shrink-0 text-ink-3">
          {plainSchedule(sched?.human_schedule)}
          {sched?.friday_weekly_enabled ? ' · 含周五精简' : ''}
        </span>
        <span className="num shrink-0 text-ink-4">
          下次 <span className="text-ink-2">{nextRun}</span>
        </span>
        <span className="num shrink-0 text-ink-4">
          今日 <span className="text-ink-2">{todayHeadline}</span>
        </span>
        {missedFire && (
          <>
            <span className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-mark)] border border-amber/45 bg-amber-soft px-2 py-0.5 text-[12px] font-semibold text-amber-ink">
              <AlertTriangle className="size-3.5" />
              {missedFire.headline}
            </span>
            {missedFire.actionable && (
              <button
                type="button"
                disabled={runBlocked}
                onClick={() => handleManualRun('auto')}
                className="btn-secondary h-7 shrink-0 gap-1.5 px-2.5 text-[12px]"
              >
                {runningPhase === 'auto' ? (
                  <Loader2 className="size-3.5 animate-spin" />
                ) : (
                  <Play className="size-3.5" />
                )}
                {isLocked ? '已有批次整理中' : '补跑一轮'}
              </button>
            )}
          </>
        )}
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className="pressable ml-auto flex h-7 shrink-0 items-center gap-1 rounded-[var(--radius-mark)] px-2 text-[12px] text-ink-3 hover:bg-bg-sunk hover:text-ink"
        >
          排程与体检
          <ChevronDown className={`size-3.5 transition-transform duration-[160ms] ${open ? 'rotate-180' : ''}`} />
        </button>
      </div>

      <Collapse open={open} lazy unmountOnExit>
        <div className="space-y-3 border-t border-line p-3">
          {error && (
            <div className="animate-shake rounded-[var(--radius-mark)] border border-hot/30 bg-hot-soft px-3 py-2 text-[12.5px] text-hot">
              {error}
            </div>
          )}
          {missedFire && (
            <div
              role="alert"
              className="flex items-center justify-between gap-3 rounded-[var(--radius-tile)] border border-amber/45 bg-amber-soft px-3 py-2 text-[12.5px] text-amber-ink"
            >
              <div className="min-w-0">
                <span className="font-semibold">{missedFire.title}</span>
                <span className="ml-2 text-ink-3">{missedFire.detail}</span>
              </div>
            </div>
          )}
          {policy && !policy.workflow_enabled && (
            <div className="flex items-center justify-between gap-3 rounded-[var(--radius-tile)] border border-amber/35 bg-amber-soft px-3 py-2 text-[12.5px] text-amber-ink">
              <span>后台自动整理总开关当前已关闭，定时与手动任务均会暂停。</span>
              <button
                type="button"
                onClick={() => onNavigate('settings', { settingsTab: 'storage' })}
                className="pressable h-7 shrink-0 rounded-[var(--radius-mark)] bg-amber px-2.5 text-[12px] font-semibold text-amber-contrast"
              >
                前往开启
              </button>
            </div>
          )}

          {/* Cron editor */}
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-[11.5px] text-ink-3">
              触发频率
              <select
                value={preset}
                onChange={(e) => handlePresetChange(e.target.value as CronPreset)}
                className="field-input mt-1 block h-8 w-44 px-2.5 text-[12.5px] text-ink"
              >
                <option value="daily">每天</option>
                <option value="weekdays">工作日（周一至周五）</option>
                <option value="friday">每周五</option>
                <option value="custom">自定义 Cron</option>
              </select>
            </label>
            {preset !== 'custom' && (
              <>
                <label className="text-[11.5px] text-ink-3">
                  小时（上海时间）
                  <select
                    value={hour}
                    onChange={(e) => handleHourChange(e.target.value)}
                    className="field-input num mt-1 block h-8 w-24 px-2.5 text-[12.5px] text-ink"
                  >
                    {HOURS.map((h) => (
                      <option key={h} value={h}>
                        {h} 时
                      </option>
                    ))}
                  </select>
                </label>
                <label className="text-[11.5px] text-ink-3">
                  分钟
                  <select
                    value={MINUTES.includes(minute) ? minute : '00'}
                    onChange={(e) => handleMinuteChange(e.target.value)}
                    className="field-input num mt-1 block h-8 w-24 px-2.5 text-[12.5px] text-ink"
                  >
                    {MINUTES.map((m) => (
                      <option key={m} value={m}>
                        {m} 分
                      </option>
                    ))}
                  </select>
                </label>
                <span className="chip mb-1.5 text-ink-2">
                  <Clock className="size-3 text-accent" />
                  {humanPreview(preset, hour, minute)}
                </span>
              </>
            )}
            <div className="mb-1.5 ml-auto flex items-center gap-2">
              {cronDirty && (
                <button
                  type="button"
                  onClick={() => data && syncEditor(data)}
                  className="pressable h-7 rounded-[var(--radius-mark)] border border-line px-2.5 text-[12px] text-ink-3 hover:text-ink"
                >
                  还原
                </button>
                )}
              <button
                type="button"
                disabled={!cronDirty || savingSchedule}
                onClick={() =>
                  patchSchedule(
                    { daily_cron: cronDraft.trim() },
                    (snap) => `定时规则已更新为「${snap.scheduler.human_schedule}」，立即生效`,
                    '保存定时规则失败'
                  )
                }
                className="btn-primary-action h-7 gap-1.5 px-3 text-[12px]"
              >
                {savingSchedule ? <Loader2 className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
                {cronDirty ? '保存排程' : '已生效'}
              </button>
            </div>
          </div>
          <Collapse open={preset === 'custom'}>
            <input
              type="text"
              aria-label="自定义 5 段 Cron 表达式（分 时 日 月 周）"
              value={cronDraft}
              onChange={(e) => handleCronInput(e.target.value)}
              placeholder="0 20 * * *"
              className="field-input h-8 w-72 font-mono px-3 text-[12.5px]"
            />
          </Collapse>

          <div className="flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-line-soft pt-2.5 text-[12px]">
            <div className="flex items-center gap-2.5">
              <Switch
                size="sm"
                checked={Boolean(sched?.friday_weekly_enabled)}
                disabled={savingSchedule}
                onChange={(next) =>
                  patchSchedule(
                    { friday_weekly_enabled: next },
                    () => (next ? '已开启周五自动附带规则与笔记体检' : '已关闭周五自动附带体检（仍可随时手动预览或执行）'),
                    '切换设置失败'
                  )
                }
                ariaLabel="周五自动附带精简体检"
              />
              <span className="text-ink-2">周五整理结束时顺带体检规则与笔记</span>
            </div>
            <span className="text-ink-4">
              补跑宽限 <span className="num text-ink-2">{catchupWindow}</span> · 自动补跑{' '}
              <span className="text-ink-2">{catchupStateLabel}</span> · 服务启动{' '}
              <span className="num text-ink-2">{formatShanghaiTimestamp(sched?.started_at)}</span>
            </span>
            <span className="text-ink-4">
              审批方式 <span className="text-ink-2">{approvalMode}</span> · 整理模型{' '}
              <span className="text-ink-2">{formatRunnerMode(policy?.runner_mode || 'dry_run')}</span>
            </span>
            <span className="num text-ink-4">
              定时整理 <span className="text-ink-2">{metrics?.total_scheduled_passed ?? 0}</span> 次通过 / 共{' '}
              <span className="text-ink-2">{metrics?.total_scheduled_runs ?? 0}</span> 次 · 上次{' '}
              <span className="text-ink-2">{formatShanghaiTimestamp(sched?.last_scheduled_run_at || sched?.last_run_at)}</span>
            </span>
          </div>

          {/* Friday review: preview first, execute on a second click. */}
          <div className="space-y-2 rounded-[var(--radius-tile)] bg-bg-sunk/60 p-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <Sparkles className="size-4 text-accent" />
              <h3 className="text-[13px] font-semibold text-ink">周五定期精简</h3>
              <span className="text-[12px] text-ink-3">休眠 14 天零命中的试运行规则、扫描过保鲜期的笔记、找出重复规则与长期未用的 Skill。</span>
              <div className="ml-auto flex items-center gap-2">
                <button
                  type="button"
                  disabled={dreamBusy}
                  onClick={() => handleDreamAction(true)}
                  className="pressable inline-flex h-7 items-center gap-1.5 rounded-[var(--radius-mark)] border border-accent/25 bg-accent-soft px-2.5 text-[12px] font-semibold text-accent-ink"
                >
                  {dreamBusy && <Loader2 className="size-3.5 animate-spin" />}
                  预览精简建议
                </button>
                <ConfirmButton
                  label="执行精简"
                  confirmLabel="确认写入精简结果？"
                  disabled={dreamBusy}
                  onConfirm={() => handleDreamAction(false)}
                  className="h-7 rounded-[var(--radius-mark)] border border-line bg-surface px-2.5 text-[12px] font-medium text-ink-2"
                  confirmClassName="h-7 rounded-[var(--radius-mark)] border border-amber bg-amber px-2.5 text-[12px] font-semibold text-amber-contrast"
                />
                <button
                  type="button"
                  disabled={runBlocked}
                  onClick={() => handleManualRun('weekly')}
                  className="pressable h-7 rounded-[var(--radius-mark)] px-2 text-[12px] text-ink-3 hover:bg-bg-muted hover:text-ink"
                >
                  单独跑周复盘
                </button>
              </div>
            </div>
            {activeDream && (
              <div className="flex flex-wrap gap-x-3 gap-y-1 text-[12px] text-ink-2">
                {activeDream.dry_run && <span className="chip">预览结果</span>}
                <span>周期：{activeDream.period_key}</span>
                <span>待休眠规则：{activeDream.auto_dormant_rules.length} 条</span>
                {Boolean(activeDream.auto_archived_cards?.length) && (
                  <span className="font-medium text-amber-ink">自动退场笔记：{activeDream.auto_archived_cards?.length} 篇</span>
                )}
                <span>待复核笔记：{activeDream.expired_cards.length} 篇</span>
                <span>重复规则候选：{activeDream.merge_candidates.length} 对</span>
                <span>Skill 提醒：{activeDream.skill_alerts.length} 个</span>
                <span>待处理分歧：{activeDream.open_dissents_count} 条</span>
              </div>
            )}
            {activeDream && activeDream.proposals.length > 0 && (
              <ul className="list-disc space-y-0.5 pl-5 text-[12px] text-ink-2">
                {activeDream.proposals.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            )}
            {latestDreamEvent && (
              <div className="num border-t border-line-soft pt-1.5 text-[11.5px] text-ink-4">
                最近正式执行（{formatShanghaiTimestamp(latestDreamEvent.created_at)}）：{latestDreamEvent.summary}
              </div>
            )}
          </div>

          <AutomationsWatchdogsSection
            recovery={data?.daemons.recovery}
            feishu={data?.daemons.feishu}
            recovering={recovering}
            onRecoveryNow={handleRecoveryNow}
            onNavigate={onNavigate}
          />
          <AutomationsHistorySection recentRuns={data?.recent_runs || []} onNavigate={onNavigate} />
        </div>
      </Collapse>
    </section>
  )
}
