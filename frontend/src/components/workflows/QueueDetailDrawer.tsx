import React, { useEffect, useMemo, useState } from 'react'
import {
  Ban,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileText,
  History,
  RotateCcw,
  UserCheck,
  UserX,
  Zap,
} from 'lucide-react'
import {
  formatRelativeTime,
  formatShanghaiTimestamp,
  labelOf,
} from '../../lib/labels'
import type {
  AuditEventRecord,
  DistillQueueItem,
  QueueAction,
  SessionRecord,
} from '../../types'
import { CopyButton } from '../CodeBlock'
import { StatusBadge } from '../StatusBadge'
import { SlideOverDrawer, type DrawerNavProps } from '../ui/SlideOverDrawer'

function readPayloadString(
  payload: Record<string, unknown> | null | undefined,
  key: string
): string {
  const val = payload?.[key]
  return typeof val === 'string' ? val : ''
}

function readPayloadNumber(
  payload: Record<string, unknown> | null | undefined,
  key: string
): number | null {
  const val = payload?.[key]
  return typeof val === 'number' && Number.isFinite(val) ? val : null
}

const PREVIEW_COLLAPSE_CHARS = 720
const PREVIEW_COLLAPSE_LINES = 14

export const QueueDetailDrawer: React.FC<{
  item: DistillQueueItem | null
  session: SessionRecord | null
  open: boolean
  nav?: DrawerNavProps
  events: AuditEventRecord[]
  eventsLoading: boolean
  clientLabel: string
  channelLabel: string
  priorityLabel: string
  excludeReasonLabel: string
  statusLabels: Record<string, string>
  excludeReasonLabels: Record<string, string>
  acting: boolean
  triggerBusy: boolean
  onClose: () => void
  onAction: (action: QueueAction) => void
  onTrigger: () => void
  onJumpToRun: (runId: string) => void
}> = ({
  item,
  session,
  open,
  nav,
  events,
  eventsLoading,
  clientLabel,
  channelLabel,
  priorityLabel,
  excludeReasonLabel,
  statusLabels,
  excludeReasonLabels,
  acting,
  triggerBusy,
  onClose,
  onAction,
  onTrigger,
  onJumpToRun,
}) => {
  const [contentExpanded, setContentExpanded] = useState(false)

  useEffect(() => {
    setContentExpanded(false)
  }, [item?.queue_id])

  const previewInfo = useMemo(() => {
    if (!item) {
      return {
        text: '',
        sourceLabel: '',
        turnRange: '',
        summaryHint: '',
        isLong: false,
      }
    }
    const chunkText = readPayloadString(item.payload, 'chunk_text').trim()
    const turnStart = readPayloadNumber(item.payload, 'turn_start')
    const turnEnd = readPayloadNumber(item.payload, 'turn_end')
    const turnRange =
      turnStart !== null && turnEnd !== null && turnEnd > 0
        ? turnStart > 0
          ? `第 ${turnStart}–${turnEnd} 轮`
          : `共 ${turnEnd} 轮`
        : ''

    const sessionContent = (session?.content || '').trim()
    const sessionSummary = (session?.summary || '').trim()

    let text = ''
    let sourceLabel = '对话正文预览'
    let summaryHint = ''

    if (chunkText) {
      text = chunkText
      sourceLabel = item.chunk_total > 1 ? `分片正文 (${item.chunk_index}/${item.chunk_total})` : '对话正文'
      if (sessionSummary && sessionSummary !== chunkText) {
        summaryHint = sessionSummary
      }
    } else if (sessionContent) {
      text = sessionContent
      sourceLabel = '会话正文'
      if (sessionSummary && sessionSummary !== sessionContent) {
        summaryHint = sessionSummary
      }
    } else if (sessionSummary) {
      text = sessionSummary
      sourceLabel = '会话摘要'
    }

    const lineCount = text ? text.split('\n').length : 0
    const isLong = text.length > PREVIEW_COLLAPSE_CHARS || lineCount > PREVIEW_COLLAPSE_LINES

    return { text, sourceLabel, turnRange, summaryHint, isLong }
  }, [item, session])

  const subagentMeta = useMemo(() => {
    if (!item?.is_subagent) return null
    const nickname = readPayloadString(item.payload, 'subagent_nickname')
    const role = readPayloadString(item.payload, 'subagent_role')
    return { nickname, role }
  }, [item])

  if (!item) {
    return (
      <SlideOverDrawer open={false} onClose={onClose} title="" widthClass="max-w-[580px]">
        {null}
      </SlideOverDrawer>
    )
  }

  const title = item.title || item.session_key
  const isOptOut = item.exclude_reason_code === 'USER_OPT_OUT'
  const isProcessed = item.status === 'processed'
  const isProcessing = item.status === 'processing'
  const canSelect = !isProcessed && !isProcessing
  const canTrigger = item.status === 'queued'
  const canRequeue =
    item.status === 'excluded' ||
    item.status === 'withdrawn' ||
    item.status === 'dead_letter'

  const badges = (
    <>
      <StatusBadge status={item.status} dictType="queue_status" variant="pill" />
      {item.priority === 'P0_CORE' && (
        <span className="inline-flex items-center rounded-full border border-hot/35 bg-hot-soft px-2 py-0.5 text-[11px] font-semibold text-hot">
          P0 核心
        </span>
      )}
      {item.is_subagent && (
        <span className="inline-flex items-center rounded-full border border-accent/30 bg-accent-soft px-2 py-0.5 text-[11px] font-medium text-accent-ink">
          子代理{subagentMeta?.nickname ? ` · ${subagentMeta.nickname}` : ''}
          {subagentMeta?.role ? ` (${subagentMeta.role})` : ''}
        </span>
      )}
      {item.chunk_total > 1 && (
        <span className="chip mono">
          分片 {item.chunk_index}/{item.chunk_total}
        </span>
      )}
      {item.revision > 1 && <span className="chip mono">v{item.revision}</span>}
    </>
  )

  const footer = (
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-wrap items-center gap-1.5">
        {canTrigger && (
          <button
            type="button"
            disabled={acting}
            onClick={() => onAction('exclude')}
            className="btn-secondary text-[12px]"
            title="本次不整理这段对话（5 秒内可撤销，也可随时重新加入）"
          >
            <Ban className="w-3.5 h-3.5" />
            移出队列
          </button>
        )}
        {canSelect && !isOptOut && (
          <button
            type="button"
            disabled={acting}
            onClick={() => onAction('opt_out')}
            className="pressable inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-control)] border border-line bg-surface px-2.5 text-[12px] text-ink-3 hover:border-hot/45 hover:text-hot disabled:opacity-45"
            title="标记后，后续同步归档也会永久跳过此会话"
          >
            <UserX className="w-3.5 h-3.5" />
            不再整理
          </button>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2 ml-auto">
        {canRequeue &&
          (isOptOut ? (
            <button
              type="button"
              disabled={acting}
              onClick={() => onAction('clear_opt_out')}
              className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12px]"
            >
              <UserCheck className="w-3.5 h-3.5" />
              恢复整理
            </button>
          ) : (
            <button
              type="button"
              disabled={acting}
              onClick={() => onAction('requeue')}
              className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12px]"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              重新加入队列
            </button>
          ))}
        {canTrigger && (
          <button
            type="button"
            disabled={triggerBusy || acting}
            onClick={onTrigger}
            className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12px]"
          >
            <Zap className="w-3.5 h-3.5" />
            插队整理
          </button>
        )}
      </div>
    </div>
  )

  return (
    <SlideOverDrawer
      open={open}
      onClose={onClose}
      title={title}
      badges={badges}
      subtitle={
        <span className="wb-meta">
          <span>{clientLabel}</span>
          <span className="wb-dot-sep">{channelLabel}</span>
          <span className="wb-dot-sep" title={formatShanghaiTimestamp(item.created_at)}>
            {formatRelativeTime(item.created_at)}
          </span>
        </span>
      }
      nav={nav}
      footer={footer}
      widthClass="max-w-[580px]"
    >
      <div className="space-y-5">
        {/* Status reason / focus callout */}
        {item.status === 'excluded' && (
          <div className="rounded-[var(--radius-tile)] border border-line-strong bg-bg-sunk/70 px-3.5 py-2.5 text-[12.5px] text-ink-2">
            <span className="font-medium text-ink">移出原因：</span>
            <span>{excludeReasonLabel}</span>
            {item.exclude_reason_detail && (
              <span className="text-ink-3"> · {item.exclude_reason_detail}</span>
            )}
          </div>
        )}
        {item.status === 'dead_letter' && (
          <div className="rounded-[var(--radius-tile)] border border-hot/35 bg-hot-soft px-3.5 py-2.5 text-[12.5px] text-hot">
            <span className="font-medium">失败原因：</span>
            <span>{item.last_error || '重试已达上限，可重新加入再次尝试'}</span>
          </div>
        )}
        {item.focus_note && (
          <div className="rounded-[var(--radius-tile)] border border-accent/30 bg-accent-softer px-3.5 py-2.5 text-[12.5px] text-ink-2">
            <span className="font-medium text-accent-ink">重点关注：</span>
            <span>{item.focus_note}</span>
          </div>
        )}

        {/* Metadata Grid */}
        <section className="rounded-[var(--radius-tile)] border border-line-soft bg-bg-sunk/45 p-3.5">
          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-2.5 text-[12px]">
            <div className="sm:col-span-2 min-w-0">
              <dt className="text-[11px] text-ink-4">工作区完整路径</dt>
              <dd className="mt-0.5 flex items-center justify-between gap-2">
                <span
                  className="mono text-ink-2 break-all"
                  title={item.workspace || undefined}
                >
                  {item.workspace || '—'}
                </span>
                {item.workspace && (
                  <CopyButton text={item.workspace} label="复制" className="shrink-0 !h-6 !text-[11px]" />
                )}
              </dd>
            </div>

            <div>
              <dt className="text-[11px] text-ink-4">来源工具</dt>
              <dd className="mt-0.5 font-medium text-ink-2">{clientLabel}</dd>
            </div>

            <div>
              <dt className="text-[11px] text-ink-4">入队方式</dt>
              <dd className="mt-0.5 text-ink-2">{channelLabel}</dd>
            </div>

            <div>
              <dt className="text-[11px] text-ink-4">创建时间</dt>
              <dd className="mt-0.5 num text-ink-2">
                {formatShanghaiTimestamp(item.created_at)}
              </dd>
            </div>

            <div>
              <dt className="text-[11px] text-ink-4">优先级</dt>
              <dd className="mt-0.5 text-ink-2">
                {priorityLabel || item.priority || '默认'}
                {item.is_oversized && item.chunk_total <= 1 ? ' · 长对话已精简' : ''}
              </dd>
            </div>

            <div className="sm:col-span-2 min-w-0">
              <dt className="text-[11px] text-ink-4">会话键</dt>
              <dd className="mt-0.5 flex items-center justify-between gap-2">
                <span className="mono text-[11.5px] text-ink-2 break-all">
                  {item.session_key}
                </span>
                <CopyButton text={item.session_key} label="复制" className="shrink-0 !h-6 !text-[11px]" />
              </dd>
            </div>

            {(item.chunk_total > 1 || item.revision > 1 || item.retry_count > 0 || previewInfo.turnRange) && (
              <div>
                <dt className="text-[11px] text-ink-4">分片与重试</dt>
                <dd className="mt-0.5 num text-ink-2">
                  分片 {item.chunk_index}/{item.chunk_total}
                  {previewInfo.turnRange ? ` · ${previewInfo.turnRange}` : ''}
                  {item.revision > 1 ? ` · 第 ${item.revision} 版` : ''}
                  {item.retry_count > 0 ? ` · 重试 ${item.retry_count}/${item.max_retries}` : ''}
                </dd>
              </div>
            )}

            {item.run_id && (
              <div>
                <dt className="text-[11px] text-ink-4">关联批次</dt>
                <dd className="mt-0.5">
                  <button
                    type="button"
                    onClick={() => {
                      const targetRun = item.run_id
                      if (!targetRun) return
                      onClose()
                      onJumpToRun(targetRun)
                    }}
                    className="pressable mono inline-flex items-center gap-1 text-[12px] text-accent-ink hover:underline"
                  >
                    <span>{item.run_id}</span>
                    <ExternalLink className="w-3 h-3 shrink-0" />
                  </button>
                </dd>
              </div>
            )}
          </dl>
        </section>

        {/* Real Content Preview */}
        <section className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-ink">
              <FileText className="w-3.5 h-3.5 text-ink-4" />
              <span>{previewInfo.sourceLabel || '对话内容预览'}</span>
              {previewInfo.turnRange && (
                <span className="num font-normal text-[11.5px] text-ink-4">
                  · {previewInfo.turnRange}
                </span>
              )}
            </h3>
            {previewInfo.text && (
              <CopyButton text={previewInfo.text} label="复制正文" className="!h-6 !text-[11px]" />
            )}
          </div>

          {previewInfo.summaryHint && (
            <p className="text-[12px] text-ink-3 leading-relaxed rounded-[var(--radius-control)] bg-bg-sunk/50 px-3 py-2 border border-line-soft">
              <span className="font-medium text-ink-2">摘要：</span>
              {previewInfo.summaryHint}
            </p>
          )}

          {previewInfo.text ? (
            <div className="rounded-[var(--radius-tile)] border border-line bg-surface-2 overflow-hidden">
              <div
                className={`relative px-3.5 py-3 ${
                  !contentExpanded && previewInfo.isLong ? 'max-h-[260px] overflow-hidden' : ''
                }`}
              >
                <pre className="whitespace-pre-wrap break-words font-mono text-[12px] leading-[1.65] text-ink-2">
                  {previewInfo.text}
                </pre>
                {!contentExpanded && previewInfo.isLong && (
                  <div className="pointer-events-none absolute inset-x-0 bottom-0 h-14 bg-gradient-to-t from-surface-2 via-surface-2/85 to-transparent" />
                )}
              </div>
              {previewInfo.isLong && (
                <div className="border-t border-line-soft bg-bg-sunk/40 px-3.5 py-1.5 flex items-center justify-between text-[11.5px]">
                  <span className="num text-ink-4">
                    共 {previewInfo.text.length.toLocaleString()} 字
                  </span>
                  <button
                    type="button"
                    onClick={() => setContentExpanded((v) => !v)}
                    className="pressable inline-flex items-center gap-1 font-medium text-accent-ink hover:underline"
                  >
                    {contentExpanded ? (
                      <>
                        <ChevronUp className="w-3.5 h-3.5" />
                        收起全文
                      </>
                    ) : (
                      <>
                        <ChevronDown className="w-3.5 h-3.5" />
                        展开全文
                      </>
                    )}
                  </button>
                </div>
              )}
            </div>
          ) : (
            <div className="rounded-[var(--radius-tile)] border border-dashed border-line px-4 py-6 text-center text-[12.5px] text-ink-4">
              暂无可预览的对话正文（仅保存了元信息，或归档原文尚未抽取）。
            </div>
          )}
        </section>

        {/* Chronological Audit Trail */}
        <section className="space-y-2.5">
          <h3 className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-ink">
            <History className="w-3.5 h-3.5 text-ink-4" />
            <span>流转与审计轨迹</span>
            {!eventsLoading && events.length > 0 && (
              <span className="num text-[11.5px] font-normal text-ink-4">
                ({events.length})
              </span>
            )}
          </h3>

          {eventsLoading ? (
            <div className="space-y-2 py-1" aria-busy="true">
              <div className="skeleton-block h-4 w-3/4" />
              <div className="skeleton-block h-4 w-2/3" />
              <div className="skeleton-block h-4 w-1/2" />
            </div>
          ) : events.length === 0 ? (
            <p className="text-[12px] text-ink-4 py-1">暂无状态变化记录。</p>
          ) : (
            <ol className="relative ml-2 border-l border-line pl-4 space-y-3">
              {events.map((event) => (
                <li key={event.seq} className="relative text-[12px]">
                  <span className="absolute -left-[21px] top-1.5 size-2 rounded-full border border-surface bg-line-strong" />
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {event.from_status || event.to_status ? (
                        <span className="inline-flex items-center gap-1 font-medium text-ink-2">
                          <span className="text-ink-3">
                            {labelOf(statusLabels, event.from_status, event.from_status || '—')}
                          </span>
                          <span className="text-ink-4">→</span>
                          <span className="text-ink">
                            {labelOf(statusLabels, event.to_status, event.to_status || '—')}
                          </span>
                        </span>
                      ) : (
                        <span className="font-medium text-ink-2">{event.event_type}</span>
                      )}
                      {event.reason_code && (
                        <span className="mono rounded-[var(--radius-mark)] bg-bg-sunk px-1.5 py-0.5 text-[11px] text-ink-3">
                          {labelOf(excludeReasonLabels, event.reason_code, event.reason_code)}
                        </span>
                      )}
                    </div>
                    <span
                      className="num text-[11px] text-ink-4"
                      title={formatShanghaiTimestamp(event.created_at)}
                    >
                      {formatRelativeTime(event.created_at)}
                    </span>
                  </div>
                  {event.summary && (
                    <p className="mt-0.5 text-[12px] text-ink-3 leading-relaxed">
                      {event.summary}
                    </p>
                  )}
                </li>
              ))}
            </ol>
          )}
        </section>
      </div>
    </SlideOverDrawer>
  )
}
