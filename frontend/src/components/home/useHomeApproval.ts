import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api'
import { errorMessage } from '../../lib/errors'
import { FEISHU_LISTENER_STATE_LABELS, labelOf } from '../../lib/labels'
import type { FeishuCheckStatus, WorkflowRunRecord } from '../../types'
import { useToast } from '../ui/Toast'

interface ApprovalSelectionState {
  runId: string
  selected: number[]
  initCount: number
}

const EMPTY_SELECTION: ApprovalSelectionState = {
  runId: '',
  selected: [],
  initCount: -1,
}

function formatFeishuLabel(st: FeishuCheckStatus): string {
  if (st.enabled === false) return '未启用'
  if (st.interactive === false) return '仅文本通知（未开启交互卡片）'
  if (st.listener === null || st.listener === undefined) return '未配置'
  if (st.valid && st.listener.state === 'ready') {
    return '链路已验证，可在飞书卡片上直接审批'
  }
  if (st.listener.state === 'ready') {
    return '监听就绪（自检未通过，审批走文本通知）'
  }
  const stateLabel = labelOf(FEISHU_LISTENER_STATE_LABELS, st.listener.state, '未知')
  return `监听${stateLabel}，审批走文本通知`
}

function buildAllSelection(run: WorkflowRunRecord): ApprovalSelectionState {
  return {
    runId: run.run_id,
    selected: run.planned_writes.map((_, idx) => idx),
    initCount: run.planned_writes.length,
  }
}

/**
 * Manages the in-place `BatchApprovalDrawer` on HomePage:
 * - Opens immediately with `overview.latest_run` as fallback while fetching fresh run
 *   details via `api.listRuns()` and live Feishu link status via `api.feishuCheckStatus()`.
 * - Preserves `initCount`-based selection rebuild whenever `planned_writes.length` changes.
 * - Closes cleanly if SSE / fresh fetch reveals the run is no longer awaiting approval.
 */
