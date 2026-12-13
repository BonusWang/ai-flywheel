import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, ArrowRight, Check, Loader2, Pause, Sparkles } from 'lucide-react'
import type { NavigateFn } from '../App'
import { api } from '../api'
import { PillTabs } from '../components/PageLayout'
import { StatusBadge } from '../components/StatusBadge'
import { useToast } from '../components/ui/Toast'
import { WRITE_KIND_LABELS, WriteDiff, writeGateReasons } from '../components/inbox/WriteDiff'
import { errorMessage } from '../lib/errors'
import {
  RULE_AUDIT_ACTION_LABELS,
  TRIGGER_LABELS,
  formatRelativeTime,
  formatShanghaiTimestamp,
  labelOf,
} from '../lib/labels'
import type {
  AutomationsSnapshot,
  DissentRecord,
  MistakeObservation,
  OutcomeRecord,
  OverviewResponse,
  QueueSummary,
  RuleAuditItem,
  RuleAuditReport,
  WorkflowRunRecord,
} from '../types'

type Section = 'all' | 'approval' | 'mistake' | 'dissent' | 'audit'

/** The unit of approval is the batch: a run is one batch, and it is approved or dropped whole. */
interface ApprovalItem {
  kind: 'approval'
  id: string
  at: string
  run: WorkflowRunRecord
}
interface MistakeItem {
  kind: 'mistake'
  id: string
  at: string
  obs: MistakeObservation
}
interface DissentItem {
  kind: 'dissent'
  id: string
  at: string
  dissent: DissentRecord
}
interface AuditItem {
  kind: 'audit'
  id: string
  at: string
  item: RuleAuditItem
}
type InboxItem = ApprovalItem | MistakeItem | DissentItem | AuditItem

const SECTIONS: ReadonlyArray<{ key: Section; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'approval', label: '待审批' },
  { key: 'mistake', label: '错题' },
  { key: 'dissent', label: '分歧' },
  { key: 'audit', label: '审计' },
]

const KIND_CLASS: Record<InboxItem['kind'], string> = {
  approval: 'border-amber/45 bg-amber-soft text-amber-ink',
  mistake: 'border-accent/35 bg-accent-soft text-accent-ink',
  dissent: 'border-line-strong bg-bg-muted text-ink-2',
  audit: 'border-line bg-surface-2 text-ink-3',
}

/** A mistake that was missed silently, or that keeps happening, is promoted before the rest. */
const mistakeRank = (obs: MistakeObservation): number =>
  obs.severity_grade === 'red_silent' ? 0 : obs.occurrence_count >= 3 ? 1 : 2
const AUDIT_RANK: Record<RuleAuditItem['action'], number> = {
  suggest_park: 0,
  merge: 1,
  demote_to_card: 2,
  graduate_to_code: 3,
  keep: 9,
}
const byNewest = (a: { created_at: string }, b: { created_at: string }) =>
  b.created_at.localeCompare(a.created_at)

const titleOf = (item: InboxItem): string => {
  switch (item.kind) {
    case 'approval':
      return `批次 ${item.run.batch_date || ''} #${item.run.batch_seq ?? '-'} · ${item.run.planned_writes.length} 项写入建议`
    case 'mistake':
      return item.obs.title
    case 'dissent':
      return item.dissent.target_title || item.dissent.target_id
    case 'audit':
      return item.item.title
  }
}

/** A day in Shanghai, the way `core/time_utils` counts one: every "today" on the page is this day. */
const shanghaiDay = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
})
const isRealPass = (outcome: OutcomeRecord): boolean =>
  outcome.checks.some((check) => check.kind === 'real' && check.result === 'pass')

const Key: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <kbd className="rounded-[3px] border border-line bg-bg-muted px-1.5 py-px font-sans text-[11px] text-ink-2">
    {children}
  </kbd>
)

/** One labelled line of a detail pane. */
const Fact: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div className="grid grid-cols-[96px_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-[12.5px]">
    <dt className="text-ink-4">{label}</dt>
    <dd className="whitespace-pre-wrap break-words text-ink-2">{children}</dd>
  </div>
)

