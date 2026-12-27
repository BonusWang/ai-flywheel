import React, { useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, ChevronDown, Terminal } from 'lucide-react'
import { dictLabel, useDicts } from '../../lib/DictsContext'
import {
  APPROVAL_MODE_LABELS,
  CLIENT_LABELS,
  STAGE_PLAIN_NAMES,
  formatRelativeTime,
  formatRunnerMode,
  labelOf,
} from '../../lib/labels'
import type { AuditEventRecord, SessionRecord, WorkflowRunRecord } from '../../types'
import { MarkdownView } from '../MarkdownView'
import { SegmentedControl, tabId, tabPanelId } from '../PageLayout'
import { StatusBadge } from '../StatusBadge'
import { Collapse } from '../ui/Collapse'
import { ApprovalDrawer } from './ApprovalDrawer'
import { NodeDetailPanel } from './NodeDetailPanel'
import { NoiseFunnelStrip } from './NoiseFunnelStrip'

type DiagnosticsTab = 'stages' | 'events'

const DIAG_TABS_ID = 'run-detail-diag-tabs'

function defaultNodeIdForRun(run: WorkflowRunRecord): string {
  const failed = run.nodes.find((n) => n.status === 'FAILED')
  if (failed) return failed.node_id
  const running = run.nodes.find((n) => n.status === 'RUNNING')
  if (running) return running.node_id
  if (run.status === 'AWAITING_APPROVAL') return 'P04_WRITE_VERIFY'
  const p04 = run.nodes.find((n) => n.node_id === 'P04_WRITE_VERIFY' && n.status === 'PASS')
  if (p04) return p04.node_id
  return run.nodes[0]?.node_id || 'P00_PREPARE'
}

function firstErrorLine(raw: string | null | undefined): string {
  if (!raw) return ''
  const line = raw
    .split(/\r?\n/)
    .map((part) => part.trim())
    .find(Boolean)
  return line || ''
}

