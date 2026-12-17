import React, { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Pause, Plus, RefreshCcw } from 'lucide-react'
import { dictLabel, useDicts } from '../../lib/DictsContext'
import { useEscapeLayer } from '../../lib/overlayEscape'
import {
  DOMAIN_LABELS,
  RULE_STATUS_LABELS,
  formatDateYMD,
  formatShanghaiTimestamp,
} from '../../lib/labels'
import type { DissentRecord, RuleAuditItem, RuleRecord } from '../../types'
import { StatusBadge } from '../StatusBadge'
import { Collapse } from '../ui/Collapse'
import { SlideOverDrawer, type DrawerNavProps } from '../ui/SlideOverDrawer'

const AUDIT_CLASS: Record<RuleAuditItem['action'], string> = {
  keep: 'text-ink-3',
  merge: 'text-accent-ink border-accent/35',
  demote_to_card: 'text-ink-2',
  suggest_park: 'text-amber-ink border-amber/40',
  graduate_to_code: 'text-accent-ink border-accent/35',
}

const RuleFact: React.FC<{ label: string; value: string | null | undefined }> = ({
  label,
  value,
}) =>
  value ? (
    <div className="min-w-0">
      <dt className="text-[11px] text-ink-4">{label}</dt>
      <dd className="mt-0.5 text-[12.5px] text-ink-2 leading-relaxed break-words">{value}</dd>
    </div>
  ) : null

