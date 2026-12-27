import {
  APPROVAL_MODE_LABELS,
  CLIENT_LABELS,
  PHASE_LABELS,
  STAGE_PLAIN_NAMES,
  TRIGGER_LABELS,
  formatRunnerMode,
  formatShanghaiTimestamp,
  labelOf,
} from '../../lib/labels'
import type {
  DistillQueueItem,
  PlannedWrite,
  WorkflowLock,
  WorkflowRunRecord,
} from '../../types'
import type {
  ApprovalDetail,
  ApprovalWriteView,
  BlockedRunDetail,
  HomeData,
  PendingItem,
  RetryableQueueDetail,
  RunFailureDetail,
} from './deskTypes'
import { extractFailureDigest } from './failureDigest'
import { PENDING_KINDS, comparePendingItems, statusLabelOf } from './pendingKinds'

/** The batch's human id, e.g. `2026-12-26 #02`; the engine has no separate batch UUID. */
export function batchIdOf(run: {
  batch_date?: string | null
  batch_seq?: number | null
}): string | null {
  if (!run.batch_date) return null
  const seq = typeof run.batch_seq === 'number' ? run.batch_seq : 0
  return `${run.batch_date} #${String(seq).padStart(2, '0')}`
}

/** The full run detail page in the runs space. */
export function runDetailHref(runId: string): string {
  return `/runs?tab=pipeline&run=${encodeURIComponent(runId)}`
}

/** The dead-letter view of the queue in the runs space. */
export const DEAD_LETTER_HREF = '/runs?tab=queue&status=dead_letter'

export function stepLabelOf(nodeId: string | null | undefined, fallbackName?: string | null): string {
  if (!nodeId) return fallbackName?.trim() || '批次执行'
  const plain = STAGE_PLAIN_NAMES[nodeId]
  if (plain) return `${plain}（${nodeId}）`
  return fallbackName?.trim() ? `${nodeId} · ${fallbackName.trim()}` : nodeId
}

function firstLine(text: string | null | undefined): string {
  if (!text) return ''
  const line = text
    .split(/\r?\n/)
    .map((part) => part.trim())
    .find(Boolean)
  return line || ''
}

function truncate(text: string, max: number): string {
  const clean = text.replace(/\s+/g, ' ').trim()
  if (clean.length <= max) return clean
  return `${clean.slice(0, max - 1).trimEnd()}…`
}

const SENSITIVE_ACTIONS = new Set(['delete', 'overwrite', 'replace', 'remove'])

function isSensitivePlannedWrite(pw: PlannedWrite): boolean {
  return (
    Boolean(pw.approval_reason) ||
    pw.target_kind === 'skill_improvement' ||
    SENSITIVE_ACTIONS.has((pw.action || '').toLowerCase())
  )
}

function plannedTargetKindLabel(pw: PlannedWrite): string {
  if (pw.target_kind === 'skill_improvement') return 'Skill'
  if (pw.target_kind === 'flywheel_rule') return '避坑规则'
  return '知识笔记'
}

const PLANNED_ACTION_LABELS: Record<string, string> = {
  create: '新建',
  update: '更新',
  append: '追加',
  register_rule: '登记规则',
  overwrite: '覆盖',
  replace: '替换',
  delete: '删除',
  remove: '移除',
}

function plannedActionLabel(pw: PlannedWrite): string {
  const raw = (pw.action || '').trim()
  return PLANNED_ACTION_LABELS[raw.toLowerCase()] ?? raw ?? '写入'
}

const TARGET_UNITS: Record<string, string> = { 知识笔记: '篇', 避坑规则: '条', Skill: '个' }

function targetScopeOf(writes: PlannedWrite[]): string {
  const counts: Record<string, number> = {}
  for (const pw of writes) {
    const kind = plannedTargetKindLabel(pw)
    counts[kind] = (counts[kind] ?? 0) + 1
  }
  const parts = Object.entries(counts).map(([kind, n]) => `${kind} ${n} ${TARGET_UNITS[kind] ?? '项'}`)
  return parts.length > 0 ? parts.join('、') : '没有计划写入'
}

