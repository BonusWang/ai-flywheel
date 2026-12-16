import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Check,
  Clock,
  Loader2,
  Play,
  RefreshCw,
  Shield,
  Sparkles,
} from 'lucide-react'
import { api } from '../api'
import type { NavigateFn } from '../App'
import { AutomationsHistorySection } from '../components/automations/AutomationsHistorySection'
import { AutomationsWatchdogsSection } from '../components/automations/AutomationsWatchdogsSection'
import { PillTabs } from '../components/PageLayout'
import { AnimatedNumber } from '../components/ui/AnimatedNumber'
import { Collapse } from '../components/ui/Collapse'
import { ConfirmButton } from '../components/ui/ConfirmButton'
import { Switch } from '../components/ui/Switch'
import { useToast } from '../components/ui/Toast'
import { errorMessage } from '../lib/errors'
import {
  HOURS,
  MINUTES,
  buildCronFromVisual,
  formatCatchupWindow,
  humanPreview,
  parseCronToVisual,
  type CronPreset,
} from '../lib/cronVisual'
import {
  APPROVAL_MODE_LABELS,
  PHASE_LABELS,
  formatRunnerMode,
  formatShanghaiTimestamp,
  labelOf,
  preferredScrollBehavior,
} from '../lib/labels'
import type { AutomationsSnapshot, DreamResult, DreamStatusPayload } from '../types'

interface Props {
  refreshToken: number
  onNavigate: NavigateFn
  onGlobalRefresh: () => void
}

type SectionKey = 'scheduler' | 'daily' | 'daemons' | 'history'

function AutomationsSkeleton() {
  return (
    <div className="mx-auto max-w-[var(--page-max-wide)] space-y-5" aria-busy="true">
      <div className="pb-4 border-b border-line space-y-2">
        <div className="skeleton-block h-7 w-36" />
        <div className="skeleton-block h-4 w-80 max-w-full" />
      </div>
      <div className="skeleton-block h-9 w-96 max-w-full rounded-full" />
      <div className="card p-6 space-y-3">
        <div className="skeleton-block h-5 w-32" />
        <div className="skeleton-block h-12 w-full" />
      </div>
      <div className="card p-6 space-y-4">
        <div className="skeleton-block h-5 w-44" />
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="skeleton-block h-28 w-full" />
          <div className="skeleton-block h-28 w-full" />
        </div>
      </div>
    </div>
  )
}

