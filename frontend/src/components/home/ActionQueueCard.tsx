import React from 'react'
import { ChevronRight } from 'lucide-react'
import type { NavigateFn } from '../../App'
import { formatDateYMD } from '../../lib/labels'
import type { GrowthMetricsLive, WorkflowRunRecord } from '../../types'
import { extractFailureDigest } from './failureDigest'

interface ActionQueueItem {
  key: string
  tone: 'amber-urgent' | 'hot-urgent' | 'hot' | 'amber'
  title: React.ReactNode
  detail?: string
  ctaLabel: string
  ctaStyle: 'amber-solid' | 'hot-link' | 'subtle'
  onClick: () => void
  secondaryLink?: {
    label: string
    onClick: () => void
  }
}

interface Props {
  latestRun: WorkflowRunRecord | null
  growth: GrowthMetricsLive | null
  highPriorityMistakeCount: number | null
  manualRetroCount: number
  ready: boolean
  onOpenApproval: (run: WorkflowRunRecord) => void
  onNavigate: NavigateFn
}

export const ActionQueueCard: React.FC<Props> = ({
  latestRun,
  growth,
  highPriorityMistakeCount,
  manualRetroCount,
  ready,
  onOpenApproval,
  onNavigate,
}) => {
  const awaitingApproval = latestRun?.status === 'AWAITING_APPROVAL'
  const effectiveMistakeCount = highPriorityMistakeCount ?? growth?.red_count ?? 0
  const openDissents = growth?.open_dissent_count ?? 0
  const expiredCards = growth?.expired_card_count ?? 0
  const attentionSkills = growth?.stale_skill_count ?? 0

  const items: ActionQueueItem[] = []

  if (awaitingApproval && latestRun) {
    items.push({
      key: 'awaiting-approval',
      tone: 'amber-urgent',
      title: (
        <>
          <span className="font-semibold text-amber-ink">待审批：</span>
          <span className="num font-semibold">{formatDateYMD(latestRun.started_at)}</span>{' '}
          批次产出{' '}
          <span className="num font-semibold">{latestRun.planned_writes.length}</span>{' '}
          项写入建议
        </>
      ),
      detail: '确认后才会落盘写入知识库与规则台账',
      ctaLabel: '立即审批',
      ctaStyle: 'amber-solid',
      onClick: () => onOpenApproval(latestRun),
      secondaryLink: {
        label: '查看进度',
        onClick: () => onNavigate('runs', { runsTab: 'pipeline', runId: latestRun.run_id }),
      },
    })
  }

  if (latestRun?.status === 'FAILED') {
    const fail = extractFailureDigest(latestRun)
    items.push({
      key: 'latest-failed',
      tone: 'hot-urgent',
      title: (
        <>
          <span className="font-semibold text-hot">最近批次失败</span>
          <span className="mx-1.5 text-line-strong">·</span>
          <span className="mono text-[12px] text-ink-2">{fail.nodeLabel}</span>
        </>
      ),
      detail: fail.conciseReason,
      ctaLabel: '排查详情',
      ctaStyle: 'hot-link',
      onClick: () => onNavigate('runs', { runsTab: 'pipeline', runId: latestRun.run_id }),
    })
  }

  if (effectiveMistakeCount > 0) {
    items.push({
      key: 'high-priority-mistakes',
      tone: 'hot',
      title: (
        <>
          <span className="num font-semibold">{effectiveMistakeCount}</span> 条高优错题待拍板
        </>
      ),
      detail: '高危漏检或已达标复现错题，可优先确认升级为避坑规则',
      ctaLabel: '去拍板',
      ctaStyle: 'subtle',
      onClick: () => onNavigate('rules', { rulesTab: 'action', cluesSub: 'action' }),
    })
  }

  if (openDissents > 0) {
    items.push({
      key: 'open-dissents',
      tone: 'amber',
      title: (
        <>
          <span className="num font-semibold">{openDissents}</span> 条规则分歧待处理
        </>
      ),
      ctaLabel: '去处理',
      ctaStyle: 'subtle',
      onClick: () => onNavigate('rules', { rulesTab: 'action', cluesSub: 'dissents' }),
    })
  }

  if (manualRetroCount > 0) {
    items.push({
      key: 'manual-retros',
      tone: 'amber',
      title: (
        <>
          <span className="num font-semibold">{manualRetroCount}</span> 组异常线索待人工处置
        </>
      ),
      detail: '关联会话不在待整理队列中，需人工转入观察或结案',
      ctaLabel: '去处置',
      ctaStyle: 'subtle',
      onClick: () => onNavigate('rules', { rulesTab: 'action', cluesSub: 'action' }),
    })
  }

  if (attentionSkills > 0) {
    items.push({
      key: 'attention-skills',
      tone: 'amber',
      title: (
        <>
          <span className="num font-semibold">{attentionSkills}</span> 个 Skill 待检修
        </>
      ),
      ctaLabel: '去检修',
      ctaStyle: 'subtle',
      onClick: () => onNavigate('rules', { rulesTab: 'assets', assetsSkillFilter: 'attention' }),
    })
  }

  if (expiredCards > 0) {
    items.push({
      key: 'expired-cards',
      tone: 'amber',
      title: (
        <>
          <span className="num font-semibold">{expiredCards}</span> 篇知识笔记待复核
        </>
      ),
      ctaLabel: '去复核',
      ctaStyle: 'subtle',
      onClick: () => onNavigate('rules', { rulesTab: 'assets', assetsDocFilter: 'expired' }),
    })
  }

  if (items.length === 0) {
    if (!ready) return null
    return (
      <section
        aria-label="待我拍板"
        className="flex items-center justify-between gap-3 rounded-[var(--radius-card)] border border-line bg-surface px-4 py-2.5 text-[12.5px] text-ink-3"
      >
        <div className="flex items-center gap-2 min-w-0">
          <span className="size-1.5 rounded-full bg-ok shrink-0" />
          <span className="truncate">当前无待拍板事项，系统按计划自动运行</span>
        </div>
        <span className="text-[11.5px] text-ink-4 shrink-0">全部清零</span>
      </section>
    )
  }

  return (
    <section aria-label="待我拍板" className="wb-list">
      <div className="flex items-center justify-between gap-2 border-b border-line-soft bg-panel-quiet px-4 py-2">
        <div className="flex items-center gap-2">
          <h2 className="text-[12px] font-semibold text-ink-2">待我拍板</h2>
          <span className="num text-[11.5px] font-medium text-ink-4">{items.length} 项</span>
        </div>
        <span className="text-[11.5px] text-ink-4">按优先级排列</span>
      </div>
      <div className="divide-y divide-line-soft">
        {items.map((item) => {
          const rowAccentClass =
            item.tone === 'amber-urgent'
              ? 'bg-amber-soft/40 hover:bg-amber-soft/60 shadow-[inset_2.5px_0_0_var(--amber)]'
              : item.tone === 'hot-urgent'
                ? 'bg-hot-soft/35 hover:bg-hot-soft/55 shadow-[inset_2.5px_0_0_var(--hot)]'
                : ''
          const dotClass =
            item.tone === 'amber-urgent'
              ? 'status-dot-live bg-amber'
              : item.tone === 'hot-urgent' || item.tone === 'hot'
                ? 'size-1.5 rounded-full bg-hot'
                : 'size-1.5 rounded-full bg-amber'

          if (item.secondaryLink) {
            return (
              <div
                key={item.key}
                onClick={item.onClick}
                title={item.detail}
                className={`wb-row group flex flex-wrap sm:flex-nowrap w-full items-center justify-between gap-3 px-4 py-3 cursor-pointer ${rowAccentClass}`}
              >
                <div className="flex min-w-0 flex-1 basis-full sm:basis-0 items-center gap-2.5">
                  <span className={`${dotClass} shrink-0`} />
                  <div className="min-w-0 flex-1">
                    <div className="line-clamp-2 sm:line-clamp-none sm:truncate text-[13.5px] font-medium text-ink">
                      {item.title}
                    </div>
                    {item.detail && (
                      <div className="mt-0.5 line-clamp-2 sm:line-clamp-none sm:truncate text-[12px] text-ink-4">
                        {item.detail}
                      </div>
                    )}
                  </div>
                </div>

                <div
                  className="flex items-center gap-2.5 shrink-0 ml-auto"
                  onClick={(e) => e.stopPropagation()}
                >
                  <button
                    type="button"
                    onClick={item.secondaryLink.onClick}
                    className="pressable inline-flex items-center gap-0.5 text-[12px] font-medium text-ink-3 hover:text-ink"
                  >
                    {item.secondaryLink.label}
                    <ChevronRight className="w-3.5 h-3.5 text-ink-4" />
                  </button>
                  <button
                    type="button"
                    onClick={item.onClick}
                    className="pressable inline-flex h-7 shrink-0 items-center gap-1 rounded-[var(--radius-control)] bg-amber px-3 text-[12px] font-semibold text-amber-contrast hover:opacity-90"
                  >
                    {item.ctaLabel}
                    <ChevronRight className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            )
          }

          return (
            <button
              key={item.key}
              type="button"
              onClick={item.onClick}
              title={item.detail}
              className={`wb-row group flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left ${rowAccentClass}`}
            >
              <div className="flex min-w-0 flex-1 items-center gap-2.5">
                <span className={`${dotClass} shrink-0`} />
                <div className="min-w-0 flex-1">
                  <div className="line-clamp-2 sm:line-clamp-none sm:truncate text-[13px] font-medium text-ink">
                    {item.title}
                  </div>
                  {item.detail && (
                    <div className="mt-0.5 line-clamp-2 sm:line-clamp-none sm:truncate text-[12px] text-ink-4">
                      {item.detail}
                    </div>
                  )}
                </div>
              </div>

              {item.ctaStyle === 'hot-link' ? (
                <span className="inline-flex shrink-0 items-center gap-0.5 text-[12px] font-semibold text-hot group-hover:opacity-85">
                  {item.ctaLabel}
                  <ChevronRight className="w-3.5 h-3.5" />
                </span>
              ) : (
                <span className="inline-flex shrink-0 items-center gap-0.5 text-[12px] font-medium text-ink-3 transition-colors group-hover:text-accent-ink">
                  {item.ctaLabel}
                  <ChevronRight className="w-3.5 h-3.5 text-ink-4 group-hover:text-accent" />
                </span>
              )}
            </button>
          )
        })}
      </div>
    </section>
  )
}
