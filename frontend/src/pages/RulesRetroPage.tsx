import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, Layers, Plus } from 'lucide-react'
import type { RouteIntent } from '../App'
import { api } from '../api'
import { PillTabs } from '../components/PageLayout'
import { AssetsFreshnessTab } from '../components/rules/AssetsFreshnessTab'
import { CluesObservationsTab } from '../components/rules/CluesObservationsTab'
import { CoreCardModal } from '../components/rules/CoreCardModal'
import { OutcomesLedgerTab } from '../components/rules/OutcomesLedgerTab'
import { PolicyYamlTab } from '../components/rules/PolicyYamlTab'
import { RulesListTab } from '../components/rules/RulesListTab'
import { AnimatedNumber } from '../components/ui/AnimatedNumber'
import { Collapse } from '../components/ui/Collapse'
import { useToast } from '../components/ui/Toast'
import { dictLabel, useDicts } from '../lib/DictsContext'
import { errorMessage } from '../lib/errors'
import { RULE_AUDIT_ACTION_LABELS, RULE_STATUS_LABELS } from '../lib/labels'
import type {
  CoreCardPayload,
  DissentRecord,
  GrowthMetricsLive,
  KnowledgeDocSummary,
  MistakeObservation,
  OutcomeRecord,
  PolicyItem,
  PolicySet,
  RetroItem,
  RuleAuditItem,
  RuleAuditReport,
  RuleRecord,
  SkillAssetRecord,
} from '../types'

type RulesTabKey = 'rules' | 'clues' | 'assets' | 'outcomes' | 'guidelines'

interface Props {
  refreshToken: number
  onGlobalRefresh: () => void
  intent?: RouteIntent
}

const RULE_STATUS_ORDER: Array<'all' | RuleRecord['status']> = [
  'all',
  'verified_active',
  'unverified_active',
  'needs_revision',
  'dormant',
  'parked',
  'retired',
]

/** The audit's verdicts, most actionable first; `keep` is the one that asks for nothing. */
const AUDIT_ORDER: ReadonlyArray<RuleAuditItem['action']> = [
  'merge',
  'demote_to_card',
  'suggest_park',
  'graduate_to_code',
  'keep',
]

