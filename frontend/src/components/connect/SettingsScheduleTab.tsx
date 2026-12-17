import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Check,
  ChevronRight,
  Clock,
  Loader2,
  Play,
  RefreshCw,
  Save,
  Shield,
  ShieldAlert,
} from 'lucide-react'
import { api } from '../../api'
import type { NavigateFn } from '../../App'
import {
  HOURS,
  MINUTES,
  buildCronFromVisual,
  formatCatchupWindow,
  humanPreview,
  parseCronToVisual,
  type CronPreset,
} from '../../lib/cronVisual'
import { errorMessage } from '../../lib/errors'
import {
  APPROVAL_MODE_LABELS,
  PHASE_LABELS,
  formatRunnerMode,
  formatShanghaiTimestamp,
  labelOf,
  preferredScrollBehavior,
} from '../../lib/labels'
import type {
  AutomationsSnapshot,
  ConnectConfigSnapshot,
  DreamResult,
  DreamStatusPayload,
} from '../../types'
import { AutomationsDreamCard } from '../automations/AutomationsDreamCard'
import { AutomationsWatchdogsSection } from '../automations/AutomationsWatchdogsSection'
import { AnimatedNumber } from '../ui/AnimatedNumber'
import { Collapse } from '../ui/Collapse'
import { Switch } from '../ui/Switch'
import { useToast } from '../ui/Toast'

interface SafetyValvesRuntime {
  workflow_enabled?: boolean
  auto_approve_writes?: boolean
  model_execution_enabled?: boolean | null
  cli_execution_enabled?: boolean
  skill_write_enabled?: boolean
}

interface ExtendedSafetyConnectConfig extends ConnectConfigSnapshot {
  safety_valves?: ConnectConfigSnapshot['safety_valves'] & SafetyValvesRuntime
}

interface SafetyValvesDraft {
  workflowEnabled: boolean
  autoApproveWrites: boolean
  modelExecutionEnabled: boolean
  skillWriteEnabled: boolean
}

const INITIAL_VALVES: SafetyValvesDraft = {
  workflowEnabled: true,
  autoApproveWrites: false,
  modelExecutionEnabled: true,
  skillWriteEnabled: true,
}

function extractSafetyValves(cfg: ConnectConfigSnapshot | undefined): SafetyValvesDraft | null {
  if (!cfg) return null
  const ext: ExtendedSafetyConnectConfig = cfg
  const sv = ext.safety_valves
  return {
    workflowEnabled: sv?.workflow_enabled !== false,
    autoApproveWrites: Boolean(sv?.auto_approve_writes),
    modelExecutionEnabled:
      sv?.model_execution_enabled != null
        ? Boolean(sv.model_execution_enabled)
        : sv?.cli_execution_enabled !== false,
    skillWriteEnabled: sv?.skill_write_enabled !== false,
  }
}

function sameSafetyValves(a: SafetyValvesDraft, b: SafetyValvesDraft): boolean {
  return (
    a.workflowEnabled === b.workflowEnabled &&
    a.autoApproveWrites === b.autoApproveWrites &&
    a.modelExecutionEnabled === b.modelExecutionEnabled &&
    a.skillWriteEnabled === b.skillWriteEnabled
  )
}

export interface ScheduleTabStatus {
  dirty: boolean
  saving: boolean
  canSave: boolean
  refreshing: boolean
  missedToday: boolean
  running: boolean
  humanSchedule: string
}

export interface ScheduleTabActions {
  saveAll: () => Promise<void>
  discardAll: () => void
  refresh: () => Promise<void>
}

interface Props {
  refreshToken?: number
  queuedCount?: number
  connectConfig: ConnectConfigSnapshot | undefined
  onNavigate?: NavigateFn
  onGlobalRefresh?: () => void
  onConfigSynced: () => Promise<void>
  onRestartNotice: (reasons: string[]) => void
  onStatusChange?: (status: ScheduleTabStatus) => void
  actionsRef?: React.MutableRefObject<ScheduleTabActions | null>
}

function ScheduleSkeleton() {
  return (
    <div className="space-y-5" aria-busy="true">
      <div className="wb-kpi-strip grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-line">
        {[0, 1, 2, 3].map((idx) => (
          <div key={idx} className="px-4 py-3.5 space-y-2">
            <div className="skeleton-block h-3.5 w-24" />
            <div className="skeleton-block h-5 w-36" />
            <div className="skeleton-block h-3.5 w-28" />
          </div>
        ))}
      </div>
      <div className="card p-5 space-y-4">
        <div className="skeleton-block h-5 w-36" />
        <div className="skeleton-block h-14 w-full" />
        <div className="skeleton-block h-12 w-full" />
      </div>
      <div className="card p-5 space-y-4">
        <div className="skeleton-block h-5 w-44" />
        <div className="skeleton-block h-20 w-full" />
      </div>
    </div>
  )
}

/**
 * Tab 1 of SettingsPage (`调度与审批`):
 * Live scheduler status & hot-reload Cron editor, smart approval stratification +
 * 4 safety valves, weekly Dream consolidation, and bottom compact daemon watchdogs.
 */