export const RunDetailPanel: React.FC<{
  run: WorkflowRunRecord
  isExpanded?: boolean
  isApprovalDrawerOpen?: boolean
  sessions: SessionRecord[]
  events: AuditEventRecord[]
  approvedIndices: number[]
  busy: boolean
  feishuLabel: string
  onToggleIndex: (idx: number) => void
  onSelectAll: (selectAll: boolean) => void
  onOpenApproval?: () => void
  onApprove: () => void
  onReject: () => void
}> = ({
  run,
  isExpanded = true,
  isApprovalDrawerOpen = false,
  sessions,
  events,
  approvedIndices,
  busy,
  feishuLabel,
  onToggleIndex,
  onSelectAll,
  onOpenApproval,
  onApprove,
  onReject,
}) => {
  const dicts = useDicts()
  const isAwaiting = run.status === 'AWAITING_APPROVAL'
  const isFailed = run.status === 'FAILED'

  const [diagOpen, setDiagOpen] = useState(isFailed)
  const [diagTab, setDiagTab] = useState<DiagnosticsTab>('stages')
  const [selectedNodeId, setSelectedNodeId] = useState<string>(() => defaultNodeIdForRun(run))

  const prevRunIdRef = useRef(run.run_id)
  const prevStatusRef = useRef(run.status)

  useEffect(() => {
    if (prevRunIdRef.current !== run.run_id) {
      prevRunIdRef.current = run.run_id
      prevStatusRef.current = run.status
      setDiagOpen(run.status === 'FAILED')
      setDiagTab('stages')
      setSelectedNodeId(defaultNodeIdForRun(run))
      return
    }
    if (prevStatusRef.current !== 'FAILED' && run.status === 'FAILED') {
      setDiagOpen(true)
      setSelectedNodeId(defaultNodeIdForRun(run))
    }
    prevStatusRef.current = run.status
  }, [run])

  const failedNode = useMemo(
    () => run.nodes.find((n) => n.status === 'FAILED') ?? null,
    [run.nodes]
  )
  const runningNode = useMemo(
    () => run.nodes.find((n) => n.status === 'RUNNING') ?? null,
    [run.nodes]
  )
  const activeNode =
    run.nodes.find((n) => n.node_id === selectedNodeId) || run.nodes[0] || null

  const batchSessions = useMemo(
    () => sessions.filter((s) => run.admitted_sessions.includes(s.session_key)),
    [sessions, run.admitted_sessions]
  )

  const rawFailureText = (run.error || failedNode?.error || '').trim()
  const conciseFailure = firstErrorLine(rawFailureText) || '批次执行中断，请查看下方技术诊断。'
  const hasMultilineFailure = rawFailureText.includes('\n') && rawFailureText !== conciseFailure

  return (
    <div className="border-t border-line-soft bg-bg-sunk/45 px-5 py-4 space-y-3.5">
      <Collapse open={isAwaiting} unmountOnExit>
        <ApprovalDrawer
          run={run}
          active={isExpanded && isAwaiting && !isApprovalDrawerOpen}
          emitFeishuTestId={isExpanded && !isApprovalDrawerOpen}
          approvedIndices={approvedIndices}
          busy={busy}
          feishuLabel={feishuLabel}
          onToggleIndex={onToggleIndex}
          onSelectAll={onSelectAll}
          onOpenFocused={onOpenApproval}
          onApprove={onApprove}
          onReject={onReject}
        />
      </Collapse>

      {/* Primary conclusion block */}
      <section className="card p-4 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-line-soft">
          <h3 className="text-[13px] font-semibold text-ink">本批结论</h3>
          <span className="text-[11.5px] text-ink-4">
            {labelOf(APPROVAL_MODE_LABELS, run.approval_mode, '智能审批')} ·{' '}
            {formatRunnerMode(run.runner_mode)} · <span className="mono">{run.run_id}</span>
          </span>
        </div>

        {isFailed ? (
          <div className="space-y-2.5">
            <div className="rounded-[var(--radius-tile)] border border-hot/30 bg-hot-soft/70 px-3.5 py-3 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2 text-[12.5px] font-semibold text-hot">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>
                  {failedNode
                    ? `在 ${failedNode.node_id.split('_')[0]} · ${
                        STAGE_PLAIN_NAMES[failedNode.node_id] || failedNode.name
                      } 环节失败`
                    : '本批执行失败'}
                </span>
              </div>
              <p className="text-[13px] text-ink leading-relaxed break-words">{conciseFailure}</p>
              {hasMultilineFailure && (
                <p className="text-[11.5px] text-ink-3">
                  完整报错与逐环节日志已在下方「技术诊断」自动展开。
                </p>
              )}
              <p className="text-[11.5px] text-ink-4 pt-0.5">
                已按失败回滚契约释放独占锁，未落盘对话已退回待整理队列。
              </p>
            </div>
            {run.digest_markdown && (
              <div className="pt-1">
                <MarkdownView content={run.digest_markdown} />
              </div>
            )}
          </div>
        ) : run.digest_markdown ? (
          <MarkdownView content={run.digest_markdown} />
        ) : (
          <p className="text-[13px] text-ink-4">
            {isAwaiting
              ? `本批已整理出 ${run.planned_writes.length} 项写入建议，审批通过并完成落盘核验后会自动生成本批结论。`
              : run.status === 'RUNNING'
                ? `本批正在执行中${
                    runningNode
                      ? `（当前：${runningNode.node_id.split('_')[0]} ${
                          STAGE_PLAIN_NAMES[runningNode.node_id] || runningNode.name
                        }）`
                      : ''
                  }，完成后会自动生成结论摘要。`
                : run.status === 'CANCELLED'
                  ? '本批写入已放弃，相关对话已退回待整理队列。'
                  : '本批尚未生成结论摘要。'}
          </p>
        )}
      </section>

      {/* Admitted sessions block */}
      <section className="card p-4 space-y-2">
        <div className="flex items-center justify-between gap-2 pb-1.5 border-b border-line-soft">
          <h3 className="text-[13px] font-semibold text-ink">
            涉及对话{' '}
            <span className="num font-normal text-[12px] text-ink-4">
              ({run.admitted_sessions.length})
            </span>
          </h3>
        </div>

        {batchSessions.length === 0 ? (
          <div className="space-y-2">
            <p className="text-[12.5px] text-ink-4">
              {run.admitted_sessions.length > 0
                ? `本批共纳入 ${run.admitted_sessions.length} 段对话记录。`
                : '本批未纳入新的对话记录。'}
            </p>
            {run.admitted_sessions.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {run.admitted_sessions.slice(0, 8).map((key) => (
                  <span key={key} className="chip mono max-w-[260px] truncate" title={key}>
                    {key}
                  </span>
                ))}
                {run.admitted_sessions.length > 8 && (
                  <span className="text-[11.5px] text-ink-4 self-center num">
                    等 {run.admitted_sessions.length} 段
                  </span>
                )}
              </div>
            )}
          </div>
        ) : (
          <div
            className={`divide-y divide-line-soft ${
              batchSessions.length > 5 ? 'max-h-[280px] overflow-y-auto pr-1' : ''
            }`}
          >
            {batchSessions.map((s) => (
              <div
                key={s.session_key}
                className="py-2 flex items-center justify-between gap-3"
              >
                <div className="min-w-0">
                  <div className="text-[13px] font-medium text-ink truncate">
                    {s.title || s.session_key}
                  </div>
                  <div className="text-[11.5px] text-ink-4 truncate">
                    {dictLabel(dicts, 'client_type', s.client, labelOf(CLIENT_LABELS, s.client))}
                    {s.summary ? ` · ${s.summary}` : ''}
                  </div>
                </div>
                <StatusBadge status={s.status} variant="dot" />
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Collapsible Technical Diagnostics (collapsed by default; auto-expanded on FAILED) */}
      <section className="rounded-[var(--radius-card)] border border-line bg-surface/80 overflow-hidden">
        <button
          type="button"
          aria-expanded={diagOpen}
          onClick={() => setDiagOpen((open) => !open)}
          className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left transition-colors hover:bg-bg-sunk/60"
        >
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <Terminal className="w-3.5 h-3.5 text-ink-4 shrink-0" />
            <span className="text-[12.5px] font-semibold text-ink-2">技术诊断</span>
            <span className="text-[11.5px] text-ink-4 num">
              筛选漏斗 · {run.nodes.length} 阶段与模型用量 · {events.length} 条审计记录
            </span>
            {isFailed && (
              <span className="rounded-full bg-hot-soft px-2 py-0.5 text-[10.5px] font-medium text-hot">
                含异常细节
              </span>
            )}
          </div>
          <span className="inline-flex shrink-0 items-center gap-1 text-[11.5px] text-ink-4">
            <span>{diagOpen ? '收起' : '展开'}</span>
            <ChevronDown
              className={`w-3.5 h-3.5 transition-transform duration-200 ease-[var(--ease-out-quint)] ${
                diagOpen ? 'rotate-180' : ''
              }`}
            />
          </span>
        </button>

        <Collapse open={diagOpen} lazy>
          <div className="border-t border-line-soft bg-bg-sunk/25 px-4 py-3.5 space-y-3.5">
            <NoiseFunnelStrip run={run} />

            <div className="flex flex-wrap items-center justify-between gap-2">
              <SegmentedControl
                ariaLabel="技术诊断视图"
                idBase={DIAG_TABS_ID}
                size="sm"
                items={[
                  { key: 'stages', label: '阶段详情与模型用量', count: run.nodes.length },
                  { key: 'events', label: '审计轨迹', count: events.length || undefined },
                ]}
                active={diagTab}
                onChange={(k) => setDiagTab(k === 'events' ? 'events' : 'stages')}
              />
              <span className="mono text-[11px] text-ink-4">{run.run_id}</span>
            </div>

            <div
              key={diagTab}
              role="tabpanel"
              id={tabPanelId(DIAG_TABS_ID, diagTab)}
              aria-labelledby={tabId(DIAG_TABS_ID, diagTab)}
              className="animate-tab-enter"
            >
              {diagTab === 'stages' ? (
                <NodeDetailPanel
                  nodes={run.nodes}
                  activeNode={activeNode}
                  onSelectNode={setSelectedNodeId}
                />
              ) : (
                <div className="card p-3.5">
                  {events.length === 0 ? (
                    <p className="text-[12.5px] text-ink-4">暂无操作审计记录。</p>
                  ) : (
                    <div className="divide-y divide-line-soft">
                      {events.map((ev) => (
                        <div
                          key={ev.seq}
                          className="py-2 flex flex-wrap items-center justify-between gap-2 text-[12px]"
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            <span className="chip mono">{ev.event_type}</span>
                            <span className="text-ink-2 break-words">{ev.summary}</span>
                          </div>
                          <span className="num text-[11.5px] text-ink-4 shrink-0">
                            {formatRelativeTime(ev.created_at)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </Collapse>
      </section>
    </div>
  )
}
