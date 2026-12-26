import React, { useEffect, useState } from 'react'
import {
  AlertCircle,
  Check,
  ExternalLink,
  FileCheck2,
  History,
  Loader2,
  RotateCcw,
  X,
} from 'lucide-react'
import type { NavigateFn } from '../../App'
import { api } from '../../api'
import { errorMessage } from '../../lib/errors'
import {
  OUTCOME_STATUS_LABELS,
  formatShanghaiTimestamp,
  labelOf,
} from '../../lib/labels'
import type { AuditEventRecord, OutcomeRecord } from '../../types'
import { CopyButton } from '../CodeBlock'
import { MarkdownView } from '../MarkdownView'
import { Modal } from '../ui/Modal'
import { SlideOverDrawer } from '../ui/SlideOverDrawer'
import { useToast } from '../ui/Toast'
import type { ApprovalDetail, PendingItem } from './deskTypes'
import { navigateToHref } from './detailHref'
import {
  RECEIPTS_VISIBLE,
  approvalIndicesOf,
  eventSourceOf,
  receiptsOf,
  retryPlanOf,
  timelineOf,
} from './drawerModel'
import { SEVERITY_LABELS, SEVERITY_TONE, tagOf } from './pendingKinds'

type ConfirmMode = 'approve' | 'reject' | 'retry' | null

const Section: React.FC<{ title: string; aside?: React.ReactNode; children: React.ReactNode }> = ({
  title,
  aside,
  children,
}) => (
  <section className="space-y-2">
    <div className="flex items-center justify-between gap-2">
      <h3 className="text-[12.5px] font-semibold text-ink">{title}</h3>
      {aside && <span className="num text-[11.5px] text-ink-4">{aside}</span>}
    </div>
    {children}
  </section>
)

const MetaRow: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
    <dt className="text-[11.5px] text-ink-4">{label}</dt>
    <dd className="min-w-0 text-right text-[12px] text-ink-2 break-words">{children}</dd>
  </div>
)

const SkeletonLines: React.FC<{ label: string }> = ({ label }) => (
  <div className="space-y-2 py-1" role="status" aria-label={label}>
    <div className="skeleton-block h-3.5 w-3/4" />
    <div className="skeleton-block h-3.5 w-2/3" />
    <div className="skeleton-block h-3.5 w-1/2" />
  </div>
)

function toneText(tone: 'red' | 'blue' | 'amber'): string {
  return tone === 'red' ? 'text-hot' : tone === 'blue' ? 'text-accent-ink' : 'text-amber-ink'
}

function toneDot(tone: 'red' | 'blue' | 'amber'): string {
  return tone === 'red' ? 'bg-hot' : tone === 'blue' ? 'bg-accent' : 'bg-amber'
}

const EVENT_TRAIL_LABEL = '事件时间线'

function EventRow({ event }: { event: AuditEventRecord }) {
  return (
    <li className="relative text-[12px]">
      <span className="absolute -left-[21px] top-1.5 size-2 rounded-full border border-surface bg-line-strong" />
      <div className="flex flex-wrap items-baseline justify-between gap-x-2">
        <span className="font-medium text-ink-2 break-words">
          {event.summary || event.event_type}
        </span>
        <span className="num text-[11px] text-ink-4">
          {formatShanghaiTimestamp(event.created_at)}
        </span>
      </div>
      {event.summary && event.event_type && (
        <span className="mono block text-[11px] text-ink-4">{event.event_type}</span>
      )}
    </li>
  )
}

const ReceiptSummary: React.FC<{ receipt: OutcomeRecord }> = ({ receipt }) => (
  <li className="rounded-[var(--radius-tile)] border border-line-soft bg-surface-2/60 px-3 py-2 text-[12px]">
    <div className="flex flex-wrap items-baseline justify-between gap-x-2">
      <span className="font-medium text-ink-2">
        {labelOf(OUTCOME_STATUS_LABELS, receipt.status, receipt.status)}
        {receipt.summary ? ` · ${receipt.summary}` : ''}
      </span>
      <span className="num text-[11px] text-ink-4">
        {formatShanghaiTimestamp(receipt.created_at)}
      </span>
    </div>
    <span className="mono block text-[11px] text-ink-4 break-all">{receipt.session_key}</span>
  </li>
)

