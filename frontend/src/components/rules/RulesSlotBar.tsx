import React, { useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { RULE_AUDIT_ACTION_LABELS } from '../../lib/labels'
import type { RuleAuditItem, RuleAuditReport } from '../../types'
import { Collapse } from '../ui/Collapse'

/** The audit's verdicts, most actionable first; `keep` is the one that asks for nothing. */
const AUDIT_ORDER: ReadonlyArray<RuleAuditItem['action']> = [
  'merge',
  'demote_to_card',
  'suggest_park',
  'graduate_to_code',
  'keep',
]

export const RulesSlotBar: React.FC<{
  audit: RuleAuditReport | null
  auditError: string | null
  activeRules: number
  onSelectRuleId?: (ruleId: string) => void
}> = ({ audit, auditError, activeRules, onSelectRuleId }) => {
  const [auditOpen, setAuditOpen] = useState(false)

  const maxActive = audit?.max_active_rules ?? 0
  const overCap = audit?.over_cap ?? false
  const fill = maxActive > 0 ? Math.min(100, (activeRules / maxActive) * 100) : 0
  const auditDetailCount =
    (audit?.merge_candidates.length ?? 0) +
    (audit?.demote_to_card_candidates.length ?? 0) +
    (audit?.graduate_to_code_candidates.length ?? 0)

  return (
    <div className="card px-4 py-2.5 text-[12.5px]">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className="shrink-0 text-ink-3 font-medium">活跃规则</span>
        <span
          className={`num shrink-0 text-[14px] font-semibold ${
            overCap ? 'text-hot' : 'text-ink'
          }`}
        >
          {audit ? activeRules : '—'}
          <span className="text-[12px] font-normal text-ink-4">
            {' '}
            / {audit ? maxActive : '—'}
          </span>
        </span>
        <div
          role="progressbar"
          aria-label="活跃规则名额"
          aria-valuemin={0}
          aria-valuemax={audit ? maxActive : undefined}
          aria-valuenow={audit ? activeRules : undefined}
          className="h-1.5 w-32 sm:w-44 shrink-0 overflow-hidden rounded-full bg-bg-muted"
        >
          <div
            className={`h-full rounded-full transition-[width] duration-[220ms] ease-[var(--ease-out-quint)] motion-reduce:transition-none ${
              overCap ? 'bg-hot' : fill >= 100 ? 'bg-amber' : 'bg-accent'
            }`}
            style={{ width: `${fill}%` }}
          />
        </div>
        <span className={`min-w-0 text-[12px] ${overCap ? 'font-medium text-hot' : 'text-ink-4'}`}>
          {!audit
            ? auditError ?? '正在读取审计…'
            : overCap
              ? `超出上限 ${activeRules - maxActive} 条，建议停放或合并`
              : `还可新增 ${Math.max(0, maxActive - activeRules)} 条`}
        </span>

        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          {audit &&
            AUDIT_ORDER.filter((action) => audit.counts[action] > 0).map((action) => (
              <span
                key={action}
                className={`chip ${
                  action === 'keep' ? 'text-ink-3' : 'border-amber/40 text-amber-ink'
                }`}
              >
                {RULE_AUDIT_ACTION_LABELS[action]}
                <span className="num font-semibold text-ink">{audit.counts[action]}</span>
              </span>
            ))}
          {audit && audit.incomplete_active_count > 0 && (
            <span
              className="chip border-amber/40 text-amber-ink"
              title="why / apply_when / sunset_condition 三件套没有填全的生效或待改规则"
            >
              缺三件套
              <span className="num font-semibold text-ink">{audit.incomplete_active_count}</span>
            </span>
          )}
          {auditDetailCount > 0 && (
            <button
              type="button"
              aria-expanded={auditOpen}
              onClick={() => setAuditOpen((v) => !v)}
              className="pressable inline-flex items-center gap-1 h-6 px-2 rounded-[var(--radius-mark)] text-[12px] text-ink-3 hover:bg-bg-sunk hover:text-ink"
            >
              审计明细
              <ChevronDown
                className={`w-3.5 h-3.5 transition-transform duration-200 ease-[var(--ease-out-quint)] ${
                  auditOpen ? 'rotate-180' : ''
                }`}
              />
            </button>
          )}
        </div>
      </div>

      {/* What the read-only audit would change; it writes nothing by itself. */}
      <Collapse open={auditOpen && Boolean(audit)}>
        <div className="mt-2.5 space-y-1.5 border-t border-line-soft pt-2.5 text-[12px]">
          <p className="text-ink-4 text-[11.5px] num">
            生成于 {audit?.generated_at.slice(0, 19).replace('T', ' ')} · 只读评估，不改动任何规则
          </p>
          {audit?.merge_candidates.map((pair) => (
            <div
              key={`${pair.rule_a}-${pair.rule_b}`}
              className="flex flex-wrap items-center gap-2 text-ink-2"
            >
              <span className="chip shrink-0 text-accent-ink">合并</span>
              <span className="min-w-0 break-words">
                {onSelectRuleId ? (
                  <>
                    <button
                      type="button"
                      onClick={() => onSelectRuleId(pair.rule_a)}
                      className="hover:text-accent underline decoration-line-strong underline-offset-2"
                    >
                      {pair.title_a}
                    </button>
                    {' ↔ '}
                    <button
                      type="button"
                      onClick={() => onSelectRuleId(pair.rule_b)}
                      className="hover:text-accent underline decoration-line-strong underline-offset-2"
                    >
                      {pair.title_b}
                    </button>
                  </>
                ) : (
                  `${pair.title_a} ↔ ${pair.title_b}`
                )}
              </span>
              <span className="num shrink-0 text-ink-4">触发词重叠 {pair.trigger_overlap}</span>
            </div>
          ))}
          {audit?.demote_to_card_candidates.map((item) => (
            <div key={item.rule_id} className="flex flex-wrap items-center gap-2 text-ink-2">
              <span className="chip shrink-0">降级为项目卡</span>
              {onSelectRuleId ? (
                <button
                  type="button"
                  onClick={() => onSelectRuleId(item.rule_id)}
                  className="min-w-0 break-words text-left hover:text-accent underline decoration-line-strong underline-offset-2"
                >
                  {item.title}
                </button>
              ) : (
                <span className="min-w-0 break-words">{item.title}</span>
              )}
              <span className="min-w-0 break-words text-ink-4">{item.reason}</span>
            </div>
          ))}
          {audit?.graduate_to_code_candidates.map((item) => (
            <div key={item.rule_id} className="flex flex-wrap items-center gap-2 text-ink-2">
              <span className="chip shrink-0 text-accent-ink">毕业进代码</span>
              {onSelectRuleId ? (
                <button
                  type="button"
                  onClick={() => onSelectRuleId(item.rule_id)}
                  className="min-w-0 break-words text-left hover:text-accent underline decoration-line-strong underline-offset-2"
                >
                  {item.title}
                </button>
              ) : (
                <span className="min-w-0 break-words">{item.title}</span>
              )}
              <span className="min-w-0 break-words text-ink-4">
                {item.suggested_mechanism} · {item.reason}
              </span>
            </div>
          ))}
        </div>
      </Collapse>
    </div>
  )
}
