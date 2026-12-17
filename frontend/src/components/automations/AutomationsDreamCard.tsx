import React from 'react'
import { Loader2, Sparkles } from 'lucide-react'
import { formatShanghaiTimestamp } from '../../lib/labels'
import type { DreamResult, DreamStatusPayload } from '../../types'
import { ConfirmButton } from '../ui/ConfirmButton'

interface Props {
  dreamStatus: DreamStatusPayload | null
  dreamResult: DreamResult | null
  dreamBusy: boolean
  onDreamAction: (dryRun: boolean) => void
}

export const AutomationsDreamCard: React.FC<Props> = ({
  dreamStatus,
  dreamResult,
  dreamBusy,
  onDreamAction,
}) => {
  const activeDream = dreamResult || dreamStatus?.preview
  const latestEv = dreamStatus?.latest_event
  const autoParked = activeDream?.auto_parked_rules ?? []
  const autoRetiredParked = activeDream?.auto_retired_parked_rules ?? []
  const autoArchived = activeDream?.auto_archived_cards ?? []
  const isPreview = Boolean(activeDream?.dry_run)

  return (
    <section className="card p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <Sparkles className="w-4 h-4 text-accent shrink-0" />
            <h2 className="text-[14.5px] font-semibold text-ink">周五定期精简（Dream）</h2>
            {isPreview && (
              <span className="inline-flex items-center gap-1 text-[11.5px] font-medium text-accent-ink">
                <span className="size-1.5 rounded-full bg-accent" />
                只读预览
              </span>
            )}
          </div>
          <p className="mt-1 text-[12.5px] text-ink-3 leading-relaxed">
            自动休眠 14 天零命中的试运行规则、停放长期未命中的已生效规则并盲测退场、扫描过保鲜期的笔记，并找出重复规则与长期未用的 Skill。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <button
            type="button"
            disabled={dreamBusy}
            onClick={() => onDreamAction(true)}
            className="btn-secondary"
          >
            {dreamBusy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            <span>预览精简建议</span>
          </button>
          <ConfirmButton
            label="执行精简"
            confirmLabel="确认写入精简结果？"
            disabled={dreamBusy}
            onConfirm={() => onDreamAction(false)}
            className="btn-secondary"
            confirmClassName="inline-flex items-center justify-center h-8 px-3 rounded-[var(--radius-control)] border border-amber bg-amber text-amber-contrast text-[12.5px] font-semibold whitespace-nowrap"
          />
        </div>
      </div>

      {activeDream && (
        <div className="border-t border-line-soft pt-3.5 wb-meta num text-ink-2">
          <span>周期：{activeDream.period_key}</span>
          <span className="wb-dot-sep">
            {isPreview ? '待休眠规则' : '已休眠规则'} {activeDream.auto_dormant_rules.length} 条
          </span>
          <span
            className={`wb-dot-sep ${autoParked.length > 0 ? 'text-amber-ink font-medium' : ''}`}
          >
            {isPreview ? '待停放观察' : '已停放观察'} {autoParked.length} 条
          </span>
          <span
            className={`wb-dot-sep ${
              autoRetiredParked.length > 0 ? 'text-amber-ink font-medium' : ''
            }`}
          >
            {isPreview ? '待盲测停用' : '已盲测停用'} {autoRetiredParked.length} 条
          </span>
          {autoArchived.length > 0 && (
            <span className="wb-dot-sep text-amber-ink font-medium">
              自动退场笔记 {autoArchived.length} 篇
            </span>
          )}
          <span className="wb-dot-sep">待复核笔记 {activeDream.expired_cards.length} 篇</span>
          <span className="wb-dot-sep">重复规则候选 {activeDream.merge_candidates.length} 对</span>
          <span className="wb-dot-sep">Skill 提醒 {activeDream.skill_alerts.length} 个</span>
          <span className="wb-dot-sep">待处理分歧 {activeDream.open_dissents_count} 条</span>
        </div>
      )}

      {(autoParked.length > 0 || autoRetiredParked.length > 0) && (
        <div className="border-t border-line-soft pt-3 space-y-2 text-[12px]">
          {autoParked.length > 0 && (
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="font-medium text-amber-ink">
                {isPreview ? '拟自动停放观察' : '已自动停放观察'}（{autoParked.length}）：
              </span>
              {autoParked.map((rule) => (
                <span
                  key={rule.rule_id}
                  title={`${rule.rule_id}${rule.last_hit_at ? ` · 最近命中 ${rule.last_hit_at.slice(0, 10)}` : ''}`}
                  className="max-w-[280px] truncate rounded-[var(--radius-mark)] border border-amber/30 bg-amber-soft/50 px-2 py-0.5 text-amber-ink"
                >
                  {rule.title}
                </span>
              ))}
            </div>
          )}
          {autoRetiredParked.length > 0 && (
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="font-medium text-ink-2">
                {isPreview ? '拟盲测期满停用' : '已盲测期满停用'}（{autoRetiredParked.length}）：
              </span>
              {autoRetiredParked.map((rule) => (
                <span
                  key={rule.rule_id}
                  title={`${rule.rule_id}${rule.parked_at ? ` · 停放于 ${rule.parked_at.slice(0, 10)}` : ''}`}
                  className="max-w-[280px] truncate rounded-[var(--radius-mark)] border border-line bg-bg-sunk px-2 py-0.5 text-ink-2"
                >
                  {rule.title}
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      {activeDream && activeDream.proposals.length > 0 && (
        <ul className="border-t border-line-soft pt-3 list-disc pl-5 space-y-1 text-[12.5px] text-ink-2">
          {activeDream.proposals.map((item, idx) => (
            <li key={idx}>{item}</li>
          ))}
        </ul>
      )}

      {latestEv && (
        <div className="border-t border-line-soft pt-2.5 text-[12px] text-ink-4 num">
          最近正式执行（{formatShanghaiTimestamp(latestEv.created_at)}）：{latestEv.summary}
        </div>
      )}
    </section>
  )
}