/**
 * The Inbox: everything that waits for a person, in one list with one detail pane.
 *
 * The four readings on top say whether the work is verified, how full the rule slots are,
 * how much is queued and when the scheduler fires next. Below, a batch waiting for
 * approval is one item — it is approved or dropped as a whole, as the pipeline runs it.
 * `J`/`K` move, `A` accepts, `R` refuses and `S` skips to the next item.
 *
 * The page never reads the knowledge base to learn that something changed: it re-reads
 * on arrival, after its own actions and when the event stream says a run moved.
 */
export const InboxPage: React.FC<{
  overview: OverviewResponse | null
  refreshToken: number
  onGlobalRefresh: () => void
  onNavigate: NavigateFn
}> = ({ overview, refreshToken, onGlobalRefresh, onNavigate }) => {
  const toast = useToast()
  const [runs, setRuns] = useState<WorkflowRunRecord[]>([])
  const [observations, setObservations] = useState<MistakeObservation[]>([])
  const [dissents, setDissents] = useState<DissentRecord[]>([])
  const [audit, setAudit] = useState<RuleAuditReport | null>(null)
  const [queue, setQueue] = useState<QueueSummary | null>(null)
  const [outcomes, setOutcomes] = useState<OutcomeRecord[]>([])
  const [automation, setAutomation] = useState<AutomationsSnapshot | null>(null)
  const [loadedOnce, setLoadedOnce] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [section, setSection] = useState<Section>('all')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  /** Which writes of each waiting batch are checked; a batch starts with all of them. */
  const [approved, setApproved] = useState<Record<string, number[]>>({})
  /** Which write of a waiting batch the detail pane shows. */
  const [viewed, setViewed] = useState<Record<string, number>>({})
  const [busy, setBusy] = useState(false)
  /** The item whose refusal is armed: `R` has to be pressed twice for it. */
  const [armedId, setArmedId] = useState<string | null>(null)
  const disarmTimer = useRef<number | null>(null)

  // Only the newest read may write to the page.
  const readSeq = useRef(0)

  const load = useCallback(async () => {
    const seq = (readSeq.current += 1)
    const results = await Promise.allSettled([
      api.listRuns(),
      api.listObservations(),
      api.listDissents('open'),
      api.auditRules(),
      api.listQueue({ limit: 1 }),
      api.listOutcomes(500),
      api.automations(),
    ])
    if (seq !== readSeq.current) return
    const problems: string[] = []
    const take = <T,>(name: string, result: PromiseSettledResult<T>, apply: (value: T) => void) => {
      if (result.status === 'fulfilled') apply(result.value)
      else problems.push(`${name}：${errorMessage(result.reason, '加载失败')}`)
    }
    take('整理批次', results[0], (res) => setRuns(res.runs))
    take('错题', results[1], (res) => setObservations(res.observations ?? []))
    take('分歧', results[2], (res) => setDissents(res.dissents ?? []))
    take('规则审计', results[3], setAudit)
    take('待整理队列', results[4], (res) => setQueue(res.summary))
    take('实证记录', results[5], (res) => setOutcomes(res.outcomes ?? []))
    take('调度', results[6], setAutomation)
    setError(problems.length > 0 ? `有一部分没有读出来：${problems.join('；')}` : null)
    setLoadedOnce(true)
  }, [])

  useEffect(() => {
    load()
  }, [refreshToken, load])

  useEffect(
    () => () => {
      if (disarmTimer.current) window.clearTimeout(disarmTimer.current)
    },
    []
  )

  const items = useMemo<InboxItem[]>(() => {
    const waiting: InboxItem[] = runs
      .filter((run) => run.status === 'AWAITING_APPROVAL')
      .map((run) => ({ kind: 'approval', id: `approval:${run.run_id}`, at: run.started_at, run }))
    const promotable: InboxItem[] = observations
      .filter((obs) => obs.status === 'observing' && !obs.promoted_rule_id)
      .sort((a, b) => mistakeRank(a) - mistakeRank(b) || b.occurrence_count - a.occurrence_count || byNewest(a, b))
      .map((obs) => ({ kind: 'mistake', id: `mistake:${obs.obs_id}`, at: obs.created_at, obs }))
    const open: InboxItem[] = dissents
      .filter((dissent) => dissent.status === 'open')
      .sort(byNewest)
      .map((dissent) => ({ kind: 'dissent', id: `dissent:${dissent.dissent_id}`, at: dissent.created_at, dissent }))
    const todos: InboxItem[] = (audit?.items ?? [])
      .filter((item) => item.action !== 'keep')
      .sort((a, b) => AUDIT_RANK[a.action] - AUDIT_RANK[b.action])
      .map((item) => ({ kind: 'audit', id: `audit:${item.rule_id}`, at: audit?.generated_at ?? '', item }))
    return [...waiting, ...promotable, ...open, ...todos]
  }, [runs, observations, dissents, audit])

  const countOf = (key: Section): number => (key === 'all' ? items.length : items.filter((item) => item.kind === key).length)
  const visible = section === 'all' ? items : items.filter((item) => item.kind === section)
  const selected = items.find((item) => item.id === selectedId) ?? null

  // A batch starts with every write checked.
  useEffect(() => {
    setApproved((prev) => {
      const next = { ...prev }
      for (const run of runs) {
        if (run.status === 'AWAITING_APPROVAL' && !next[run.run_id]) {
          next[run.run_id] = run.planned_writes.map((_, index) => index)
        }
      }
      return next
    })
  }, [runs])

  // The selection always points at something that is on the list.
  useEffect(() => {
    if (selectedId && items.some((item) => item.id === selectedId)) return
    setSelectedId(items[0]?.id ?? null)
  }, [items, selectedId])

  /** Runs one write and reports it; a failure is a toast, never a silent stay. */
  const act = async (failure: string, work: () => Promise<void>) => {
    setBusy(true)
    setArmedId(null)
    try {
      await work()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, failure) })
    } finally {
      setBusy(false)
    }
  }

  /** Arms the refusal of the selected batch for three seconds; only the second press drops it. */
  const armRefuse = () => {
    if (!selected) return
    setArmedId(selected.id)
    if (disarmTimer.current) window.clearTimeout(disarmTimer.current)
    disarmTimer.current = window.setTimeout(() => setArmedId(null), 3000)
  }

  const approveBatch = (item: ApprovalItem) => {
    const indices = approved[item.run.run_id] ?? []
    if (indices.length === 0) {
      toast.push({ tone: 'warn', message: '请至少勾选 1 项写入建议' })
      return
    }
    return act('审批提交失败', async () => {
      await api.approveRun(item.run.run_id, indices, { background: true })
      toast.push(`已同意写入 ${indices.length} 项建议，正在落盘核验…`)
      onGlobalRefresh()
    })
  }

  const dropBatch = (item: ApprovalItem) =>
    act('取消写入失败', async () => {
      await api.rejectRun(item.run.run_id, '用户在收件箱放弃本次写入')
      toast.push({ tone: 'info', message: '已放弃本批写入，相关对话已退回待整理队列' })
      onGlobalRefresh()
    })

  const promote = (item: MistakeItem) =>
    act('晋升规则失败', async () => {
      const res = await api.promoteObservation(item.obs.obs_id)
      toast.push({
        message: `已晋升为试运行规则：「${res.rule.title}」`,
        onUndo: async () => {
          await api.transitionRule(res.rule.rule_id, 'retired', '撤销晋升')
          onGlobalRefresh()
        },
      })
      onGlobalRefresh()
    })

  const archive = (item: MistakeItem) =>
    act('归档错题失败', async () => {
      await api.archiveObservation(item.obs.obs_id)
      toast.push({
        message: `已归档错题：「${item.obs.title}」`,
        onUndo: async () => {
          await api.restoreObservation(item.obs.obs_id)
          onGlobalRefresh()
        },
      })
      onGlobalRefresh()
    })

  const settleDissent = (item: DissentItem, status: 'merged' | 'dismissed') =>
    act('更新分歧失败', async () => {
      await api.updateDissentStatus(item.dissent.dissent_id, status)
      toast.push({
        message: status === 'merged' ? '已记为纳入规则' : '已忽略这条分歧',
        onUndo: async () => {
          await api.updateDissentStatus(item.dissent.dissent_id, 'open')
          onGlobalRefresh()
        },
      })
      onGlobalRefresh()
    })

  const parkAudited = (item: AuditItem) =>
    act('停放规则失败', async () => {
      await api.parkRule(item.item.rule_id, '按审计建议停放')
      toast.push({
        message: `已停放规则：「${item.item.title}」`,
        onUndo: async () => {
          await api.unparkRule(item.item.rule_id, '撤销停放')
          onGlobalRefresh()
        },
      })
      onGlobalRefresh()
    })

  const moveTo = (index: number) => {
    const next = visible[index]
    if (!next) return
    setSelectedId(next.id)
    setArmedId(null)
    requestAnimationFrame(() =>
      document.getElementById(`inbox-row-${next.id}`)?.scrollIntoView({ block: 'nearest' })
    )
  }

  const step = (delta: number) => {
    if (visible.length === 0) return
    const at = visible.findIndex((item) => item.id === selectedId)
    moveTo(Math.min(visible.length - 1, Math.max(0, at + delta)))
  }

  /**
   * What `A` and `R` do to the selected item. Accepting and refusing a mistake, a dissent
   * or an audit item can be undone from its toast; a dropped batch cannot, so that one
   * is refused by the keyboard only when armed (`armRefuse`).
   */
  const keyAction = (key: 'a' | 'r'): (() => void) | null => {
    if (!selected) return null
    switch (selected.kind) {
      case 'approval':
        return key === 'a' ? () => approveBatch(selected) : () => dropBatch(selected)
      case 'mistake':
        return key === 'a' ? () => promote(selected) : () => archive(selected)
      case 'dissent':
        return () => settleDissent(selected, key === 'a' ? 'merged' : 'dismissed')
      case 'audit':
        if (key === 'r') return null
        return selected.item.action === 'suggest_park' ? () => parkAudited(selected) : () => onNavigate('rules')
    }
  }

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return
      const target = event.target instanceof Element ? event.target : null
      if (
        target?.closest('input, textarea, select, [contenteditable="true"], [data-yaml-editor]') ||
        document.querySelector('[role="dialog"]')
      ) {
        return
      }
      const key = event.key.toLowerCase()
      if (!['j', 'k', 'a', 'r', 's'].includes(key)) return
      event.preventDefault()
      if (key === 'j') step(1)
      else if (key === 'k') step(-1)
      else if (key === 's') step(1)
      else if (busy) return
      else if (key === 'a') keyAction('a')?.()
      else if (armedId === selected?.id) keyAction('r')?.()
      else armRefuse()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [step, keyAction, busy, armedId, selected])

  // ---- The four readings ------------------------------------------------------------
  const today = useMemo(() => {
    const key = shanghaiDay.format(new Date())
    const todays = outcomes.filter((outcome) => outcome.origin === 'natural' && shanghaiDay.format(new Date(outcome.created_at)) === key)
    const passed = todays.filter(isRealPass).length
    return { total: todays.length, passed, rate: todays.length ? Math.round((passed / todays.length) * 100) : null }
  }, [outcomes])

  const activeRules = audit?.active_rules ?? null
  const maxActive = audit?.max_active_rules ?? null
  const queued = queue?.by_status.queued ?? null
  const sched = automation?.scheduler ?? null
  const scheduleOn = Boolean(sched?.enabled)
  const nextRun = sched?.next_run_at
    ? `下次 ${formatShanghaiTimestamp(sched.next_run_at).slice(5, 16)}`
    : sched?.preview_next_run_at
      ? `开启后 ${formatShanghaiTimestamp(sched.preview_next_run_at).slice(5, 16)}`
      : '未排程'
  // The backend already reports the all-time rate as a percentage with one decimal.
  const cumulative = overview?.metrics.real_verification_rate
  const feishu = automation?.daemons.feishu

  const batch = selected?.kind === 'approval' ? selected : null
  const checked = batch ? approved[batch.run.run_id] ?? [] : []
  const writeIndex = batch ? Math.min(viewed[batch.run.run_id] ?? 0, batch.run.planned_writes.length - 1) : 0
  const write = batch?.run.planned_writes[writeIndex] ?? null
  const toggleWrite = (runId: string, index: number) =>
    setApproved((prev) => {
      const current = prev[runId] ?? []
      return { ...prev, [runId]: current.includes(index) ? current.filter((i) => i !== index) : [...current, index] }
    })

  interface Reading {
    key: string
    label: string
    value: string
    valueClass?: string
    note: string
    /** Where the reading leads when clicked. */
    go?: () => void
  }
  const readings: Reading[] = [
    {
      key: 'verify',
      label: '今日实证率',
      value: today.rate === null ? '—' : `${today.rate}%`,
      note:
        today.total === 0
          ? '今天还没有带实测证据的记录'
          : `今日 ${today.passed}/${today.total} 通过${
              cumulative === null || cumulative === undefined ? '' : ` · 累计 ${cumulative}%`
            }`,
    },
    {
      key: 'rules',
      label: '活跃规则',
      value: activeRules === null || maxActive === null ? '—' : `${activeRules} / ${maxActive}`,
      note:
        audit === null
          ? '正在读取'
          : audit.over_cap
            ? `超出上限 ${audit.active_rules - audit.max_active_rules} 条，按审计建议停放或合并`
            : `还可新增 ${Math.max(0, audit.max_active_rules - audit.active_rules)} 条`,
      go: () => onNavigate('rules'),
    },
    {
      key: 'queue',
      label: '待整理队列',
      value: queued === null ? '—' : String(queued),
      note:
        queue === null
          ? '正在读取'
          : queue.estimated_batches > 0
            ? `约 ${queue.estimated_batches} 轮整理完毕 · 处理中 ${queue.by_status.processing}`
            : '队列已清空',
      go: () => onNavigate('runs', { runsTab: 'queue' }),
    },
    {
      key: 'schedule',
      label: '调度',
      value: sched ? (scheduleOn ? sched.human_schedule.replace('（上海时间）', '') : '已暂停') : '—',
      valueClass: 'text-[16px]',
      note: sched ? (sched.missed_today ? '今日定时已错过，去 Runs 补跑' : nextRun) : '正在读取',
      go: () => onNavigate('runs'),
    },
  ]

  return (
    <div className="space-y-3">
      <header className="flex h-9 items-center gap-3 border-b border-line">
        <h1 className="text-[15px] font-semibold text-ink">Inbox</h1>
        <span className="text-[12px] text-ink-4">
          {items.length === 0 ? '没有等你处理的事项' : `${items.length} 项等你处理`}
        </span>
      </header>

      {/* 56px KPI bar */}
      <div className="grid h-14 shrink-0 grid-cols-4 gap-px overflow-hidden rounded-[var(--radius-card)] border border-line bg-line">
        {readings.map((reading) => {
          const body = (
            <>
              <div className="min-w-0">
                <div className="text-[11.5px] text-ink-4">{reading.label}</div>
                <div className={`num truncate text-[20px] font-semibold leading-6 text-ink ${reading.valueClass ?? ''}`}>
                  {reading.value}
                </div>
              </div>
              <div
                title={reading.note}
                className="num ml-auto max-w-[52%] shrink-0 truncate text-right text-[12px] leading-5 text-ink-3"
              >
                {reading.note}
              </div>
            </>
          )
          return reading.go ? (
            <button
              key={reading.key}
              type="button"
              onClick={reading.go}
              className="flex min-w-0 items-center gap-3 bg-surface px-4 text-left transition-colors duration-[110ms] hover:bg-surface-2"
            >
              {body}
            </button>
          ) : (
            <div key={reading.key} className="flex min-w-0 items-center gap-3 bg-surface px-4">
              {body}
            </div>
          )
        })}
      </div>

      {error && (
        <div className="animate-shake rounded-[var(--radius-mark)] border border-hot/30 bg-hot-soft px-3 py-2 text-[12.5px] text-hot">
          {error}
        </div>
      )}

      {/* 38% list / 62% detail */}
      <div className="flex h-[calc(100vh-140px)] min-h-0 overflow-hidden rounded-[var(--radius-card)] border border-line bg-surface">
        <section className="flex w-[38%] min-w-0 shrink-0 flex-col border-r border-line" aria-label="收件箱列表">
          <div className="flex h-11 shrink-0 items-center border-b border-line px-2">
            <PillTabs
              items={SECTIONS.map((entry) => ({ key: entry.key, label: entry.label, count: countOf(entry.key) }))}
              active={section}
              onChange={setSection}
            />
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto" aria-busy={!loadedOnce}>
            {!loadedOnce ? (
              <div className="space-y-px p-2" aria-hidden="true">
                {[0, 1, 2, 3, 4, 5].map((i) => (
                  <div key={i} className="skeleton-block h-8 w-full" />
                ))}
              </div>
            ) : visible.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center gap-1.5 p-6 text-center">
                <Check className="size-5 text-ok" />
                <p className="text-[13px] font-medium text-ink">这一栏已经清空</p>
                <p className="text-[12px] text-ink-4">新的审批、错题、分歧和审计建议会出现在这里。</p>
              </div>
            ) : (
              <div className="p-1.5">
                {visible.map((item) => {
                  const active = item.id === selectedId
                  return (
                    <button
                      key={item.id}
                      id={`inbox-row-${item.id}`}
                      type="button"
                      aria-current={active ? 'true' : undefined}
                      onClick={() => {
                        setSelectedId(item.id)
                        setArmedId(null)
                      }}
                      className={`flex h-9 w-full items-center gap-2 rounded-[var(--radius-mark)] border-l-2 px-2 text-left transition-colors duration-[110ms] ${
                        active
                          ? 'border-accent bg-accent-soft'
                          : 'border-transparent hover:bg-bg-sunk'
                      }`}
                    >
                      <span className={`chip shrink-0 ${KIND_CLASS[item.kind]}`}>
                        {item.kind === 'approval' ? '待审批' : item.kind === 'mistake' ? '错题' : item.kind === 'dissent' ? '分歧' : '审计'}
                      </span>
                      <span className={`min-w-0 flex-1 truncate text-[12.5px] ${active ? 'font-medium text-ink' : 'text-ink-2'}`}>
                        {titleOf(item)}
                      </span>
                      <span className="shrink-0 text-[11px] text-ink-4">{item.at ? formatRelativeTime(item.at) : ''}</span>
                    </button>
                  )
                })}
              </div>
            )}
          </div>
          <div className="flex h-8 shrink-0 items-center gap-2 whitespace-nowrap border-t border-line px-2.5 text-[11.5px] text-ink-4">
            <Key>J</Key>
            <Key>K</Key> 切换
            <Key>A</Key> 同意
            <Key>R</Key> 拒绝
            <Key>S</Key> 跳过
          </div>
        </section>

        <section className="flex min-w-0 flex-1 flex-col" aria-label="详情">
          {!selected ? (
            <div className="flex flex-1 items-center justify-center p-8 text-[12.5px] text-ink-4">
              {loadedOnce ? '选左边的一项查看详情。' : '正在读取…'}
            </div>
          ) : (
            <>
              <div className="shrink-0 border-b border-line px-4 py-2">
                <div className="flex items-center gap-2">
                  <span className={`chip ${KIND_CLASS[selected.kind]}`}>
                    {selected.kind === 'approval' ? '待审批' : selected.kind === 'mistake' ? '错题' : selected.kind === 'dissent' ? '分歧' : '审计'}
                  </span>
                  <h2 className="min-w-0 truncate text-[13.5px] font-semibold text-ink">{titleOf(selected)}</h2>
                  <span className="ml-auto shrink-0 text-[11.5px] text-ink-4">{formatShanghaiTimestamp(selected.at)}</span>
                </div>
              </div>

              {selected.kind === 'approval' && batch && write && (
                <>
                  <div className="flex min-h-0 flex-1 flex-col gap-2 p-3">
                    <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-ink-3">
                      <span>
                        触发：{labelOf(TRIGGER_LABELS, batch.run.trigger, batch.run.trigger)} · 来自{' '}
                        {batch.run.admitted_sessions.length} 段对话
                      </span>
                      <span>审批模式：{batch.run.approval_mode ?? '—'}</span>
                      {feishu && (
                        <span>
                          飞书审批：{!feishu.enabled ? '未启用' : feishu.interactive ? feishu.availability : '仅文本通知'}
                        </span>
                      )}
                      <button
                        type="button"
                        onClick={() => onNavigate('runs', { runsTab: 'pipeline', runId: batch.run.run_id })}
                        className="pressable inline-flex items-center gap-1 text-accent-ink hover:underline"
                      >
                        在 Runs 查看这个批次
                        <ArrowRight className="size-3" />
                      </button>
                    </div>

                    {/* Every write of the batch, checked means "write it". */}
                    <div className="shrink-0 divide-y divide-line-soft rounded-[var(--radius-control)] border border-line">
                      {batch.run.planned_writes.map((planned, index) => {
                        const on = checked.includes(index)
                        const shown = index === writeIndex
                        return (
                          <div
                            key={`${batch.run.run_id}-${index}`}
                            className={`flex h-8 items-center gap-2 px-2 text-[12.5px] ${shown ? 'bg-accent-softer' : ''}`}
                          >
                            <input
                              type="checkbox"
                              checked={on}
                              aria-label={`写入：${planned.title}`}
                              onChange={() => toggleWrite(batch.run.run_id, index)}
                              className="size-3.5 shrink-0 accent-accent"
                            />
                            <button type="button" onClick={() => setViewed((prev) => ({ ...prev, [batch.run.run_id]: index }))} className="flex min-w-0 flex-1 items-center gap-2 text-left">
                              <span className="chip shrink-0">{WRITE_KIND_LABELS[planned.target_kind]}</span>
                              <span className={`truncate ${on ? 'text-ink' : 'text-ink-4 line-through'}`}>
                                {planned.title}
                              </span>
                              {planned.relative_path && (
                                <span className="mono max-w-[42%] shrink-0 truncate text-[11px] text-accent-ink">
                                  {planned.relative_path}
                                </span>
                              )}
                            </button>
                          </div>
                        )
                      })}
                    </div>

                    <div className="min-h-0 flex-1">
                      <WriteDiff write={write} />
                    </div>
                    <div className="max-h-28 shrink-0 space-y-1 overflow-y-auto text-[12px]">
                      <div className="text-ink-2">{write.summary}</div>
                      {write.side_effects?.map((effect, index) => (
                        <div
                          key={`${effect.target_path}-${index}`}
                          className="rounded-[var(--radius-mark)] border border-accent/20 bg-accent-soft/35 px-2 py-1 text-ink-2"
                        >
                          {effect.status === 'already_present' ? '索引已登记，本次无新增' : '随本次批准同步项目笔记索引'}
                          <span className="mono ml-2 text-[11px] text-ink-3">{effect.target_path}</span>
                        </div>
                      ))}
                      <div className="text-[11.5px] text-ink-3">
                        写入前的判断（审批前的预测）：{writeGateReasons(write).join('；')}。Schema 校验在 P04 写入时执行。
                      </div>
                    </div>
                  </div>
                  <div className="flex h-12 shrink-0 items-center gap-2 border-t border-line px-4">
                    <span className="num text-[12px] text-ink-4">
                      已勾选 {checked.length}/{batch.run.planned_writes.length} 项
                    </span>
                    <div className="ml-auto flex items-center gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => (armedId === selected.id ? dropBatch(batch) : armRefuse())}
                        className={`btn-secondary ${armedId === selected.id ? 'border-hot bg-hot text-hot-contrast' : ''}`}
                      >
                        <AlertTriangle className="size-3.5" />
                        {armedId === selected.id ? '再按一次确认整批放弃' : '整批放弃'}
                      </button>
                      <button type="button" disabled={busy || checked.length === 0} onClick={() => approveBatch(batch)} className="btn-primary-action">
                        {busy ? <Loader2 className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
                        同意并写入 ({checked.length}/{batch.run.planned_writes.length})
                      </button>
                    </div>
                  </div>
                </>
              )}

              {selected.kind === 'mistake' && (
                <>
                  <dl className="min-h-0 flex-1 space-y-2 overflow-y-auto p-4">
                    <Fact label="现象">{selected.obs.phenomenon}</Fact>
                    <Fact label="真相">{selected.obs.truth}</Fact>
                    <Fact label="思考根因">{selected.obs.thinking_root_cause}</Fact>
                    <Fact label="严重度">
                      <StatusBadge status={selected.obs.severity_grade} />
                    </Fact>
                    <Fact label="被谁发现">
                      {selected.obs.caught_by === 'user' ? '用户' : selected.obs.caught_by === 'tool' ? '工具' : '模型自查'}
                    </Fact>
                    <Fact label="出现次数">{selected.obs.occurrence_count} 次</Fact>
                    <Fact label="根因">{selected.obs.root_cause_key}</Fact>
                  </dl>
                  <div className="flex h-12 shrink-0 items-center gap-2 border-t border-line px-4">
                    <span className="text-[12px] text-ink-4">晋升后会生成一条试运行规则，可在 Governance 继续修改。</span>
                    <div className="ml-auto flex items-center gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => archive(selected)}
                        className="btn-secondary"
                      >
                        归档
                      </button>
                      <button type="button" disabled={busy} onClick={() => promote(selected)} className="btn-primary-action">
                        <Sparkles className="size-3.5" />
                        晋升为规则
                      </button>
                    </div>
                  </div>
                </>
              )}

              {selected.kind === 'dissent' && (
                <>
                  <dl className="min-h-0 flex-1 space-y-2 overflow-y-auto p-4">
                    <Fact label="针对">
                      {selected.dissent.target_type === 'rule' ? '规则' : selected.dissent.target_type === 'skill' ? 'Skill' : '知识笔记'}
                      {' · '}
                      {selected.dissent.target_title || selected.dissent.target_id}
                    </Fact>
                    <Fact label="反例">{selected.dissent.counter_claim}</Fact>
                    <Fact label="适用条件">{selected.dissent.condition_scope}</Fact>
                    <Fact label="证据">{selected.dissent.evidence_pointer}</Fact>
                    <Fact label="来源会话">{selected.dissent.session_key}</Fact>
                  </dl>
                  <div className="flex h-12 shrink-0 items-center gap-2 border-t border-line px-4">
                    <span className="text-[12px] text-ink-4">分歧保留反例、不覆盖规则；纳入后由规则修改承接。</span>
                    <div className="ml-auto flex items-center gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => settleDissent(selected, 'dismissed')}
                        className="btn-secondary"
                      >
                        忽略
                      </button>
                      <button type="button" disabled={busy} onClick={() => settleDissent(selected, 'merged')} className="btn-primary-action">
                        <Check className="size-3.5" />
                        已纳入规则
                      </button>
                    </div>
                  </div>
                </>
              )}

              {selected.kind === 'audit' && (
                <>
                  <dl className="min-h-0 flex-1 space-y-2 overflow-y-auto p-4">
                    <Fact label="审计建议">
                      <span className="font-medium text-amber-ink">{selected.item.action_label}</span>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-ink-2">
                        {selected.item.reasons.map((reason, index) => (
                          <li key={index}>{reason}</li>
                        ))}
                      </ul>
                    </Fact>
                    <Fact label="状态">
                      <StatusBadge status={selected.item.status} />
                    </Fact>
                    <Fact label="提醒 / 复发">
                      已提醒 {selected.item.hit_count} 次 · 复发 {selected.item.recurrence_count} 次
                    </Fact>
                    <Fact label="为什么">{selected.item.why || '—'}</Fact>
                    <Fact label="何时适用">{selected.item.apply_when || '—'}</Fact>
                    <Fact label="退场条件">{selected.item.sunset_condition || '—'}</Fact>
                    {selected.item.parked_at && <Fact label="停放于">{formatShanghaiTimestamp(selected.item.parked_at)}</Fact>}
                  </dl>
                  <div className="flex h-12 shrink-0 items-center gap-2 border-t border-line px-4">
                    <span className="text-[12px] text-ink-4">
                      审计只读、不改动规则；{RULE_AUDIT_ACTION_LABELS[selected.item.action]}要在规则页落实。
                    </span>
                    <div className="ml-auto flex items-center gap-2">
                      {selected.item.action === 'suggest_park' && (
                        <button type="button" disabled={busy} onClick={() => parkAudited(selected)} className="btn-primary-action">
                          <Pause className="size-3.5" />
                          停放这条规则
                        </button>
                      )}
                      <button type="button" onClick={() => onNavigate('rules')} className="btn-secondary">
                        打开规则页
                        <ArrowRight className="size-3.5" />
                      </button>
                    </div>
                  </div>
                </>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  )
}