const ReceiptDetail: React.FC<{ receipt: OutcomeRecord }> = ({ receipt }) => (
  <li className="rounded-[var(--radius-tile)] border border-line-soft bg-surface-2/60 px-3 py-2.5 text-[12px]">
    <div className="flex flex-wrap items-baseline justify-between gap-x-2">
      <span className="font-medium text-ink-2">
        {labelOf(OUTCOME_STATUS_LABELS, receipt.status, receipt.status)}
      </span>
      <span className="num text-[11px] text-ink-4">
        {formatShanghaiTimestamp(receipt.created_at)}
      </span>
    </div>
    <span className="mono block text-[11px] text-ink-4 break-all">{receipt.session_key}</span>
    {receipt.summary && <p className="mt-1 text-ink-3">{receipt.summary}</p>}
    {receipt.checks?.length > 0 && (
      <dl className="mt-1.5 space-y-0.5">
        {receipt.checks.map((check, i) => (
          <div key={`${check.name}-${i}`} className="flex flex-wrap justify-between gap-x-2">
            <dt className="text-ink-4">
              {check.name}
              {check.required ? '（必需）' : ''}
            </dt>
            <dd className="text-ink-3">
              {check.result}
              {check.note ? ` · ${check.note}` : ''}
            </dd>
          </div>
        ))}
      </dl>
    )}
    {receipt.artifacts?.length > 0 && (
      <p className="mt-1.5 text-ink-3">
        <span className="text-ink-4">产物：</span>
        <span className="mono break-all">{receipt.artifacts.join('、')}</span>
      </p>
    )}
    {receipt.applied_rule_ids?.length > 0 && (
      <p className="mt-1 text-ink-3">
        <span className="text-ink-4">应用规则：</span>
        <span className="mono break-all">{receipt.applied_rule_ids.join('、')}</span>
      </p>
    )}
    {receipt.used_skills?.length > 0 && (
      <p className="mt-1 text-ink-3">
        <span className="text-ink-4">使用 Skill：</span>
        {receipt.used_skills.join('、')}
      </p>
    )}
    {receipt.used_knowledge_paths?.length > 0 && (
      <p className="mt-1 text-ink-3">
        <span className="text-ink-4">引用知识：</span>
        <span className="mono break-all">{receipt.used_knowledge_paths.join('、')}</span>
      </p>
    )}
  </li>
)

/**
 * The detail drawer for one pending item: header (title, type, severity, status, time),
 * body (scope, cause, related ids, timeline, receipts) and a fixed footer whose actions
 * confirm before they change anything. Complex work continues on the full detail page.
 */
