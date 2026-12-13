import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Eye, Layers, Loader2, Plus, RotateCcw, Save } from 'lucide-react'
import type { RouteIntent } from '../App'
import { api } from '../api'
import { PillTabs } from '../components/PageLayout'
import { AssetsFreshnessTab } from '../components/rules/AssetsFreshnessTab'
import { CluesObservationsTab } from '../components/rules/CluesObservationsTab'
import { CoreCardModal } from '../components/rules/CoreCardModal'
import { OutcomesLedgerTab } from '../components/rules/OutcomesLedgerTab'
import { PolicyStudioTab, type PolicyStudioActions } from '../components/rules/PolicyStudioTab'
import { isWebOverridden, STUDIO_POLICY_IDS } from '../components/rules/policyStudioModel'
import { RulesListTab } from '../components/rules/RulesListTab'
import { AnimatedNumber } from '../components/ui/AnimatedNumber'
import { ConfirmButton } from '../components/ui/ConfirmButton'
import { useToast } from '../components/ui/Toast'
import { RULE_STATUS_LABELS } from '../lib/labels'
import type {
  CoreCardPayload,
  DissentRecord,
  GrowthMetricsLive,
  KnowledgeDocSummary,
  MistakeObservation,
  OutcomeRecord,
  PolicySet,
  RetroItem,
  RuleRecord,
  SkillAssetRecord,
} from '../types'

type RulesTabKey = 'rules' | 'clues' | 'assets' | 'outcomes' | 'guidelines'

/** The width at which the sidebar replaces the mobile top bar and bottom tabs. */
const DESKTOP_QUERY = '(min-width: 961px)'

const NO_DIRTY_POLICIES: { dirty: boolean; names: string[] } = { dirty: false, names: [] }

/** The page header's height on phones, where the sticky top bar hides anything that scrolls under it. */
const MOBILE_HEADER_HEIGHT = 56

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

