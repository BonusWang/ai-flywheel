import React, { useEffect, useState } from 'react'
import {
  Activity,
  Archive,
  CheckCircle2,
  Layers,
  Loader2,
  Play,
  Shield,
} from 'lucide-react'
import type { NavigateFn } from '../App'
import { api } from '../api'
import { ActionQueueCard } from '../components/home/ActionQueueCard'
import { LatestRunSummaryCard } from '../components/home/LatestRunSummaryCard'
import { useHomeApproval } from '../components/home/useHomeApproval'
import { PageHeader, PageShell } from '../components/PageLayout'
import { groupRetroItems } from '../components/rules/cluesUtils'
import { CoreCardModal } from '../components/rules/CoreCardModal'
import { AnimatedNumber } from '../components/ui/AnimatedNumber'
import { useToast } from '../components/ui/Toast'
import { BatchApprovalDrawer } from '../components/workflows/BatchApprovalDrawer'
import { errorMessage } from '../lib/errors'
import {
  APPROVAL_MODE_LABELS,
  deliverySummary,
  formatShanghaiToday,
  labelOf,
} from '../lib/labels'
import type {
  AutomationsSnapshot,
  CoreCardPayload,
  GrowthMetricsLive,
  OverviewResponse,
  QueueSummary,
  RuleAuditReport,
} from '../types'

interface Props {
  overview: OverviewResponse | null
  onNavigate: NavigateFn
  onGlobalRefresh?: () => void
}

function HomeSkeleton() {
  return (
    <PageShell busy>
      <div className="flex flex-wrap items-end justify-between gap-3 pb-3.5 border-b border-line">
        <div className="space-y-2">
          <div className="skeleton-block h-7 w-32" />
          <div className="skeleton-block h-4 w-72 max-w-full" />
        </div>
        <div className="flex items-center gap-2">
          <div className="skeleton-block h-8 w-24" />
          <div className="skeleton-block h-8 w-28" />
        </div>
      </div>
      <div className="rounded-[var(--radius-card)] border border-line bg-panel-quiet px-3.5 py-2.5">
        <div className="skeleton-block h-4 w-80 max-w-full" />
      </div>
      <div className="card p-4 space-y-2.5">
        <div className="skeleton-block h-4 w-28" />
        <div className="skeleton-block h-9 w-full" />
      </div>
      <div className="wb-kpi-strip grid-cols-1 sm:grid-cols-3 divide-y divide-line sm:divide-y-0 sm:divide-x">
        {[0, 1, 2].map((i) => (
          <div key={i} className="px-4 py-3.5 space-y-2">
            <div className="skeleton-block h-3.5 w-20" />
            <div className="skeleton-block h-6 w-24" />
            <div className="skeleton-block h-3 w-32" />
          </div>
        ))}
      </div>
      <div className="card p-4 space-y-3">
        <div className="skeleton-block h-5 w-40" />
        <div className="skeleton-block h-4 w-full" />
        <div className="skeleton-block h-4 w-5/6" />
        <div className="skeleton-block h-4 w-3/4" />
      </div>
    </PageShell>
  )
}

