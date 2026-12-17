import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api'
import { errorMessage } from '../../lib/errors'
import { FEISHU_LISTENER_STATE_LABELS, labelOf } from '../../lib/labels'
import type {
  DistillQueueItem,
  QueueReTriageResult,
  QueueSummary,
  SessionRecord,
  WorkflowRunRecord,
} from '../../types'
import { useToast } from '../ui/Toast'
import type { ManualSessionInput } from './ManualSessionForm'

export interface ApprovalSelection {
  selected: number[]
  initCount: number
}

export const LAST_CLIENT_STORAGE_KEY = 'flywheel-manual-client'

const QUEUE_PAGE_LIMIT = 500

const EMPTY_QUEUE_SUMMARY: QueueSummary = {
  total: 0,
  by_status: {
    queued: 0,
    processing: 0,
    processed: 0,
    excluded: 0,
    withdrawn: 0,
    dead_letter: 0,
  },
  by_client: {},
  by_channel: {
    mcp_explicit: 0,
    manual_portal: 0,
    codex_archive: 0,
    claude_exit: 0,
    legacy_scan: 0,
  },
  estimated_batches: 0,
}

function toBackendQueueStatus(statusFilter: string): string | undefined {
  if (!statusFilter || statusFilter === 'all') return undefined
  return statusFilter
}