export const RulesRetroPage: React.FC<Props> = ({
  refreshToken,
  onGlobalRefresh,
  intent,
}) => {
  const toast = useToast()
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
  const [policies, setPolicies] = useState<PolicySet>({})
  const [showCoreCard, setShowCoreCard] = useState(false)
  const [filter, setFilter] = useState<string>('all')
  const [showCreate, setShowCreate] = useState(false)
  const [policyDraft, setPolicyDraft] = useState<{ dirty: boolean; names: string[] }>(NO_DIRTY_POLICIES)
  const [policyBusy, setPolicyBusy] = useState(false)
  const [previewOpen, setPreviewOpen] = useState(false)
  const policyActionsRef = useRef<PolicyStudioActions | null>(null)
  const policyDirty = policyDraft.dirty
  const hasWebOverride = useMemo(
    () => STUDIO_POLICY_IDS.some((id) => isWebOverridden(policies[id])),
    [policies]
  )

  // The header's save button scrolls away with the header: remember when it is out of sight,
  // so a compact save bar can take its place at the bottom of the screen.
  const pageHeaderRef = useRef<HTMLElement>(null)
  const [headerAway, setHeaderAway] = useState(false)
  useEffect(() => {
    const header = pageHeaderRef.current
    if (!header || typeof IntersectionObserver === 'undefined') return
    let observer: IntersectionObserver | null = null
    const watch = () => {
      observer?.disconnect()
      observer = new IntersectionObserver(
        (entries) => {
          const entry = entries[entries.length - 1]
          if (entry) setHeaderAway(!entry.isIntersecting)
        },
        {
          threshold: 0,
          rootMargin: window.matchMedia(DESKTOP_QUERY).matches
            ? '0px'
            : `-${MOBILE_HEADER_HEIGHT}px 0px 0px 0px`,
        }
      )
      observer.observe(header)
    }
    watch()
    const desktop = window.matchMedia(DESKTOP_QUERY)
    desktop.addEventListener('change', watch)
    return () => {
      desktop.removeEventListener('change', watch)
      observer?.disconnect()
    }
  }, [])

  const handlePolicyDirty = useCallback(
    (dirty: boolean, names: string[]) => setPolicyDraft({ dirty, names }),
    []
  )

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
  const invalidateReads = useCallback(() => {
    loadSeqRef.current += 1
  }, [])

  const loadAll = useCallback(async () => {
    const seq = (loadSeqRef.current += 1)
    try {
      const [rRes, dRes, qRes, pRes, oRes, gRes, sRes, kRes, outRes, ccRes] = await Promise.all([
        api.listRules(),
        api.listDissents().catch(() => ({ dissents: [] })),
        api.listRetro(),
        api.listPolicies(),
        api.listObservations(),
        api.growthMetrics(),
        api.listSkills().catch(() => ({ skills: [], probed_count: 0 })),
        api.listKnowledge().catch(() => ({ sink_type: '', root: '', documents: [] })),
        api.listOutcomes().catch(() => ({ outcomes: [] })),
        api.coreCard().catch(() => null),
      ])
      if (seq !== loadSeqRef.current) return
      setRules(rRes.rules)
      setDissentsByRule(rRes.dissents_by_rule || {})
      setDissents(dRes.dissents || [])
      setRetros(qRes.items)
      setPolicies(pRes.policies)
      setObservations(oRes.observations)
      setGrowth(gRes.live)
      setSkills(sRes.skills)
      setKnowledgeDocs(kRes.documents)
      setOutcomes(outRes.outcomes)
      if (ccRes) setCoreCard(ccRes)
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

  return (
    <div className="mx-auto max-w-[var(--page-max-wide)] space-y-5">
      <header
        ref={pageHeaderRef}
        className="flex flex-wrap items-end justify-between gap-3 pb-4 border-b border-line"
      >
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
          {tab === 'guidelines' && (
            <>
              <button
                type="button"
                onClick={() => setPreviewOpen(true)}
                className="pressable inline-flex items-center gap-1.5 h-8 px-3 rounded-[var(--radius-control)] border border-line bg-surface text-[12.5px] text-ink-2 hover:border-line-strong hover:text-ink"
              >
                <Eye className="w-3.5 h-3.5 text-accent" />
                预览注入文本
              </button>
              <ConfirmButton
                label={
                  <span className="inline-flex items-center gap-1.5">
                    <RotateCcw className="w-3.5 h-3.5" />
                    恢复配置基线
                  </span>
                }
                confirmLabel={policyDirty ? '确认清除网页自定义并放弃未保存修改？' : '确认清除网页自定义？'}
                title={
                  !hasWebOverride
                    ? '当前没有网页自定义，已经在配置基线上'
                    : policyDirty
                      ? '清除存在网页自定义的策略覆盖，回到下层的配置基线；本页所有未保存的修改会一并放弃'
                      : '清除存在网页自定义的策略覆盖，回到下层的配置基线'
                }
                disabled={policyBusy || !hasWebOverride}
                onConfirm={() => policyActionsRef.current?.reset()}
                className="h-8 px-2.5 rounded-[var(--radius-control)] text-[12.5px] text-ink-3 hover:bg-bg-sunk hover:text-ink disabled:text-ink-4 disabled:hover:bg-transparent disabled:hover:text-ink-4"
                confirmClassName="h-8 px-3 rounded-[var(--radius-control)] border border-hot bg-hot text-hot-contrast text-[12.5px] font-semibold"
              />
              {/* Risk tiers: read-only and restorative on the left, the draft on the right of the hairline. */}
              <span aria-hidden="true" className="hidden sm:block w-px h-4 bg-line-strong" />
              {policyDirty && (
                <button
                  type="button"
                  disabled={policyBusy}
                  onClick={() => policyActionsRef.current?.discard()}
                  className="pressable h-8 px-3 rounded-[var(--radius-control)] border border-line bg-surface text-[12.5px] text-ink-3 hover:border-line-strong hover:text-ink"
                >
                  放弃修改
                </button>
              )}
              <button
                type="button"
                disabled={!policyDirty || policyBusy}
                onClick={() => policyActionsRef.current?.save()}
                title="只保存有改动的策略（Ctrl / ⌘ + S）"
                className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12.5px]"
              >
                {policyBusy ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Save className="w-3.5 h-3.5" />
                )}
                <span>{policyBusy ? '保存中…' : policyDirty ? '保存修改' : '已同步'}</span>
              </button>
            </>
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
              <div className="mt-0.5 text-[15px] font-semibold text-ink num">
                <AnimatedNumber value={growth.active_rule_count} /> 条生效
                <span className="ml-2 text-[12px] text-ink-4 font-normal">
                  · {growth.dormant_rule_count} 条休眠
                </span>
              </div>
            </div>
            <span className="text-[11.5px] text-ink-4 shrink-0 whitespace-nowrap">
              14天零命中休眠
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
            { key: 'guidelines', label: '执行规矩' },
          ]}
          active={tab}
          onChange={(k) => setTab(k as RulesTabKey)}
        />

        {tab === 'rules' && rules.length > 0 && (
          <div className="flex flex-wrap gap-1.5 text-[12px]">
            {visibleStatusFilters.map((k) => {
              const label = k === 'all' ? '全部' : RULE_STATUS_LABELS[k] || k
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
        <RulesListTab
          rules={filteredRules}
          dissentsByRule={dissentsByRule}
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
        <PolicyStudioTab
          policies={policies}
          onChanged={reload}
          onDirtyChange={handlePolicyDirty}
          onBusyChange={setPolicyBusy}
          invalidateReads={invalidateReads}
          actionsRef={policyActionsRef}
          previewOpen={previewOpen}
          onClosePreview={() => setPreviewOpen(false)}
        />
      </div>

      {/* Compact save bar: only while something is unsaved and the header's own buttons are out of view. */}
      {tab === 'guidelines' && policyDirty && headerAway && (
        <div
          role="region"
          aria-label="未保存的修改"
          className="fixed inset-x-3 bottom-[118px] z-40 animate-fade-up lg:inset-x-0 lg:bottom-6 lg:flex lg:justify-center lg:px-6"
        >
          <div className="mx-auto flex w-full flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-[var(--radius-card)] border border-line-strong bg-surface px-4 py-2.5 shadow-[var(--shadow-soft)] lg:w-auto lg:max-w-md">
            <span className="min-w-0 truncate text-xs font-medium text-amber-ink">
              未保存：{policyDraft.names.join('、')}
            </span>
            <div className="flex shrink-0 items-center gap-2">
              <button
                type="button"
                disabled={policyBusy}
                onClick={() => policyActionsRef.current?.discard()}
                className="pressable h-7 px-2.5 rounded-[var(--radius-control)] border border-line bg-surface text-[12px] text-ink-3 hover:border-line-strong hover:text-ink"
              >
                放弃
              </button>
              <button
                type="button"
                disabled={policyBusy}
                onClick={() => policyActionsRef.current?.save()}
                className="btn-primary-action h-7 px-3 rounded-[var(--radius-control)] text-[12px]"
              >
                {policyBusy ? '保存中…' : '保存修改'}
              </button>
            </div>
          </div>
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
