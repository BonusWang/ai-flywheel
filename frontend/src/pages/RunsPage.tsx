import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { GitBranch, Inbox } from 'lucide-react'
import type { RouteIntent } from '../App'
import { api } from '../api'
import { PageShell, UnderlineTabs, tabId, tabPanelId } from '../components/PageLayout'
import { Collapse } from '../components/ui/Collapse'
import { BatchApprovalDrawer } from '../components/workflows/BatchApprovalDrawer'
import { ManualSessionForm } from '../components/workflows/ManualSessionForm'
import { QueueReTriageBanner } from '../components/workflows/QueueBulkControls'
import { QueueInventoryPanel } from '../components/workflows/QueueInventoryPanel'
import { RunsPipelinePanel } from '../components/workflows/RunsPipelinePanel'
import {
  RunsWorkbenchHeader,
  formatRunsTabSummary,
} from '../components/workflows/RunsWorkbenchHeader'
import { useRunsWorkbench } from '../components/workflows/useRunsWorkbench'
import type { AuditEventRecord, QueueSummary, WorkflowRunRecord } from '../types'

interface Props {
  refreshToken: number
  onGlobalRefresh: () => void
  intent?: RouteIntent
}

const RUNS_TABS_ID = 'runs-tabs'

function normalizeQueueStatus(raw?: string): string {
  if (raw === undefined) return 'queued'
  if (raw === '' || raw === 'all') return 'all'
  return raw
}