export const HomePage: React.FC<Props> = ({ overview, onNavigate, onGlobalRefresh }) => {
  const toast = useToast()
  const [automations, setAutomations] = useState<AutomationsSnapshot | null>(null)
  const [growth, setGrowth] = useState<GrowthMetricsLive | null>(null)
  const [ruleAudit, setRuleAudit] = useState<RuleAuditReport | null>(null)
  const [highPriorityMistakeCount, setHighPriorityMistakeCount] = useState<number | null>(null)
  const [manualRetroCount, setManualRetroCount] = useState(0)
  const [ready, setReady] = useState(false)
  const [coreCard, setCoreCard] = useState<CoreCardPayload | null>(null)
  const [coreCardLoading, setCoreCardLoading] = useState(true)
  const [showCoreCardModal, setShowCoreCardModal] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [startingRun, setStartingRun] = useState(false)
  const [syncedQueueSummary, setSyncedQueueSummary] = useState<QueueSummary | null>(null)

  const approval = useHomeApproval({
    latestRun: overview?.latest_run ?? null,
    onGlobalRefresh,
  })

  useEffect(() => {
    setSyncedQueueSummary(null)
  }, [overview?.queue_summary])

  const runsTotal = overview?.metrics.workflow_runs_total
  const preflightCount = overview?.metrics.preflight_activations
  const latestRunId = overview?.latest_run?.run_id
  const latestRunStatus = overview?.latest_run?.status
  const overviewQueued = overview?.queue_summary?.by_status?.queued
  const openRetroTotal = overview?.metrics.open_retro_count
  const rulesTotal = overview?.metrics.rules_total

  useEffect(() => {
    let cancelled = false
    Promise.all([
      api.automations().catch(() => null),
      api.growthMetrics().catch(() => null),
      api.coreCard().catch(() => null),
      api.auditRules().catch(() => null),
      api.listObservations().catch(() => null),
      api.listRetro().catch(() => null),
    ]).then(([aRes, gRes, cRes, auditRes, obsRes, retroRes]) => {
      if (cancelled) return
      if (aRes) setAutomations(aRes)
      if (gRes) setGrowth(gRes.live)
      if (cRes) setCoreCard(cRes)
      if (auditRes) setRuleAudit(auditRes)
      if (obsRes) {
        const count = obsRes.observations.filter(
          (o) =>
            o.status === 'observing' &&
            (o.severity_grade === 'red_silent' || o.occurrence_count >= 3)
        ).length
        setHighPriorityMistakeCount(count)
      }
      if (retroRes) {
        const manualCount = groupRetroItems(retroRes.items, 'open', '').filter(
          (g) => !g.hasQueuedSession
        ).length
        setManualRetroCount(manualCount)
      }
      setCoreCardLoading(false)
      setReady(true)
    })
    return () => {
      cancelled = true
    }
  }, [
    runsTotal,
    preflightCount,
    latestRunId,
    latestRunStatus,
    overviewQueued,
    openRetroTotal,
    rulesTotal,
  ])

  if (!overview) {
    return <HomeSkeleton />
  }

  const { site, metrics, latest_run, safety_valves, workflow_lock } = overview
  const brand = site.brand

  const activeQueueSummary = syncedQueueSummary ?? overview.queue_summary
  const queuedCount = activeQueueSummary?.by_status?.queued ?? metrics.sessions_pending
  const estimatedBatches = activeQueueSummary?.estimated_batches

  const verifiedRules = metrics.rules_by_status.verified_active || 0
  const unverifiedRules = metrics.rules_by_status.unverified_active || 0
  const parkedRules = metrics.rules_by_status.parked || 0
  const activeRulesCount = verifiedRules + unverifiedRules
  const maxActiveRules = ruleAudit?.max_active_rules ?? 15
  const rulesOverCap = activeRulesCount > maxActiveRules

  const sched = automations?.scheduler
  const policy = automations?.policy
  const cleanHumanSchedule = sched ? sched.human_schedule.replace('（上海时间）', '') : ''
  const scheduleSummaryText = sched
    ? sched.enabled
      ? `${cleanHumanSchedule}${sched.friday_weekly_enabled ? ' · 含周五精简' : ''}`
      : '定时暂停'
    : '调度读取中…'

  const queueKpiSubtext = sched
    ? sched.enabled
      ? `${estimatedBatches && estimatedBatches > 0 ? `约 ${estimatedBatches} 轮 · ` : ''}${cleanHumanSchedule}`
      : estimatedBatches && estimatedBatches > 0
        ? `预计约 ${estimatedBatches} 轮 · 定时暂停`
        : '自动调度已暂停'
    : '读取调度中…'

  const effectiveApprovalLabel = policy
    ? labelOf(
        APPROVAL_MODE_LABELS,
        policy.effective_approval_mode,
        policy.effective_approval_mode
      )
    : safety_valves.auto_approve_writes
      ? '全部自动'
      : '智能审批'

  const coreCardToneClass =
    coreCard && coreCard.lines >= 200
      ? 'text-hot font-medium'
      : coreCard && coreCard.lines >= 170
        ? 'text-amber-ink font-medium'
        : 'text-ink-2'

  const handleOpenCoreCard = () => {
    setShowCoreCardModal(true)
    if (!coreCard && !coreCardLoading) {
      setCoreCardLoading(true)
      api
        .coreCard()
        .then((cRes) => setCoreCard(cRes))
        .catch(() => {})
        .finally(() => setCoreCardLoading(false))
    }
  }

  const handleSyncArchives = async () => {
    if (syncing) return
    setSyncing(true)
    try {
      const res = await api.syncQueue()
      if (res.summary) setSyncedQueueSummary(res.summary)
      const report = res.sync ?? {}
      const scanned = Number(report.scanned ?? 0)
      const enqueued = Number(report.enqueued ?? 0)
      const excluded = Number(report.excluded ?? 0)
      toast.push(
        enqueued > 0
          ? `已同步归档：扫描 ${scanned} 个文件，新加入 ${enqueued} 段待整理对话${
              excluded > 0 ? `（跳过 ${excluded} 段闲聊）` : ''
            }`
          : `已同步归档：扫描 ${scanned} 个文件，没有新的待整理对话`
      )
      onGlobalRefresh?.()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '同步归档失败') })
    } finally {
      setSyncing(false)
    }
  }

  const handleStartRun = async () => {
    if (startingRun) return
    setStartingRun(true)
    try {
      const res = await api.startRun(
        { phase: 'auto', auto_approve: null },
        { background: true }
      )
      toast.push({ tone: 'info', message: '已启动新一轮整理，进度将实时同步' })
      onGlobalRefresh?.()
      const runId = res.run?.run_id ?? res.run_id ?? undefined
      onNavigate('runs', runId ? { runsTab: 'pipeline', runId } : { runsTab: 'pipeline' })
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '启动整理失败') })
    } finally {
      setStartingRun(false)
    }
  }

  return (
    <PageShell>
      {/* 1. Crisp Workbench PageHeader */}
      <PageHeader
        title="今日"
        meta={<span className="num text-[12px] text-ink-4">{formatShanghaiToday()}</span>}
        subtitle={`${brand.name} · 聚焦待拍板事项与运行脉搏，常规整理按计划自动完成。`}
        actions={
          <>
            <button
              type="button"
              onClick={handleSyncArchives}
              disabled={syncing || startingRun}
              className="btn-secondary"
            >
              {syncing ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Archive className="w-3.5 h-3.5 text-ink-3" />
              )}
              <span>{syncing ? '同步中…' : '同步归档'}</span>
            </button>
            <button
              type="button"
              onClick={handleStartRun}
              disabled={startingRun}
              className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12.5px]"
            >
              {startingRun ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Play className="w-3.5 h-3.5" />
              )}
              <span>{startingRun ? '启动中…' : '立即整理一轮'}</span>
            </button>
          </>
        }
      />

      {/* 2. Quiet Inline Runtime Pulse Strip */}
      <section
        aria-label="运行脉搏"
        className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-[var(--radius-card)] border border-line bg-panel-quiet px-3.5 py-2"
      >
        <div className="wb-meta">
          <button
            type="button"
            onClick={() => onNavigate('settings', { settingsTab: 'schedule' })}
            className="pressable inline-flex items-center gap-1.5 text-ink-2 hover:text-ink"
          >
            <span
              className={`size-1.5 shrink-0 rounded-full ${
                sched?.missed_today
                  ? 'bg-amber'
                  : sched?.enabled
                    ? 'bg-ok'
                    : sched
                      ? 'bg-ink-4/50'
                      : 'bg-line-strong'
              }`}
            />
            <span>{scheduleSummaryText}</span>
            {sched?.missed_today && (
              <span className="text-[11.5px] font-medium text-amber-ink">今日待补跑</span>
            )}
          </button>

          <span aria-hidden="true" className="select-none text-line-strong">
            ·
          </span>

          <button
            type="button"
            onClick={() => onNavigate('settings', { settingsTab: 'schedule' })}
            className="pressable inline-flex items-center gap-1.5 text-ink-3 hover:text-ink"
          >
            <span>{effectiveApprovalLabel}</span>
            {!safety_valves.workflow_enabled && (
              <span className="text-[11.5px] font-medium text-amber-ink">自动整理已关</span>
            )}
          </button>

          <span aria-hidden="true" className="select-none text-line-strong">
            ·
          </span>

          <button
            type="button"
            onClick={handleOpenCoreCard}
            className={`pressable inline-flex items-center gap-1.5 hover:text-accent-ink ${coreCardToneClass}`}
          >
            <Layers className="w-3.5 h-3.5 text-ink-4 shrink-0" />
            <span className="num">
              {coreCard ? `速查卡 ${coreCard.lines}/200 行` : '速查卡'}
            </span>
          </button>
        </div>

        {workflow_lock && (
          <button
            type="button"
            onClick={() =>
              onNavigate('runs', { runsTab: 'pipeline', runId: workflow_lock.run_id })
            }
            className="pressable inline-flex items-center gap-1.5 rounded-full bg-accent-soft px-2.5 py-0.5 text-[11.5px] font-medium text-accent-ink hover:opacity-90"
          >
            <span className="status-dot-live bg-accent" />
            <span>批次执行中</span>
          </button>
        )}
      </section>

      {/* 3. Top 「待我拍板」 Action Queue (with in-place BatchApprovalDrawer) */}
      <ActionQueueCard
        latestRun={latest_run}
        growth={growth}
        highPriorityMistakeCount={highPriorityMistakeCount}
        manualRetroCount={manualRetroCount}
        ready={ready}
        onOpenApproval={approval.openApproval}
        onNavigate={onNavigate}
      />

      {/* 4. Compact 3-Column KPI Strip */}
      <section
        aria-label="关键指标"
        className="wb-kpi-strip grid-cols-1 sm:grid-cols-3 divide-y divide-line sm:divide-y-0 sm:divide-x"
      >
        <button
          type="button"
          onClick={() => onNavigate('runs', { runsTab: 'queue' })}
          className="group px-4 py-3.5 text-left transition-colors duration-[150ms] ease-[var(--ease-out-quint)] hover:bg-bg-sunk/60 focus-visible:relative focus-visible:z-10"
        >
          <div className="flex items-center justify-between gap-2 text-[11.5px] text-ink-4">
            <span className="transition-colors group-hover:text-ink-2">待整理对话</span>
            <Activity className="w-3.5 h-3.5 text-accent shrink-0" />
          </div>
          <div className="mt-1.5 text-[21px] font-bold leading-tight text-ink num">
            <AnimatedNumber value={queuedCount} />
            <span className="ml-1 text-[12px] font-normal text-ink-3">段排队</span>
          </div>
          <div className="mt-1 truncate text-[11.5px] text-ink-4">{queueKpiSubtext}</div>
        </button>

        <button
          type="button"
          onClick={() => onNavigate('rules', { rulesTab: 'rules' })}
          className="group px-4 py-3.5 text-left transition-colors duration-[150ms] ease-[var(--ease-out-quint)] hover:bg-bg-sunk/60 focus-visible:relative focus-visible:z-10"
        >
          <div className="flex items-center justify-between gap-2 text-[11.5px] text-ink-4">
            <span className="transition-colors group-hover:text-ink-2">活跃避坑规则</span>
            <Shield className="w-3.5 h-3.5 text-accent shrink-0" />
          </div>
          <div
            className={`mt-1.5 text-[21px] font-bold leading-tight num ${
              rulesOverCap ? 'text-hot' : 'text-ink'
            }`}
          >
            <AnimatedNumber value={activeRulesCount} />
            <span className="ml-1 text-[13px] font-normal text-ink-4">/ {maxActiveRules}</span>
          </div>
          <div className="mt-1 truncate text-[11.5px] text-ink-4 num">
            {verifiedRules} 已生效 · {unverifiedRules} 试运行
            {parkedRules > 0 ? ` · ${parkedRules} 停放` : ''}
          </div>
        </button>

        <button
          type="button"
          onClick={() => onNavigate('rules', { rulesTab: 'rules' })}
          className="group px-4 py-3.5 text-left transition-colors duration-[150ms] ease-[var(--ease-out-quint)] hover:bg-bg-sunk/60 focus-visible:relative focus-visible:z-10"
        >
          <div className="flex items-center justify-between gap-2 text-[11.5px] text-ink-4">
            <span className="transition-colors group-hover:text-ink-2">交付首次通过率</span>
            <CheckCircle2 className="w-3.5 h-3.5 text-ok shrink-0" />
          </div>
          <div className="mt-1.5 text-[21px] font-bold leading-tight text-ink num">
            {metrics.deliveries?.first_pass_rate != null ? (
              <AnimatedNumber value={metrics.deliveries.first_pass_rate} suffix="%" />
            ) : (
              <span className="text-[16px] font-semibold text-ink-3">暂无样本</span>
            )}
          </div>
          <div className="mt-1 truncate text-[11.5px] text-ink-4 num">
            {deliverySummary(metrics.deliveries)}
          </div>
          <div className="mt-1 text-[11.5px] text-ink-4 num">
            含实测通过项的回执占比 {metrics.real_verification_rate == null ? '暂无样本' : `${metrics.real_verification_rate}%`}
            （共 {metrics.natural_outcomes_total} 条）
          </div>
        </button>
      </section>

      {metrics.experience && <ExperienceSummary data={metrics.experience} />}

      {/* 5. Concise Latest Batch Conclusion */}
      <LatestRunSummaryCard
        latestRun={latest_run}
        onOpenApproval={approval.openApproval}
        onNavigate={onNavigate}
      />

      {/* In-Place Shared Batch Approval Drawer */}
      <BatchApprovalDrawer
        run={approval.run}
        open={approval.open}
        approvedIndices={approval.approvedIndices}
        busy={approval.busy}
        feishuLabel={approval.feishuLabel}
        onClose={approval.closeApproval}
        onToggleIndex={approval.toggleIndex}
        onSelectAll={approval.selectAll}
        onApprove={approval.approve}
        onReject={approval.reject}
      />

      {/* Shared Core Card Modal */}
      <CoreCardModal
        open={showCoreCardModal}
        card={coreCard}
        loading={coreCardLoading}
        onClose={() => setShowCoreCardModal(false)}
        onRebuilt={setCoreCard}
      />
    </PageShell>
  )
}