export function useRunsWorkbench(options: {
  refreshToken: number
  queueStatusFilter: string
  onGlobalRefresh: () => void
  onRunsLoaded?: (runs: WorkflowRunRecord[], queueSummary: QueueSummary | null) => void
}) {
  const { refreshToken, queueStatusFilter, onGlobalRefresh, onRunsLoaded } = options
  const toast = useToast()
  const onRunsLoadedRef = useRef(onRunsLoaded)
  onRunsLoadedRef.current = onRunsLoaded
  const queueStatusRef = useRef(queueStatusFilter)
  queueStatusRef.current = queueStatusFilter
  const queueReqSeqRef = useRef(0)

  const [runs, setRuns] = useState<WorkflowRunRecord[]>([])
  const [sessions, setSessions] = useState<SessionRecord[]>([])
  const [queueItems, setQueueItems] = useState<DistillQueueItem[]>([])
  const [queueTotal, setQueueTotal] = useState(0)
  const [queueSummary, setQueueSummary] = useState<QueueSummary>(EMPTY_QUEUE_SUMMARY)
  const [queueLoading, setQueueLoading] = useState(false)
  const [loadedOnce, setLoadedOnce] = useState(false)
  const [approvalSel, setApprovalSel] = useState<Record<string, ApprovalSelection>>({})
  const [busy, setBusy] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [reTriage, setReTriage] = useState<QueueReTriageResult | null>(null)
  const [reTriageBusy, setReTriageBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [feishuLabel, setFeishuLabel] = useState('未配置')

  useEffect(() => {
    api
      .feishuCheckStatus()
      .then((st) => {
        if (st.enabled === false) {
          setFeishuLabel('未启用')
          return
        }
        if (st.interactive === false) {
          setFeishuLabel('仅文本通知（未开启交互卡片）')
          return
        }
        if (st.listener === null || st.listener === undefined) {
          setFeishuLabel('未配置')
          return
        }
        if (st.valid && st.listener.state === 'ready') {
          setFeishuLabel('链路已验证，可在飞书卡片上直接审批')
        } else if (st.listener.state === 'ready') {
          setFeishuLabel('监听就绪（自检未通过，审批走文本通知）')
        } else {
          const stateLabel = labelOf(FEISHU_LISTENER_STATE_LABELS, st.listener.state, '未知')
          setFeishuLabel(`监听${stateLabel}，审批走文本通知`)
        }
      })
      .catch(() => setFeishuLabel('未配置'))
  }, [refreshToken])

  const loadQueueForStatus = useCallback(async (statusFilter: string) => {
    const reqSeq = ++queueReqSeqRef.current
    setQueueLoading(true)
    try {
      const res = await api.listQueue({
        status: toBackendQueueStatus(statusFilter),
        limit: QUEUE_PAGE_LIMIT,
      })
      if (reqSeq !== queueReqSeqRef.current) return
      setQueueItems(res.items)
      setQueueTotal(res.total)
      setQueueSummary(res.summary)
    } catch (e: unknown) {
      if (reqSeq !== queueReqSeqRef.current) return
      toast.push({ tone: 'error', message: errorMessage(e, '切换队列视图失败') })
    } finally {
      if (reqSeq === queueReqSeqRef.current) {
        setQueueLoading(false)
      }
    }
  }, [toast])

  const loadData = useCallback(async () => {
    const reqSeq = ++queueReqSeqRef.current
    const queryStatus = toBackendQueueStatus(queueStatusRef.current)
    const [runsOutcome, sessOutcome, queueOutcome] = await Promise.allSettled([
      api.listRuns(),
      api.listSessions(),
      api.listQueue({ status: queryStatus, limit: QUEUE_PAGE_LIMIT }),
    ])

    const errors: string[] = []
    let loadedRuns: WorkflowRunRecord[] | null = null
    let loadedQueueSummary: QueueSummary | null = null

    if (runsOutcome.status === 'fulfilled') {
      loadedRuns = runsOutcome.value.runs
      setRuns(loadedRuns)
    } else {
      errors.push(errorMessage(runsOutcome.reason, '加载整理批次失败'))
    }

    if (sessOutcome.status === 'fulfilled') {
      setSessions(sessOutcome.value.sessions)
    }

    if (queueOutcome.status === 'fulfilled') {
      if (reqSeq === queueReqSeqRef.current) {
        setQueueItems(queueOutcome.value.items)
        setQueueTotal(queueOutcome.value.total)
        loadedQueueSummary = queueOutcome.value.summary
        setQueueSummary(loadedQueueSummary)
        setQueueLoading(false)
      }
    } else if (reqSeq === queueReqSeqRef.current) {
      setQueueLoading(false)
      const msg = errorMessage(queueOutcome.reason, '')
      if (msg === 'Not Found' || msg.includes('404')) {
        errors.push('后台服务版本较旧，请重启 flywheel serve 后刷新页面。')
      } else {
        errors.push(`加载待整理队列失败：${msg || '未知错误'}`)
      }
    }

    setError(errors.length > 0 ? errors.join('；') : null)
    setLoadedOnce(true)

    if (loadedRuns) {
      const nextRuns = loadedRuns
      // Preserve initCount approval selection rebuild whenever planned_writes count changes
      setApprovalSel((prev) => {
        const next = { ...prev }
        for (const r of nextRuns) {
          const count = r.planned_writes.length
          const cur = next[r.run_id]
          if (!cur || cur.initCount !== count) {
            next[r.run_id] = {
              selected: r.planned_writes.map((_, idx) => idx),
              initCount: count,
            }
          }
        }
        return next
      })
      onRunsLoadedRef.current?.(nextRuns, loadedQueueSummary)
    }
  }, [])

  useEffect(() => {
    loadData()
  }, [refreshToken, loadData])

  const prevQueueStatusRef = useRef(queueStatusFilter)
  useEffect(() => {
    if (prevQueueStatusRef.current === queueStatusFilter) return
    prevQueueStatusRef.current = queueStatusFilter
    void loadQueueForStatus(queueStatusFilter)
  }, [queueStatusFilter, loadQueueForStatus])

  const togglePlannedIdx = useCallback((runId: string, idx: number) => {
    setApprovalSel((prev) => {
      const cur = prev[runId]?.selected ?? []
      return {
        ...prev,
        [runId]: {
          selected: cur.includes(idx) ? cur.filter((i) => i !== idx) : [...cur, idx],
          initCount: prev[runId]?.initCount ?? 0,
        },
      }
    })
  }, [])

  const setAllPlanned = useCallback((run: WorkflowRunRecord, selectAll: boolean) => {
    setApprovalSel((prev) => ({
      ...prev,
      [run.run_id]: {
        selected: selectAll ? run.planned_writes.map((_, i) => i) : [],
        initCount: run.planned_writes.length,
      },
    }))
  }, [])

  const syncArchives = useCallback(async () => {
    setSyncing(true)
    setError(null)
    try {
      const res = await api.syncQueue()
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
      await loadData()
      onGlobalRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '同步归档失败') })
    } finally {
      setSyncing(false)
    }
  }, [loadData, onGlobalRefresh, toast])

  const previewReTriage = useCallback(async () => {
    setReTriageBusy(true)
    try {
      const res = await api.reTriageQueue(true)
      if (res.changed_count === 0) {
        setReTriage(null)
        toast.push({
          tone: 'info',
          message: `已评估 ${res.checked} 段对话，全部符合最新筛选规则，无需调整`,
        })
      } else {
        setReTriage(res)
      }
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '规则重筛失败') })
    } finally {
      setReTriageBusy(false)
    }
  }, [toast])

  const applyReTriage = useCallback(async () => {
    setReTriageBusy(true)
    try {
      const res = await api.reTriageQueue(false)
      setReTriage(null)
      toast.push(`已按最新规则更新 ${res.changed_count} 段对话`)
      await loadData()
      onGlobalRefresh()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '应用规则重筛失败') })
    } finally {
      setReTriageBusy(false)
    }
  }, [loadData, onGlobalRefresh, toast])

  const dismissReTriage = useCallback(() => {
    setReTriage(null)
  }, [])

  const startBatchRun = useCallback(
    async (
      body: { phase: string; auto_approve?: boolean | null; queue_ids?: string[] },
      successMessage: string,
      errorFallback: string
    ) => {
      setBusy(true)
      setError(null)
      try {
        const res = await api.startRun(body, { background: true })
        toast.push({ tone: 'info', message: successMessage })
        await loadData()
        onGlobalRefresh()
        return res
      } catch (e: unknown) {
        toast.push({ tone: 'error', message: errorMessage(e, errorFallback) })
        return null
      } finally {
        setBusy(false)
      }
    },
    [loadData, onGlobalRefresh, toast]
  )

  const approveBatch = useCallback(
    async (run: WorkflowRunRecord): Promise<boolean> => {
      const indices = approvalSel[run.run_id]?.selected ?? run.planned_writes.map((_, i) => i)
      if (indices.length === 0) return false
      setBusy(true)
      setError(null)
      try {
        await api.approveRun(run.run_id, indices, { background: true })
        toast.push(`已同意写入 ${indices.length} 项建议，正在落盘核验…`)
        await loadData()
        onGlobalRefresh()
        return true
      } catch (e: unknown) {
        toast.push({ tone: 'error', message: errorMessage(e, '审批提交失败') })
        return false
      } finally {
        setBusy(false)
      }
    },
    [approvalSel, loadData, onGlobalRefresh, toast]
  )

  const rejectBatch = useCallback(
    async (run: WorkflowRunRecord): Promise<boolean> => {
      setBusy(true)
      setError(null)
      try {
        await api.rejectRun(run.run_id, '用户在沉淀页放弃本次写入')
        toast.push({ tone: 'info', message: '已放弃本批写入，相关对话已退回待整理队列' })
        await loadData()
        onGlobalRefresh()
        return true
      } catch (e: unknown) {
        toast.push({ tone: 'error', message: errorMessage(e, '取消写入失败') })
        return false
      } finally {
        setBusy(false)
      }
    },
    [loadData, onGlobalRefresh, toast]
  )

  const registerManualSession = useCallback(
    async (data: ManualSessionInput): Promise<boolean> => {
      setBusy(true)
      setError(null)
      try {
        try {
          localStorage.setItem(LAST_CLIENT_STORAGE_KEY, data.client)
        } catch {
          // ignore storage errors
        }
        await api.registerSession({
          client: data.client,
          session_id: `manual-${Date.now().toString(36)}`,
          title: data.title,
          project: 'generic',
          summary: data.summary || data.title,
          content: `User: ${data.title}\nAssistant: ${data.summary || data.title}`,
          tags: ['manual'],
        })
        toast.push(`已加入待整理队列：「${data.title}」`)
        await loadData()
        onGlobalRefresh()
        return true
      } catch (e: unknown) {
        toast.push({ tone: 'error', message: errorMessage(e, '添加对话失败') })
        return false
      } finally {
        setBusy(false)
      }
    },
    [loadData, onGlobalRefresh, toast]
  )

  return {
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
  }
}