export const RuleDetailDrawer: React.FC<{
  rule: RuleRecord | null
  open: boolean
  onClose: () => void
  nav?: DrawerNavProps
  audit?: RuleAuditItem
  dissents: DissentRecord[]
  busyId: string | null
  initialDissentFormOpen?: boolean
  onTransition: (rule: RuleRecord, nextStatus: RuleRecord['status']) => Promise<void>
  onPark: (rule: RuleRecord) => Promise<void>
  onUnpark: (rule: RuleRecord) => Promise<void>
  onAddDissent: (ruleId: string, claim: string, scope: string) => Promise<boolean>
  onDissentStatus: (dissentId: string, status: 'merged' | 'dismissed') => Promise<void>
}> = ({
  rule,
  open,
  onClose,
  nav,
  audit,
  dissents,
  busyId,
  initialDissentFormOpen = false,
  onTransition,
  onPark,
  onUnpark,
  onAddDissent,
  onDissentStatus,
}) => {
  const dicts = useDicts()
  const [dissentFormOpen, setDissentFormOpen] = useState(initialDissentFormOpen)
  const [dissentClaim, setDissentClaim] = useState('')
  const [dissentScope, setDissentScope] = useState('')

  useEffect(() => {
    setDissentFormOpen(initialDissentFormOpen)
    setDissentClaim('')
    setDissentScope('')
  }, [rule?.rule_id, initialDissentFormOpen, open])

  useEscapeLayer(Boolean(rule && dissentFormOpen), () => {
    setDissentFormOpen(false)
  })

  if (!rule) {
    return (
      <SlideOverDrawer open={false} onClose={onClose} title="">
        {null}
      </SlideOverDrawer>
    )
  }

  const idle = busyId !== rule.rule_id
  const hasForbidden = rule.forbidden_routes.length > 0
  const canRevive =
    rule.status === 'needs_revision' || rule.status === 'dormant' || rule.status === 'retired'
  const domainLabel = dictLabel(
    dicts,
    'rule_domain',
    rule.domain,
    DOMAIN_LABELS[rule.domain] || rule.domain
  )

  const submitDissent = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!dissentClaim.trim() || !idle) return
    const ok = await onAddDissent(rule.rule_id, dissentClaim.trim(), dissentScope.trim())
    if (ok) {
      setDissentFormOpen(false)
      setDissentClaim('')
      setDissentScope('')
    }
  }

  return (
    <SlideOverDrawer
      open={open}
      onClose={onClose}
      nav={nav}
      widthClass="max-w-[600px]"
      badges={
        <>
          <StatusBadge status={rule.status} dictType="rule_status" />
          <span className="chip">{domainLabel}</span>
          <span className="chip num">v{rule.version}</span>
          {audit && audit.action !== 'keep' && (
            <span className={`chip ${AUDIT_CLASS[audit.action] ?? ''}`}>
              审计：{audit.action_label}
            </span>
          )}
          {audit && audit.missing_fields.length > 0 && (
            <span
              className="chip border-amber/40 text-amber-ink"
              title={`缺少：${audit.missing_fields.join('、')}`}
            >
              缺三件套 {audit.missing_fields.length}/3
            </span>
          )}
        </>
      }
      title={rule.title}
      subtitle={
        <div className="wb-meta num">
          <span>已提醒 {rule.hit_count} 次</span>
          <span className="wb-dot-sep">实测有效 {rule.natural_pass_count} 次</span>
          <span className="wb-dot-sep">创建于 {formatDateYMD(rule.created_at)}</span>
          {rule.last_hit_at && (
            <span className="wb-dot-sep">最近命中 {formatDateYMD(rule.last_hit_at)}</span>
          )}
        </div>
      }
      footer={
        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
          <button
            type="button"
            onClick={() => setDissentFormOpen((v) => !v)}
            className="btn-secondary !h-8 !px-2.5"
          >
            <Plus
              className={`w-3.5 h-3.5 transition-transform duration-150 ${
                dissentFormOpen ? 'rotate-45' : ''
              }`}
            />
            <span>{dissentFormOpen ? '收起例外' : '记下例外'}</span>
          </button>

          <div className="flex flex-wrap items-center gap-1.5">
            {rule.status === 'parked' ? (
              <button
                type="button"
                disabled={!idle}
                onClick={() => onUnpark(rule)}
                title="取消停放，规则恢复为已生效"
                className="btn-primary-action h-8 px-3 rounded-[var(--radius-control)] text-[12px]"
              >
                <RefreshCcw className="w-3.5 h-3.5" />
                恢复生效
              </button>
            ) : (
              canRevive && (
                <button
                  type="button"
                  disabled={!idle}
                  onClick={() => onTransition(rule, 'unverified_active')}
                  className="btn-primary-action h-8 px-3 rounded-[var(--radius-control)] text-[12px]"
                >
                  <RefreshCcw className="w-3.5 h-3.5" />
                  {rule.status === 'dormant' ? '唤醒启用' : '重新启用'}
                </button>
              )
            )}

            {rule.status === 'unverified_active' && (
              <button
                type="button"
                disabled={!idle}
                onClick={() => onTransition(rule, 'verified_active')}
                className="pressable inline-flex items-center gap-1 h-8 px-3 rounded-[var(--radius-control)] bg-ok-soft text-ok-ink border border-ok/25 font-medium hover:opacity-90 disabled:opacity-50"
              >
                <CheckCircle2 className="w-3.5 h-3.5" />
                设为
                {dictLabel(dicts, 'rule_status', 'verified_active', RULE_STATUS_LABELS.verified_active)}
              </button>
            )}

            {rule.status !== 'parked' && rule.status !== 'retired' && (
              <button
                type="button"
                disabled={!idle}
                onClick={() => onPark(rule)}
                title="停放：暂停提醒，盲测观察是否还用得上这条规则"
                className="btn-secondary !h-8 !px-2.5 hover:!border-amber/50 hover:!text-amber-ink"
              >
                <Pause className="w-3.5 h-3.5" />
                停放观察
              </button>
            )}

            {rule.status !== 'retired' && (
              <button
                type="button"
                disabled={!idle}
                onClick={() => onTransition(rule, 'retired')}
                className="btn-secondary !h-8 !px-2.5 hover:!border-hot/40 hover:!text-hot"
              >
                停用
              </button>
            )}
          </div>
        </div>
      }
    >
      <div className="space-y-5 text-[13px]">
        {/* Audit reasons */}
        {audit && (audit.reasons.length > 0 || audit.missing_fields.length > 0) && (
          <div className="rounded-[var(--radius-tile)] bg-amber-soft/50 border border-amber/30 px-3.5 py-2.5 space-y-1 text-[12.5px]">
            {audit.reasons.length > 0 && (
              <p className="text-amber-ink font-medium">
                审计建议（{audit.action_label}）：{audit.reasons.join('；')}
              </p>
            )}
            {audit.missing_fields.length > 0 && (
              <p className="text-ink-3 text-[12px]">
                缺少高阶三件套字段：{audit.missing_fields.join('、')}
              </p>
            )}
          </div>
        )}

        {/* Triggers */}
        {rule.triggers.length > 0 && (
          <section className="space-y-1.5">
            <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
              触发词
            </h3>
            <div className="flex flex-wrap gap-1.5">
              {rule.triggers.map((t) => (
                <span key={t} className="chip text-ink-2">
                  {t}
                </span>
              ))}
            </div>
          </section>
        )}

        {/* High-order 3-piece reasoning */}
        {(rule.why || rule.apply_when || rule.sunset_condition || rule.parked_at) && (
          <section className="space-y-2">
            <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
              规则依据与生命周期
            </h3>
            <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-5 gap-y-2.5 border-l-2 border-line pl-3">
              <RuleFact label="为什么" value={rule.why} />
              <RuleFact label="何时适用" value={rule.apply_when} />
              <RuleFact label="退场条件" value={rule.sunset_condition} />
              <RuleFact
                label="停放于"
                value={rule.parked_at ? formatShanghaiTimestamp(rule.parked_at) : null}
              />
            </dl>
          </section>
        )}

        {/* Do & Don't */}
        <section className="space-y-2">
          <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
            执行清单
          </h3>
          <div className={`grid grid-cols-1 ${hasForbidden ? 'sm:grid-cols-2' : ''} gap-2.5 text-[12.5px]`}>
            <div className="rounded-[var(--radius-tile)] bg-bg-sunk/70 border border-line-soft p-3">
              <div className="text-[12px] font-semibold text-ink-2 mb-1.5">要做什么</div>
              <ul className="list-disc pl-4 space-y-1 text-ink-2 leading-relaxed">
                {rule.checklist.length > 0 ? (
                  rule.checklist.map((c, i) => <li key={i}>{c}</li>)
                ) : (
                  <li className="text-ink-4">遵守标题约定</li>
                )}
              </ul>
            </div>
            {hasForbidden && (
              <div className="rounded-[var(--radius-tile)] bg-hot-soft/45 border border-hot/20 p-3">
                <div className="text-[12px] font-semibold text-hot mb-1.5">不要做什么</div>
                <ul className="list-disc pl-4 space-y-1 text-ink-2 leading-relaxed">
                  {rule.forbidden_routes.map((f, i) => (
                    <li key={i}>{f}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </section>

        {/* Attached open dissents + inline form */}
        <section className="space-y-2.5 pt-4 border-t border-line-soft">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide flex items-center gap-1.5">
              <span>已知例外场景</span>
              {dissents.length > 0 && (
                <span className="num text-amber-ink font-semibold">({dissents.length})</span>
              )}
            </h3>
            <button
              type="button"
              onClick={() => setDissentFormOpen((v) => !v)}
              className="text-[12px] text-accent-ink hover:underline"
            >
              {dissentFormOpen ? '取消添加' : '+ 添加例外场景'}
            </button>
          </div>

          <Collapse open={dissentFormOpen} unmountOnExit>
            <form
              onSubmit={submitDissent}
              className="p-3 rounded-[var(--radius-tile)] bg-bg-sunk/70 border border-line space-y-2 text-[12px]"
            >
              <input
                autoFocus
                required
                value={dissentClaim}
                onChange={(e) => setDissentClaim(e.target.value)}
                placeholder="写下这条规则什么时候不适用、或遇到什么反例"
                className="field-input w-full px-2.5 py-1.5"
              />
              <input
                value={dissentScope}
                onChange={(e) => setDissentScope(e.target.value)}
                placeholder="例外条件（选填，例如：只读查询或本地脚本）"
                className="field-input w-full px-2.5 py-1.5"
              />
              <div className="flex justify-end gap-1.5">
                <button
                  type="button"
                  onClick={() => {
                    setDissentFormOpen(false)
                    setDissentClaim('')
                    setDissentScope('')
                  }}
                  className="btn-secondary !h-7 !px-2.5 !text-[12px]"
                >
                  取消
                </button>
                <button
                  type="submit"
                  disabled={!dissentClaim.trim() || !idle}
                  className="btn-primary-action h-7 px-3 rounded-[var(--radius-control)] text-[12px]"
                >
                  保存例外
                </button>
              </div>
            </form>
          </Collapse>

          {dissents.length > 0 ? (
            <div className="rounded-[var(--radius-tile)] bg-amber-soft/45 border border-amber/25 p-3 space-y-2.5 text-[12.5px]">
              <div className="flex items-center gap-1.5 text-[12px] font-medium text-amber-ink">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                <span>保留反例供下次复核，不直接覆盖原规则</span>
              </div>
              {dissents.map((d) => (
                <div
                  key={d.dissent_id}
                  className="pt-2 border-t border-amber/20 flex flex-wrap items-start justify-between gap-2"
                >
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <p className="text-ink-2 break-words">{d.counter_claim}</p>
                    {d.condition_scope && (
                      <p className="text-[11.5px] text-ink-4">适用边界：{d.condition_scope}</p>
                    )}
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      disabled={busyId === d.dissent_id}
                      onClick={() => onDissentStatus(d.dissent_id, 'merged')}
                      className="pressable h-6 px-2 rounded-[var(--radius-mark)] bg-ok-soft text-ok-ink text-[11px] font-medium disabled:opacity-50"
                    >
                      已纳入规则
                    </button>
                    <button
                      type="button"
                      disabled={busyId === d.dissent_id}
                      onClick={() => onDissentStatus(d.dissent_id, 'dismissed')}
                      className="pressable h-6 px-2 rounded-[var(--radius-mark)] border border-line bg-surface text-ink-3 text-[11px] hover:text-ink disabled:opacity-50"
                    >
                      忽略
                    </button>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            !dissentFormOpen && (
              <p className="text-[12px] text-ink-4">暂无未决例外或反例记录。</p>
            )
          )}
        </section>

        {/* Version lineage & metadata */}
        <section className="space-y-2 pt-4 border-t border-line-soft">
          <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
            版本沿革与来源
          </h3>
          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-5 gap-y-2 text-[12px]">
            <div>
              <dt className="text-[11px] text-ink-4">规则 ID</dt>
              <dd className="mono text-ink-2 break-all">{rule.rule_id}</dd>
            </div>
            <div>
              <dt className="text-[11px] text-ink-4">来源指针</dt>
              <dd className="text-ink-2 break-words">
                {rule.source_pointers.join('、') || '系统内置'}
              </dd>
            </div>
            {rule.effective_from && (
              <div>
                <dt className="text-[11px] text-ink-4">生效窗口</dt>
                <dd className="num text-ink-2">
                  {rule.effective_from.slice(0, 10)} ~{' '}
                  {rule.effective_to ? rule.effective_to.slice(0, 10) : '现行'}
                </dd>
              </div>
            )}
            {rule.supersedes_rule_id && (
              <div>
                <dt className="text-[11px] text-ink-4">替代旧规则</dt>
                <dd className="mono text-ink-2 break-all">{rule.supersedes_rule_id}</dd>
              </div>
            )}
            {rule.root_cause_key && (
              <div>
                <dt className="text-[11px] text-ink-4">关联根因标识</dt>
                <dd className="mono text-ink-2 break-all">{rule.root_cause_key}</dd>
              </div>
            )}
            <div>
              <dt className="text-[11px] text-ink-4">更新时间</dt>
              <dd className="num text-ink-3">{formatShanghaiTimestamp(rule.updated_at)}</dd>
            </div>
          </dl>
        </section>
      </div>
    </SlideOverDrawer>
  )
}
