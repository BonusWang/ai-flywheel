import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, Layers, Loader2, Plus } from 'lucide-react'
import type { RouteIntent } from '../App'
import { api } from '../api'
import { PillTabs } from '../components/PageLayout'
import { AssetsFreshnessTab } from '../components/rules/AssetsFreshnessTab'
import { CluesObservationsTab } from '../components/rules/CluesObservationsTab'
import type { SubViewKey } from '../components/rules/cluesUtils'
import { CoreCardModal } from '../components/rules/CoreCardModal'
import { OutcomesLedgerTab } from '../components/rules/OutcomesLedgerTab'
import { PolicyYamlTab } from '../components/rules/PolicyYamlTab'
import { RulesListTab } from '../components/rules/RulesListTab'
import { useToast } from '../components/ui/Toast'
import { errorMessage } from '../lib/errors'
import { RULE_AUDIT_ACTION_LABELS, RULE_STATUS_LABELS } from '../lib/labels'
import type {
  CoreCardPayload,
  DissentRecord,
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

type GovTab = 'rules' | 'assets' | 'policies'
type AssetsView = 'assets' | 'ledger'
/** The rule list itself, or one of the clue sub-views under it. */
type RulesView = 'rules' | SubViewKey

const TABS: ReadonlyArray<{ key: GovTab; label: string }> = [
  { key: 'rules', label: '规则与错题' },
  { key: 'assets', label: '知识与 Skill 资产' },
  { key: 'policies', label: '策略 YAML' },
]

const RULE_VIEWS: ReadonlyArray<{ key: RulesView; label: string }> = [
  { key: 'rules', label: '规则列表' },
  { key: 'observations', label: '观察池' },
  { key: 'dissents', label: '分歧' },
  { key: 'retros', label: '异常线索' },
]

const AUDIT_ORDER: ReadonlyArray<RuleAuditItem['action']> = [
  'merge',
  'demote_to_card',
  'suggest_park',
  'graduate_to_code',
  'keep',
]

/** Old links still name the five earlier tabs; they land on the tab that holds their content now. */
const tabOf = (value: string | undefined): GovTab =>
  value === 'assets' || value === 'outcomes'
    ? 'assets'
    : value === 'policies' || value === 'guidelines'
      ? 'policies'
      : 'rules'

interface Props {
  refreshToken: number
  onGlobalRefresh: () => void
  intent?: RouteIntent
}

/**
 * The Governance space: three flat tabs, each read when it is first opened and kept
 * mounted afterwards. The rules tab asks for the rules and the read-only audit; the
 * asset tab for Skills and knowledge documents (the evidence ledger only when it is
 * opened); the policy tab for the three policies. The clue sub-views read on demand.
 */
export const RulesRetroPage: React.FC<Props> = ({ refreshToken, onGlobalRefresh, intent }) => {
  const toast = useToast()
  const [tab, setTab] = useState<GovTab>(() => tabOf(intent?.rulesTab))
  const [visited, setVisited] = useState<Record<GovTab, boolean>>(() => ({
    rules: tabOf(intent?.rulesTab) === 'rules',
    assets: tabOf(intent?.rulesTab) === 'assets',
    policies: tabOf(intent?.rulesTab) === 'policies',
  }))
  const [rulesView, setRulesView] = useState<RulesView>(() =>
    intent?.rulesTab === 'clues' ? intent.cluesSub || 'action' : 'rules'
  )
  const [assetsView, setAssetsView] = useState<AssetsView>(() =>
    intent?.rulesTab === 'outcomes' ? 'ledger' : 'assets'
  )

  const [rules, setRules] = useState<RuleRecord[]>([])
  const [dissentsByRule, setDissentsByRule] = useState<Record<string, DissentRecord[]>>({})
  const [audit, setAudit] = useState<RuleAuditReport | null>(null)
  const [auditOpen, setAuditOpen] = useState(false)
  const [rulesError, setRulesError] = useState<string | null>(null)
  const [auditError, setAuditError] = useState<string | null>(null)
  const [filter, setFilter] = useState<string>('all')
  const [showCreate, setShowCreate] = useState(false)

  const [observations, setObservations] = useState<MistakeObservation[]>([])
  const [dissents, setDissents] = useState<DissentRecord[]>([])
  const [retros, setRetros] = useState<RetroItem[]>([])
  const [cluesLoaded, setCluesLoaded] = useState(false)
  const [cluesError, setCluesError] = useState<string | null>(null)

  const [skills, setSkills] = useState<SkillAssetRecord[]>([])
  const [knowledgeDocs, setKnowledgeDocs] = useState<KnowledgeDocSummary[]>([])
  const [assetsError, setAssetsError] = useState<string | null>(null)
  const [outcomes, setOutcomes] = useState<OutcomeRecord[]>([])
  const [outcomesLoaded, setOutcomesLoaded] = useState(false)
  const [outcomesError, setOutcomesError] = useState<string | null>(null)

  const [policies, setPolicies] = useState<PolicySet | null>(null)
  const [policiesError, setPoliciesError] = useState<string | null>(null)
  const [coreCard, setCoreCard] = useState<CoreCardPayload | null>(null)
  const [showCoreCard, setShowCoreCard] = useState(false)

  const openTab = useCallback((next: GovTab) => {
    setTab(next)
    setVisited((prev) => (prev[next] ? prev : { ...prev, [next]: true }))
  }, [])

  // Apply explicit deep-link navigation intents.
  useEffect(() => {
    if (!intent?.nonce) return
    if (intent.rulesTab) openTab(tabOf(intent.rulesTab))
    if (intent.rulesTab === 'clues' || intent.cluesSub) {
      setRulesView(intent.rulesTab === 'clues' ? intent.cluesSub || 'action' : 'rules')
    }
    if (intent.rulesTab === 'outcomes') setAssetsView('ledger')
  }, [intent?.nonce, intent?.rulesTab, intent?.cluesSub, openTab])

  /**
   * Every read is stamped and only the newest one of its kind may write to the page: a
   * slower response that was issued earlier is dropped instead of overwriting what a later
   * read — or a write — has already established.
   */
  const stamps = useRef<Record<string, number>>({})
  const read = useCallback(
    async <T,>(kind: string, work: () => Promise<T>, apply: (value: T) => void, fail: (error: unknown) => void) => {
      const stamp = (stamps.current[kind] = (stamps.current[kind] ?? 0) + 1)
      try {
        const value = await work()
        if (stamp === stamps.current[kind]) apply(value)
      } catch (error: unknown) {
        if (stamp === stamps.current[kind]) fail(error)
      }
    },
    []
  )

  const loadRules = useCallback(
    () =>
      Promise.all([
        read(
          'rules',
          api.listRules,
          (res) => {
            setRules(res.rules)
            setDissentsByRule(res.dissents_by_rule ?? {})
            setRulesError(null)
          },
          (e: unknown) => setRulesError(errorMessage(e, '加载规则失败'))
        ),
        read(
          'audit',
          api.auditRules,
          (res) => {
            setAudit(res)
            setAuditError(null)
          },
          (e: unknown) => setAuditError(errorMessage(e, '规则审计不可用'))
        ),
      ]),
    [read]
  )

  const loadClues = useCallback(async () => {
    // Any of the three reads failing leaves the clue views short, so the page says so.
    let failed = false
    const fail = (e: unknown) => {
      failed = true
      setCluesError(errorMessage(e, '加载错题与分歧失败'))
    }
    await Promise.all([
      read('observations', api.listObservations, (res) => setObservations(res.observations ?? []), fail),
      read('dissents', () => api.listDissents(), (res) => setDissents(res.dissents ?? []), fail),
      read('retro', api.listRetro, (res) => setRetros(res.items ?? []), fail),
    ])
    if (!failed) setCluesError(null)
    setCluesLoaded(true)
  }, [read])

  const loadAssets = useCallback(
    () =>
      Promise.all([
        read(
          'skills',
          api.listSkills,
          (res) => setSkills(res.skills),
          (e: unknown) => setAssetsError(errorMessage(e, '加载 Skill 资产失败'))
        ),
        read(
          'knowledge',
          api.listKnowledge,
          (res) => setKnowledgeDocs(res.documents),
          (e: unknown) => setAssetsError(errorMessage(e, '加载知识笔记失败'))
        ),
      ]),
    [read]
  )

  const loadOutcomes = useCallback(
    () =>
      read(
        'outcomes',
        () => api.listOutcomes(),
        (res) => {
          setOutcomes(res.outcomes)
          setOutcomesError(null)
          setOutcomesLoaded(true)
        },
        (e: unknown) => setOutcomesError(errorMessage(e, '加载实证台账失败'))
      ),
    [read]
  )

  const loadPolicies = useCallback(
    () =>
      read(
        'policies',
        api.listPolicies,
        (res) => {
          setPolicies(res.policies)
          setPoliciesError(null)
        },
        (e: unknown) => setPoliciesError(errorMessage(e, '加载策略失败'))
      ),
    [read]
  )

  const cluesWanted = visited.rules && rulesView !== 'rules'
  const outcomesWanted = visited.assets && assetsView === 'ledger'

  // Each tab is read when it is first opened — only that tab, not the ones already open.
  useEffect(() => {
    if (visited.rules) loadRules()
  }, [visited.rules, loadRules])
  useEffect(() => {
    if (visited.assets) loadAssets()
  }, [visited.assets, loadAssets])
  useEffect(() => {
    if (visited.policies) loadPolicies()
  }, [visited.policies, loadPolicies])

  // Every later refresh re-reads the open tabs, and what their sub-views had already read.
  const lastRefresh = useRef(refreshToken)
  useEffect(() => {
    if (lastRefresh.current === refreshToken) return
    lastRefresh.current = refreshToken
    if (visited.rules) loadRules()
    if (visited.assets) loadAssets()
    if (visited.policies) loadPolicies()
    if (visited.assets && outcomesLoaded) loadOutcomes()
    if (visited.rules && cluesLoaded) loadClues()
  }, [
    refreshToken,
    visited.rules,
    visited.assets,
    visited.policies,
    cluesLoaded,
    outcomesLoaded,
    loadRules,
    loadAssets,
    loadPolicies,
    loadClues,
    loadOutcomes,
  ])

  useEffect(() => {
    if (cluesWanted) loadClues()
  }, [cluesWanted, loadClues])

  useEffect(() => {
    if (outcomesWanted) loadOutcomes()
  }, [outcomesWanted, loadOutcomes])

  const reload = useCallback(async () => {
    await Promise.all([
      visited.rules ? loadRules() : null,
      visited.assets ? loadAssets() : null,
      visited.policies ? loadPolicies() : null,
    ])
    onGlobalRefresh()
  }, [visited.rules, visited.assets, visited.policies, loadRules, loadAssets, loadPolicies, onGlobalRefresh])

  /** The core card is read when its modal is first opened; rebuilding is the only write. */
  const openCoreCard = async () => {
    setShowCoreCard(true)
    if (coreCard) return
    try {
      setCoreCard(await api.coreCard())
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '加载随身速查卡失败') })
    }
  }

  const auditById = useMemo(() => {
    const out: Record<string, RuleAuditItem> = {}
    for (const item of audit?.items ?? []) out[item.rule_id] = item
    return out
  }, [audit])

  const statusCounts = useMemo(() => {
    const counts: Record<string, number> = { all: rules.length }
    for (const r of rules) counts[r.status] = (counts[r.status] || 0) + 1
    return counts
  }, [rules])

  // Hide empty secondary status chips so nobody clicks into a dead end.
  const visibleStatusFilters = useMemo(
    () =>
      Object.keys(RULE_STATUS_LABELS).filter(
        (k) => k === filter || k === 'verified_active' || k === 'unverified_active' || (statusCounts[k] || 0) > 0
      ),
    [filter, statusCounts]
  )

  const filteredRules = filter === 'all' ? rules : rules.filter((r) => r.status === filter)
  const activeRules = audit?.active_rules ?? 0
  const maxActive = audit?.max_active_rules ?? 0
  const fill = maxActive > 0 ? Math.min(100, (activeRules / maxActive) * 100) : 0
  const auditDetailCount =
    (audit?.merge_candidates.length ?? 0) +
    (audit?.demote_to_card_candidates.length ?? 0) +
    (audit?.graduate_to_code_candidates.length ?? 0)
  const overridden = Object.values(policies ?? {}).filter((item) => item._has_ui_override).length

  return (
    <div className="space-y-3">
      <header className="flex h-9 items-center gap-3 border-b border-line">
        <h1 className="text-[15px] font-semibold text-ink">Governance</h1>
        <span className="text-[12px] text-ink-4">规则、错题与分歧、知识资产、执行策略</span>
        <div className="ml-auto flex items-center gap-2">
          <button type="button" onClick={openCoreCard} className="btn-secondary">
            <Layers className="size-3.5 text-accent" />
            <span>随身速查卡{coreCard ? ` (${coreCard.lines}/200)` : ''}</span>
          </button>
          {tab === 'rules' && rulesView === 'rules' && (
            <button
              type="button"
              onClick={() => setShowCreate((v) => !v)}
              aria-expanded={showCreate}
              className={`btn-secondary ${showCreate ? 'border-accent/45 bg-accent-soft text-accent-ink' : ''}`}
            >
              <Plus
                className={`size-3.5 transition-transform duration-[160ms] ease-[var(--ease-out-quint)] ${
                  showCreate ? 'rotate-45' : ''
                }`}
              />
              <span>{showCreate ? '收起表单' : '新增规则'}</span>
            </button>
          )}
        </div>
      </header>

      <div className="flex h-9 items-center gap-3 border-b border-line">
        <PillTabs
          items={TABS.map((item) => ({
            key: item.key,
            label: item.label,
            count:
              item.key === 'rules'
                ? rules.length
                : item.key === 'assets'
                  ? skills.length
                  : policies
                    ? overridden
                    : undefined,
          }))}
          active={tab}
          onChange={openTab}
        />
        {tab === 'rules' && (
          <>
            <PillTabs items={RULE_VIEWS.map((item) => ({ key: item.key, label: item.label }))} active={rulesView} onChange={setRulesView} />
            {rulesView === 'rules' && rules.length > 0 && (
              <div className="ml-auto flex items-center gap-1 text-[12px]">
                {(['all', ...visibleStatusFilters] as string[]).map((k) => {
                  const label = k === 'all' ? '全部' : RULE_STATUS_LABELS[k]
                  const active = filter === k
                  return (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setFilter(k)}
                      aria-pressed={active}
                      className={`pressable inline-flex h-6 items-center gap-1 rounded-[var(--radius-mark)] px-2 ${
                        active ? 'bg-accent-soft font-semibold text-accent-ink' : 'text-ink-4 hover:bg-bg-sunk hover:text-ink'
                      }`}
                    >
                      <span>{label}</span>
                      <span className="num text-[11px] text-ink-4">{statusCounts[k] || 0}</span>
                    </button>
                  )
                })}
              </div>
            )}
          </>
        )}
        {tab === 'assets' && (
          <PillTabs
            items={[
              { key: 'assets', label: '资产与保鲜', count: skills.length },
              { key: 'ledger', label: '实证台账', count: outcomesLoaded ? outcomes.length : undefined },
            ]}
            active={assetsView}
            onChange={setAssetsView}
          />
        )}
      </div>

      {/* ---- Tab 1: rules and mistakes ---- */}
      {visited.rules && (
        <div className={tab === 'rules' ? 'space-y-3' : 'hidden'}>
          {rulesView === 'rules' ? (
            <>
              {/* The slot bar: how many of the allowed active rules are in use. */}
              <div className="card flex h-10 items-center gap-3 px-3 text-[12px]">
                <span className="shrink-0 text-ink-3">活跃规则</span>
                <span className="num shrink-0 text-[14px] font-semibold text-ink">
                  {audit ? activeRules : '—'}
                  <span className="text-[12px] font-normal text-ink-4"> / {audit ? maxActive : '—'}</span>
                </span>
                <div
                  role="progressbar"
                  aria-label="活跃规则名额"
                  aria-valuemin={0}
                  aria-valuemax={maxActive}
                  aria-valuenow={activeRules}
                  className="h-1.5 w-56 shrink-0 rounded-[var(--radius-mark)] bg-bg-muted"
                >
                  <div
                    className={`h-full rounded-[var(--radius-mark)] transition-[width] duration-[220ms] ease-[var(--ease-out-quint)] motion-reduce:transition-none ${
                      audit?.over_cap ? 'bg-hot' : fill >= 100 ? 'bg-amber' : 'bg-accent'
                    }`}
                    style={{ width: `${fill}%` }}
                  />
                </div>
                <span className={`shrink-0 ${audit?.over_cap ? 'font-medium text-hot' : 'text-ink-4'}`}>
                  {!audit
                    ? auditError ?? '正在读取审计…'
                    : audit.over_cap
                      ? `超出上限 ${activeRules - maxActive} 条，请按下面的审计建议停放或合并`
                      : `还可新增 ${Math.max(0, maxActive - activeRules)} 条`}
                </span>
                <div className="ml-auto flex items-center gap-1.5">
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
                  {auditDetailCount > 0 && (
                    <button
                      type="button"
                      aria-expanded={auditOpen}
                      onClick={() => setAuditOpen((v) => !v)}
                      className="pressable inline-flex h-6 items-center gap-1 rounded-[var(--radius-mark)] px-2 text-ink-3 hover:bg-bg-sunk hover:text-ink"
                    >
                      审计明细
                      <ChevronDown className={`size-3.5 ${auditOpen ? 'rotate-180' : ''}`} />
                    </button>
                  )}
                </div>
              </div>

              {/* What the read-only audit would change; it writes nothing by itself. */}
              {auditOpen && audit && (
                <div className="card space-y-1.5 p-3 text-[12px]">
                  <span className="text-ink-4">生成于 {audit.generated_at.slice(0, 19).replace('T', ' ')} · 只读评估，不改动任何规则</span>
                  {audit.merge_candidates.map((pair) => (
                    <div key={`${pair.rule_a}-${pair.rule_b}`} className="flex items-center gap-2 text-ink-2">
                      <span className="chip shrink-0 text-accent-ink">合并</span>
                      <span className="min-w-0 truncate">
                        {pair.title_a} ↔ {pair.title_b}
                      </span>
                      <span className="num shrink-0 text-ink-4">触发词重叠 {pair.trigger_overlap}</span>
                    </div>
                  ))}
                  {audit.demote_to_card_candidates.map((item) => (
                    <div key={item.rule_id} className="flex items-center gap-2 text-ink-2">
                      <span className="chip shrink-0">降级为项目卡</span>
                      <span className="min-w-0 truncate">{item.title}</span>
                      <span className="min-w-0 truncate text-ink-4">{item.reason}</span>
                    </div>
                  ))}
                  {audit.graduate_to_code_candidates.map((item) => (
                    <div key={item.rule_id} className="flex items-center gap-2 text-ink-2">
                      <span className="chip shrink-0 text-accent-ink">毕业进代码</span>
                      <span className="min-w-0 truncate">{item.title}</span>
                      <span className="min-w-0 truncate text-ink-4">
                        {item.suggested_mechanism} · {item.reason}
                      </span>
                    </div>
                  ))}
                </div>
              )}

              {rulesError && (
                <div className="animate-shake rounded-[var(--radius-mark)] border border-hot/30 bg-hot-soft px-3 py-2 text-[12.5px] text-hot">
                  {rulesError}
                </div>
              )}

              <RulesListTab
                rules={filteredRules}
                dissentsByRule={dissentsByRule}
                auditById={auditById}
                showCreate={showCreate}
                onCloseCreate={() => setShowCreate(false)}
                onChanged={reload}
                onResetStatusFilter={filter !== 'all' ? () => setFilter('all') : undefined}
              />
            </>
          ) : (
            <>
              {cluesError && (
                <div className="animate-shake rounded-[var(--radius-mark)] border border-hot/30 bg-hot-soft px-3 py-2 text-[12.5px] text-hot">
                  {cluesError}
                </div>
              )}
              {cluesLoaded ? (
                <CluesObservationsTab
                  key={rulesView}
                  observations={observations}
                  dissents={dissents}
                  retros={retros}
                  initialSubView={rulesView}
                  intentNonce={intent?.nonce}
                  onChanged={reload}
                />
              ) : (
                <div className="flex h-24 items-center justify-center gap-2 text-[12.5px] text-ink-3" aria-busy="true">
                  {!cluesError && <Loader2 className="size-4 animate-spin" />}
                  {cluesError ? '错题与分歧没有加载出来' : '正在读取错题、分歧与异常线索…'}
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* ---- Tab 2: knowledge and Skill assets, and the evidence ledger ---- */}
      {visited.assets && (
        <div className={tab === 'assets' ? 'space-y-3' : 'hidden'}>
          {assetsError && (
            <div className="animate-shake rounded-[var(--radius-mark)] border border-hot/30 bg-hot-soft px-3 py-2 text-[12.5px] text-hot">
              {assetsError}
            </div>
          )}
          <div className={assetsView === 'assets' ? '' : 'hidden'}>
            <AssetsFreshnessTab
              skills={skills}
              knowledgeDocs={knowledgeDocs}
              initialDocFilter={intent?.assetsDocFilter}
              initialSkillFilter={intent?.assetsSkillFilter}
              intentNonce={intent?.nonce}
              onChanged={reload}
            />
          </div>
          {assetsView === 'ledger' &&
            (outcomesLoaded ? (
              <OutcomesLedgerTab outcomes={outcomes} />
            ) : (
              <div className="flex h-24 items-center justify-center gap-2 text-[12.5px] text-ink-3" aria-busy="true">
                {!outcomesError && <Loader2 className="size-4 animate-spin" />}
                {outcomesError ?? '正在读取实证台账…'}
              </div>
            ))}
        </div>
      )}

      {/* ---- Tab 3: the three policies as one layer of YAML ---- */}
      {visited.policies && (
        <div className={tab === 'policies' ? 'h-[calc(100vh-120px)]' : 'hidden'}>
          <PolicyYamlTab
            policies={policies}
            error={policiesError}
            onRetry={loadPolicies}
            onPolicySaved={(policy: PolicyItem) =>
              setPolicies((prev) =>
                policy.policy_id && prev ? { ...prev, [policy.policy_id]: policy } : prev
              )
            }
          />
        </div>
      )}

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
