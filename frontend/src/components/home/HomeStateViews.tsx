import React from 'react'
import { AlertCircle, Inbox, Loader2, Play } from 'lucide-react'
import { formatShanghaiTimestamp } from '../../lib/labels'
import { CopyButton } from '../CodeBlock'

/** Loading: two quiet skeleton columns inside the page frame. */
export const HomeDeskSkeleton: React.FC = () => (
  <div
    role="status"
    aria-label="正在加载今日状态"
    className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)]"
  >
    <div className="card space-y-3 p-4">
      <div className="skeleton-block h-4 w-24" />
      {[0, 1, 2].map((i) => (
        <div key={i} className="space-y-2 rounded-[var(--radius-tile)] border border-line-soft p-3">
          <div className="skeleton-block h-4 w-2/3" />
          <div className="skeleton-block h-3 w-1/2" />
          <div className="skeleton-block h-3 w-4/5" />
        </div>
      ))}
    </div>
    <div className="card space-y-3 p-4">
      <div className="skeleton-block h-4 w-24" />
      <div className="skeleton-block h-5 w-40" />
      <div className="skeleton-block h-4 w-full" />
      <div className="skeleton-block h-4 w-5/6" />
      <div className="skeleton-block h-4 w-3/4" />
    </div>
  </div>
)

/**
 * Failed: old data is cleared, the error page sits inside the page frame.
 * 重试 is the primary action, 查看最近运行 the secondary one; the error details stay
 * collapsed until expanded so the reason can be copied without cluttering the page.
 */
export const HomeErrorState: React.FC<{
  reason: 'error' | 'timeout'
  message: string
  failedAt: string
  lastSuccessfulLoadAt: string | null
  onRetry: () => void
  onViewRecentRuns: () => void
}> = ({ reason, message, failedAt, lastSuccessfulLoadAt, onRetry, onViewRecentRuns }) => {
  const reasonLabel = reason === 'timeout' ? '请求超时' : '请求出错'
  const detailText = [
    `今日状态加载失败（${reasonLabel}）`,
    `错误信息：${message}`,
    `失败时间：${failedAt}`,
    lastSuccessfulLoadAt ? `上次成功加载：${lastSuccessfulLoadAt}` : '',
  ]
    .filter(Boolean)
    .join('\n')
  return (
    <section
      role="alert"
      aria-label="今日状态加载失败"
      className="card border-hot/30 bg-surface p-5 sm:p-6"
    >
      <div className="flex items-start gap-3.5">
        <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-full bg-hot-soft text-hot">
          <AlertCircle className="h-5 w-5" />
        </span>
        <div className="min-w-0 flex-1 space-y-3">
          <div className="space-y-1">
            <h2 className="text-[16px] font-semibold leading-tight text-ink">今日状态加载失败</h2>
            <p className="text-[13px] leading-5 text-ink-2">
              {reason === 'timeout'
                ? `读取今日数据超过预期时间没有返回。旧数据已清空，避免你按过期数字做决定。`
                : '读取今日数据时出错。旧数据已清空，避免你按过期数字做决定。'}
            </p>
          </div>
          <div className="space-y-1 text-[12.5px] text-ink-3">
            <p>
              失败时间：<span className="num">{formatShanghaiTimestamp(failedAt)}</span>
              <span className="mx-1.5 text-line-strong">·</span>
              {reasonLabel}
            </p>
            {lastSuccessfulLoadAt ? (
              <p>
                上次成功加载：<span className="num">{formatShanghaiTimestamp(lastSuccessfulLoadAt)}</span>
              </p>
            ) : (
              <p>本次会话还没有成功加载过今日状态。</p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={onRetry}
              className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12.5px]"
            >
              <span>重试</span>
            </button>
            <button type="button" onClick={onViewRecentRuns} className="btn-secondary">
              <span>查看最近运行</span>
            </button>
          </div>
          <details className="rounded-[var(--radius-tile)] border border-line-soft bg-bg-sunk/50 px-3.5 py-2.5 text-[12.5px] text-ink-2">
            <summary className="cursor-pointer select-none font-medium text-ink">错误详情</summary>
            <dl className="mt-2.5 grid grid-cols-[72px_minmax(0,1fr)] gap-x-3 gap-y-1.5">
              <dt className="text-ink-4">失败原因</dt>
              <dd>{reasonLabel}</dd>
              <dt className="text-ink-4">错误信息</dt>
              <dd className="break-words">{message}</dd>
              <dt className="text-ink-4">失败时间</dt>
              <dd className="num break-all">{failedAt}</dd>
            </dl>
            <div className="mt-2.5">
              <CopyButton text={detailText} label="复制错误详情" />
            </div>
          </details>
        </div>
      </div>
    </section>
  )
}

/** Empty: the engine has no run data yet; one next step is offered. */
export const HomeEmptyState: React.FC<{
  startingRun: boolean
  onStartRun: () => void
  onOpenQueue: () => void
}> = ({ startingRun, onStartRun, onOpenQueue }) => (
  <section aria-label="暂无数据" className="card px-5 py-10 text-center sm:px-8">
    <div className="mx-auto flex max-w-md flex-col items-center gap-3">
      <span className="flex size-10 items-center justify-center rounded-full bg-bg-sunk text-ink-3">
        <Inbox className="h-5 w-5" />
      </span>
      <h2 className="text-[16px] font-semibold text-ink">暂无数据</h2>
      <p className="text-[13px] leading-5 text-ink-3">
        引擎还没有任何整理批次的记录。启动第一轮整理，这里就会显示需要你处理的事项和运行脉搏。
      </p>
      <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
        <button
          type="button"
          onClick={onStartRun}
          disabled={startingRun}
          className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12.5px]"
        >
          {startingRun ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Play className="h-3.5 w-3.5" />
          )}
          <span>{startingRun ? '启动中…' : '立即整理一轮'}</span>
        </button>
        <button type="button" onClick={onOpenQueue} className="btn-secondary">
          <span>查看待整理队列</span>
        </button>
      </div>
    </div>
  </section>
)