export const RunsPage: React.FC<Props> = ({ refreshToken, onGlobalRefresh, intent }) => {
  const [expandedRunId, setExpandedRunId] = useState<string | null>(null)
  const [approvalRunId, setApprovalRunId] = useState<string | null>(null)
  const [runEvents, setRunEvents] = useState<AuditEventRecord[]>([])
  const [showNewSession, setShowNewSession] = useState(false)

  const [activeTab, setActiveTab] = useState<'queue' | 'pipeline' | null>(
    intent?.runsTab ?? (intent?.runId ? 'pipeline' : intent?.queueStatus ? 'queue' : null)
  )
  const [queueStatusFilter, setQueueStatusFilter] = useState(() =>
    normalizeQueueStatus(intent?.queueStatus)
  )
  const [pendingJumpRunId, setPendingJumpRunId] = useState<string | null>(intent?.runId ?? null)
  const openApprovalOnJumpRef = useRef<boolean>(Boolean(intent?.runId))

  const handleRunsLoaded = useCallback(
    (loadedRuns: WorkflowRunRecord[], loadedQueueSummary: QueueSummary | null) => {
      setActiveTab((prev) => {
        if (prev !== null) return prev
        const awaiting = loadedRuns.some((run) => run.status === 'AWAITING_APPROVAL')
        const hasBacklog = (loadedQueueSummary?.by_status.queued ?? 0) > 0
        return awaiting || !hasBacklog ? 'pipeline' : 'queue'
      })
      setExpandedRunId((prev) => {
        if (prev && loadedRuns.some((r) => r.run_id === prev)) return prev
        const awaiting = loadedRuns.find((r) => r.status === 'AWAITING_APPROVAL')
        return awaiting ? awaiting.run_id : null
      })
    },
    []
  )

  const {
    runs,
    sessions,
    queueItems,
    queueTotal,
    queueSummary,
    queueLoading,
    loadedOnce,
    approvalSel,
    busy,
    syncing,
    reTriage,
    reTriageBusy,
    error,
    feishuLabel,
    loadData,
    togglePlannedIdx,
    setAllPlanned,
    syncArchives,
    previewReTriage,
    applyReTriage,
    dismissReTriage,
    startBatchRun,
    approveBatch,
    rejectBatch,
    registerManualSession,
  } = useRunsWorkbench({
    refreshToken,
    queueStatusFilter,
    onGlobalRefresh,
    onRunsLoaded: handleRunsLoaded,
  })

  useEffect(() => {
    if (!intent?.nonce) return
    if (intent.runId) {
      setActiveTab('pipeline')
      openApprovalOnJumpRef.current = true
      setPendingJumpRunId(intent.runId)
    } else if (intent.runsTab) {
      setActiveTab(intent.runsTab)
    }
    if (intent.queueStatus !== undefined) {
      setQueueStatusFilter(normalizeQueueStatus(intent.queueStatus))
    }
  }, [intent?.nonce, intent?.runId, intent?.runsTab, intent?.queueStatus])

  useEffect(() => {
    if (!expandedRunId) {
      setRunEvents([])
      return
    }
    let cancelled = false
    api
      .getRunEvents(expandedRunId)
      .then((res) => {
        if (!cancelled) setRunEvents(res.events)
      })
      .catch(() => {
        if (!cancelled) setRunEvents([])
      })
    return () => {
      cancelled = true
    }
  }, [expandedRunId, refreshToken])

  const awaitingRuns = useMemo(
    () => runs.filter((r) => r.status === 'AWAITING_APPROVAL'),
    [runs]
  )
  const awaitingCount = awaitingRuns.length
  const primaryAwaitingRun = awaitingRuns[0] ?? null

  const approvalRun = useMemo(
    () =>
      approvalRunId
        ? runs.find((r) => r.run_id === approvalRunId && r.status === 'AWAITING_APPROVAL') ?? null
        : null,
    [runs, approvalRunId]
  )

  useEffect(() => {
    if (loadedOnce && approvalRunId && !approvalRun) {
      setApprovalRunId(null)
    }
  }, [loadedOnce, approvalRunId, approvalRun])

  const effectiveTab: 'queue' | 'pipeline' =
    activeTab ?? (awaitingCount > 0 ? 'pipeline' : 'queue')
  const showQueueTab = effectiveTab === 'queue'

  const triggerRun = async (autoApprove: boolean | null = null) => {
    const res = await startBatchRun(
      { phase: 'auto', auto_approve: autoApprove },
      '已启动新一轮整理，进度将实时同步',
      '启动整理失败'
    )
    if (!res) return
    setActiveTab('pipeline')
    if (res.run) {
      setExpandedRunId(res.run.run_id)
      if (res.run.status === 'AWAITING_APPROVAL') {
        setApprovalRunId(res.run.run_id)
      }
    } else if (res.run_id) {
      setExpandedRunId(res.run_id)
      openApprovalOnJumpRef.current = false
      setPendingJumpRunId(res.run_id)
    }
  }

  const triggerQueueIds = async (queueIds: string[]) => {
    if (queueIds.length === 0) return
    const res = await startBatchRun(
      { phase: 'auto', queue_ids: queueIds },
      `已将 ${queueIds.length} 段对话插队送入整理`,
      '插队整理失败'
    )
    if (!res) return
    setActiveTab('pipeline')
    const runId = res.run?.run_id ?? res.run_id ?? null
    if (runId) {
      setExpandedRunId(runId)
      openApprovalOnJumpRef.current = false
      setPendingJumpRunId(runId)
    }
  }

  const jumpToRun = (runId: string) => {
    setActiveTab('pipeline')
    openApprovalOnJumpRef.current = false
    setPendingJumpRunId(runId)
  }

  const resolveJump = useCallback((run: WorkflowRunRecord | null) => {
    if (run) {
      setExpandedRunId(run.run_id)
      if (run.status === 'AWAITING_APPROVAL' && openApprovalOnJumpRef.current) {
        setApprovalRunId(run.run_id)
      }
    }
    openApprovalOnJumpRef.current = false
    setPendingJumpRunId(null)
  }, [])

  const handleApprove = async (run: WorkflowRunRecord) => {
    const ok = await approveBatch(run)
    if (!ok) return
    setApprovalRunId(null)
    setActiveTab('pipeline')
    setExpandedRunId(run.run_id)
  }

  const handleReject = async (run: WorkflowRunRecord) => {
    const ok = await rejectBatch(run)
    if (ok) setApprovalRunId(null)
  }

  const toggleRow = (run: WorkflowRunRecord) => {
    setExpandedRunId((prev) => (prev === run.run_id ? null : run.run_id))
  }

  return (
    <PageShell>
      <RunsWorkbenchHeader
        syncing={syncing}
        busy={busy}
        showNewSession={showNewSession}
        reTriageBusy={reTriageBusy}
        primaryAwaitingRun={primaryAwaitingRun}
        awaitingCount={awaitingCount}
        onSyncArchives={syncArchives}
        onToggleNewSession={() => setShowNewSession((v) => !v)}
        onPreviewReTriage={previewReTriage}
        onTriggerRun={() => triggerRun(null)}
        onOpenApproval={(runId) => setApprovalRunId(runId)}
      />

      {error && (
        <div className="animate-shake px-4 py-3 rounded-[var(--radius-card)] bg-hot-soft border border-hot/30 text-[12.5px] text-hot">
          {error}
        </div>
      )}

      <Collapse open={showNewSession}>
        <div className="pb-1">
          <ManualSessionForm
            open={showNewSession}
            busy={busy}
            onClose={() => setShowNewSession(false)}
            onSubmit={registerManualSession}
          />
        </div>
      </Collapse>

      <QueueReTriageBanner
        reTriage={reTriage}
        busy={reTriageBusy}
        items={queueItems}
        onApply={applyReTriage}
        onDismiss={dismissReTriage}
      />

      <UnderlineTabs
        ariaLabel="沉淀工作区视图"
        idBase={RUNS_TABS_ID}
        active={effectiveTab}
        onChange={(key) => setActiveTab(key === 'pipeline' ? 'pipeline' : 'queue')}
        rightSlot={
          <span className="num text-[12px] text-ink-4">
            {formatRunsTabSummary(showQueueTab, queueSummary, runs.length, awaitingCount)}
          </span>
        }
        items={[
          {
            key: 'queue',
            label: '待整理对话',
            icon: <Inbox className="w-3.5 h-3.5" />,
            count: queueSummary.by_status.queued,
          },
          {
            key: 'pipeline',
            label: '整理批次',
            icon: <GitBranch className="w-3.5 h-3.5" />,
            count: runs.length,
            badge:
              awaitingCount > 0 ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-soft px-1.5 py-0.5 text-[10.5px] font-medium text-amber-ink">
                  <span className="status-dot-live bg-amber" />
                  {awaitingCount} 待审批
                </span>
              ) : undefined,
          },
        ]}
      />

      <div
        key={effectiveTab}
        role="tabpanel"
        id={tabPanelId(RUNS_TABS_ID, effectiveTab)}
        aria-labelledby={tabId(RUNS_TABS_ID, effectiveTab)}
        className="animate-tab-enter"
      >
        {!loadedOnce ? (
          <div className="wb-list p-5 space-y-3" aria-busy="true">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="skeleton-block h-14 w-full" />
            ))}
          </div>
        ) : showQueueTab ? (
          <QueueInventoryPanel
            items={queueItems}
            total={queueTotal}
            summary={queueSummary}
            loading={queueLoading}
            sessions={sessions}
            statusFilter={queueStatusFilter}
            onStatusFilterChange={setQueueStatusFilter}
            busy={busy}
            onRefresh={loadData}
            onTriggerQueueIds={triggerQueueIds}
            onJumpToRun={jumpToRun}
          />
        ) : (
          <RunsPipelinePanel
            runs={runs}
            sessions={sessions}
            loadedOnce={loadedOnce}
            expandedRunId={expandedRunId}
            approvalRunId={approvalRun?.run_id ?? null}
            runEvents={runEvents}
            approvalSel={approvalSel}
            busy={busy}
            feishuLabel={feishuLabel}
            pendingJumpRunId={pendingJumpRunId}
            onResolveJump={resolveJump}
            onToggleRow={toggleRow}
            onOpenApproval={(target) => setApprovalRunId(target.run_id)}
            onToggleIndex={togglePlannedIdx}
            onSelectAll={setAllPlanned}
            onApprove={handleApprove}
            onReject={handleReject}
          />
        )}
      </div>

      <BatchApprovalDrawer
        run={approvalRun}
        open={Boolean(approvalRun)}
        approvedIndices={approvalRun ? approvalSel[approvalRun.run_id]?.selected ?? [] : []}
        busy={busy}
        feishuLabel={feishuLabel}
        onClose={() => setApprovalRunId(null)}
        onToggleIndex={(pIdx) => {
          if (approvalRun) togglePlannedIdx(approvalRun.run_id, pIdx)
        }}
        onSelectAll={(selectAll) => {
          if (approvalRun) setAllPlanned(approvalRun, selectAll)
        }}
        onApprove={() => {
          if (approvalRun) handleApprove(approvalRun)
        }}
        onReject={() => {
          if (approvalRun) handleReject(approvalRun)
        }}
      />
    </PageShell>
  )
}