function toWriteView(pw: PlannedWrite, index: number): ApprovalWriteView {
  return {
    index,
    title: pw.title?.trim() || '未命名写入',
    targetKindLabel: plannedTargetKindLabel(pw),
    actionLabel: plannedActionLabel(pw),
    relativePath: pw.relative_path ?? null,
    summary: pw.summary?.trim() || '',
    contentPreview: pw.content_preview ?? '',
    sensitive: isSensitivePlannedWrite(pw),
    approvalReason: pw.approval_reason?.trim() || null,
    sideEffectCount: pw.side_effects?.length ?? 0,
  }
}

function targetPathsOf(writes: PlannedWrite[]): string[] {
  const paths: string[] = []
  for (const pw of writes) {
    if (pw.relative_path && !paths.includes(pw.relative_path)) paths.push(pw.relative_path)
    for (const effect of pw.side_effects ?? []) {
      if (effect.target_path && !paths.includes(effect.target_path)) paths.push(effect.target_path)
    }
  }
  return paths.slice(0, 12)
}

function riskHintsOf(writes: PlannedWrite[], views: ApprovalWriteView[]): string[] {
  const hints: string[] = []
  const sensitive = views.filter((v) => v.sensitive).length
  if (sensitive > 0) hints.push(`${sensitive} 项属于敏感写入，会改写既有内容或涉及 Skill`)
  const destructive = writes.filter((pw) =>
    SENSITIVE_ACTIONS.has((pw.action || '').toLowerCase())
  ).length
  if (destructive > 0) hints.push(`${destructive} 项会覆盖或删除既有内容`)
  const sideEffects = writes.reduce((n, pw) => n + (pw.side_effects?.length ?? 0), 0)
  if (sideEffects > 0) hints.push(`另有 ${sideEffects} 处附带索引或关联文件会一并更新`)
  const firstReason = views.find((v) => v.approvalReason)?.approvalReason
  if (firstReason) hints.push(`暂停原因：${truncate(firstReason, 80)}`)
  return hints
}

function projectApproval(run: WorkflowRunRecord): PendingItem {
  const writes = run.planned_writes ?? []
  const views = writes.map(toWriteView)
  const batchId = batchIdOf(run)
  const targetScope = targetScopeOf(writes)
  const sensitiveCount = views.filter((v) => v.sensitive).length
  const p04 = run.nodes.find((n) => n.node_id === 'P04_WRITE_VERIFY') ?? null
  const waitingSince = run.updated_at || run.started_at
  const spec = PENDING_KINDS.approval
  const detail: ApprovalDetail = {
    type: 'approval',
    runId: run.run_id,
    batchId,
    runStatus: run.status,
    triggerLabel: labelOf(TRIGGER_LABELS, run.trigger, run.trigger),
    runnerModeLabel: formatRunnerMode(run.runner_mode),
    approvalModeLabel: labelOf(APPROVAL_MODE_LABELS, run.approval_mode, '—'),
    phaseLabel: labelOf(PHASE_LABELS, run.phase, run.phase),
    plannedWriteCount: views.length,
    targetScope,
    targetPaths: targetPathsOf(writes),
    writes: views,
    sensitiveCount,
    riskHints: riskHintsOf(writes, views),
    admittedCount: run.admitted_sessions?.length ?? 0,
    admittedSessions: [...(run.admitted_sessions ?? [])],
    startedAt: run.started_at,
    waitingSince,
    summary:
      `本批共 ${views.length} 项计划写入（${targetScope}）` +
      `${sensitiveCount > 0 ? `，其中 ${sensitiveCount} 项属于敏感写入` : ''}。` +
      '批准后按计划写入并逐项核验；驳回会放弃本批全部写入计划。',
  }
  return {
    id: `approval:${run.run_id}`,
    kind: 'approval',
    severity: spec.severity,
    title: `${batchId ? `批次 ${batchId} ` : ''}有 ${views.length} 项计划写入等待审批`,
    statusLabel: statusLabelOf('approval', 'awaiting'),
    occurredAt: waitingSince,
    scope: targetScope,
    latestEvent: p04?.summary?.trim() || `计划写入 ${views.length} 项已生成，等待你的决定`,
    actions: [...spec.defaultActions],
    runId: run.run_id,
    batchId,
    approvalId: null,
    detailHref: runDetailHref(run.run_id),
    detail,
  }
}