export const SettingsScheduleTab: React.FC<Props> = ({
  refreshToken = 0,
  queuedCount,
  connectConfig,
  onNavigate,
  onGlobalRefresh,
  onConfigSynced,
  onRestartNotice,
  onStatusChange,
  actionsRef,
}) => {
  const toast = useToast()
  const [data, setData] = useState<AutomationsSnapshot | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Live visual / raw Cron editor state (hot-reloaded via PUT /api/site/automations/schedule)
  const [cronDraft, setCronDraft] = useState('0 20 * * *')
  const [preset, setPreset] = useState<CronPreset>('daily')
  const [hour, setHour] = useState('20')
  const [minute, setMinute] = useState('00')
  const [savingSchedule, setSavingSchedule] = useState(false)
  const [togglingScheduler, setTogglingScheduler] = useState(false)
  const [togglingFriday, setTogglingFriday] = useState(false)

  // Smart approval stratification editor state (persisted atomically with safety valves)
  const [approvalModeDraft, setApprovalModeDraft] = useState('smart')
  const [smartIncidentsDraft, setSmartIncidentsDraft] = useState(false)
  const [smartProjectConfigDraft, setSmartProjectConfigDraft] = useState(false)
  const [splitRoutineDraft, setSplitRoutineDraft] = useState(false)
  const [thresholdDraft, setThresholdDraft] = useState('6')

  // 4 Safety Valves state (hydrated from connectConfig.safety_valves)
  const [valvesState, setValvesState] = useState<{
    baseline: SafetyValvesDraft | null
    draft: SafetyValvesDraft
  }>({
    baseline: null,
    draft: INITIAL_VALVES,
  })
  const [savingGovernance, setSavingGovernance] = useState(false)

  // Manual run, recovery watchdog & Dream state
  const [runningPhase, setRunningPhase] = useState<string | null>(null)
  const [recovering, setRecovering] = useState(false)
  const [dreamStatus, setDreamStatus] = useState<DreamStatusPayload | null>(null)
  const [dreamResult, setDreamResult] = useState<DreamResult | null>(null)
  const [dreamBusy, setDreamBusy] = useState(false)
  const [fetchedAt, setFetchedAt] = useState(0)

  // Refs to avoid clobbering active user drafts during SSE background refreshes
  const cronDirtyRef = useRef(false)
  const approvalDirtyRef = useRef(false)
  const savingMutexRef = useRef(false)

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

  // Hydrate 4 safety valves cleanly without clobbering unsaved local toggles
  useEffect(() => {
    const incoming = extractSafetyValves(connectConfig)
    if (!incoming) return
    setValvesState((prev) => {
      if (!prev.baseline) {
        return { baseline: incoming, draft: incoming }
      }
      const isClean = sameSafetyValves(prev.draft, prev.baseline)
      return {
        baseline: incoming,
        draft: isClean ? incoming : prev.draft,
      }
    })
  }, [connectConfig])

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
        if (syncEditor || !cronDirtyRef.current) {
          syncCronDraftFromSnapshot(snap)
        }
        if (syncEditor || !approvalDirtyRef.current) {
          syncApprovalDraftFromSnapshot(snap)
        }
        setError(null)
      } catch (e: unknown) {
        setError(errorMessage(e, '加载调度与审批状态失败'))
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [syncCronDraftFromSnapshot, syncApprovalDraftFromSnapshot]
  )

  const prevRefreshTokenRef = useRef(refreshToken)

  useEffect(() => {
    void load(true)
  }, [load])

  useEffect(() => {
    if (refreshToken === prevRefreshTokenRef.current) return
    prevRefreshTokenRef.current = refreshToken
    if (refreshToken > 0) {
      void load(false)
    }
  }, [refreshToken, load])

  const valvesDraft = valvesState.draft
  const valvesBaseline = valvesState.baseline

  const setValveField = useCallback(
    <K extends keyof SafetyValvesDraft>(key: K, value: SafetyValvesDraft[K]) => {
      setValvesState((prev) => ({
        ...prev,
        draft: { ...prev.draft, [key]: value },
      }))
    },
    []
  )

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

  const parsedThreshold = useMemo(() => {
    const trimmed = thresholdDraft.trim()
    if (!/^\d+$/.test(trimmed)) return null
    const value = Number.parseInt(trimmed, 10)
    if (!Number.isInteger(value) || value < 1 || value > 32) return null
    return value
  }, [thresholdDraft])

  const draftEffectiveApprovalMode = useMemo(() => {
    if (approvalModeDraft === 'auto') {
      return valvesDraft.autoApproveWrites ? 'auto' : 'smart'
    }
    return approvalModeDraft
  }, [approvalModeDraft, valvesDraft.autoApproveWrites])

  const showSmartControls =
    approvalModeDraft === 'smart' || draftEffectiveApprovalMode === 'smart'

  const cronDirty = useMemo(() => {
    if (!data) return false
    return cronDraft.trim() !== (data.scheduler.cron || '').trim()
  }, [cronDraft, data])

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

  const valvesDirty = useMemo(() => {
    if (!valvesBaseline) return false
    return !sameSafetyValves(valvesDraft, valvesBaseline)
  }, [valvesDraft, valvesBaseline])

  const governanceDirty = approvalDirty || valvesDirty
  const anyDirty = cronDirty || governanceDirty
  const anySaving = savingSchedule || savingGovernance || togglingScheduler || togglingFriday

  cronDirtyRef.current = cronDirty
  approvalDirtyRef.current = approvalDirty

  const emitRestartNoticeIfNeeded = useCallback(
    (restartRequired: boolean, reasons: string[] | undefined, fallbackLabel: string) => {
      if (!restartRequired) return
      const normalized = reasons && reasons.length > 0 ? reasons : [fallbackLabel]
      onRestartNotice(normalized)
    },
    [onRestartNotice]
  )

  const handleToggleAuto = async (nextEnabled: boolean) => {
    if (!data || savingMutexRef.current) return
    savingMutexRef.current = true
    setTogglingScheduler(true)
    setError(null)
    try {
      const res = await api.updateAutomationSchedule({ schedule_enabled: nextEnabled })
      setData(res.automations)
      setFetchedAt(Date.now())
      emitRestartNoticeIfNeeded(res.restart_required, res.restart_reasons, 'workflow.schedule_enabled')
      toast.push(
        nextEnabled
          ? `自动调度已开启（${res.automations.scheduler.human_schedule}），立即生效`
          : '自动调度已暂停，手动整理仍随时可用'
      )
      await onConfigSynced()
      onGlobalRefresh?.()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '切换自动调度失败') })
    } finally {
      setTogglingScheduler(false)
      savingMutexRef.current = false
    }
  }

  const handleSaveCron = useCallback(async () => {
    if (!data || !cronDirty || savingMutexRef.current) return
    if (!cronDraft.trim()) {
      toast.push({ tone: 'error', message: '请输入有效的 5 段 Cron 表达式' })
      return
    }
    savingMutexRef.current = true
    setSavingSchedule(true)
    setError(null)
    try {
      const res = await api.updateAutomationSchedule({ daily_cron: cronDraft.trim() })
      setData(res.automations)
      setFetchedAt(Date.now())
      syncCronDraftFromSnapshot(res.automations)
      emitRestartNoticeIfNeeded(res.restart_required, res.restart_reasons, 'workflow.daily_cron')
      toast.push(`定时规则已更新为「${res.automations.scheduler.human_schedule}」，立即生效`)
      await onConfigSynced()
      onGlobalRefresh?.()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '保存定时规则失败') })
    } finally {
      setSavingSchedule(false)
      savingMutexRef.current = false
    }
  }, [
    data,
    cronDirty,
    cronDraft,
    syncCronDraftFromSnapshot,
    emitRestartNoticeIfNeeded,
    onConfigSynced,
    onGlobalRefresh,
    toast,
  ])

  const handleToggleFridayWeekly = async (nextVal: boolean) => {
    if (!data || savingMutexRef.current) return
    savingMutexRef.current = true
    setTogglingFriday(true)
    setError(null)
    try {
      const res = await api.updateAutomationSchedule({ friday_weekly_enabled: nextVal })
      setData(res.automations)
      setFetchedAt(Date.now())
      emitRestartNoticeIfNeeded(
        res.restart_required,
        res.restart_reasons,
        'workflow.friday_weekly_enabled'
      )
      toast.push(
        nextVal
          ? '已开启周五自动附带规则与笔记体检，立即生效'
          : '已关闭周五自动附带体检（仍可随时手动预览或执行）'
      )
      await onConfigSynced()
      onGlobalRefresh?.()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '切换周五体检设置失败') })
    } finally {
      setTogglingFriday(false)
      savingMutexRef.current = false
    }
  }

  const buildGovernancePatch = useCallback((): Record<string, unknown> => {
    const patch: Record<string, unknown> = {}
    if (approvalDirty) {
      const workflowPatch: Record<string, unknown> = {
        approval_mode: approvalModeDraft,
        auto_approve_writes: approvalModeDraft === 'auto',
      }
      if (showSmartControls) {
        workflowPatch.smart_auto_approve_incidents = smartIncidentsDraft
        workflowPatch.smart_auto_approve_project_config = smartProjectConfigDraft
        workflowPatch.split_routine_and_sensitive = splitRoutineDraft
        workflowPatch.high_write_count_threshold = parsedThreshold ?? 6
      }
      patch.workflow = workflowPatch
    }
    if (valvesDirty) {
      patch.safety_valves = {
        workflow_enabled: valvesDraft.workflowEnabled,
        auto_approve_writes: valvesDraft.autoApproveWrites,
        model_execution_enabled: valvesDraft.modelExecutionEnabled,
        skill_write_enabled: valvesDraft.skillWriteEnabled,
      }
      if (!approvalDirty && valvesDraft.autoApproveWrites !== valvesBaseline?.autoApproveWrites) {
        patch.workflow = {
          auto_approve_writes: approvalModeDraft === 'auto',
        }
      }
    }
    return patch
  }, [
    approvalDirty,
    approvalModeDraft,
    showSmartControls,
    smartIncidentsDraft,
    smartProjectConfigDraft,
    splitRoutineDraft,
    parsedThreshold,
    valvesDirty,
    valvesDraft,
    valvesBaseline,
  ])

  const handleSaveGovernance = useCallback(async () => {
    if (!data || !governanceDirty || savingMutexRef.current) return
    if (approvalDirty && showSmartControls && parsedThreshold === null) {
      toast.push({ tone: 'error', message: '自动放行条数阈值须为 1 至 32 之间的整数' })
      return
    }
    savingMutexRef.current = true
    setSavingGovernance(true)
    setError(null)
    try {
      const patch = buildGovernancePatch()
      const saved = await api.updateConfig(patch)
      emitRestartNoticeIfNeeded(
        saved.restart_required,
        saved.restart_reasons,
        'flywheel.yaml（请重启后台服务使启动项生效）'
      )
      if (valvesDirty) {
        setValvesState({ baseline: valvesDraft, draft: valvesDraft })
      }
      const [freshSnap] = await Promise.all([api.automations(), onConfigSynced()])
      setData(freshSnap)
      setFetchedAt(Date.now())
      syncApprovalDraftFromSnapshot(freshSnap)
      if (saved.restart_required) {
        toast.push({ tone: 'warn', message: '审批与安全阀已保存，部分项需重启服务后生效' })
      } else {
        toast.push(
          `审批与安全阀已保存（当前按「${labelOf(
            APPROVAL_MODE_LABELS,
            freshSnap.policy.effective_approval_mode
          )}」执行），立即生效`
        )
      }
      onGlobalRefresh?.()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '保存审批与安全阀设置失败') })
    } finally {
      setSavingGovernance(false)
      savingMutexRef.current = false
    }
  }, [
    data,
    governanceDirty,
    approvalDirty,
    showSmartControls,
    parsedThreshold,
    buildGovernancePatch,
    emitRestartNoticeIfNeeded,
    valvesDirty,
    valvesDraft,
    onConfigSynced,
    syncApprovalDraftFromSnapshot,
    onGlobalRefresh,
    toast,
  ])

  /** Serialized save for Ctrl/Cmd+S, sticky dirty bar, and PageHeader primary action. */
  const handleSaveAll = useCallback(async () => {
    if (!data || !anyDirty || savingMutexRef.current) return
    if (cronDirty && !cronDraft.trim()) {
      toast.push({ tone: 'error', message: '请输入有效的 5 段 Cron 表达式' })
      return
    }
    if (approvalDirty && showSmartControls && parsedThreshold === null) {
      toast.push({ tone: 'error', message: '自动放行条数阈值须为 1 至 32 之间的整数' })
      return
    }
    savingMutexRef.current = true
    if (cronDirty) setSavingSchedule(true)
    if (governanceDirty) setSavingGovernance(true)
    setError(null)
    let needsRestart = false
    const collectedReasons: string[] = []
    try {
      let latestSnap = data
      if (cronDirty) {
        const res = await api.updateAutomationSchedule({ daily_cron: cronDraft.trim() })
        latestSnap = res.automations
        setData(res.automations)
        setFetchedAt(Date.now())
        syncCronDraftFromSnapshot(res.automations)
        if (res.restart_required) {
          needsRestart = true
          collectedReasons.push(...(res.restart_reasons || []))
        }
      }
      if (governanceDirty) {
        const saved = await api.updateConfig(buildGovernancePatch())
        if (saved.restart_required) {
          needsRestart = true
          collectedReasons.push(...(saved.restart_reasons || []))
        }
        if (valvesDirty) {
          setValvesState({ baseline: valvesDraft, draft: valvesDraft })
        }
        latestSnap = await api.automations()
        setData(latestSnap)
        setFetchedAt(Date.now())
        syncApprovalDraftFromSnapshot(latestSnap)
      }
      await onConfigSynced()
      emitRestartNoticeIfNeeded(
        needsRestart,
        collectedReasons,
        'flywheel.yaml（请重启后台服务使启动项生效）'
      )
      if (needsRestart) {
        toast.push({ tone: 'warn', message: '调度与审批设置已保存，部分项需重启服务后生效' })
      } else {
        toast.push('调度与审批设置已保存并立即生效')
      }
      onGlobalRefresh?.()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '保存调度与审批设置失败') })
    } finally {
      setSavingSchedule(false)
      setSavingGovernance(false)
      savingMutexRef.current = false
    }
  }, [
    data,
    anyDirty,
    cronDirty,
    cronDraft,
    approvalDirty,
    showSmartControls,
    parsedThreshold,
    governanceDirty,
    syncCronDraftFromSnapshot,
    buildGovernancePatch,
    valvesDirty,
    valvesDraft,
    syncApprovalDraftFromSnapshot,
    onConfigSynced,
    emitRestartNoticeIfNeeded,
    onGlobalRefresh,
    toast,
  ])

  const handleDiscardAll = useCallback(() => {
    if (data) {
      syncCronDraftFromSnapshot(data)
      syncApprovalDraftFromSnapshot(data)
    }
    setValvesState((prev) => (prev.baseline ? { ...prev, draft: prev.baseline } : prev))
    toast.push({ tone: 'info', message: '已还原未保存的调度与审批设置' })
  }, [data, syncCronDraftFromSnapshot, syncApprovalDraftFromSnapshot, toast])

  const handleDiscardGovernance = useCallback(() => {
    if (data) syncApprovalDraftFromSnapshot(data)
    setValvesState((prev) => (prev.baseline ? { ...prev, draft: prev.baseline } : prev))
  }, [data, syncApprovalDraftFromSnapshot])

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
      onGlobalRefresh?.()
      await load(false)
      if (rid) {
        onNavigate?.('runs', { runsTab: 'pipeline', runId: rid })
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
      setFetchedAt(Date.now())
      toast.push(
        res.reaped_count > 0
          ? `巡检完成：已自动恢复 ${res.reaped_count} 个卡住的批次并释放锁`
          : '巡检完成：没有卡住的批次，运行状态正常'
      )
      onGlobalRefresh?.()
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
      if (!dryRun) onGlobalRefresh?.()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '执行周五精简失败') })
    } finally {
      setDreamBusy(false)
    }
  }

  const sched = data?.scheduler
  const metrics = data?.metrics
  const policy = data?.policy
  const recovery = data?.daemons.recovery
  const feishu = data?.daemons.feishu
  const isRunning = Boolean(sched?.running)
  const isLocked = Boolean(data?.lock)
  const missedToday = Boolean(sched?.missed_today)

  // Expose actions and status upward to SettingsPage (Ctrl/Cmd+S, header save, tab badge)
  useEffect(() => {
    if (!actionsRef) return
    actionsRef.current = {
      saveAll: handleSaveAll,
      discardAll: handleDiscardAll,
      refresh: () => load(false, true),
    }
    return () => {
      actionsRef.current = null
    }
  }, [actionsRef, handleSaveAll, handleDiscardAll, load])

  const canSaveAll = !(approvalDirty && showSmartControls && parsedThreshold === null)

  useEffect(() => {
    onStatusChange?.({
      dirty: anyDirty,
      saving: anySaving,
      canSave: canSaveAll,
      refreshing,
      missedToday,
      running: isRunning,
      humanSchedule: sched?.human_schedule || '',
    })
  }, [
    onStatusChange,
    anyDirty,
    anySaving,
    canSaveAll,
    refreshing,
    missedToday,
    isRunning,
    sched?.human_schedule,
  ])

  if (loading && !data) {
    return <ScheduleSkeleton />
  }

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
    if (metrics.today_passed_count > 0) return 'text-ok-ink'
    if (metrics.today_failed_count > 0) return 'text-hot'
    return 'text-ink-2'
  })()

  const scrollToValves = () => {
    const el = document.getElementById('safety-valves-section')
    el?.scrollIntoView({ behavior: preferredScrollBehavior(), block: 'start' })
  }

  return (
    <div key="tab-schedule" className="animate-tab-enter space-y-5">
      {error && (
        <div className="animate-shake rounded-[var(--radius-card)] border border-hot/30 bg-hot-soft px-4 py-2.5 text-[13px] text-hot">
          {error}
        </div>
      )}

      {policy && !policy.workflow_enabled && (
        <div className="rounded-[var(--radius-card)] border border-amber/35 bg-amber-soft px-4 py-2.5 text-[13px] text-amber-ink flex flex-wrap items-center justify-between gap-2">
          <div className="inline-flex items-center gap-2 min-w-0">
            <ShieldAlert className="w-4 h-4 shrink-0" />
            <span>
              后台自动整理总开关（<code className="mono text-[12px]">workflow_enabled</code>）当前已关闭，定时与手动任务均会暂停。
            </span>
          </div>
          <button
            type="button"
            onClick={scrollToValves}
            className="pressable inline-flex items-center gap-1 h-7 px-2.5 rounded-[var(--radius-mark)] bg-amber text-amber-contrast text-[12px] font-semibold hover:opacity-90 shrink-0"
          >
            <span>定位到安全阀</span>
          </button>
        </div>
      )}

      {missedFire && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-amber/45 bg-amber-soft px-4 py-3"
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
              onClick={() => void handleManualRun('auto')}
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

      {/* 1. Live Scheduler Status Strip */}
      <div className="wb-kpi-strip grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-line">
        <div className="px-4 py-3.5 space-y-1">
          <div className="text-[11.5px] font-medium text-ink-4">调度运行态</div>
          <div
            className={`flex items-center gap-1.5 text-[13.5px] font-semibold ${
              isRunning ? 'text-ink' : sched?.enabled ? 'text-amber-ink' : 'text-ink-3'
            }`}
          >
            <span
              className={
                isRunning
                  ? 'status-dot-live bg-ok shrink-0'
                  : 'size-1.5 rounded-full bg-ink-4 shrink-0'
              }
            />
            <span className="truncate">
              {isRunning
                ? '按排程自动运行'
                : sched?.enabled && !sched.role_active
                  ? '后台服务未常驻（仅保存排程）'
                  : '已暂停'}
            </span>
          </div>
          <div className="text-[12px] text-ink-3 truncate">
            {sched?.human_schedule}
            {sched?.friday_weekly_enabled ? ' · 含周五精简' : ''}
          </div>
        </div>

        <div className="px-4 py-3.5 space-y-1">
          <div className="text-[11.5px] font-medium text-ink-4">下次计划触发</div>
          <div className="num text-[13.5px] font-semibold text-ink">
            {sched?.next_run_at
              ? formatShanghaiTimestamp(sched.next_run_at)
              : sched?.preview_next_run_at
                ? `暂停中（开启后 ${formatShanghaiTimestamp(sched.preview_next_run_at)}）`
                : '未排程'}
          </div>
          <div className="num text-[12px] text-ink-4 truncate">
            上次：{formatShanghaiTimestamp(sched?.last_scheduled_run_at || sched?.last_run_at)}
          </div>
        </div>

        <div className="px-4 py-3.5 space-y-1">
          <div className="text-[11.5px] font-medium text-ink-4">服务进程启动</div>
          <div className="num text-[13.5px] font-semibold text-ink">
            {formatShanghaiTimestamp(sched?.started_at)}
          </div>
          <div className="text-[12px] text-ink-4">
            {sched?.role_active ? 'serve 常驻角色运行中' : '非 serve 模式（无后台守护）'}
          </div>
        </div>

        <div className="px-4 py-3.5 space-y-1">
          <div className="text-[11.5px] font-medium text-ink-4">
            漏跑补跑与今日（{metrics?.today_date || '—'}）
          </div>
          <div className="num text-[13.5px] font-semibold text-ink">
            宽限 {catchupWindow} · 自动补跑{catchupStateLabel}
          </div>
          <div className={`text-[12px] truncate num ${todayColorClass}`} title={todayHeadline}>
            {todayHeadline} · 待整理 {queuedCount ?? metrics?.pending_sessions ?? 0} 段
          </div>
        </div>
      </div>

      {/* 2. Master Scheduler Toggle & Hot-Reload Cron Editor */}
      <section className="card divide-y divide-line">
        <div className="p-5 flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="text-[14.5px] font-semibold text-ink">后台定时总开关</h2>
              <span className="wb-meta num">
                累计定时通过 <AnimatedNumber value={metrics?.total_scheduled_passed ?? 0} /> /{' '}
                <AnimatedNumber value={metrics?.total_scheduled_runs ?? 0} /> 次
              </span>
            </div>
            <p className="mt-1 text-[12.5px] text-ink-3">
              到点按上海时间自动整理对话并按审批策略落盘；开关与排程保存后立即热重载，无需重启服务。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3 shrink-0">
            <div className="flex items-center gap-2">
              <span className="text-[12.5px] font-medium text-ink-2">
                {togglingScheduler ? '切换中…' : sched?.enabled ? '已开启' : '已暂停'}
              </span>
              <Switch
                checked={Boolean(sched?.enabled)}
                disabled={anySaving}
                onChange={(next) => void handleToggleAuto(next)}
                ariaLabel="自动执行总开关"
              />
            </div>
            <button
              type="button"
              disabled={Boolean(runningPhase) || isLocked}
              onClick={() => void handleManualRun('auto')}
              className="btn-secondary"
            >
              {runningPhase === 'auto' ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Play className="w-3.5 h-3.5 text-accent" />
              )}
              <span>{isLocked ? '已有批次整理中' : '立即整理一轮'}</span>
            </button>
          </div>
        </div>

        <div className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0">
              <h3 className="text-[14px] font-semibold text-ink">定时触发时间（热重载）</h3>
              <p className="mt-0.5 text-[12.5px] text-ink-3">
                选择常用频率与上海时间，或切换到自定义 5 段 Cron 表达式，保存后立即热重载。
              </p>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {cronDirty && (
                <button
                  type="button"
                  disabled={anySaving}
                  onClick={() => data && syncCronDraftFromSnapshot(data)}
                  className="btn-secondary"
                >
                  还原
                </button>
              )}
              <button
                type="button"
                disabled={!cronDirty || anySaving}
                onClick={() => void handleSaveCron()}
                className="btn-primary-action h-8 rounded-[var(--radius-control)] px-3.5 text-[12.5px]"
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

          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label className="block text-[12px] font-medium text-ink-3 mb-1">触发频率</label>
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
                  <label className="block text-[12px] font-medium text-ink-3 mb-1">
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
                  <label className="block text-[12px] font-medium text-ink-3 mb-1">分钟</label>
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
                <div className="h-9 flex items-center pl-1">
                  <span className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-ink-2">
                    <Clock className="w-3.5 h-3.5 text-accent" />
                    <span>{humanPreview(preset, hour, minute)}</span>
                  </span>
                </div>
              </>
            )}
          </div>

          <Collapse open={preset === 'custom'}>
            <div className="pt-1">
              <label className="block text-[12px] font-medium text-ink-3 mb-1">
                自定义 5 段 Cron 表达式（分 时 日 月 周）
              </label>
              <input
                type="text"
                value={cronDraft}
                onChange={(e) => handleCronInput(e.target.value)}
                placeholder="0 20 * * *"
                className="field-input h-9 w-full max-w-md mono px-3 text-[13px]"
              />
            </div>
          </Collapse>
        </div>

        <div className="px-5 py-2.5 flex flex-wrap items-center justify-between gap-2 bg-bg-sunk/40 text-[12px] text-ink-3">
          <div className="wb-meta">
            <span>执行模型：{formatRunnerMode(policy?.runner_mode || 'dry_run')}</span>
            <span className="wb-dot-sep">
              当前生效审批：{labelOf(APPROVAL_MODE_LABELS, effectiveApprovalMode)}
              {smartPolicySummary ? `（${smartPolicySummary}）` : ''}
            </span>
          </div>
          <div className="flex items-center gap-3">
            <button
              type="button"
              disabled={refreshing}
              onClick={() => void load(false, true)}
              className="pressable inline-flex items-center gap-1 text-ink-3 hover:text-ink"
            >
              <RefreshCw className={`w-3 h-3 ${refreshing ? 'animate-spin' : ''}`} />
              <span>刷新状态</span>
            </button>
            {onNavigate && (
              <button
                type="button"
                onClick={() => onNavigate('settings', { settingsTab: 'storage' })}
                className="pressable inline-flex items-center gap-0.5 text-accent-ink font-medium hover:underline"
              >
                <span>目录与模型</span>
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        </div>
      </section>

      {/* 3. Smart Approval Stratification + 4 Safety Valves */}
      <section id="safety-valves-section" className="card divide-y divide-line">
        <div className="p-5 flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <Shield className="w-4 h-4 text-accent shrink-0" />
              <h2 className="text-[14.5px] font-semibold text-ink">智能审批分层与四道安全阀</h2>
            </div>
            <p className="mt-0.5 text-[12.5px] text-ink-3">
              安全阀具有最高裁决权，写入前护栏始终优先于自动模式；修改支持 Ctrl / Cmd + S 原子保存至{' '}
              <code className="mono text-[11.5px] text-ink-2">flywheel.yaml</code>。
            </p>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {governanceDirty && (
              <button
                type="button"
                disabled={anySaving}
                onClick={handleDiscardGovernance}
                className="btn-secondary"
              >
                还原
              </button>
            )}
            <button
              type="button"
              disabled={
                !governanceDirty ||
                anySaving ||
                (approvalDirty && showSmartControls && parsedThreshold === null)
              }
              onClick={() => void handleSaveGovernance()}
              className="btn-primary-action h-8 rounded-[var(--radius-control)] px-3.5 text-[12.5px]"
            >
              {savingGovernance ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Check className="w-3.5 h-3.5" />
              )}
              <span>{governanceDirty ? '保存审批与安全阀' : '已生效'}</span>
            </button>
          </div>
        </div>

        {/* Sub-part A: Smart Approval Stratification */}
        <div className="p-5 space-y-4">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label
                htmlFor="settings-approval-mode"
                className="block text-[12px] font-medium text-ink-3 mb-1"
              >
                写入审批策略
              </label>
              <select
                id="settings-approval-mode"
                value={approvalModeDraft}
                disabled={anySaving}
                onChange={(e) => setApprovalModeDraft(e.target.value)}
                className="field-input h-9 px-2.5 text-[13px]"
              >
                <option value="smart">智能审批（按敏感级别分层放行）</option>
                <option value="always">每次确认（全部写入挂起审批）</option>
                <option value="auto">全部自动（受下方「自动审批安全阀」约束）</option>
              </select>
            </div>
            {approvalModeDraft === 'auto' && !valvesDraft.autoApproveWrites && (
              <span className="inline-flex h-9 items-center gap-1.5 text-[12px] font-medium text-amber-ink">
                <span className="size-1.5 rounded-full bg-amber shrink-0" />
                安全阀生效：「允许全自动落盘」关闭，当前将自动降级为「智能审批」执行
              </span>
            )}
          </div>

          <Collapse open={showSmartControls}>
            <div className="border-t border-line-soft pt-1 divide-y divide-line-soft">
              <div className="py-3 flex items-center justify-between gap-4">
                <div className="min-w-0">
                  <div className="text-[13px] font-medium text-ink">事故卡自动放行</div>
                  <p className="mt-0.5 text-[12px] text-ink-4">
                    非私密、非破坏性的协作事故卡在智能审批下自动放行落盘。
                  </p>
                </div>
                <Switch
                  size="sm"
                  checked={smartIncidentsDraft}
                  disabled={anySaving}
                  onChange={setSmartIncidentsDraft}
                  ariaLabel="事故卡自动放行"
                />
              </div>

              <div className="py-3 flex items-center justify-between gap-4">
                <div className="min-w-0">
                  <div className="text-[13px] font-medium text-ink">非涉密项目配置页自动放行</div>
                  <p className="mt-0.5 text-[12px] text-ink-4">
                    放行不含凭据且未标记私密的项目配置页；既有私密页仍强制审批。
                  </p>
                </div>
                <Switch
                  size="sm"
                  checked={smartProjectConfigDraft}
                  disabled={anySaving}
                  onChange={setSmartProjectConfigDraft}
                  ariaLabel="非涉密项目配置页自动放行"
                />
              </div>

              <div className="py-3 flex items-center justify-between gap-4">
                <div className="min-w-0">
                  <div className="text-[13px] font-medium text-ink">同批常规与重大分流执行</div>
                  <p className="mt-0.5 text-[12px] text-ink-4">
                    常规项自动落盘，仅重大项推审批；取消分流子批不回退已结算对话。
                  </p>
                </div>
                <Switch
                  size="sm"
                  checked={splitRoutineDraft}
                  disabled={anySaving}
                  onChange={setSplitRoutineDraft}
                  ariaLabel="同批常规与重大分流执行"
                />
              </div>

              <div className="py-3 flex items-center justify-between gap-4">
                <div className="min-w-0">
                  <label
                    htmlFor="settings-high-write-threshold"
                    className="block text-[13px] font-medium text-ink"
                  >
                    自动放行条数阈值
                  </label>
                  <p className="mt-0.5 text-[12px] text-ink-4">
                    单批常规写入超过此值时挂起人工审批（1–32 项）。
                  </p>
                  {parsedThreshold === null && (
                    <p className="mt-1 text-[11.5px] text-hot">请输入 1 至 32 之间的整数</p>
                  )}
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <input
                    id="settings-high-write-threshold"
                    type="number"
                    min={1}
                    max={32}
                    step={1}
                    disabled={anySaving}
                    value={thresholdDraft}
                    onChange={(e) => setThresholdDraft(e.target.value)}
                    aria-label="自动放行条数阈值"
                    className={`field-input h-8 w-16 num px-2 text-right text-[13px] ${
                      parsedThreshold === null ? 'field-input-error' : ''
                    }`}
                  />
                  <span className="text-[12px] text-ink-3">项</span>
                </div>
              </div>

              <div className="pt-3 flex items-center gap-2 text-[12px] text-ink-3">
                <Shield className="w-3.5 h-3.5 text-accent shrink-0" />
                <span>
                  硬护栏：Skill 新建/追加、删除/覆盖核心、含凭据/私密页始终由人工审批。
                </span>
              </div>
            </div>
          </Collapse>
        </div>

        {/* Sub-part B: 4 Safety Valves */}
        <div className="p-5 space-y-2">
          <div className="flex flex-wrap items-baseline justify-between gap-2 pb-1">
            <h3 className="text-[13.5px] font-semibold text-ink">四道运行安全阀（safety_valves）</h3>
            <span className="wb-meta">关闭任一安全阀即触发一票否决</span>
          </div>

          <div className="divide-y divide-line-soft">
            <div className="py-3 flex items-center justify-between gap-4">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[13px] font-medium text-ink">开启后台自动整理总开关</span>
                  <code className="mono text-[11.5px] text-ink-4">workflow_enabled</code>
                </div>
                <p className="mt-0.5 text-[12px] text-ink-4">
                  关闭后，所有定时触发、漏跑补跑与手动批次整理均会暂停。
                </p>
              </div>
              <Switch
                size="sm"
                checked={valvesDraft.workflowEnabled}
                disabled={anySaving || !valvesBaseline}
                onChange={(next) => setValveField('workflowEnabled', next)}
                ariaLabel="开启后台自动整理总开关"
              />
            </div>

            <div className="py-3 flex items-center justify-between gap-4">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[13px] font-medium text-ink">允许全自动落盘（自动审批安全阀）</span>
                  <code className="mono text-[11.5px] text-ink-4">auto_approve_writes</code>
                </div>
                <p className="mt-0.5 text-[12px] text-ink-4">
                  仅当此开关开启时「全部自动」审批模式才会生效；关闭时「全部自动」会被强制降级为「智能审批」。
                </p>
              </div>
              <Switch
                size="sm"
                checked={valvesDraft.autoApproveWrites}
                disabled={anySaving || !valvesBaseline}
                onChange={(next) => setValveField('autoApproveWrites', next)}
                ariaLabel="允许全自动落盘"
              />
            </div>

            <div className="py-3 flex items-center justify-between gap-4">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[13px] font-medium text-ink">允许调用模型与本地 CLI 执行器</span>
                  <code className="mono text-[11.5px] text-ink-4">model_execution_enabled</code>
                </div>
                <p className="mt-0.5 text-[12px] text-ink-4">
                  控制 P02/P03 是否允许调用外部模型 API 或本地 CLI；关闭后仅允许本地演练（无静默降级）。
                </p>
              </div>
              <Switch
                size="sm"
                checked={valvesDraft.modelExecutionEnabled}
                disabled={anySaving || !valvesBaseline}
                onChange={(next) => setValveField('modelExecutionEnabled', next)}
                ariaLabel="允许调用模型与本地 CLI 执行器"
              />
            </div>

            <div className="py-3 flex items-center justify-between gap-4">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[13px] font-medium text-ink">允许审批后追加写入本地 Skill 文件</span>
                  <code className="mono text-[11.5px] text-ink-4">skill_write_enabled</code>
                </div>
                <p className="mt-0.5 text-[12px] text-ink-4">
                  开启后，经人工批准的 Skill 建议可创建或只增不删地追加至本地 SKILL.md。
                </p>
              </div>
              <Switch
                size="sm"
                checked={valvesDraft.skillWriteEnabled}
                disabled={anySaving || !valvesBaseline}
                onChange={(next) => setValveField('skillWriteEnabled', next)}
                ariaLabel="允许审批后追加写入本地 Skill 文件"
              />
            </div>
          </div>
        </div>
      </section>

      {/* 4. Weekly Dream Consolidation */}
      <div className="space-y-3">
        <div className="card px-5 py-4 flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-0 flex-1">
            <div className="text-[13.5px] font-semibold text-ink">
              周五定时整理附带规则与笔记体检
            </div>
            <p className="mt-0.5 text-[12px] text-ink-4">
              开启后，每周五定时整理结束时自动休眠 14 天零命中的试运行规则、停放长期未命中规则并标记过保鲜期笔记（热生效）。
            </p>
          </div>
          <div className="flex items-center gap-3 shrink-0">
            <button
              type="button"
              disabled={Boolean(runningPhase) || isLocked}
              onClick={() => void handleManualRun('weekly')}
              className="btn-secondary"
            >
              {runningPhase === 'weekly' && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>单独跑周复盘</span>
            </button>
            <Switch
              size="sm"
              checked={Boolean(sched?.friday_weekly_enabled)}
              disabled={anySaving}
              onChange={(next) => void handleToggleFridayWeekly(next)}
              ariaLabel="周五自动附带精简体检"
            />
          </div>
        </div>

        <AutomationsDreamCard
          dreamStatus={dreamStatus}
          dreamResult={dreamResult}
          dreamBusy={dreamBusy}
          onDreamAction={(dryRun) => void handleDreamAction(dryRun)}
        />
      </div>

      {/* 5. Bottom Compact 2-Row Daemon Watchdogs */}
      <AutomationsWatchdogsSection
        recovery={recovery}
        feishu={feishu}
        recovering={recovering}
        onRecoveryNow={() => void handleRecoveryNow()}
        onNavigate={onNavigate}
      />

      {/* Sticky Dirty Bar for unsaved Cron / Approval / Safety Valve edits */}
      {anyDirty && (
        <div className="sticky bottom-4 z-20 flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-line-strong bg-surface/95 px-4 py-2.5 shadow-[var(--shadow-soft)] backdrop-blur-md">
          <span className="inline-flex items-center gap-2 text-[12.5px] font-medium text-ink">
            <span className="size-2 rounded-full bg-amber shrink-0" />
            <span>
              有未保存的
              {cronDirty && governanceDirty
                ? '排程与审批安全阀'
                : cronDirty
                  ? '定时排程'
                  : '审批与安全阀'}
              修改
            </span>
            <span className="hidden sm:inline text-[12px] font-normal text-ink-4">
              （支持 Ctrl / Cmd + S 快捷保存）
            </span>
          </span>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              disabled={anySaving}
              onClick={handleDiscardAll}
              className="btn-secondary"
            >
              放弃修改
            </button>
            <button
              type="button"
              disabled={
                anySaving || (approvalDirty && showSmartControls && parsedThreshold === null)
              }
              onClick={() => void handleSaveAll()}
              className="btn-primary-action h-8 rounded-[var(--radius-control)] px-3.5 text-[12.5px]"
            >
              {anySaving ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Save className="w-3.5 h-3.5" />
              )}
              <span>{anySaving ? '保存中…' : '保存修改'}</span>
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