export function useHomeApproval(options: {
  latestRun: WorkflowRunRecord | null
  onGlobalRefresh?: () => void
}) {
  const { latestRun, onGlobalRefresh } = options
  const toast = useToast()

  const [open, setOpen] = useState(false)
  const [approvalRun, setApprovalRun] = useState<WorkflowRunRecord | null>(null)
  const [selection, setSelection] = useState<ApprovalSelectionState>(EMPTY_SELECTION)
  const [busy, setBusy] = useState(false)
  const [feishuLabel, setFeishuLabel] = useState('未配置')

  const requestSeqRef = useRef(0)
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const syncSelectionForRun = useCallback((run: WorkflowRunRecord) => {
    setSelection((prev) => {
      const count = run.planned_writes.length
      if (prev.runId === run.run_id && prev.initCount === count) {
        return prev
      }
      return buildAllSelection(run)
    })
  }, [])

  // Keep open drawer synchronized with SSE-driven overview refreshes
  useEffect(() => {
    if (!open || !approvalRun || !latestRun) return
    if (latestRun.run_id !== approvalRun.run_id) {
      if (busy) return
      const targetRunId = approvalRun.run_id
      const seq = ++requestSeqRef.current
      api
        .listRuns()
        .then((res) => {
          if (!mountedRef.current || seq !== requestSeqRef.current) return
          const fresh = res.runs.find((r) => r.run_id === targetRunId)
          if (!fresh || fresh.status !== 'AWAITING_APPROVAL') {
            setOpen(false)
            return
          }
          const writesChanged = fresh.planned_writes.length !== approvalRun.planned_writes.length
          const versionAdvanced = (fresh.version ?? 0) > (approvalRun.version ?? 0)
          if (writesChanged || versionAdvanced) {
            setApprovalRun(fresh)
            syncSelectionForRun(fresh)
          }
        })
        .catch(() => {})
      return
    }
    if (latestRun.status !== 'AWAITING_APPROVAL') {
      if (!busy) {
        setOpen(false)
      }
      return
    }
    const writesChanged = latestRun.planned_writes.length !== approvalRun.planned_writes.length
    const versionAdvanced = (latestRun.version ?? 0) > (approvalRun.version ?? 0)
    if (writesChanged || versionAdvanced) {
      setApprovalRun(latestRun)
      syncSelectionForRun(latestRun)
    }
  }, [open, approvalRun, latestRun, busy, syncSelectionForRun])

  const openApproval = useCallback(
    (fallbackRun: WorkflowRunRecord) => {
      const seq = ++requestSeqRef.current
      setApprovalRun(fallbackRun)
      syncSelectionForRun(fallbackRun)
      setOpen(true)

      api
        .listRuns()
        .then((res) => {
          if (!mountedRef.current || seq !== requestSeqRef.current) return
          const fresh = res.runs.find((r) => r.run_id === fallbackRun.run_id)
          if (!fresh) return
          if (fresh.status !== 'AWAITING_APPROVAL') {
            setOpen(false)
            toast.push({ tone: 'info', message: '该批次已不再处于待审批状态，已更新最新状态' })
            onGlobalRefresh?.()
            return
          }
          setApprovalRun(fresh)
          syncSelectionForRun(fresh)
        })
        .catch(() => {
          // Keep fallback run open if refresh fails transiently
        })

      api
        .feishuCheckStatus()
        .then((st) => {
          if (!mountedRef.current || seq !== requestSeqRef.current) return
          setFeishuLabel(formatFeishuLabel(st))
        })
        .catch(() => {
          if (!mountedRef.current || seq !== requestSeqRef.current) return
          setFeishuLabel('未配置')
        })
    },
    [onGlobalRefresh, syncSelectionForRun, toast]
  )

  const closeApproval = useCallback(() => {
    if (busy) return
    requestSeqRef.current += 1
    setOpen(false)
  }, [busy])

  const toggleIndex = useCallback((idx: number) => {
    setSelection((prev) => {
      if (idx < 0 || idx >= prev.initCount) return prev
      const exists = prev.selected.includes(idx)
      return {
        ...prev,
        selected: exists ? prev.selected.filter((i) => i !== idx) : [...prev.selected, idx],
      }
    })
  }, [])

  const selectAll = useCallback(
    (checked: boolean) => {
      if (!approvalRun) return
      setSelection({
        runId: approvalRun.run_id,
        selected: checked ? approvalRun.planned_writes.map((_, i) => i) : [],
        initCount: approvalRun.planned_writes.length,
      })
    },
    [approvalRun]
  )

  const approvedIndices =
    approvalRun && selection.runId === approvalRun.run_id
      ? selection.selected
      : approvalRun
        ? approvalRun.planned_writes.map((_, i) => i)
        : []

  const approve = useCallback(async () => {
    if (!approvalRun || busy) return
    const indices =
      selection.runId === approvalRun.run_id
        ? selection.selected
        : approvalRun.planned_writes.map((_, i) => i)
    if (indices.length === 0) return

    setBusy(true)
    try {
      await api.approveRun(approvalRun.run_id, indices, { background: true })
      if (!mountedRef.current) return
      toast.push(`已同意写入 ${indices.length} 项建议，正在落盘核验…`)
      setOpen(false)
      onGlobalRefresh?.()
    } catch (e: unknown) {
      if (!mountedRef.current) return
      toast.push({ tone: 'error', message: errorMessage(e, '审批提交失败') })
    } finally {
      if (mountedRef.current) setBusy(false)
    }
  }, [approvalRun, busy, onGlobalRefresh, selection, toast])

  const reject = useCallback(async () => {
    if (!approvalRun || busy) return
    setBusy(true)
    try {
      await api.rejectRun(approvalRun.run_id, '用户在今日行动台放弃本次写入')
      if (!mountedRef.current) return
      toast.push({ tone: 'info', message: '已放弃本批写入，相关对话已退回待整理队列' })
      setOpen(false)
      onGlobalRefresh?.()
    } catch (e: unknown) {
      if (!mountedRef.current) return
      toast.push({ tone: 'error', message: errorMessage(e, '取消写入失败') })
    } finally {
      if (mountedRef.current) setBusy(false)
    }
  }, [approvalRun, busy, onGlobalRefresh, toast])

  return {
    open: open && Boolean(approvalRun),
    run: approvalRun,
    approvedIndices,
    busy,
    feishuLabel,
    openApproval,
    closeApproval,
    toggleIndex,
    selectAll,
    approve,
    reject,
  }
}