export const PendingDrawer: React.FC<{
  item: PendingItem | null
  onClose: () => void
  onNavigate: NavigateFn
  /** Called after an action succeeded: the item is handled, the list must refresh. */
  onCompleted: () => void
}> = ({ item, onClose, onNavigate, onCompleted }) => {
  const toast = useToast()
  const [events, setEvents] = useState<AuditEventRecord[] | null>(null)
  const [eventsError, setEventsError] = useState<string | null>(null)
  const [receipts, setReceipts] = useState<OutcomeRecord[] | null>(null)
  const [receiptsError, setReceiptsError] = useState<string | null>(null)
  const [showOlder, setShowOlder] = useState(false)
  const [confirm, setConfirm] = useState<ConfirmMode>(null)
  const [rejectReason, setRejectReason] = useState('')
  const [rejectError, setRejectError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [fullOpen, setFullOpen] = useState(false)

  const itemId = item?.id ?? null

  useEffect(() => {
    setEvents(null)
    setEventsError(null)
    setReceipts(null)
    setReceiptsError(null)
    setShowOlder(false)
    setConfirm(null)
    setRejectReason('')
    setRejectError(null)
    setActionError(null)
    setBusy(false)
    setFullOpen(false)
    if (!item) return
    let cancelled = false

    const source = eventSourceOf(item)
    if (source) {
      const request =
        source.kind === 'run' ? api.getRunEvents(source.id) : api.getQueueEvents(source.id)
      request
        .then((res) => {
          if (!cancelled) setEvents(res.events ?? [])
        })
        .catch((e: unknown) => {
          if (!cancelled) {
            setEvents([])
            setEventsError(errorMessage(e, '读取事件失败'))
          }
        })
    } else {
      setEvents([])
    }

    api
      .listOutcomes(200)
      .then((res) => {
        if (!cancelled) setReceipts(receiptsOf(item, res.outcomes ?? []))
      })
      .catch((e: unknown) => {
        if (!cancelled) {
          setReceipts([])
          setReceiptsError(errorMessage(e, '读取回执失败'))
        }
      })

    return () => {
      cancelled = true
    }
    // Reload only when a different item is opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [itemId])

  const detail = item?.detail ?? null
  const timeline = events ? timelineOf(events) : null
  const shownEvents = timeline
    ? showOlder
      ? [...timeline.latest, ...timeline.older]
      : timeline.latest
    : []

  const requestConfirm = (mode: Exclude<ConfirmMode, null>) => {
    setActionError(null)
    setRejectError(null)
    setConfirm(mode)
  }

  const submit = async () => {
    if (!item || !confirm || busy) return
    const d = item.detail

    if (confirm === 'reject' && d.type === 'approval') {
      const reason = rejectReason.trim()
      if (!reason) {
        setRejectError('请填写驳回原因')
        return
      }
      setBusy(true)
      setActionError(null)
      try {
        await api.rejectRun(d.runId, reason)
        toast.push({ tone: 'info', message: '已驳回本批写入计划，对话已退回待整理队列' })
        onCompleted()
      } catch (e: unknown) {
        const msg = errorMessage(e, '驳回失败')
        setActionError(msg)
        toast.push({ tone: 'error', message: msg })
      } finally {
        setBusy(false)
      }
      return
    }

    if (confirm === 'approve' && d.type === 'approval') {
      const indices = approvalIndicesOf(item)
      setBusy(true)
      setActionError(null)
      try {
        await api.approveRun(d.runId, indices, { background: true })
        toast.push({ tone: 'ok', message: `已批准 ${indices.length} 项计划写入，正在写入与核验…` })
        onCompleted()
      } catch (e: unknown) {
        const msg = errorMessage(e, '批准失败')
        setActionError(msg)
        toast.push({ tone: 'error', message: msg })
      } finally {
        setBusy(false)
      }
      return
    }

    if (confirm === 'retry') {
      const plan = retryPlanOf(item)
      if (!plan) return
      setBusy(true)
      setActionError(null)
      try {
        if (plan.kind === 'start-run') {
          await api.startRun({ phase: plan.phase, auto_approve: null }, { background: true })
          toast.push({ tone: 'info', message: '已发起新一轮整理，进度将实时同步' })
        } else {
          await api.queueItemAction(plan.queueId, 'requeue')
          toast.push({ tone: 'ok', message: '已重新加入待整理队列，下一轮整理时会再处理' })
        }
        onCompleted()
      } catch (e: unknown) {
        const msg = errorMessage(e, '重试失败')
        setActionError(msg)
        toast.push({ tone: 'error', message: msg })
      } finally {
        setBusy(false)
      }
    }
  }

  const goFullDetail = (href: string) => {
    onClose()
    navigateToHref(href, onNavigate)
  }

  const renderConfirmation = () => {
    if (!item || !detail) return null
    if (confirm === 'approve' && detail.type === 'approval') {
      const d: ApprovalDetail = detail
      return (
        <div className="space-y-2" role="group" aria-label="确认批准">
          <p className="text-[12.5px] font-semibold text-ink">确认批准本批计划写入？</p>
          <p className="num text-[12px] text-ink-2">计划写入数量：{d.plannedWriteCount} 项</p>
          <p className="text-[12px] text-ink-2">目标范围：{d.targetScope}</p>
          {d.sensitiveCount > 0 && (
            <p className="text-[12px] text-hot">其中 {d.sensitiveCount} 项属于敏感写入，会改写既有内容或涉及 Skill。</p>
          )}
          {actionError && <p className="text-[12px] text-hot">{actionError}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={submit}
              className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12px]"
            >
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Check className="h-3.5 w-3.5" />}
              确认批准
            </button>
            <button type="button" disabled={busy} onClick={() => setConfirm(null)} className="btn-secondary text-[12px]">
              取消
            </button>
          </div>
        </div>
      )
    }
    if (confirm === 'reject' && detail.type === 'approval') {
      return (
        <div className="space-y-2" role="group" aria-label="确认驳回">
          <label htmlFor="pending-reject-reason" className="block text-[12.5px] font-semibold text-ink">
            驳回原因（必填）
          </label>
          <textarea
            id="pending-reject-reason"
            value={rejectReason}
            onChange={(e) => {
              setRejectReason(e.target.value)
              if (rejectError) setRejectError(null)
            }}
            rows={2}
            placeholder="说明为什么驳回这批写入计划"
            aria-invalid={rejectError ? true : undefined}
            className="w-full rounded-[var(--radius-control)] border border-line bg-surface px-2.5 py-1.5 text-[12px] text-ink outline-none focus:border-accent"
          />
          {rejectError && <p className="text-[12px] text-hot">{rejectError}</p>}
          {actionError && <p className="text-[12px] text-hot">{actionError}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={submit}
              className="h-8 px-3.5 rounded-[var(--radius-control)] border border-hot/40 bg-hot-soft text-[12px] text-hot pressable inline-flex items-center gap-1.5"
            >
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <X className="h-3.5 w-3.5" />}
              确认驳回
            </button>
            <button type="button" disabled={busy} onClick={() => setConfirm(null)} className="btn-secondary text-[12px]">
              取消
            </button>
          </div>
        </div>
      )
    }
    if (confirm === 'retry') {
      const plan = retryPlanOf(item)
      if (!plan) return null
      const targetLine =
        plan.kind === 'start-run' && detail.type === 'run-failure'
          ? `重试对象：${detail.batchId ? `批次 ${detail.batchId}` : `运行 ${detail.runId}`}`
          : detail.type === 'retryable'
            ? `重试对象：「${detail.title}」`
            : ''
      const actionLine =
        plan.kind === 'start-run'
          ? `实际动作：发起新一轮整理，本批失败的计划写入不会重放。`
          : `实际动作：重新加入待整理队列，下一轮整理时再处理。`
      return (
        <div className="space-y-2" role="group" aria-label="确认重试">
          <p className="text-[12.5px] font-semibold text-ink">确认重试？</p>
          <p className="text-[12px] text-ink-2">{targetLine}</p>
          {detail.type === 'run-failure' && (
            <p className="text-[12px] text-ink-2">
              原批次在 {detail.failedNodeLabel} 失败（{detail.phaseLabel}）。
            </p>
          )}
          {detail.type === 'retryable' && detail.chunkLabel && (
            <p className="text-[12px] text-ink-2">范围：{detail.chunkLabel}</p>
          )}
          <p className="text-[12px] text-ink-3">{actionLine}</p>
          {actionError && <p className="text-[12px] text-hot">{actionError}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={submit}
              className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12px]"
            >
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RotateCcw className="h-3.5 w-3.5" />}
              确认重试
            </button>
            <button type="button" disabled={busy} onClick={() => setConfirm(null)} className="btn-secondary text-[12px]">
              取消
            </button>
          </div>
        </div>
      )
    }
    return null
  }

  const renderFooter = () => {
    if (!item || !detail) return null
    if (confirm) return renderConfirmation()
    const runLinkLabel = '打开完整运行详情'
    const queueLinkLabel = '打开完整队列详情'
    return (
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {item.actions.includes('approve') && detail.type === 'approval' && (
            <button
              type="button"
              onClick={() => requestConfirm('approve')}
              className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12px]"
            >
              <Check className="h-3.5 w-3.5" />
              批准
            </button>
          )}
          {item.actions.includes('reject') && detail.type === 'approval' && (
            <button
              type="button"
              onClick={() => requestConfirm('reject')}
              className="pressable inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-control)] border border-line bg-surface px-3 text-[12px] text-ink-3 hover:border-hot/45 hover:text-hot"
            >
              <X className="h-3.5 w-3.5" />
              驳回
            </button>
          )}
          {item.actions.includes('retry') && retryPlanOf(item) && (
            <button
              type="button"
              onClick={() => requestConfirm('retry')}
              className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12px]"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              重试
            </button>
          )}
        </div>
        <button
          type="button"
          onClick={() => goFullDetail(item.detailHref)}
          className="btn-secondary text-[12px]"
        >
          <ExternalLink className="h-3.5 w-3.5" />
          {detail.type === 'retryable' ? queueLinkLabel : runLinkLabel}
        </button>
      </div>
    )
  }

  const body = () => {
    if (!item || !detail) return null
    const tone = SEVERITY_TONE[item.severity]
    return (
      <div className="space-y-5">
        {/* 影响范围 / 原因 */}
        {item.scope && detail.type !== 'approval' && detail.type !== 'run-failure' && (
          <Section title="影响范围">
            <p className="text-[12.5px] text-ink-2">{item.scope}</p>
          </Section>
        )}
        {item.latestEvent && (
          <Section title={detail.type === 'approval' ? '当前状态' : '原因'}>
            <p className="text-[12.5px] text-ink-2 break-words">{item.latestEvent}</p>
          </Section>
        )}

        {detail.type === 'approval' && (
          <>
            <Section title="审批摘要">
              <p className="text-[12.5px] leading-relaxed text-ink-2">{detail.summary}</p>
            </Section>
            <details className="rounded-[var(--radius-tile)] border border-line-soft bg-surface-2/50 px-3.5 py-2.5">
              <summary className="cursor-pointer text-[12.5px] font-medium text-ink-2">
                计划写入明细与风险提示（{detail.plannedWriteCount} 项）
              </summary>
              <div className="mt-3 space-y-3">
                <dl className="space-y-1">
                  <MetaRow label="计划写入数量">{detail.plannedWriteCount} 项</MetaRow>
                  <MetaRow label="目标范围">{detail.targetScope}</MetaRow>
                  {detail.batchId && <MetaRow label="批次">{detail.batchId}</MetaRow>}
                  <MetaRow label="发起方式">{detail.triggerLabel}</MetaRow>
                  <MetaRow label="运行模式">{detail.runnerModeLabel}</MetaRow>
                  <MetaRow label="审批方式">{detail.approvalModeLabel}</MetaRow>
                </dl>
                {detail.targetPaths.length > 0 && (
                  <div>
                    <div className="text-[11.5px] text-ink-4">涉及路径</div>
                    <ul className="mt-1 space-y-0.5">
                      {detail.targetPaths.map((path) => (
                        <li key={path} className="mono text-[11.5px] text-ink-2 break-all">
                          {path}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                <ul className="space-y-2" aria-label="计划写入逐项摘要">
                  {detail.writes.map((w) => (
                    <li
                      key={w.index}
                      className="rounded-[var(--radius-tile)] border border-line-soft bg-surface px-3 py-2 text-[12px]"
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="num text-ink-4">#{w.index + 1}</span>
                        <span className="font-medium text-ink">{w.title}</span>
                        <span className="chip">{w.targetKindLabel}</span>
                        <span className="chip">{w.actionLabel}</span>
                        {w.sensitive && <span className="text-[11px] font-medium text-hot">敏感写入</span>}
                      </div>
                      {w.relativePath && (
                        <div className="mono mt-0.5 text-[11px] text-ink-4 break-all">{w.relativePath}</div>
                      )}
                      {w.summary && <p className="mt-1 text-ink-2">{w.summary}</p>}
                      {w.approvalReason && (
                        <p className="mt-1 text-[11.5px] text-amber-ink">暂停原因：{w.approvalReason}</p>
                      )}
                    </li>
                  ))}
                </ul>
                {detail.riskHints.length > 0 && (
                  <div>
                    <div className="text-[11.5px] text-ink-4">风险提示</div>
                    <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[12px] text-ink-2" aria-label="风险提示">
                      {detail.riskHints.map((hint) => (
                        <li key={hint}>{hint}</li>
                      ))}
                    </ul>
                  </div>
                )}
                <button
                  type="button"
                  onClick={() => goFullDetail(item.detailHref)}
                  className="pressable inline-flex items-center gap-1 text-[12px] text-accent-ink hover:underline"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  打开批次与运行详情
                </button>
              </div>
            </details>
          </>
        )}

        {detail.type === 'run-failure' && (
          <Section title="失败详情">
            <dl className="space-y-1.5 rounded-[var(--radius-tile)] border border-line-soft bg-surface-2/50 px-3.5 py-2.5">
              <MetaRow label="失败环节">{detail.failedNodeLabel}</MetaRow>
              <MetaRow label="失败时间">
                {detail.finishedAt ? formatShanghaiTimestamp(detail.finishedAt) : '未知'}
              </MetaRow>
              <MetaRow label="影响范围">{item.scope ?? `${detail.admittedCount} 段对话`}</MetaRow>
              <MetaRow label="批次">{detail.batchId ?? detail.runId}</MetaRow>
              <MetaRow label="整理阶段">{detail.phaseLabel}</MetaRow>
            </dl>
          </Section>
        )}

        {detail.type === 'blocked' && (
          <Section title="阻塞详情">
            <dl className="space-y-1.5 rounded-[var(--radius-tile)] border border-line-soft bg-surface-2/50 px-3.5 py-2.5">
              <MetaRow label="当前环节">{detail.currentStepLabel}</MetaRow>
              <MetaRow label="最后心跳">
                {detail.lastHeartbeatAt ? formatShanghaiTimestamp(detail.lastHeartbeatAt) : '没有心跳记录'}
              </MetaRow>
              <MetaRow label="失联判定">超过 {detail.staleAfterSeconds} 秒没有更新</MetaRow>
              <MetaRow label="批次">{detail.batchId ?? detail.runId}</MetaRow>
            </dl>
          </Section>
        )}

        {detail.type === 'retryable' && (
          <Section title="失败详情">
            <dl className="space-y-1.5 rounded-[var(--radius-tile)] border border-line-soft bg-surface-2/50 px-3.5 py-2.5">
              <MetaRow label="项目">{detail.project || '—'}</MetaRow>
              <MetaRow label="来源">{detail.clientLabel}</MetaRow>
              {detail.chunkLabel && <MetaRow label="分片">{detail.chunkLabel}</MetaRow>}
              <MetaRow label="重试次数">
                {detail.retryCount}/{detail.maxRetries}
              </MetaRow>
              <MetaRow label="入队时间">{formatShanghaiTimestamp(detail.enqueuedAt)}</MetaRow>
              <MetaRow label="最近尝试">{formatShanghaiTimestamp(detail.lastAttemptAt)}</MetaRow>
              <MetaRow label="失败原因">{detail.lastError}</MetaRow>
            </dl>
            {detail.focusNote && (
              <p className="rounded-[var(--radius-tile)] border border-accent/30 bg-accent-softer px-3.5 py-2 text-[12px] text-ink-2">
                <span className="font-medium text-accent-ink">重点关注：</span>
                {detail.focusNote}
              </p>
            )}
          </Section>
        )}

        {/* 关联对象（可展开） */}
        <details className="rounded-[var(--radius-tile)] border border-line-soft bg-surface-2/50 px-3.5 py-2.5">
          <summary className="cursor-pointer text-[12.5px] font-medium text-ink-2">关联对象与标识</summary>
          <dl className="mt-3 space-y-2">
            {item.runId && (
              <div>
                <dt className="text-[11.5px] text-ink-4">运行 ID</dt>
                <dd className="mt-0.5 flex flex-wrap items-center gap-1.5">
                  <span className="mono text-[11.5px] text-ink-2 break-all">{item.runId}</span>
                  <CopyButton text={item.runId} className="!h-6 !text-[11px]" />
                  <button
                    type="button"
                    onClick={() => goFullDetail(`/runs?tab=pipeline&run=${encodeURIComponent(item.runId ?? '')}`)}
                    className="pressable inline-flex items-center gap-1 text-[11.5px] text-accent-ink hover:underline"
                  >
                    <ExternalLink className="h-3 w-3" />
                    打开运行
                  </button>
                </dd>
              </div>
            )}
            {item.batchId && (
              <div>
                <dt className="text-[11.5px] text-ink-4">批次 ID</dt>
                <dd className="mt-0.5 flex flex-wrap items-center gap-1.5">
                  <span className="mono text-[11.5px] text-ink-2 break-all">{item.batchId}</span>
                  <CopyButton text={item.batchId} className="!h-6 !text-[11px]" />
                </dd>
              </div>
            )}
            {detail.type === 'retryable' && (
              <>
                <div>
                  <dt className="text-[11.5px] text-ink-4">队列项 ID</dt>
                  <dd className="mt-0.5 flex flex-wrap items-center gap-1.5">
                    <span className="mono text-[11.5px] text-ink-2 break-all">{detail.queueId}</span>
                    <CopyButton text={detail.queueId} className="!h-6 !text-[11px]" />
                  </dd>
                </div>
                <div>
                  <dt className="text-[11.5px] text-ink-4">会话键</dt>
                  <dd className="mt-0.5 flex flex-wrap items-center gap-1.5">
                    <span className="mono text-[11.5px] text-ink-2 break-all">{detail.sessionKey}</span>
                    <CopyButton text={detail.sessionKey} className="!h-6 !text-[11px]" />
                  </dd>
                </div>
              </>
            )}
          </dl>
        </details>

        {/* 时间线 */}
        <Section title="时间线" aside={events ? `${events.length} 条` : undefined}>
          {eventsError ? (
            <p className="text-[12px] text-ink-4">{eventsError}</p>
          ) : events === null ? (
            <SkeletonLines label="正在加载时间线" />
          ) : shownEvents.length === 0 ? (
            <p className="text-[12px] text-ink-4">暂无事件记录。</p>
          ) : (
            <>
              <ol className="relative ml-2 space-y-3 border-l border-line pl-4" aria-label={EVENT_TRAIL_LABEL}>
                {shownEvents.map((event) => (
                  <EventRow key={event.seq} event={event} />
                ))}
              </ol>
              {timeline && timeline.older.length > 0 && (
                <button
                  type="button"
                  onClick={() => setShowOlder((v) => !v)}
                  className="pressable text-[12px] font-medium text-accent-ink hover:underline"
                >
                  {showOlder ? '收起更早的事件' : `展开更早的 ${timeline.older.length} 条`}
                </button>
              )}
            </>
          )}
        </Section>

        {/* 回执证据 */}
        <Section title="回执证据" aside={receipts && receipts.length > 0 ? `${receipts.length} 条` : undefined}>
          {receiptsError ? (
            <p className="text-[12px] text-ink-4">{receiptsError}</p>
          ) : receipts === null ? (
            <SkeletonLines label="正在加载回执" />
          ) : receipts.length === 0 ? (
            <p className="text-[12px] text-ink-4">
              {detail.type === 'approval'
                ? '批准并写入完成后才会产生回执。'
                : '暂无可核对的回执。'}
            </p>
          ) : (
            <ul className="space-y-1.5">
              {receipts.slice(0, RECEIPTS_VISIBLE).map((receipt) => (
                <ReceiptSummary key={receipt.outcome_id} receipt={receipt} />
              ))}
            </ul>
          )}
          <button
            type="button"
            onClick={() => setFullOpen(true)}
            className="btn-secondary text-[12px]"
          >
            <FileCheck2 className="h-3.5 w-3.5" />
            查看完整回执与日志
          </button>
        </Section>
      </div>
    )
  }

  const renderFullModal = () => {
    if (!item || !detail) return null
    return (
      <Modal
        open={fullOpen}
        onClose={() => setFullOpen(false)}
        title="完整回执与日志"
        subtitle={item.title}
        maxWidthClass="max-w-3xl"
      >
        <div className="space-y-5">
          <section className="space-y-2">
            <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink">
              <FileCheck2 className="h-3.5 w-3.5 text-ink-4" />
              完整回执（{receipts?.length ?? 0} 条）
            </h3>
            {receiptsError ? (
              <p className="text-[12px] text-ink-4">{receiptsError}</p>
            ) : receipts && receipts.length > 0 ? (
              <ul className="space-y-2">
                {receipts.map((receipt) => (
                  <ReceiptDetail key={receipt.outcome_id} receipt={receipt} />
                ))}
              </ul>
            ) : (
              <p className="text-[12px] text-ink-4">暂无回执。</p>
            )}
          </section>

          {detail.type === 'run-failure' && (
            <section className="space-y-2">
              <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink">
                <AlertCircle className="h-3.5 w-3.5 text-hot" />
                运行日志与错误
              </h3>
              {detail.digestMarkdown && (
                <div className="rounded-[var(--radius-tile)] border border-line-soft bg-surface-2/60 px-3.5 py-2.5">
                  <MarkdownView content={detail.digestMarkdown} />
                </div>
              )}
              {detail.rawError && (
                <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-[var(--radius-tile)] border border-line-soft bg-bg-sunk/60 px-3.5 py-2.5 font-mono text-[11.5px] leading-relaxed text-ink-2">
                  {detail.rawError}
                </pre>
              )}
              {detail.artifacts.length > 0 && (
                <div>
                  <div className="text-[11.5px] text-ink-4">产物</div>
                  <ul className="mt-1 space-y-0.5">
                    {detail.artifacts.map((artifact) => (
                      <li key={artifact} className="mono text-[11.5px] text-ink-2 break-all">
                        {artifact}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </section>
          )}

          {detail.type === 'retryable' && (
            <section className="space-y-2">
              <h3 className="text-[12.5px] font-semibold text-ink">原始错误</h3>
              <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-[var(--radius-tile)] border border-line-soft bg-bg-sunk/60 px-3.5 py-2.5 font-mono text-[11.5px] leading-relaxed text-ink-2">
                {detail.lastError}
              </pre>
            </section>
          )}

          {detail.type === 'blocked' && (
            <section className="space-y-2">
              <h3 className="text-[12.5px] font-semibold text-ink">阻塞说明</h3>
              <p className="text-[12.5px] text-ink-2">{detail.reason}</p>
            </section>
          )}

          <section className="space-y-2">
            <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink">
              <History className="h-3.5 w-3.5 text-ink-4" />
              全部事件（{events?.length ?? 0} 条）
            </h3>
            {events && events.length > 0 ? (
              <ol className="relative ml-2 space-y-3 border-l border-line pl-4">
                {[...events]
                  .sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0))
                  .map((event) => (
                    <EventRow key={event.seq} event={event} />
                  ))}
              </ol>
            ) : (
              <p className="text-[12px] text-ink-4">暂无事件记录。</p>
            )}
          </section>
        </div>
      </Modal>
    )
  }

  const tone = item ? SEVERITY_TONE[item.severity] : 'amber'

  return (
    <>
      <SlideOverDrawer
        open={Boolean(item)}
        onClose={onClose}
        title={item?.title ?? ''}
        widthClass="max-w-[560px]"
        badges={
          item && (
            <>
              <span className="chip">{tagOf(item.kind)}</span>
              <span className={`inline-flex items-center gap-1 text-[11.5px] font-medium ${toneText(tone)}`}>
                <span className={`size-1.5 shrink-0 rounded-full ${toneDot(tone)}`} aria-hidden="true" />
                {SEVERITY_LABELS[item.severity]}
              </span>
              <span className="chip">{item.statusLabel}</span>
            </>
          )
        }
        subtitle={
          item ? (
            <span className="num">{formatShanghaiTimestamp(item.occurredAt)}</span>
          ) : undefined
        }
        footer={renderFooter()}
      >
        {body()}
      </SlideOverDrawer>
      {renderFullModal()}
    </>
  )
}