export const RulesRetroPage: React.FC<Props> = ({
  refreshToken,
  onGlobalRefresh,
  intent,
}) => {
  const toast = useToast()
  const dicts = useDicts()
  const [tab, setTab] = useState<RulesTabKey>(intent?.rulesTab || 'rules')
  const [loadedOnce, setLoadedOnce] = useState(false)
  const [rules, setRules] = useState<RuleRecord[]>([])
  const [dissentsByRule, setDissentsByRule] = useState<Record<string, DissentRecord[]>>({})
  const [dissents, setDissents] = useState<DissentRecord[]>([])
  const [observations, setObservations] = useState<MistakeObservation[]>([])
  const [growth, setGrowth] = useState<GrowthMetricsLive | null>(null)
  const [retros, setRetros] = useState<RetroItem[]>([])
  const [skills, setSkills] = useState<SkillAssetRecord[]>([])
  const [knowledgeDocs, setKnowledgeDocs] = useState<KnowledgeDocSummary[]>([])
  const [outcomes, setOutcomes] = useState<OutcomeRecord[]>([])
  const [coreCard, setCoreCard] = useState<CoreCardPayload | null>(null)
  const [policies, setPolicies] = useState<PolicySet | null>(null)
  const [policiesError, setPoliciesError] = useState<string | null>(null)
  const [audit, setAudit] = useState<RuleAuditReport | null>(null)
  const [auditError, setAuditError] = useState<string | null>(null)
  const [auditOpen, setAuditOpen] = useState(false)
  const [showCoreCard, setShowCoreCard] = useState(false)
  const [filter, setFilter] = useState<string>('all')
  const [showCreate, setShowCreate] = useState(false)

  useEffect(() => {
    if (!intent?.nonce) return
    if (intent.rulesTab) setTab(intent.rulesTab)
  }, [intent?.nonce, intent?.rulesTab])

  /**
   * Every read is stamped with a number and only the newest one may write to the page: a
   * slower response that was issued earlier is dropped instead of overwriting what a later
   * read — or a write, which bumps the number too — has already established.
   */
  const loadSeqRef = useRef(0)

  const loadAll = useCallback(async () => {
    const seq = (loadSeqRef.current += 1)
    // The audit only decorates the rules and the policies only fill the 执行规矩 tab: each
    // fails on its own, with its own message, instead of emptying the whole page.
    let auditFailure: unknown = null
    let policyFailure: unknown = null
    try {
      const [rRes, dRes, qRes, pRes, oRes, gRes, sRes, kRes, outRes, ccRes, aRes] = await Promise.all([
        api.listRules(),
        api.listDissents().catch(() => ({ dissents: [] })),
        api.listRetro(),
        api.listPolicies().catch((e: unknown) => {
          policyFailure = e
          return { policies: null }
        }),
        api.listObservations(),
        api.growthMetrics(),
        api.listSkills().catch(() => ({ skills: [], probed_count: 0 })),
        api.listKnowledge().catch(() => ({ sink_type: '', root: '', documents: [] })),
        api.listOutcomes().catch(() => ({ outcomes: [] })),
        api.coreCard().catch(() => null),
        api.auditRules().catch((e: unknown) => {
          auditFailure = e
          return null
        }),
      ])
      if (seq !== loadSeqRef.current) return
      setRules(rRes.rules)
      setDissentsByRule(rRes.dissents_by_rule || {})
      setDissents(dRes.dissents || [])
      setRetros(qRes.items)
      setPolicies(pRes.policies)
      setPoliciesError(policyFailure ? errorMessage(policyFailure, '加载策略失败') : null)
      setObservations(oRes.observations)
      setGrowth(gRes.live)
      setSkills(sRes.skills)
      setKnowledgeDocs(kRes.documents)
      setOutcomes(outRes.outcomes)
      if (ccRes) setCoreCard(ccRes)
      setAudit(aRes)
      setAuditError(aRes ? null : auditFailure ? errorMessage(auditFailure, '规则审计不可用') : null)
      setLoadedOnce(true)
    } catch (error: unknown) {
      // A read that is no longer the newest one must not decide that the page has loaded either.
      if (seq !== loadSeqRef.current) return
      setLoadedOnce(true)
      throw error
    }
  }, [])

  useEffect(() => {
    loadAll().catch(() => setLoadedOnce(true))
  }, [refreshToken, loadAll])

  const reload = useCallback(async () => {
    await loadAll()
    onGlobalRefresh()
  }, [loadAll, onGlobalRefresh])

  const actionRequiredCount =
    observations.filter(
      (o) =>
        o.status === 'observing' &&
        (o.severity_grade === 'red_silent' || o.occurrence_count >= 3)
    ).length + dissents.filter((d) => d.status === 'open').length

  const statusCounts = useMemo(() => {
    const counts: Record<string, number> = { all: rules.length }
    for (const r of rules) {
      counts[r.status] = (counts[r.status] || 0) + 1
    }
    return counts
  }, [rules])

  // Hide empty secondary status chips so users never click into dead ends
  const visibleStatusFilters = useMemo(
    () =>
      RULE_STATUS_ORDER.filter(
        (k) =>
          k === 'all' ||
          k === filter ||
          k === 'verified_active' ||
          k === 'unverified_active' ||
          (statusCounts[k] || 0) > 0
      ),
    [filter, statusCounts]
  )

  const filteredRules = filter === 'all' ? rules : rules.filter((r) => r.status === filter)

  /** The audit's verdict on each rule, by rule id; absent until the audit has loaded. */
  const auditById = useMemo(() => {
    const out: Record<string, RuleAuditItem> = {}
    for (const item of audit?.items ?? []) out[item.rule_id] = item
    return out
  }, [audit])

  // Both counts mean the same thing to the backend (`verified_active` + `unverified_active`);
  // the audit is the one that also knows the cap.
  const activeRules = audit?.active_rules ?? growth?.active_rule_count ?? 0
  const maxActive = audit?.max_active_rules ?? 0
  const overCap = audit?.over_cap ?? false
  const fill = maxActive > 0 ? Math.min(100, (activeRules / maxActive) * 100) : 0
  const auditDetailCount =
    (audit?.merge_candidates.length ?? 0) +
    (audit?.demote_to_card_candidates.length ?? 0) +
    (audit?.graduate_to_code_candidates.length ?? 0)
  const overridden = useMemo(
    () => Object.values(policies ?? {}).filter((item) => item._has_ui_override).length,
    [policies]
  )

  return (
    <div className="mx-auto max-w-[var(--page-max-wide)] space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3 pb-4 border-b border-line">
        <div>
          <h1 className="text-[24px] font-semibold leading-[1.3] text-ink">规则与进化</h1>
          <p className="text-[13.5px] text-ink-3 mt-1">
            管理避坑规则、错题与分歧、Skill 使用效果与笔记保鲜、完工验收记录及 AI 执行规矩。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setShowCoreCard(true)}
            className="pressable inline-flex items-center gap-1.5 h-8 px-3 rounded-[var(--radius-control)] border border-line bg-surface text-[12.5px] text-ink-2 hover:border-line-strong hover:text-ink"
          >
            <Layers className="w-3.5 h-3.5 text-accent" />
            <span>随身速查卡{coreCard ? ` (${coreCard.lines}/200)` : ''}</span>
          </button>
          {tab === 'rules' && (
            <button
              type="button"
              onClick={() => setShowCreate((v) => !v)}
              aria-expanded={showCreate}
              className={`pressable inline-flex items-center gap-1.5 h-8 px-3.5 rounded-[var(--radius-control)] text-[12.5px] font-medium ${
                showCreate
                  ? 'border border-accent/45 bg-accent-soft text-accent-ink'
                  : 'bg-accent text-accent-contrast hover:bg-accent-ink'
              }`}
            >
              <Plus
                className={`w-3.5 h-3.5 transition-transform duration-200 ease-[var(--ease-out-quint)] ${
                  showCreate ? 'rotate-45' : ''
                }`}
              />
              <span>{showCreate ? '收起表单' : '新增规则'}</span>
            </button>
          )}
        </div>
      </header>

      {/* Compact 3-metric growth health bar */}
      {growth ? (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-[12.5px]">
          <button
            type="button"
            onClick={() => setTab('clues')}
            className="card-interactive px-4 py-3 flex items-center justify-between gap-2 text-left"
          >
            <div>
              <div className="text-[11.5px] text-ink-4">错题观察池</div>
              <div className="mt-0.5 text-[15px] font-semibold text-ink num flex items-center gap-2 flex-wrap">
                <span>
                  <AnimatedNumber value={growth.observing_pool_count} /> 条待观察
                </span>
                {growth.red_count > 0 && (
                  <span className="inline-flex items-center gap-1 text-[12px] text-hot font-medium">
                    <span className="size-1.5 rounded-full bg-hot" />
                    {growth.red_count} 条漏检
                  </span>
                )}
              </div>
            </div>
            <span className="text-[11.5px] text-ink-4 shrink-0 whitespace-nowrap">
              {growth.sample_sufficient
                ? `自查拦截 ${Math.round(growth.self_catch_rate * 100)}%`
                : '样本 < 5 条'}
            </span>
          </button>

          <button
            type="button"
            onClick={() => setTab('rules')}
            className="card-interactive px-4 py-3 flex items-center justify-between gap-2 text-left"
          >
            <div>
              <div className="text-[11.5px] text-ink-4">规则健康度</div>
              <div
                className={`mt-0.5 text-[15px] font-semibold num ${
                  overCap ? 'text-hot' : 'text-ink'
                }`}
              >
                <AnimatedNumber value={activeRules} />
                {maxActive > 0 && (
                  <span className="text-[12px] text-ink-4 font-normal"> / {maxActive}</span>
                )}{' '}
                条生效
                <span className="ml-2 text-[12px] text-ink-4 font-normal">
                  · {growth.dormant_rule_count} 条休眠
                </span>
              </div>
            </div>
            <span
              className={`text-[11.5px] shrink-0 whitespace-nowrap ${
                overCap ? 'text-hot font-medium' : 'text-ink-4'
              }`}
            >
              {overCap ? `超出上限 ${activeRules - maxActive} 条` : '60天零命中停放'}
            </span>
          </button>

          <button
            type="button"
            onClick={() => setTab(growth.open_dissent_count > 0 ? 'clues' : 'assets')}
            className="card-interactive px-4 py-3 flex items-center justify-between gap-2 text-left"
          >
            <div>
              <div className="text-[11.5px] text-ink-4">分歧与笔记保鲜</div>
              <div className="mt-0.5 text-[15px] font-semibold text-ink num">
                <AnimatedNumber value={growth.open_dissent_count} /> 条分歧
                <span className="ml-2 text-[12px] text-ink-4 font-normal">
                  · {growth.expired_card_count} 篇待复核
                </span>
              </div>
            </div>
            <span className="text-[11.5px] text-ink-4 shrink-0 whitespace-nowrap">
              反例保留不覆盖
            </span>
          </button>
        </div>
      ) : !loadedOnce ? (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3" aria-busy="true">
          {[0, 1, 2].map((i) => (
            <div key={i} className="card px-4 py-3.5">
              <div className="skeleton-block h-10 w-full" />
            </div>
          ))}
        </div>
      ) : null}

      {/* Main 5 governance tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <PillTabs
          items={[
            { key: 'rules', label: '避坑规则', count: rules.length },
            { key: 'clues', label: '错题与分歧', count: actionRequiredCount },
            {
              key: 'assets',
              label: 'Skill 与保鲜',
              count: skills.length + knowledgeDocs.filter((d) => d.is_expired).length,
            },
            { key: 'outcomes', label: '完工验收', count: outcomes.length },
            {
              key: 'guidelines',
              label: '执行规矩',
              // Every policy in force, not only the locally overridden ones: with no
              // local override the old count read 0 and made an intact tab look empty.
              count: policies ? Object.keys(policies).length : undefined,
            },
          ]}
          active={tab}
          onChange={(k) => setTab(k as RulesTabKey)}
        />

        {tab === 'rules' && rules.length > 0 && (
          <div className="flex flex-wrap gap-1.5 text-[12px]">
            {visibleStatusFilters.map((k) => {
              const label =
                k === 'all' ? '全部' : dictLabel(dicts, 'rule_status', k, RULE_STATUS_LABELS[k] || k)
              const count = statusCounts[k] || 0
              const active = filter === k
              return (
                <button
                  key={k}
                  type="button"
                  onClick={() => setFilter(k)}
                  className={`pressable inline-flex items-center gap-1 px-2.5 py-1 rounded-full ${
                    active
                      ? 'bg-accent-soft text-accent-ink font-semibold'
                      : 'text-ink-4 hover:text-ink hover:bg-bg-sunk'
                  }`}
                >
                  <span>{label}</span>
                  <span className="num text-[11.5px] text-ink-4">{count}</span>
                </button>
              )
            })}
          </div>
        )}
      </div>

      {/* Keep Rules and Policy drafts alive across tab switches */}
      <div className={tab === 'rules' ? 'animate-tab-enter space-y-4' : 'hidden'}>
        {/* The slot bar: how many of the allowed active rules are in use, and what the read-only audit would change. */}
        <div className="card px-4 py-3 text-[12.5px]">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <span className="shrink-0 text-ink-3">活跃规则</span>
            <span className="num shrink-0 text-[15px] font-semibold text-ink">
              {audit ? activeRules : '—'}
              <span className="text-[12.5px] font-normal text-ink-4">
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
              className="h-1.5 w-full max-w-[14rem] shrink-0 overflow-hidden rounded-full bg-bg-muted"
            >
              <div
                className={`h-full rounded-full transition-[width] duration-[220ms] ease-[var(--ease-out-quint)] motion-reduce:transition-none ${
                  overCap ? 'bg-hot' : fill >= 100 ? 'bg-amber' : 'bg-accent'
                }`}
                style={{ width: `${fill}%` }}
              />
            </div>
            <span className={`min-w-0 ${overCap ? 'font-medium text-hot' : 'text-ink-4'}`}>
              {!audit
                ? auditError ?? '正在读取审计…'
                : overCap
                  ? `超出上限 ${activeRules - maxActive} 条，请按下面的审计建议停放或合并`
                  : `还可新增 ${Math.max(0, maxActive - activeRules)} 条`}
            </span>
            <div className="ml-auto flex flex-wrap items-center gap-1.5">
              {audit &&
                AUDIT_ORDER.filter((action) => audit.counts[action] > 0).map((action) => (
                  <span
                    key={action}
                    className={`chip ${action === 'keep' ? 'text-ink-3' : 'border-amber/40 text-amber-ink'}`}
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
                  className="pressable inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-ink-3 hover:bg-bg-sunk hover:text-ink"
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
              <p className="text-ink-4">
                生成于 {audit?.generated_at.slice(0, 19).replace('T', ' ')} · 只读评估，不改动任何规则
              </p>
              {audit?.merge_candidates.map((pair) => (
                <div
                  key={`${pair.rule_a}-${pair.rule_b}`}
                  className="flex flex-wrap items-center gap-2 text-ink-2"
                >
                  <span className="chip shrink-0 text-accent-ink">合并</span>
                  <span className="min-w-0 break-words">
                    {pair.title_a} ↔ {pair.title_b}
                  </span>
                  <span className="num shrink-0 text-ink-4">触发词重叠 {pair.trigger_overlap}</span>
                </div>
              ))}
              {audit?.demote_to_card_candidates.map((item) => (
                <div key={item.rule_id} className="flex flex-wrap items-center gap-2 text-ink-2">
                  <span className="chip shrink-0">降级为项目卡</span>
                  <span className="min-w-0 break-words">{item.title}</span>
                  <span className="min-w-0 break-words text-ink-4">{item.reason}</span>
                </div>
              ))}
              {audit?.graduate_to_code_candidates.map((item) => (
                <div key={item.rule_id} className="flex flex-wrap items-center gap-2 text-ink-2">
                  <span className="chip shrink-0 text-accent-ink">毕业进代码</span>
                  <span className="min-w-0 break-words">{item.title}</span>
                  <span className="min-w-0 break-words text-ink-4">
                    {item.suggested_mechanism} · {item.reason}
                  </span>
                </div>
              ))}
            </div>
          </Collapse>
        </div>

        <RulesListTab
          rules={filteredRules}
          dissentsByRule={dissentsByRule}
          auditById={auditById}
          showCreate={showCreate}
          onCloseCreate={() => setShowCreate(false)}
          onChanged={reload}
          onResetStatusFilter={filter !== 'all' ? () => setFilter('all') : undefined}
        />
      </div>

      {tab === 'clues' && (
        <div key="clues-tab" className="animate-tab-enter">
          <CluesObservationsTab
            observations={observations}
            dissents={dissents}
            retros={retros}
            initialSubView={intent?.cluesSub}
            intentNonce={intent?.nonce}
            onChanged={reload}
          />
        </div>
      )}

      {tab === 'assets' && (
        <div key="assets-tab" className="animate-tab-enter">
          <AssetsFreshnessTab
            skills={skills}
            knowledgeDocs={knowledgeDocs}
            initialDocFilter={intent?.assetsDocFilter}
            initialSkillFilter={intent?.assetsSkillFilter}
            intentNonce={intent?.nonce}
            onChanged={reload}
          />
        </div>
      )}

      {tab === 'outcomes' && (
        <div key="outcomes-tab" className="animate-tab-enter">
          <OutcomesLedgerTab outcomes={outcomes} />
        </div>
      )}

      <div className={tab === 'guidelines' ? 'animate-tab-enter' : 'hidden'}>
        {/* A fixed height on desktop so both panes scroll inside the card; on small screens the card grows with its stacked panes. */}
        <div className="card p-4 md:h-[min(76vh,720px)] md:min-h-[520px]">
          <PolicyYamlTab
            policies={policies}
            error={policiesError}
            overrideCount={overridden}
            onRetry={loadAll}
            onPolicySaved={(policy: PolicyItem) =>
              setPolicies((prev) =>
                policy.policy_id && prev ? { ...prev, [policy.policy_id]: policy } : prev
              )
            }
          />
        </div>
      </div>

      <CoreCardModal
        open={showCoreCard}
        card={coreCard}
        onClose={() => setShowCoreCard(false)}
        onRebuilt={(updated) => {
          setCoreCard(updated)
          toast.push('已重建 AI 随身速查卡（FLYWHEEL-CORE.md）')
        }}
      />
    </div>
  )
}