function projectRunFailure(run: WorkflowRunRecord): PendingItem {
  const info = extractFailureDigest(run)
  const batchId = batchIdOf(run)
  const spec = PENDING_KINDS['run-failure']
  const detail: RunFailureDetail = {
    type: 'run-failure',
    runId: run.run_id,
    batchId,
    phase: run.phase,
    phaseLabel: labelOf(PHASE_LABELS, run.phase, run.phase),
    triggerLabel: labelOf(TRIGGER_LABELS, run.trigger, run.trigger),
    runnerModeLabel: formatRunnerMode(run.runner_mode),
    failedNodeId: info.nodeId,
    failedNodeLabel: info.nodeLabel,
    reason: info.conciseReason,
    rawError: info.rawError,
    digestMarkdown: info.digestMarkdown,
    artifacts: info.artifacts,
    admittedCount: run.admitted_sessions?.length ?? 0,
    admittedSessions: [...(run.admitted_sessions ?? [])],
    startedAt: run.started_at,
    finishedAt: run.finished_at,
  }
  return {
    id: `run-failure:${run.run_id}`,
    kind: 'run-failure',
    severity: spec.severity,
    title: `${batchId ? `批次 ${batchId} ` : ''}运行失败：${info.nodeLabel}`,
    statusLabel: statusLabelOf('run-failure', 'failed'),
    occurredAt: run.finished_at || run.updated_at || run.started_at,
    scope: `${run.admitted_sessions?.length ?? 0} 段对话`,
    latestEvent: info.conciseReason,
    actions: [...spec.defaultActions],
    runId: run.run_id,
    batchId,
    approvalId: null,
    detailHref: runDetailHref(run.run_id),
    detail,
  }
}

/**
 * A run stuck in `RUNNING` whose executor is gone. Mirrors the backend reaper's own
 * definition (`list_stale_running_runs`): no lock row for the run, a NULL heartbeat,
 * or a heartbeat older than `stale_after_seconds`.
 */
export function staleRunInfo(
  run: WorkflowRunRecord,
  lock: WorkflowLock | null | undefined,
  nowMs: number,
  staleAfterSeconds: number
): { stalled: boolean; lockHeldByAnotherRun: boolean; heartbeatAt: string | null } {
  if (run.status !== 'RUNNING') return { stalled: false, lockHeldByAnotherRun: false, heartbeatAt: null }
  const ownLock = lock && lock.run_id === run.run_id ? lock : null
  if (!ownLock) {
    return { stalled: true, lockHeldByAnotherRun: Boolean(lock), heartbeatAt: null }
  }
  const heartbeatAt = ownLock.heartbeat_at ?? null
  if (!heartbeatAt) return { stalled: true, lockHeldByAnotherRun: false, heartbeatAt: null }
  const hbMs = Date.parse(heartbeatAt)
  if (!Number.isFinite(hbMs)) return { stalled: false, lockHeldByAnotherRun: false, heartbeatAt }
  const stalled = nowMs - hbMs > staleAfterSeconds * 1000
  return { stalled, lockHeldByAnotherRun: false, heartbeatAt }
}

export function activeStepOf(run: WorkflowRunRecord): { id: string; label: string } | null {
  const node =
    run.nodes.find((n) => n.status === 'RUNNING') ??
    run.nodes.find((n) => n.status === 'PENDING' || n.status === 'AWAITING_APPROVAL') ??
    run.nodes[run.nodes.length - 1] ??
    null
  if (!node) return null
  return { id: node.node_id, label: stepLabelOf(node.node_id, node.name) }
}

