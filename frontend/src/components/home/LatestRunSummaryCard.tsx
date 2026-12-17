import React, { useEffect, useState } from 'react'
import { ChevronRight, FileText } from 'lucide-react'
import type { NavigateFn } from '../../App'
import { formatDateYMD, formatRunnerMode } from '../../lib/labels'
import type { WorkflowRunRecord } from '../../types'
import { MarkdownView } from '../MarkdownView'
import { StatusBadge } from '../StatusBadge'
import { Collapse } from '../ui/Collapse'
import { extractFailureDigest } from './failureDigest'

interface Props {
  latestRun: WorkflowRunRecord | null
  onOpenApproval: (run: WorkflowRunRecord) => void
  onNavigate: NavigateFn
}

/**
 * Splits a standard P06 digest into its concise executive summary and the
 * verbose per-stage (`### 各环节结果`) breakdown so 「今日」 stays scannable
 * while keeping full stage details one click away.
 */
function splitDigestSections(markdown: string): { summary: string; stageDetails: string | null } {
  const match = /\n+(###\s+各环节结果[\s\S]*)$/.exec(markdown)
  if (!match || match.index <= 0) {
    return { summary: markdown, stageDetails: null }
  }
  const summary = markdown.slice(0, match.index).trim()
  const stageDetails = match[1].trim()
  return summary ? { summary, stageDetails } : { summary: markdown, stageDetails: null }
}

export const LatestRunSummaryCard: React.FC<Props> = ({
  latestRun,
  onOpenApproval,
  onNavigate,
}) => {
  const [showDiagnostics, setShowDiagnostics] = useState(false)
  const [showStageDetails, setShowStageDetails] = useState(false)

  useEffect(() => {
    setShowDiagnostics(false)
    setShowStageDetails(false)
  }, [latestRun?.run_id])

  const p00Node = latestRun?.nodes.find((n) => n.node_id === 'P00_PREPARE')
  const triageReport = p00Node?.payload?.triage_report ?? undefined
  const isFailed = latestRun?.status === 'FAILED'
  const isAwaitingApproval = latestRun?.status === 'AWAITING_APPROVAL'
  const failureInfo = isFailed && latestRun ? extractFailureDigest(latestRun) : null
  const digestParts =
    !isFailed && !isAwaitingApproval && latestRun?.digest_markdown
      ? splitDigestSections(latestRun.digest_markdown)
      : null

  return (
    <section className="card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line-soft px-4 py-3">
        <div className="flex items-center gap-2 min-w-0">
          <FileText className="w-4 h-4 text-accent shrink-0" />
          <h2 className="text-[14.5px] font-semibold text-ink">最近一次整理结论</h2>
        </div>
        {latestRun && (
          <div className="wb-meta">
            {triageReport && (triageReport.checked || 0) > 0 && (
              <span className="num">
                初筛 {triageReport.checked} → 跳过 {triageReport.skipped || 0}
              </span>
            )}
            <span
              className={`num ${
                triageReport && (triageReport.checked || 0) > 0 ? 'wb-dot-sep' : ''
              }`}
            >
              {formatDateYMD(latestRun.started_at)}
            </span>
            <span className="wb-dot-sep inline-flex items-center">
              <StatusBadge status={latestRun.status} dictType="run_status" variant="dot" />
            </span>
          </div>
        )}
      </div>

      {latestRun ? (
        <div className="p-4">
          {isFailed && failureInfo ? (
            <div className="space-y-3">
              <div className="rounded-[var(--radius-control)] border border-hot/25 bg-hot-soft/35 px-3.5 py-3 space-y-1.5">
                <div className="flex flex-wrap items-center gap-2 text-[12px]">
                  <span className="size-1.5 rounded-full bg-hot shrink-0" />
                  <span className="font-semibold text-hot">失败节点</span>
                  <span className="mono text-ink-2">{failureInfo.nodeLabel}</span>
                </div>
                <p className="text-[13px] text-ink leading-relaxed">
                  {failureInfo.conciseReason}
                </p>
                <p className="text-[11.5px] text-ink-4">
                  已按 fail-run 契约安全释放独占锁，未结算对话已退回排队队列。
                </p>
              </div>

              {failureInfo.hasDiagnostics && (
                <div>
                  <button
                    type="button"
                    aria-expanded={showDiagnostics}
                    onClick={() => setShowDiagnostics((v) => !v)}
                    className="pressable inline-flex items-center gap-1 text-[12px] font-medium text-ink-3 hover:text-ink"
                  >
                    <ChevronRight
                      className={`w-3.5 h-3.5 text-ink-4 transition-transform duration-200 ease-[var(--ease-out-quint)] ${
                        showDiagnostics ? 'rotate-90' : ''
                      }`}
                    />
                    <span>{showDiagnostics ? '收起完整诊断日志' : '查看完整诊断日志'}</span>
                  </button>
                  <Collapse open={showDiagnostics} lazy>
                    <div className="mt-2.5 space-y-2.5 rounded-[var(--radius-control)] border border-line-soft bg-bg-sunk/60 p-3.5">
                      {failureInfo.digestMarkdown && (
                        <MarkdownView content={failureInfo.digestMarkdown} />
                      )}
                      {failureInfo.rawError &&
                        (!failureInfo.digestMarkdown ||
                          !failureInfo.digestMarkdown.includes(failureInfo.rawError)) && (
                          <pre className="mono overflow-x-auto whitespace-pre-wrap break-words rounded-[var(--radius-mark)] border border-line-soft bg-surface px-3 py-2.5 text-[11.5px] leading-relaxed text-ink-2">
                            {failureInfo.rawError}
                          </pre>
                        )}
                      {failureInfo.artifacts.length > 0 && (
                        <div className="space-y-1 text-[11.5px] text-ink-4">
                          <div className="font-medium text-ink-3">相关诊断产物</div>
                          <ul className="mono space-y-0.5 break-all">
                            {failureInfo.artifacts.map((art) => (
                              <li key={art}>{art}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  </Collapse>
                </div>
              )}
            </div>
          ) : isAwaitingApproval ? (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-control)] border border-amber/35 bg-amber-soft/35 px-3.5 py-3">
              <p className="text-[13px] text-ink-2 leading-relaxed">
                本批已生成{' '}
                <strong className="num font-semibold text-ink">
                  {latestRun.planned_writes.length}
                </strong>{' '}
                项写入建议，等待确认放行后落盘并生成摘要报告。
              </p>
              <button
                type="button"
                onClick={() => onOpenApproval(latestRun)}
                className="pressable inline-flex h-7 shrink-0 items-center gap-1 rounded-[var(--radius-control)] bg-amber px-3 text-[12px] font-semibold text-amber-contrast hover:opacity-90"
              >
                立即审批
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          ) : digestParts ? (
            <div className="space-y-3">
              <MarkdownView content={digestParts.summary} />
              {digestParts.stageDetails && (
                <div>
                  <button
                    type="button"
                    aria-expanded={showStageDetails}
                    onClick={() => setShowStageDetails((v) => !v)}
                    className="pressable inline-flex items-center gap-1 text-[12px] font-medium text-ink-3 hover:text-ink"
                  >
                    <ChevronRight
                      className={`w-3.5 h-3.5 text-ink-4 transition-transform duration-200 ease-[var(--ease-out-quint)] ${
                        showStageDetails ? 'rotate-90' : ''
                      }`}
                    />
                    <span>{showStageDetails ? '收起各环节明细' : '查看各环节明细'}</span>
                  </button>
                  <Collapse open={showStageDetails} lazy>
                    <div className="mt-2.5 rounded-[var(--radius-control)] border border-line-soft bg-bg-sunk/60 p-3.5">
                      <MarkdownView content={digestParts.stageDetails} />
                    </div>
                  </Collapse>
                </div>
              )}
            </div>
          ) : latestRun.status === 'RUNNING' ? (
            <p className="py-1.5 text-[13px] text-ink-3">
              本批正在后台执行中，各阶段进度将实时同步，完成后自动展示摘要报告。
            </p>
          ) : latestRun.status === 'CANCELLED' ? (
            <p className="py-1.5 text-[13px] text-ink-4">
              本批写入已取消，未落盘任何改动，相关对话已退回排队队列。
            </p>
          ) : (
            <p className="py-1.5 text-[13px] text-ink-4">
              这一批还在等待审批或整理中，完成后会在这里展示摘要报告。
            </p>
          )}

          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-line-soft pt-2.5">
            <span className="wb-meta">
              <span>{formatRunnerMode(latestRun.runner_mode)}</span>
              {latestRun.admitted_sessions.length > 0 && (
                <span className="wb-dot-sep num">
                  审查 {latestRun.admitted_sessions.length} 段对话
                </span>
              )}
            </span>
            <button
              type="button"
              onClick={() =>
                onNavigate('runs', { runsTab: 'pipeline', runId: latestRun.run_id })
              }
              className="pressable inline-flex items-center gap-0.5 text-[12px] font-medium text-accent hover:text-accent-ink"
            >
              查看完整进度与明细
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      ) : (
        <div className="px-4 py-8 text-center space-y-2.5">
          <p className="text-[13px] text-ink-4">
            还没有整理批次，启动第一轮即可自动提炼知识笔记与避坑规则。
          </p>
          <button
            type="button"
            onClick={() => onNavigate('runs')}
            className="btn-secondary"
          >
            前往沉淀
            <ChevronRight className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
    </section>
  )
}