export const AutomationsPage: React.FC<Props> = ({
  refreshToken,
  onNavigate,
  onGlobalRefresh,
}) => {
  const toast = useToast()
  const [data, setData] = useState<AutomationsSnapshot | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [activeSection, setActiveSection] = useState<SectionKey>('scheduler')

  // Visual Cron editor state
  const [cronDraft, setCronDraft] = useState('0 20 * * *')
  const [preset, setPreset] = useState<CronPreset>('daily')
  const [hour, setHour] = useState('20')
  const [minute, setMinute] = useState('00')
  const [savingSchedule, setSavingSchedule] = useState(false)
  const [togglingScheduler, setTogglingScheduler] = useState(false)
  // Smart approval stratification editor state
  const [approvalModeDraft, setApprovalModeDraft] = useState('smart')
  const [smartIncidentsDraft, setSmartIncidentsDraft] = useState(false)
  const [smartProjectConfigDraft, setSmartProjectConfigDraft] = useState(false)
  const [splitRoutineDraft, setSplitRoutineDraft] = useState(false)
  const [thresholdDraft, setThresholdDraft] = useState('6')
  const [savingApproval, setSavingApproval] = useState(false)
  const [runningPhase, setRunningPhase] = useState<string | null>(null)
  const [recovering, setRecovering] = useState(false)
  const [dreamStatus, setDreamStatus] = useState<DreamStatusPayload | null>(null)
  const [dreamResult, setDreamResult] = useState<DreamResult | null>(null)
  const [dreamBusy, setDreamBusy] = useState(false)
  // When the snapshot on screen was read. The catch-up deadline is compared with it.
  const [fetchedAt, setFetchedAt] = useState(0)

  const syncCronDraftFromSnapshot = useCallback((snap: AutomationsSnapshot) => {
    const expr = snap.scheduler.cron || '0 20 * * *'
    setCronDraft(expr)
    const parsed = parseCronToVisual(expr)
    setPreset(parsed.preset)
    setHour(parsed.hour)
    setMinute(parsed.minute)
  }, [])

  const syncApprovalDraftFromSnapshot = useCallback((snap: AutomationsSnapshot) => {
    setApprovalModeDraft(snap.policy.approval_mode || 'smart')
    setSmartIncidentsDraft(Boolean(snap.policy.smart_auto_approve_incidents))
    setSmartProjectConfigDraft(Boolean(snap.policy.smart_auto_approve_project_config))
    setSplitRoutineDraft(Boolean(snap.policy.split_routine_and_sensitive))
    setThresholdDraft(String(snap.policy.high_write_count_threshold ?? 6))
  }, [])

  const syncDraftFromSnapshot = useCallback(
    (snap: AutomationsSnapshot) => {
      syncCronDraftFromSnapshot(snap)
      syncApprovalDraftFromSnapshot(snap)
    },
    [syncCronDraftFromSnapshot, syncApprovalDraftFromSnapshot]
  )

  const load = useCallback(
    async (syncEditor = false, showSpinner = false) => {
      if (showSpinner) setRefreshing(true)
      try {
        const [snap, dream] = await Promise.all([
          api.automations(),
          api.getDream().catch(() => null),
        ])
        setData(snap)
        setFetchedAt(Date.now())
        if (dream) setDreamStatus(dream)
        if (syncEditor) syncDraftFromSnapshot(snap)
        setError(null)
      } catch (e: unknown) {
        setError(errorMessage(e, '加载自动化调度状态失败'))
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [syncDraftFromSnapshot]
  )

  useEffect(() => {
    load(true)
  }, [load])

  useEffect(() => {
    if (refreshToken > 0) load(false)
  }, [refreshToken, load])

  const scrollToSection = (key: SectionKey) => {
    setActiveSection(key)
    const el = document.getElementById(`automation-sec-${key}`)
    if (el) el.scrollIntoView({ behavior: preferredScrollBehavior(), block: 'start' })
  }

  const handlePresetChange = (nextPreset: CronPreset) => {
    setPreset(nextPreset)
    if (nextPreset !== 'custom') {
      setCronDraft(buildCronFromVisual(nextPreset, hour, minute, cronDraft))
    }
  }

  const handleHourChange = (nextHour: string) => {
    setHour(nextHour)
    const nextPreset = preset === 'custom' ? 'daily' : preset
    setPreset(nextPreset)
    setCronDraft(buildCronFromVisual(nextPreset, nextHour, minute, cronDraft))
  }

  const handleMinuteChange = (nextMinute: string) => {
    setMinute(nextMinute)
    const nextPreset = preset === 'custom' ? 'daily' : preset
    setPreset(nextPreset)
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

  const handleToggleAuto = async (nextEnabled: boolean) => {
    if (!data || togglingScheduler) return
    setTogglingScheduler(true)
    setError(null)
    try {
      const res = await api.updateAutomationSchedule({ schedule_enabled: nextEnabled })
      setData(res.automations)
      toast.push(
        nextEnabled
          ? `自动调度已开启（${res.automations.scheduler.human_schedule}），立即生效`
          : '自动调度已暂停，手动整理仍随时可用'
      )
      onGlobalRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '切换自动调度失败') })
    } finally {
      setTogglingScheduler(false)
    }
  }

  const handleSaveCron = async () => {
    if (!data || savingSchedule) return
    setSavingSchedule(true)
    setError(null)
    try {
      const res = await api.updateAutomationSchedule({ daily_cron: cronDraft.trim() })
      setData(res.automations)
      syncCronDraftFromSnapshot(res.automations)
      toast.push(`定时规则已更新为「${res.automations.scheduler.human_schedule}」，立即生效`)
      onGlobalRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '保存定时规则失败') })
    } finally {
      setSavingSchedule(false)
    }
  }

  const handleToggleFridayWeekly = async (nextVal: boolean) => {
    if (!data || savingSchedule) return
    setSavingSchedule(true)
    setError(null)
    try {
      const res = await api.updateAutomationSchedule({ friday_weekly_enabled: nextVal })
      setData(res.automations)
      toast.push(
        nextVal
          ? '已开启周五自动附带规则与笔记体检'
          : '已关闭周五自动附带体检（仍可随时手动预览或执行）'
      )
      onGlobalRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '切换设置失败') })
    } finally {
      setSavingSchedule(false)
    }
  }

  const handleManualRun = async (phase: 'auto' | 'weekly') => {
    if (runningPhase) return
    setRunningPhase(phase)
    setError(null)
    try {
      const res = await api.startRun({ phase }, { background: true })
      const rid = res.run_id || res.run?.run_id || ''
      toast.push({
        tone: 'info',
        message: `已启动「${labelOf(PHASE_LABELS, phase)}」任务，后台整理中`,
      })
      onGlobalRefresh()
      await load(false)
      if (rid) {
        onNavigate('runs', { runsTab: 'pipeline', runId: rid })
      }
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '启动整理任务失败') })
    } finally {
      setRunningPhase(null)
    }
  }

  const handleRecoveryNow = async () => {
    if (recovering) return
    setRecovering(true)
    setError(null)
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
    setError(null)
    try {
      const res = await api.runDream(dryRun)
      setDreamResult(res.result)
      const parkedCount = res.result.auto_parked_rules?.length || 0
      const retiredParkedCount = res.result.auto_retired_parked_rules?.length || 0
      const retiredCount = res.result.auto_archived_cards?.length || 0
      toast.push(
        dryRun
          ? `预览完成：待休眠 ${res.result.auto_dormant_rules.length} 条零命中规则，${parkedCount > 0 ? `待停放 ${parkedCount} 条规则，` : ''}${retiredParkedCount > 0 ? `待盲测停用 ${retiredParkedCount} 条规则，` : ''}${retiredCount > 0 ? `待自动退场 ${retiredCount} 篇超期零助益笔记，` : ''}待复核 ${res.result.expired_cards.length} 篇笔记（未改动数据）`
          : `精简完成：已休眠 ${res.result.auto_dormant_rules.length} 条零命中规则，${parkedCount > 0 ? `已停放 ${parkedCount} 条规则，` : ''}${retiredParkedCount > 0 ? `已盲测停用 ${retiredParkedCount} 条规则，` : ''}${retiredCount > 0 ? `已自动归档 ${retiredCount} 篇超期零助益笔记，` : ''}标记 ${res.result.expired_cards.length} 篇待复核笔记`
      )
      await load(false)
      if (!dryRun) onGlobalRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '执行周五精简失败') })
    } finally {
      setDreamBusy(false)
    }
  }

  const parsedThreshold = useMemo(() => {
    const trimmed = thresholdDraft.trim()
    if (!/^\d+$/.test(trimmed)) return null
    const value = Number.parseInt(trimmed, 10)
    if (!Number.isInteger(value) || value < 1 || value > 32) return null
    return value
  }, [thresholdDraft])

  const showSmartControls =
    approvalModeDraft === 'smart' ||
    (approvalModeDraft === (data?.policy.approval_mode || 'smart') &&
      data?.policy.effective_approval_mode === 'smart')

  const approvalDirty = useMemo(() => {
    if (!data) return false
    const p = data.policy
    const savedMode = p.approval_mode || 'smart'
    const savedIncidents = Boolean(p.smart_auto_approve_incidents)
    const savedConfig = Boolean(p.smart_auto_approve_project_config)
    const savedSplit = Boolean(p.split_routine_and_sensitive)
    const savedThreshold = p.high_write_count_threshold ?? 6
    if (approvalModeDraft !== savedMode) return true
    if (!showSmartControls) return false
    return (
      smartIncidentsDraft !== savedIncidents ||
      smartProjectConfigDraft !== savedConfig ||
      splitRoutineDraft !== savedSplit ||
      thresholdDraft.trim() !== String(savedThreshold)
    )
  }, [
    data,
    approvalModeDraft,
    showSmartControls,
    smartIncidentsDraft,
    smartProjectConfigDraft,
    splitRoutineDraft,
    thresholdDraft,
  ])

  const handleSaveApprovalPolicy = async () => {
    if (!data || savingApproval) return
    if (showSmartControls && parsedThreshold === null) {
      toast.push({ tone: 'error', message: '自动放行条数阈值须为 1 至 32 之间的整数' })
      return
    }
    setSavingApproval(true)
    setError(null)
    try {
      const payload = showSmartControls
        ? {
            approval_mode: approvalModeDraft,
            smart_auto_approve_incidents: smartIncidentsDraft,
            smart_auto_approve_project_config: smartProjectConfigDraft,
            split_routine_and_sensitive: splitRoutineDraft,
            high_write_count_threshold: parsedThreshold ?? 6,
          }
        : {
            approval_mode: approvalModeDraft,
          }
      const res = await api.updateAutomationSchedule(payload)
      setData(res.automations)
      syncApprovalDraftFromSnapshot(res.automations)
      toast.push(
        `审批策略已更新为「${labelOf(APPROVAL_MODE_LABELS, res.automations.policy.effective_approval_mode)}」，立即生效`
      )
      onGlobalRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '保存审批策略失败') })
    } finally {
      setSavingApproval(false)
    }
  }

  const cronDirty = useMemo(() => {
    if (!data) return false
    return cronDraft.trim() !== (data.scheduler.cron || '').trim()
  }, [cronDraft, data])

  if (loading && !data) {
    return <AutomationsSkeleton />
  }

  const sched = data?.scheduler
  const metrics = data?.metrics
  const policy = data?.policy
  const recovery = data?.daemons.recovery
  const feishu = data?.daemons.feishu
  const isRunning = Boolean(sched?.running)
  const isLocked = Boolean(data?.lock)
  const effectiveApprovalMode = policy?.effective_approval_mode || 'smart'
  const smartPolicySummary = (() => {
    if (!policy || effectiveApprovalMode !== 'smart') return ''
    const parts: string[] = [`阈值 ≤ ${policy.high_write_count_threshold ?? 6} 项`]
    if (policy.smart_auto_approve_incidents) parts.push('事故卡自动放行')
    if (policy.smart_auto_approve_project_config) parts.push('非涉密配置页自动放行')
    if (policy.split_routine_and_sensitive) parts.push('常规/重大分流')
    if (parts.length === 1) parts.push('仅常规笔记与规则自动放行')
    return parts.join(' · ')
  })()

  // How a scheduled fire this process was not awake for is handled.
  const catchupEnabled = sched?.catchup_missed_schedule === true
  const catchupStateLabel =
    sched?.catchup_missed_schedule === true
      ? '已开启'
      : sched?.catchup_missed_schedule === false
        ? '已关闭'
        : '未知'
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
    Boolean(sched?.catchup_window_until) &&
    fetchedAt > Date.parse(String(sched?.catchup_window_until))
  const missedSchedule = (sched?.human_schedule || '').replace('（上海时间）', '')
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
    if (metrics.today_awaiting_count > 0) return `待审批 (${metrics.today_awaiting_count} 批)`
    if (missedFire) return missedFire.headline
    if (metrics.today_passed_count > 0)
      return `今日已整理 (${metrics.today_passed_count}/${metrics.today_runs_count})`
    if (metrics.today_failed_count > 0) return `今日异常 (${metrics.today_failed_count} 批)`
    return sched?.enabled
      ? `今日待触发 · ${sched.human_schedule.replace('（上海时间）', '')}`
      : '今日未执行（自动已暂停）'
  })()

  const todayColorClass = (() => {
    if (!metrics) return 'text-ink'
    if (metrics.today_awaiting_count > 0) return 'text-amber-ink'
    if (missedToday) return 'text-amber-ink'
    if (metrics.today_passed_count > 0) return 'text-ok'
    if (metrics.today_failed_count > 0) return 'text-hot'
    return 'text-ink-2'
  })()

  return (
    <div className="mx-auto max-w-[var(--page-max-wide)] space-y-5 pb-12">
      {/* Unified Page Header */}
      <header className="flex flex-wrap items-end justify-between gap-3 pb-4 border-b border-line">
        <div>
          <h1 className="text-[24px] font-semibold leading-[1.3] text-ink">自动化调度</h1>
          <p className="mt-1 text-[13.5px] text-ink-3">
            设置每日定时整理、周五规则精简体检与后台异常恢复（统一按上海时间运行）。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[12px] font-medium ${
              isRunning
                ? 'border-ok/30 bg-ok-soft text-ok-ink'
                : 'border-line bg-surface text-ink-3'
            }`}
          >
            <span
              className={`size-2 rounded-full ${isRunning ? 'status-dot-live bg-ok' : 'bg-ink-4'}`}
            />
            <span>{isRunning ? `定时运行中 · ${sched?.human_schedule}` : '自动调度已暂停'}</span>
          </span>
          <button
            type="button"
            disabled={refreshing}
            onClick={() => load(false, true)}
            className="pressable inline-flex items-center gap-1.5 h-8 rounded-[var(--radius-control)] border border-line bg-surface px-3 text-[12.5px] font-medium text-ink-2 hover:border-line-strong hover:text-ink disabled:opacity-60"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            <span>刷新</span>
          </button>
        </div>
      </header>

      {/* Section Anchor Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <PillTabs
          items={[
            { key: 'scheduler', label: '定时总开关' },
            { key: 'daily', label: '每日与周五精简' },
            { key: 'daemons', label: '后台守护' },
            { key: 'history', label: '执行记录', count: data?.recent_runs.length ?? 0 },
          ]}
          active={activeSection}
          onChange={(k) => scrollToSection(k as SectionKey)}
        />
      </div>

      {error && (
        <div className="animate-shake rounded-[var(--radius-card)] border border-hot/30 bg-hot-soft px-4 py-2.5 text-[13px] text-hot">
          {error}
        </div>
      )}

      {policy && !policy.workflow_enabled && (
        <div className="rounded-[var(--radius-card)] border border-amber/35 bg-amber-soft px-4 py-2.5 text-[13px] text-amber-ink flex flex-wrap items-center justify-between gap-2">
          <span>
            后台自动整理总开关当前已关闭，定时与手动任务均会暂停。
          </span>
          <button
            type="button"
            onClick={() => onNavigate('settings', { settingsTab: 'storage' })}
            className="pressable inline-flex items-center gap-1 h-7 px-2.5 rounded-[var(--radius-mark)] bg-amber text-amber-contrast text-[12px] font-semibold hover:opacity-90"
          >
            <span>立即前往开启</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Card 1: Background Scheduler Master Control */}
      <section
        id="automation-sec-scheduler"
        className="card p-5 sm:p-6 space-y-4 scroll-mt-20 lg:scroll-mt-6"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-[16px] font-semibold text-ink">后台定时调度</h2>
            <p className="mt-1 text-[12.5px] text-ink-3">
              到点自动整理对话并按你的审批偏好落盘；关闭后暂停自动触发，修改立即生效无需重启。
            </p>
          </div>
          <div className="flex items-center gap-2.5">
            <span className="text-[12.5px] font-medium text-ink-2">
              {togglingScheduler
                ? '切换中…'
                : sched?.enabled
                  ? '已开启'
                  : '已暂停'}
            </span>
            <Switch
              checked={Boolean(sched?.enabled)}
              disabled={togglingScheduler}
              onChange={handleToggleAuto}
              ariaLabel="自动执行总开关"
            />
          </div>
        </div>

        {/* A scheduled fire that was lost: say so, and offer the way out. */}
        {missedFire && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-tile)] border border-amber/45 bg-amber-soft px-4 py-3"
          >
            <div className="min-w-0">
              <div className="flex items-center gap-2 text-[13.5px] font-semibold text-amber-ink">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>{missedFire.title}</span>
              </div>
              <p className="mt-1 text-[12.5px] text-amber-ink">{missedFire.detail}</p>
            </div>
            {missedFire.actionable && (
              <button
                type="button"
                disabled={Boolean(runningPhase) || isLocked}
                onClick={() => handleManualRun('auto')}
                className="pressable inline-flex items-center gap-1.5 h-8 shrink-0 px-3.5 rounded-[var(--radius-control)] bg-amber text-amber-contrast text-[12.5px] font-semibold hover:opacity-90 disabled:opacity-50"
              >
                {runningPhase === 'auto' ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Play className="w-3.5 h-3.5" />
                )}
                <span>{isLocked ? '已有批次整理中' : '手动补跑一轮'}</span>
              </button>
            )}
          </div>
        )}

        {/* Live Status Strip */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-tile)] border border-line-soft bg-bg-sunk/70 px-4 py-3 text-[12.5px]">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {/* Quiet by default: the page header keeps the one live status indicator. */}
            <span
              className={`font-medium ${
                isRunning ? 'text-ink' : sched?.enabled ? 'text-amber-ink' : 'text-ink-3'
              }`}
            >
              {isRunning
                ? '按排程自动运行'
                : sched?.enabled && !sched.role_active
                  ? '后台服务未常驻（仅保存排程设置）'
                  : '已暂停'}
            </span>
            <span className="text-ink-3">
              · {sched?.human_schedule}
              {sched?.friday_weekly_enabled ? '（含周五精简体检）' : ''}
              {feishu?.enabled ? ' · 已接飞书通知' : ''}
            </span>
          </div>
          <span className="num text-[12px] text-ink-4">
            上次：{formatShanghaiTimestamp(sched?.last_scheduled_run_at || sched?.last_run_at)} ·
            下次：
            {sched?.next_run_at
              ? formatShanghaiTimestamp(sched.next_run_at)
              : sched?.preview_next_run_at
                ? `暂停中（开启后 ${formatShanghaiTimestamp(sched.preview_next_run_at)}）`
                : '未排程'}
          </span>
          {/* When this process came up, and how a fire it slept through is caught up. */}
          <div className="flex w-full flex-wrap items-center gap-x-4 gap-y-1 border-t border-line-soft pt-2 text-[12px] text-ink-3">
            <span>
              服务启动
              <span className="num ml-1.5 font-medium text-ink-2">
                {formatShanghaiTimestamp(sched?.started_at)}
              </span>
            </span>
            <span>
              补跑宽限
              <span className="num ml-1.5 font-medium text-ink-2">{catchupWindow}</span>
              <span className="mx-1.5">·</span>
              自动补跑
              <span className="ml-1.5 font-medium text-ink-2">{catchupStateLabel}</span>
            </span>
            <span>
              审批策略
              <span className="ml-1.5 font-medium text-ink-2">
                {labelOf(APPROVAL_MODE_LABELS, effectiveApprovalMode)}
              </span>
              {smartPolicySummary && (
                <span className="ml-1 text-ink-3">（{smartPolicySummary}）</span>
              )}
            </span>
          </div>
        </div>
      </section>

      {/* Card 2: Daily & Periodic Tasks */}
      <section
        id="automation-sec-daily"
        className="card p-5 sm:p-6 space-y-5 scroll-mt-20 lg:scroll-mt-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line-soft pb-4">
          <div>
            <h2 className="text-[16px] font-semibold text-ink">每日整理与周五精简</h2>
            <p className="mt-1 text-[12.5px] text-ink-3">
              按「{labelOf(APPROVAL_MODE_LABELS, policy?.effective_approval_mode || 'smart')}」策略整理对话，系统会自动按日期决定是否附带周五精简体检。
            </p>
          </div>
          <button
            type="button"
            disabled={Boolean(runningPhase) || isLocked}
            onClick={() => handleManualRun('auto')}
            className="pressable inline-flex items-center gap-1.5 h-9 rounded-[var(--radius-control)] bg-accent px-4 text-[13px] font-semibold text-accent-contrast hover:bg-accent-ink disabled:opacity-50"
          >
            {runningPhase === 'auto' ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <Play className="w-3.5 h-3.5" />
            )}
            <span>{isLocked ? '已有批次整理中' : '立即整理一轮'}</span>
          </button>
        </div>

        {/* Visual Schedule Editor: a sunk panel, so it needs no border of its own on light paper. */}
        <div className="rounded-[var(--radius-tile)] bg-bg-sunk/55 p-4 space-y-3.5 dark:border dark:border-line-soft">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label className="block text-[11.5px] font-medium text-ink-3 mb-1">触发频率</label>
              <select
                value={preset}
                onChange={(e) => handlePresetChange(e.target.value as CronPreset)}
                className="field-input h-9 px-2.5 text-[13px]"
              >
                <option value="daily">每天</option>
                <option value="weekdays">工作日（周一至周五）</option>
                <option value="friday">每周五</option>
                <option value="custom">自定义 Cron</option>
              </select>
            </div>

            {preset !== 'custom' && (
              <>
                <div>
                  <label className="block text-[11.5px] font-medium text-ink-3 mb-1">
                    小时（上海时间）
                  </label>
                  <select
                    value={hour}
                    onChange={(e) => handleHourChange(e.target.value)}
                    className="field-input h-9 num px-2.5 text-[13px]"
                  >
                    {HOURS.map((h) => (
                      <option key={h} value={h}>
                        {h} 时
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-[11.5px] font-medium text-ink-3 mb-1">分钟</label>
                  <select
                    value={MINUTES.includes(minute) ? minute : '00'}
                    onChange={(e) => handleMinuteChange(e.target.value)}
                    className="field-input h-9 num px-2.5 text-[13px]"
                  >
                    {MINUTES.map((m) => (
                      <option key={m} value={m}>
                        {m} 分
                      </option>
                    ))}
                  </select>
                </div>
                <div className="h-9 flex items-center">
                  <span className="chip text-[12px] text-ink-2">
                    <Clock className="w-3 h-3 text-accent" />
                    {humanPreview(preset, hour, minute)}
                  </span>
                </div>
              </>
            )}

            <div className="ml-auto flex items-center gap-2">
              {cronDirty && (
                <button
                  type="button"
                  onClick={() => data && syncCronDraftFromSnapshot(data)}
                  className="pressable h-9 px-3 rounded-[var(--radius-control)] border border-line bg-surface text-[12.5px] text-ink-3 hover:text-ink"
                >
                  还原
                </button>
              )}
              <button
                type="button"
                disabled={!cronDirty || savingSchedule}
                onClick={handleSaveCron}
                className="btn-primary-action h-9 gap-1.5 rounded-[var(--radius-control)] px-4 text-[12.5px]"
              >
                {savingSchedule ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Check className="w-3.5 h-3.5" />
                )}
                <span>{cronDirty ? '保存排程' : '已生效'}</span>
              </button>
            </div>
          </div>

          {/* Raw Cron input only appears when user chooses Custom */}
          <Collapse open={preset === 'custom'}>
            <div className="pt-1">
              <label className="block text-[11.5px] font-medium text-ink-3 mb-1">
                自定义 5 段 Cron 表达式（分 时 日 月 周）
              </label>
              <input
                type="text"
                value={cronDraft}
                onChange={(e) => handleCronInput(e.target.value)}
                placeholder="0 20 * * *"
                className="field-input h-9 w-full max-w-md font-mono px-3 text-[13px]"
              />
            </div>
          </Collapse>

          <div className="border-t border-line-soft pt-3 flex items-center justify-between gap-3">
            <div className="text-[12.5px]">
              <div className="font-semibold text-ink">周五顺带做一次规则与笔记体检</div>
              <p className="text-[12px] text-ink-4 mt-0.5">
                开启后，每周五定时整理结束时自动休眠 14 天零命中的试运行规则并标记过保鲜期的笔记。
              </p>
            </div>
            <Switch
              size="sm"
              checked={Boolean(sched?.friday_weekly_enabled)}
              disabled={savingSchedule}
              onChange={handleToggleFridayWeekly}
              ariaLabel="周五自动附带精简体检"
            />
          </div>
        </div>

        {/* Smart Approval Stratification & Routine/Sensitive Split Editor */}
        <div className="rounded-[var(--radius-tile)] bg-bg-sunk/55 p-4 space-y-3.5 dark:border dark:border-line-soft">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="flex flex-wrap items-end gap-3">
              <div>
                <label
                  htmlFor="automation-approval-mode"
                  className="block text-[11.5px] font-medium text-ink-3 mb-1"
                >
                  写入审批策略
                </label>
                <select
                  id="automation-approval-mode"
                  value={approvalModeDraft}
                  disabled={savingApproval}
                  onChange={(e) => setApprovalModeDraft(e.target.value)}
                  className="field-input h-9 px-2.5 text-[13px]"
                >
                  <option value="smart">智能审批（按敏感级别分层放行）</option>
                  <option value="always">每次确认（全部写入挂起审批）</option>
                  <option value="auto">全部自动（受安全阀护栏约束）</option>
                </select>
              </div>
              {policy?.approval_mode === 'auto' && policy.effective_approval_mode === 'smart' && (
                <span className="chip text-[11.5px] text-amber-ink border-amber/35 bg-amber-soft/60">
                  安全阀生效：当前按「智能审批」执行
                </span>
              )}
            </div>

            <div className="ml-auto flex items-center gap-2">
              {approvalDirty && (
                <button
                  type="button"
                  onClick={() => data && syncApprovalDraftFromSnapshot(data)}
                  className="pressable h-9 px-3 rounded-[var(--radius-control)] border border-line bg-surface text-[12.5px] text-ink-3 hover:text-ink"
                >
                  还原
                </button>
              )}
              <button
                type="button"
                disabled={
                  !approvalDirty ||
                  savingApproval ||
                  (showSmartControls && parsedThreshold === null)
                }
                onClick={handleSaveApprovalPolicy}
                className="btn-primary-action h-9 gap-1.5 rounded-[var(--radius-control)] px-4 text-[12.5px]"
              >
                {savingApproval ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Check className="w-3.5 h-3.5" />
                )}
                <span>{approvalDirty ? '保存审批策略' : '已生效'}</span>
              </button>
            </div>
          </div>

          <Collapse open={showSmartControls}>
            <div className="border-t border-line-soft pt-3.5 space-y-3">
              <div className="grid gap-2.5 sm:grid-cols-2">
                <div className="flex items-start justify-between gap-3 rounded-[var(--radius-control)] border border-line-soft bg-surface/75 px-3.5 py-2.5">
                  <div className="min-w-0">
                    <div className="text-[12.5px] font-semibold text-ink">事故卡自动放行</div>
                    <p className="mt-0.5 text-[11.5px] text-ink-4">
                      非私密、非破坏性的协作事故卡在智能审批下自动放行落盘。
                    </p>
                  </div>
                  <Switch
                    size="sm"
                    checked={smartIncidentsDraft}
                    disabled={savingApproval}
                    onChange={setSmartIncidentsDraft}
                    ariaLabel="事故卡自动放行"
                  />
                </div>

                <div className="flex items-start justify-between gap-3 rounded-[var(--radius-control)] border border-line-soft bg-surface/75 px-3.5 py-2.5">
                  <div className="min-w-0">
                    <div className="text-[12.5px] font-semibold text-ink">
                      非涉密项目配置页自动放行
                    </div>
                    <p className="mt-0.5 text-[11.5px] text-ink-4">
                      放行不含凭据且未标记私密的项目配置页；既有私密页仍强制审批。
                    </p>
                  </div>
                  <Switch
                    size="sm"
                    checked={smartProjectConfigDraft}
                    disabled={savingApproval}
                    onChange={setSmartProjectConfigDraft}
                    ariaLabel="非涉密项目配置页自动放行"
                  />
                </div>

                <div className="flex items-start justify-between gap-3 rounded-[var(--radius-control)] border border-line-soft bg-surface/75 px-3.5 py-2.5">
                  <div className="min-w-0">
                    <div className="text-[12.5px] font-semibold text-ink">
                      同批常规与重大分流执行
                    </div>
                    <p className="mt-0.5 text-[11.5px] text-ink-4">
                      常规项自动落盘，仅重大项推审批；取消分流子批不回退已结算对话。
                    </p>
                  </div>
                  <Switch
                    size="sm"
                    checked={splitRoutineDraft}
                    disabled={savingApproval}
                    onChange={setSplitRoutineDraft}
                    ariaLabel="同批常规与重大分流执行"
                  />
                </div>

                <div className="flex items-start justify-between gap-3 rounded-[var(--radius-control)] border border-line-soft bg-surface/75 px-3.5 py-2.5">
                  <div className="min-w-0">
                    <label
                      htmlFor="automation-high-write-threshold"
                      className="block text-[12.5px] font-semibold text-ink"
                    >
                      自动放行条数阈值
                    </label>
                    <p className="mt-0.5 text-[11.5px] text-ink-4">
                      单批常规写入超过此值时挂起人工审批（1–32 项）。
                    </p>
                    {parsedThreshold === null && (
                      <p className="mt-1 text-[11.5px] text-hot">
                        请输入 1 至 32 之间的整数
                      </p>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <input
                      id="automation-high-write-threshold"
                      type="number"
                      min={1}
                      max={32}
                      step={1}
                      disabled={savingApproval}
                      value={thresholdDraft}
                      onChange={(e) => setThresholdDraft(e.target.value)}
                      aria-label="自动放行条数阈值"
                      className="field-input h-8 w-16 num px-2 text-right text-[13px]"
                    />
                    <span className="text-[12px] text-ink-3">项</span>
                  </div>
                </div>
              </div>

              <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-line-soft bg-surface/60 px-3 py-2 text-[12px] text-ink-3">
                <Shield className="w-3.5 h-3.5 text-accent shrink-0 mt-0.5" />
                <span>
                  硬护栏：Skill 新建/追加、删除/覆盖核心、含凭据/私密页始终由人工审批。
                </span>
              </div>
            </div>
          </Collapse>
        </div>

        {/* 2 KPI readings on the sheet itself, split by one hairline instead of two boxed tiles. */}
        <div className="grid gap-x-6 gap-y-4 sm:grid-cols-2">
          <div className="p-1">
            <div className="text-[12px] font-medium text-ink-3">
              今日整理状态（{metrics?.today_date || '—'}）
            </div>
            <div className={`mt-2 text-[22px] font-bold tracking-tight num ${todayColorClass}`}>
              {todayHeadline}
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-ink-4">
              <span>待整理对话 {metrics?.pending_sessions ?? 0} 段</span>
              <span>·</span>
              <span>
                审批方式：{labelOf(APPROVAL_MODE_LABELS, effectiveApprovalMode)}
                {smartPolicySummary ? ` · ${smartPolicySummary}` : ''}
              </span>
            </div>
          </div>

          <div className="border-t border-line-soft p-1 sm:border-l sm:border-t-0 sm:pl-6">
            <div className="text-[12px] font-medium text-ink-3">累计定时整理统计</div>
            <div className="mt-2 text-[22px] font-bold tracking-tight num text-amber-ink">
              <AnimatedNumber value={metrics?.total_scheduled_passed ?? 0} /> 次通过 / 共{' '}
              <AnimatedNumber value={metrics?.total_scheduled_runs ?? 0} /> 次定时
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-ink-4">
              <span>全部历史批次 {metrics?.total_runs ?? 0} 次</span>
              <span>·</span>
              <span>整理模型：{formatRunnerMode(policy?.runner_mode || 'dry_run')}</span>
            </div>
          </div>
        </div>

        {/* Friday Consolidation Card (Preview-first + guarded execution) */}
        {(() => {
          const activeDream = dreamResult || dreamStatus?.preview
          const latestEv = dreamStatus?.latest_event
          const autoParked = activeDream?.auto_parked_rules ?? []
          const autoRetiredParked = activeDream?.auto_retired_parked_rules ?? []
          const isPreview = Boolean(activeDream?.dry_run)
          return (
            <div className="rounded-[var(--radius-tile)] bg-bg-sunk/40 p-4 space-y-3 sm:p-5 dark:border dark:border-line-soft">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2">
                    <Sparkles className="w-4 h-4 text-accent" />
                    <h3 className="text-[14px] font-semibold text-ink">周五定期精简</h3>
                    {isPreview && <span className="chip text-[11px]">预览结果</span>}
                  </div>
                  <p className="mt-1 text-[12px] text-ink-3">
                    自动休眠 14 天零命中的试运行规则、停放长期未命中的已生效规则并盲测退场、扫描过保鲜期的笔记，并找出重复规则与长期未用的 Skill。
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={dreamBusy}
                    onClick={() => handleDreamAction(true)}
                    className="pressable inline-flex items-center gap-1.5 h-8 px-3 rounded-[var(--radius-control)] bg-accent-soft border border-accent/25 text-[12px] font-semibold text-accent-ink hover:bg-accent/18 disabled:opacity-50"
                  >
                    {dreamBusy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                    <span>预览精简建议</span>
                  </button>
                  <ConfirmButton
                    label="执行精简"
                    confirmLabel="确认写入精简结果？"
                    disabled={dreamBusy}
                    onConfirm={() => handleDreamAction(false)}
                    className="h-8 px-3 rounded-[var(--radius-control)] border border-line bg-surface text-[12px] font-medium text-ink-2 hover:border-line-strong hover:text-ink disabled:opacity-50"
                    confirmClassName="h-8 px-3 rounded-[var(--radius-control)] border border-amber bg-amber text-amber-contrast text-[12px] font-semibold"
                  />
                  <button
                    type="button"
                    disabled={Boolean(runningPhase) || isLocked}
                    onClick={() => handleManualRun('weekly')}
                    className="pressable h-8 px-2.5 rounded-[var(--radius-control)] text-[12px] text-ink-3 hover:text-ink hover:bg-bg-sunk disabled:opacity-50"
                  >
                    单独跑周复盘
                  </button>
                </div>
              </div>

              {activeDream && (
                <div className="flex flex-wrap gap-3 text-[12px] text-ink-2 num">
                  <span>周期：{activeDream.period_key}</span>
                  <span>·</span>
                  <span>
                    {isPreview ? '待休眠规则' : '已休眠规则'}：{activeDream.auto_dormant_rules.length}{' '}
                    条
                  </span>
                  <span>·</span>
                  <span className={autoParked.length > 0 ? 'text-amber-ink font-medium' : undefined}>
                    {isPreview ? '待停放观察' : '已停放观察'}：{autoParked.length} 条
                  </span>
                  <span>·</span>
                  <span
                    className={
                      autoRetiredParked.length > 0 ? 'text-amber-ink font-medium' : undefined
                    }
                  >
                    {isPreview ? '待盲测停用' : '已盲测停用'}：{autoRetiredParked.length} 条
                  </span>
                  {activeDream.auto_archived_cards && activeDream.auto_archived_cards.length > 0 && (
                    <>
                      <span>·</span>
                      <span className="text-amber-ink font-medium">
                        自动退场笔记：{activeDream.auto_archived_cards.length} 篇
                      </span>
                    </>
                  )}
                  <span>·</span>
                  <span>待复核笔记：{activeDream.expired_cards.length} 篇</span>
                  <span>·</span>
                  <span>重复规则候选：{activeDream.merge_candidates.length} 对</span>
                  <span>·</span>
                  <span>Skill 提醒：{activeDream.skill_alerts.length} 个</span>
                  <span>·</span>
                  <span>待处理分歧：{activeDream.open_dissents_count} 条</span>
                </div>
              )}

              {(autoParked.length > 0 || autoRetiredParked.length > 0) && (
                <div className="space-y-1.5 rounded-[var(--radius-control)] border border-line-soft bg-surface/75 px-3 py-2.5 text-[12px]">
                  {autoParked.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium text-amber-ink">
                        {isPreview ? '拟自动停放观察' : '已自动停放观察'}（{autoParked.length}）：
                      </span>
                      {autoParked.map((rule) => (
                        <span
                          key={rule.rule_id}
                          title={`${rule.rule_id}${rule.last_hit_at ? ` · 最近命中 ${rule.last_hit_at.slice(0, 10)}` : ''}`}
                          className="chip max-w-[280px] border-amber/35 bg-amber-soft/60 text-amber-ink"
                        >
                          <span className="truncate">{rule.title}</span>
                        </span>
                      ))}
                    </div>
                  )}
                  {autoRetiredParked.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium text-ink-2">
                        {isPreview ? '拟盲测期满停用' : '已盲测期满停用'}（
                        {autoRetiredParked.length}）：
                      </span>
                      {autoRetiredParked.map((rule) => (
                        <span
                          key={rule.rule_id}
                          title={`${rule.rule_id}${rule.parked_at ? ` · 停放于 ${rule.parked_at.slice(0, 10)}` : ''}`}
                          className="chip max-w-[280px] text-ink-2"
                        >
                          <span className="truncate">{rule.title}</span>
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {activeDream && activeDream.proposals.length > 0 && (
                <ul className="list-disc pl-5 space-y-1 text-[12.5px] text-ink-2">
                  {activeDream.proposals.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              )}

              {latestEv && (
                <div className="pt-2 border-t border-line-soft text-[11.5px] text-ink-4 num">
                  最近正式执行（{formatShanghaiTimestamp(latestEv.created_at)}）：{latestEv.summary}
                </div>
              )}
            </div>
          )
        })()}
      </section>

      <AutomationsWatchdogsSection
        recovery={recovery}
        feishu={feishu}
        recovering={recovering}
        onRecoveryNow={handleRecoveryNow}
        onNavigate={onNavigate}
      />

      <AutomationsHistorySection
        recentRuns={data?.recent_runs || []}
        onNavigate={onNavigate}
      />
    </div>
  )
}