function projectBlockedRun(
  run: WorkflowRunRecord,
  lock: WorkflowLock | null | undefined,
  nowMs: number,
  staleAfterSeconds: number
): PendingItem | null {
  const info = staleRunInfo(run, lock, nowMs, staleAfterSeconds)
  if (!info.stalled) return null
  const batchId = batchIdOf(run)
  const step = activeStepOf(run)
  const stepLabel = step?.label ?? '批次执行'
  const spec = PENDING_KINDS.blocked
  const hbMs = info.heartbeatAt ? Date.parse(info.heartbeatAt) : NaN
  const reason = info.lockHeldByAnotherRun
    ? '运行标记为进行中，但工作流锁已不属于它，执行器可能已退出'
    : hbMs
      ? `最后心跳在 ${formatShanghaiTimestamp(info.heartbeatAt)}，超过 ${staleAfterSeconds} 秒没有更新`
      : '运行标记为进行中，但没有对应的锁记录或心跳，执行器可能已退出'
  const detail: BlockedRunDetail = {
    type: 'blocked',
    runId: run.run_id,
    batchId,
    phaseLabel: labelOf(PHASE_LABELS, run.phase, run.phase),
    runnerModeLabel: formatRunnerMode(run.runner_mode),
    currentStepId: step?.id ?? null,
    currentStepLabel: stepLabel,
    startedAt: run.started_at,
    lastHeartbeatAt: info.heartbeatAt,
    staleAfterSeconds,
    lockHeldByAnotherRun: info.lockHeldByAnotherRun,
    admittedCount: run.admitted_sessions?.length ?? 0,
    admittedSessions: [...(run.admitted_sessions ?? [])],
    reason,
  }
  const occurredAt =
    (info.heartbeatAt && Number.isFinite(hbMs) ? info.heartbeatAt : null) ||
    run.updated_at ||
    run.started_at
  return {
    id: `blocked:${run.run_id}`,
    kind: 'blocked',
    severity: spec.severity,
    title: `${batchId ? `批次 ${batchId} ` : ''}运行卡住：执行器已失联（${stepLabel}）`,
    statusLabel: statusLabelOf('blocked', 'blocked'),
    occurredAt,
    scope: `${run.admitted_sessions?.length ?? 0} 段对话 · ${stepLabel}`,
    latestEvent: reason,
    actions: [...spec.defaultActions],
    runId: run.run_id,
    batchId,
    approvalId: null,
    detailHref: runDetailHref(run.run_id),
    detail,
  }
}

function projectRetryable(item: DistillQueueItem): PendingItem {
  const spec = PENDING_KINDS.retryable
  const title = item.title?.trim() || item.session_key
  const chunkLabel = item.chunk_total > 1 ? `分片 ${item.chunk_index}/${item.chunk_total}` : null
  const clientLabel = labelOf(CLIENT_LABELS, item.client, item.client)
  const lastError = truncate(firstLine(item.last_error) || '处理失败，未记录原因', 96)
  const scopeParts = [item.project?.trim(), clientLabel, chunkLabel].filter(Boolean)
  const detail: RetryableQueueDetail = {
    type: 'retryable',
    queueId: item.queue_id,
    sessionKey: item.session_key,
    title,
    project: item.project?.trim() || '',
    clientLabel,
    chunkLabel,
    retryCount: item.retry_count,
    maxRetries: item.max_retries,
    lastError: item.last_error?.trim() || '处理失败，未记录原因',
    runId: item.run_id ?? null,
    enqueuedAt: item.created_at,
    lastAttemptAt: item.updated_at,
    focusNote: item.focus_note?.trim() || '',
  }
  return {
    id: `retryable:${item.queue_id}`,
    kind: 'retryable',
    severity: spec.severity,
    title: `「${truncate(title, 40)}」多次处理失败，已进入死信`,
    statusLabel: statusLabelOf('retryable', 'failed'),
    occurredAt: item.updated_at || item.created_at,
    scope: scopeParts.length > 0 ? scopeParts.join(' · ') : null,
    latestEvent: lastError,
    actions: [...spec.defaultActions],
    runId: item.run_id ?? null,
    batchId: null,
    approvalId: null,
    detailHref: DEAD_LETTER_HREF,
    detail,
  }
}

/**
 * Pure projection: the home payload bundle becomes the typed pending list, sorted
 * by the one comparator. Running items never appear here (they belong to the pulse),
 * and the `awaiting-info` kind is never produced because decision cards have no read route.
 */
export function projectPendingItems(data: HomeData, now: Date = new Date()): PendingItem[] {
  const nowMs = now.getTime()
  const items: PendingItem[] = []
  const run = data.overview.latest_run
  const staleAfterSeconds = data.automations.daemons?.recovery?.stale_after_seconds ?? 300
  const lock = data.overview.workflow_lock ?? data.automations.lock ?? null

  if (run) {
    if (run.status === 'AWAITING_APPROVAL') {
      items.push(projectApproval(run))
    } else if (run.status === 'FAILED') {
      items.push(projectRunFailure(run))
    } else if (run.status === 'RUNNING') {
      const blocked = projectBlockedRun(run, lock, nowMs, staleAfterSeconds)
      if (blocked) items.push(blocked)
    }
  }

  for (const item of data.deadLetters) {
    items.push(projectRetryable(item))
  }

  return items.sort(comparePendingItems)
}