function ExperienceSummary({ data }: { data: NonNullable<OverviewResponse['metrics']['experience']> }) {
  const recurred = data.recurred ?? 0
  const opportunities = recurred + (data.clear ?? 0)
  const delivered = data.delivered ?? 0
  return (
    <details className="rounded-xl border border-line bg-surface px-4 py-3 text-sm text-ink-2">
      <summary className="cursor-pointer font-medium text-ink">
        经验复用 · {data.deliveries} 项自然交付
        <span className="ml-3 text-xs text-ink-3">
          {opportunities ? `同根因复发 ${recurred} / ${opportunities}` : '暂无可判定复发机会'}
        </span>
      </summary>
      <div className="mt-3 grid gap-2 text-xs leading-5 num sm:grid-cols-2">
        <p>推荐送达 {delivered} / {data.recommended ?? 0} · 送达未知 {data.delivery_unknown ?? 0}</p>
        <p>送达后已读 {data.read ?? 0} / {delivered} · 阅读未知 {data.read_unknown ?? 0}</p>
        <p>采用后实测有效 {data.effective ?? 0} / {data.adopted ?? 0} · 缺观察记录 {data.unobserved ?? 0} 项交付</p>
        <p>复发未知 {data.unknown ?? 0} · 排除 {data.excluded ?? 0} · 建议复查 {data.review} 篇 · 多次有效 {data.reuse} 篇</p>
      </div>
      <p className="mt-2 text-xs text-ink-3">
        最近 20 批 · 纠偏 {data.supply.correction ?? 0} · 成功方法 {data.supply.success ?? 0} · 合并 {data.supply.merged ?? 0} · 通过 {data.supply.approved ?? 0}
      </p>
      <p className="mt-2 text-xs text-ink-3">最近 200 条自然交付版本按交付去重。复发按交付内根因和条件计数。</p>
    </details>
  )
}
