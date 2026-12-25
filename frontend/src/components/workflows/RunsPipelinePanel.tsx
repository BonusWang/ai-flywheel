import React, { useEffect, useMemo, useState } from 'react'
import { dictLabel, useDicts } from '../../lib/DictsContext'
import {
  PHASE_LABELS,
  TRIGGER_LABELS,
  labelOf,
  preferredScrollBehavior,
} from '../../lib/labels'
import type { AuditEventRecord, SessionRecord, WorkflowRunRecord } from '../../types'
import { ListToolbar, PaginationBar, usePagination } from '../ListControls'
import { RunPipelineRow } from './RunPipelineRow'
import type { ApprovalSelection } from './useRunsWorkbench'

export const RunsPipelinePanel: React.FC<{
  runs: WorkflowRunRecord[]
  sessions: SessionRecord[]
  loadedOnce: boolean
  expandedRunId: string | null
  approvalRunId: string | null
  runEvents: AuditEventRecord[]
  approvalSel: Record<string, ApprovalSelection>
  busy: boolean
  feishuLabel: string
  pendingJumpRunId: string | null
  onResolveJump: (run: WorkflowRunRecord | null) => void
  onToggleRow: (run: WorkflowRunRecord) => void
  onOpenApproval: (run: WorkflowRunRecord) => void
  onToggleIndex: (runId: string, idx: number) => void
  onSelectAll: (run: WorkflowRunRecord, selectAll: boolean) => void
  onApprove: (run: WorkflowRunRecord) => void
  onReject: (run: WorkflowRunRecord) => void
}> = ({
  runs,
  sessions,
  loadedOnce,
  expandedRunId,
  approvalRunId,
  runEvents,
  approvalSel,
  busy,
  feishuLabel,
  pendingJumpRunId,
  onResolveJump,
  onToggleRow,
  onOpenApproval,
  onToggleIndex,
  onSelectAll,
  onApprove,
  onReject,
}) => {
  const dicts = useDicts()
  const [runQuery, setRunQuery] = useState('')
  const [runStatusFilter, setRunStatusFilter] = useState('all')
  const [runTriggerFilter, setRunTriggerFilter] = useState('all')
  const [highlightedRunId, setHighlightedRunId] = useState<string | null>(null)

  const filteredRuns = useMemo(() => {
    const q = runQuery.trim().toLowerCase()
    return [...runs]
      .filter((r) => (runStatusFilter === 'all' ? true : r.status === runStatusFilter))
      .filter((r) => (runTriggerFilter === 'all' ? true : r.trigger === runTriggerFilter))
      .filter((r) =>
        !q
          ? true
          : `${r.batch_date || ''} ${r.run_id} ${r.phase} ${labelOf(PHASE_LABELS, r.phase)} ${r.trigger} ${labelOf(TRIGGER_LABELS, r.trigger)} ${r.runner_mode} ${r.error || ''}`
              .toLowerCase()
              .includes(q)
      )
      .sort((a, b) =>
        String(b.started_at || b.created_at || '').localeCompare(
          String(a.started_at || a.created_at || '')
        )
      )
  }, [runs, runQuery, runStatusFilter, runTriggerFilter])

  const runsPager = usePagination(filteredRuns, 10)
  const latestRunId = runs[0]?.run_id
  const hasRunFilters =
    Boolean(runQuery.trim()) || runStatusFilter !== 'all' || runTriggerFilter !== 'all'

  useEffect(() => {
    if (!pendingJumpRunId) return
    const targetRunId = pendingJumpRunId
    const index = filteredRuns.findIndex((run) => run.run_id === targetRunId)
    if (index < 0) {
      const exists = runs.some((run) => run.run_id === targetRunId)
      if (exists && hasRunFilters) {
        setRunQuery('')
        setRunStatusFilter('all')
        setRunTriggerFilter('all')
      } else if (loadedOnce && !exists) {
        onResolveJump(null)
      }
      return
    }
    const targetPage = Math.floor(index / runsPager.pageSize) + 1
    if (runsPager.page !== targetPage) {
      runsPager.setPage(targetPage)
      return
    }
    const run = runs.find((entry) => entry.run_id === targetRunId) ?? null
    onResolveJump(run)
    setHighlightedRunId(targetRunId)
    requestAnimationFrame(() => {
      const row = document.getElementById(`run-row-${targetRunId}`)
      row?.scrollIntoView({ behavior: preferredScrollBehavior(), block: 'center' })
    })
    const clearTimer = window.setTimeout(() => setHighlightedRunId(null), 1350)
    return () => window.clearTimeout(clearTimer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    pendingJumpRunId,
    filteredRuns,
    runs,
    runsPager.page,
    runsPager.pageSize,
    hasRunFilters,
    loadedOnce,
  ])

  const resetFilters = () => {
    setRunQuery('')
    setRunStatusFilter('all')
    setRunTriggerFilter('all')
    runsPager.resetPage()
  }

  return (
    <div className="space-y-3">
      {runs.length > 0 && (
        <ListToolbar
          query={runQuery}
          onQueryChange={(q) => {
            setRunQuery(q)
            runsPager.resetPage()
          }}
          placeholder="按日期、批次号或错误信息搜索…"
          enableSlashShortcut
          hasActiveFilters={hasRunFilters}
          onResetFilters={resetFilters}
        >
          <select
            aria-label="批次状态筛选"
            value={runStatusFilter}
            onChange={(e) => {
              setRunStatusFilter(e.target.value)
              runsPager.resetPage()
            }}
            className="field-input h-8 px-2.5 text-[12px]"
          >
            <option value="all">全部状态</option>
            <option value="AWAITING_APPROVAL">
              {dictLabel(dicts, 'run_status', 'AWAITING_APPROVAL', '待审批')}
            </option>
            <option value="PASS">{dictLabel(dicts, 'run_status', 'PASS', '已通过')}</option>
            <option value="FAILED">{dictLabel(dicts, 'run_status', 'FAILED', '已失败')}</option>
            <option value="PARTIAL">
              {dictLabel(dicts, 'run_status', 'PARTIAL', '部分完成')}
            </option>
            <option value="CANCELLED">
              {dictLabel(dicts, 'run_status', 'CANCELLED', '已取消')}
            </option>
            <option value="RUNNING">
              {dictLabel(dicts, 'run_status', 'RUNNING', '运行中')}
            </option>
          </select>
          <select
            aria-label="触发方式筛选"
            value={runTriggerFilter}
            onChange={(e) => {
              setRunTriggerFilter(e.target.value)
              runsPager.resetPage()
            }}
            className="field-input h-8 px-2.5 text-[12px]"
          >
            <option value="all">全部触发方式</option>
            <option value="scheduled">定时调度</option>
            <option value="supervisor">主管调度</option>
            <option value="api">手动触发</option>
            <option value="cli">命令行触发</option>
          </select>
        </ListToolbar>
      )}

      {filteredRuns.length === 0 ? (
        <div className="wb-list p-12 text-center space-y-3">
          <p className="text-[13.5px] text-ink-4">
            {runs.length === 0
              ? '还没有整理批次，点击右上角「立即整理一轮」开始第一次沉淀。'
              : '没有符合当前筛选条件的整理批次。'}
          </p>
          {hasRunFilters && (
            <button type="button" onClick={resetFilters} className="btn-secondary">
              清空筛选条件
            </button>
          )}
        </div>
      ) : (
        <div className="wb-list">
          <div className="divide-y divide-line">
            {runsPager.pageItems.map((run, idx) => (
              <div
                key={run.run_id}
                id={`run-row-${run.run_id}`}
                className={highlightedRunId === run.run_id ? 'animate-row-highlight' : ''}
              >
                <RunPipelineRow
                  run={run}
                  isLatest={run.run_id === latestRunId}
                  isExpanded={expandedRunId === run.run_id}
                  isApprovalDrawerOpen={Boolean(approvalRunId)}
                  batchNo={
                    run.batch_seq ||
                    filteredRuns.length - (runsPager.page - 1) * runsPager.pageSize - idx
                  }
                  sessions={sessions}
                  events={runEvents}
                  approvedIndices={approvalSel[run.run_id]?.selected ?? []}
                  busy={busy}
                  feishuLabel={feishuLabel}
                  onToggleRow={onToggleRow}
                  onOpenApproval={onOpenApproval}
                  onToggleIndex={(pIdx) => onToggleIndex(run.run_id, pIdx)}
                  onSelectAll={(selectAll) => onSelectAll(run, selectAll)}
                  onApprove={() => onApprove(run)}
                  onReject={() => onReject(run)}
                />
              </div>
            ))}
          </div>
          <div className="px-4 pb-3">
            <PaginationBar
              total={runsPager.total}
              page={runsPager.page}
              pageSize={runsPager.pageSize}
              totalPages={runsPager.totalPages}
              onPageChange={runsPager.setPage}
              onPageSizeChange={runsPager.setPageSize}
            />
          </div>
        </div>
      )}
    </div>
  )
}
