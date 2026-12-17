import React, { useMemo } from 'react'
import {
  Ban,
  ExternalLink,
  Eye,
  RotateCcw,
  UserCheck,
  UserX,
  Zap,
} from 'lucide-react'
import {
  formatRelativeTime,
  formatShanghaiTimestamp,
} from '../../lib/labels'
import type { DistillQueueItem, QueueAction } from '../../types'
import { StatusBadge } from '../StatusBadge'
import { ActionMenu, type ActionMenuItem } from '../ui/ActionMenu'

export const ACTION_LABELS: Record<QueueAction, string> = {
  requeue: '重新加入',
  exclude: '移出队列',
  withdraw: '撤回',
  opt_out: '不再整理',
  clear_opt_out: '恢复整理',
}

function readPayloadString(
  payload: Record<string, unknown> | null | undefined,
  key: string
): string {
  const val = payload?.[key]
  return typeof val === 'string' ? val : ''
}

export function workspaceShortName(workspace: string | null | undefined): string {
  if (!workspace) return ''
  const norm = workspace.replace(/\\/g, '/').replace(/\/+$/, '')
  const parts = norm.split('/')
  return parts[parts.length - 1] || workspace
}

/** One quiet, Linear-style inbox queue row; clicking opens the right preview drawer. */
export const QueueRow: React.FC<{
  item: DistillQueueItem
  clientLabel: string
  channelLabel: string
  excludeReasonLabel: string
  checked: boolean
  active: boolean
  acting: boolean
  triggerBusy: boolean
  isChild?: boolean
  onToggleChecked: () => void
  onInspect: () => void
  onAction: (action: QueueAction) => void
  onTrigger: () => void
  onJumpToRun: (runId: string) => void
}> = ({
  item,
  clientLabel,
  channelLabel,
  excludeReasonLabel,
  checked,
  active,
  acting,
  triggerBusy,
  isChild = false,
  onToggleChecked,
  onInspect,
  onAction,
  onTrigger,
  onJumpToRun,
}) => {
  const isOptOut = item.exclude_reason_code === 'USER_OPT_OUT'
  const isProcessed = item.status === 'processed'
  const isProcessing = item.status === 'processing'
  const canSelect = !isProcessed && !isProcessing
  const canTrigger = item.status === 'queued'
  const canRequeue =
    item.status === 'excluded' ||
    item.status === 'withdrawn' ||
    item.status === 'dead_letter'
  const title = item.title || item.session_key

  const wsShort = useMemo(() => workspaceShortName(item.workspace), [item.workspace])

  const subagentText = useMemo(() => {
    if (!item.is_subagent) return ''
    const nickname = readPayloadString(item.payload, 'subagent_nickname')
    const role = readPayloadString(item.payload, 'subagent_role')
    if (nickname && role) return `子代理 ${nickname} (${role})`
    if (nickname) return `子代理 ${nickname}`
    if (role) return `子代理 (${role})`
    return '子代理'
  }, [item.is_subagent, item.payload])

  const reasonText = useMemo(() => {
    if (item.status === 'excluded') {
      const detail = item.exclude_reason_detail ? `：${item.exclude_reason_detail}` : ''
      return `移出(${excludeReasonLabel}${detail})`
    }
    if (item.status === 'dead_letter') {
      return `失败：${item.last_error || '重试达上限'}`
    }
    return ''
  }, [item.status, item.exclude_reason_detail, item.last_error, excludeReasonLabel])

  const menuItems = useMemo<ActionMenuItem[]>(() => {
    const list: ActionMenuItem[] = [
      {
        key: 'inspect',
        label: '查看详情与轨迹',
        icon: <Eye className="w-3.5 h-3.5" />,
        onSelect: onInspect,
      },
    ]
    if (item.run_id && (isProcessed || isProcessing)) {
      const targetRunId = item.run_id
      list.push({
        key: 'jump_run',
        label: '跳转到关联批次',
        icon: <ExternalLink className="w-3.5 h-3.5" />,
        onSelect: () => onJumpToRun(targetRunId),
      })
    }
    if (canSelect && !isOptOut) {
      list.push({
        key: 'opt_out',
        label: '不再整理',
        icon: <UserX className="w-3.5 h-3.5" />,
        danger: true,
        disabled: acting,
        title: '标记后，后续同步归档也会永久跳过此会话',
        onSelect: () => onAction('opt_out'),
      })
    }
    return list
  }, [
    acting,
    canSelect,
    isOptOut,
    isProcessed,
    isProcessing,
    item.run_id,
    onAction,
    onInspect,
    onJumpToRun,
  ])

  const metaSegments: Array<{ key: string; node: React.ReactNode }> = []
  if (wsShort) {
    metaSegments.push({
      key: 'ws',
      node: (
        <span className="max-w-[180px] truncate text-ink-3" title={item.workspace}>
          {wsShort}
        </span>
      ),
    })
  }
  metaSegments.push({ key: 'client', node: <span>{clientLabel}</span> })
  metaSegments.push({ key: 'channel', node: <span>{channelLabel}</span> })
  if (subagentText) {
    metaSegments.push({
      key: 'subagent',
      node: <span className="text-accent-ink">{subagentText}</span>,
    })
  }
  if (item.chunk_total > 1) {
    metaSegments.push({
      key: 'chunk',
      node: (
        <span className="mono">
          分片 {item.chunk_index}/{item.chunk_total}
        </span>
      ),
    })
  }
  if (item.revision > 1) {
    metaSegments.push({ key: 'rev', node: <span className="mono">v{item.revision}</span> })
  }
  if (item.retry_count > 0) {
    metaSegments.push({
      key: 'retry',
      node: (
        <span className="mono text-hot">
          重试 {item.retry_count}/{item.max_retries}
        </span>
      ),
    })
  }
  metaSegments.push({
    key: 'time',
    node: (
      <span className="num" title={formatShanghaiTimestamp(item.created_at)}>
        {formatRelativeTime(item.created_at)}
      </span>
    ),
  })
  if (item.run_id && (isProcessed || isProcessing)) {
    const targetRunId = item.run_id
    metaSegments.push({
      key: 'run',
      node: (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation()
            onJumpToRun(targetRunId)
          }}
          title={`定位到批次 ${targetRunId}`}
          className="mono text-accent-ink hover:underline"
        >
          批次 {targetRunId.slice(-8)}
        </button>
      ),
    })
  }
  if (reasonText) {
    metaSegments.push({
      key: 'reason',
      node: (
        <span
          className={`max-w-[300px] truncate ${
            item.status === 'dead_letter' ? 'text-hot' : 'text-ink-3'
          }`}
          title={reasonText}
        >
          {reasonText}
        </span>
      ),
    })
  }

  return (
    <div
      data-active={active ? 'true' : undefined}
      data-checked={checked ? 'true' : undefined}
      onClick={onInspect}
      className={`wb-row cursor-pointer ${isChild ? 'px-4 py-2.5' : 'px-4 py-3'}`}
    >
      <div className="flex items-start gap-3">
        {canSelect ? (
          <input
            type="checkbox"
            aria-label={`选择 ${title}`}
            checked={checked}
            onClick={(e) => e.stopPropagation()}
            onChange={onToggleChecked}
            className="mt-1 size-3.5 shrink-0 accent-accent cursor-pointer"
          />
        ) : (
          <span className="mt-1 size-3.5 shrink-0" />
        )}

        <div className="min-w-0 flex-1">
          {/* Line 1: compact status dot + crisp title + subtle P0 accent */}
          <div className="flex items-center gap-2 min-w-0">
            <StatusBadge status={item.status} dictType="queue_status" variant="dot" />
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation()
                onInspect()
              }}
              title={`${title} (${item.session_key})`}
              className="min-w-0 truncate text-left text-[13.5px] font-medium leading-snug text-ink hover:text-accent focus-visible:outline-none"
            >
              {title}
            </button>
            {item.priority === 'P0_CORE' && (
              <span
                title="核心高优先级对话"
                className="shrink-0 rounded-[var(--radius-mark)] bg-hot-soft px-1.5 py-0.5 text-[10.5px] font-semibold leading-none text-hot"
              >
                P0
              </span>
            )}
          </div>

          {/* Line 2: quiet inline dot-separated metadata */}
          <div className="wb-meta mt-1">
            {metaSegments.map((seg, idx) => (
              <span
                key={seg.key}
                className={`inline-flex items-center ${idx > 0 ? 'wb-dot-sep' : ''}`}
              >
                {seg.node}
              </span>
            ))}
          </div>
        </div>

        {/* Right: hover/focus-revealed high-frequency actions + overflow menu */}
        <div
          className="wb-row-actions ml-auto flex shrink-0 items-center gap-1"
          onClick={(e) => e.stopPropagation()}
        >
          {canTrigger && (
            <>
              <button
                type="button"
                onClick={onTrigger}
                disabled={triggerBusy}
                title="将这段对话立即插队送入下一轮整理"
                className="pressable inline-flex h-7 items-center gap-1 rounded-[var(--radius-mark)] bg-accent-soft px-2.5 text-[11.5px] font-medium text-accent-ink hover:bg-accent/18 disabled:opacity-40"
              >
                <Zap className="w-3.5 h-3.5" />
                插队整理
              </button>
              <button
                type="button"
                onClick={() => onAction('exclude')}
                disabled={acting}
                title="本次移出队列（5 秒内可撤销，也可随时重新加入）"
                className="pressable inline-flex h-7 items-center gap-1 rounded-[var(--radius-mark)] px-2 text-[11.5px] text-ink-3 hover:bg-bg-sunk hover:text-ink disabled:opacity-40"
              >
                <Ban className="w-3.5 h-3.5" />
                移出
              </button>
            </>
          )}
          {canRequeue &&
            (isOptOut ? (
              <button
                type="button"
                onClick={() => onAction('clear_opt_out')}
                disabled={acting}
                className="pressable inline-flex h-7 items-center gap-1 rounded-[var(--radius-mark)] bg-accent-soft px-2.5 text-[11.5px] font-medium text-accent-ink hover:bg-accent/18 disabled:opacity-40"
              >
                <UserCheck className="w-3.5 h-3.5" />
                恢复整理
              </button>
            ) : (
              <button
                type="button"
                onClick={() => onAction('requeue')}
                disabled={acting}
                className="pressable inline-flex h-7 items-center gap-1 rounded-[var(--radius-mark)] bg-accent-soft px-2.5 text-[11.5px] font-medium text-accent-ink hover:bg-accent/18 disabled:opacity-40"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                重新加入
              </button>
            ))}
          <ActionMenu items={menuItems} ariaLabel={`更多操作：${title}`} />
        </div>
      </div>
    </div>
  )
}
