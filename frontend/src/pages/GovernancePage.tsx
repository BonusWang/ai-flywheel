import React, { useEffect, useMemo, useState } from 'react'
import { Layers, Plus } from 'lucide-react'
import type { RouteIntent } from '../App'
import { PageHeader, PageShell, UnderlineTabs, tabId, tabPanelId } from '../components/PageLayout'
import { AssetsFreshnessTab, countAssetAlerts } from '../components/rules/AssetsFreshnessTab'
import { CluesObservationsTab, countActionableClues } from '../components/rules/CluesObservationsTab'
import { CoreCardModal } from '../components/rules/CoreCardModal'
import { PolicyYamlTab } from '../components/rules/PolicyYamlTab'
import {
  EMPTY_CREATE_RULE_DRAFT,
  RulesListTab,
  type CreateRuleDraft,
} from '../components/rules/RulesListTab'
import { RulesSlotBar } from '../components/rules/RulesSlotBar'
import { useGovernanceData, type GovernanceTabKey } from '../components/rules/useGovernanceData'
import type { OverviewResponse, RuleAuditItem } from '../types'

interface Props {
  overview?: OverviewResponse | null
  refreshToken: number
  onGlobalRefresh: () => void
  intent?: RouteIntent
}

const GOV_TABS_ID = 'governance-tabs'

const TabSkeleton: React.FC = () => (
  <div className="wb-list p-4 space-y-2.5" aria-busy="true">
    <div className="skeleton-block h-10 w-full" />
    <div className="skeleton-block h-10 w-full" />
    <div className="skeleton-block h-10 w-full" />
  </div>
)

function resolveIntentTab(intent?: RouteIntent): GovernanceTabKey | null {
  if (intent?.rulesTab) return intent.rulesTab
  if (intent?.cluesSub) return 'action'
  if (intent?.assetsDocFilter || intent?.assetsSkillFilter) return 'assets'
  return null
}

export const GovernancePage: React.FC<Props> = ({
  overview,
  refreshToken,
  onGlobalRefresh,
  intent,
}) => {
  const [tab, setTab] = useState<GovernanceTabKey>(() => resolveIntentTab(intent) || 'rules')
  const [showCoreCard, setShowCoreCard] = useState(false)
  const [showCreate, setShowCreate] = useState(false)
  const [focusRuleRequest, setFocusRuleRequest] = useState<{
    ruleId: string
    nonce: number
  } | null>(null)
  // Kept at page level so a half-filled new-rule form survives a tab switch.
  const [ruleDraft, setRuleDraft] = useState<CreateRuleDraft>(EMPTY_CREATE_RULE_DRAFT)

  useEffect(() => {
    if (!intent?.nonce) return
    const next = resolveIntentTab(intent)
    if (next) setTab(next)
  }, [
    intent,
    intent?.nonce,
    intent?.rulesTab,
    intent?.cluesSub,
    intent?.assetsDocFilter,
    intent?.assetsSkillFilter,
  ])

  const gov = useGovernanceData({
    activeTab: tab,
    refreshToken,
    coreCardOpen: showCoreCard,
    onGlobalRefresh,
  })

  const auditById = useMemo(() => {
    const out: Record<string, RuleAuditItem> = {}
    for (const item of gov.audit?.items ?? []) out[item.rule_id] = item
    return out
  }, [gov.audit])

  const rulesTabCount = useMemo(() => {
    if (gov.audit?.active_rules !== undefined) return gov.audit.active_rules
    if (gov.growth?.active_rule_count !== undefined) return gov.growth.active_rule_count
    if (gov.loadedTabs.rules) {
      return gov.rules.filter(
        (r) => r.status === 'verified_active' || r.status === 'unverified_active'
      ).length
    }
    const byStatus = overview?.metrics.rules_by_status
    if (!byStatus) return undefined
    return (byStatus.verified_active || 0) + (byStatus.unverified_active || 0)
  }, [gov.audit, gov.growth, gov.loadedTabs.rules, gov.rules, overview?.metrics.rules_by_status])

  const activeRules = rulesTabCount ?? 0
  const overridden = useMemo(
    () => Object.values(gov.policies ?? {}).filter((item) => item._has_ui_override).length,
    [gov.policies]
  )
  const actionRequiredCount = useMemo(
    () => countActionableClues(gov.observations, gov.dissents, gov.retros),
    [gov.observations, gov.dissents, gov.retros]
  )
  const assetsIssueCount = useMemo(
    () => countAssetAlerts(gov.skills, gov.knowledgeDocs),
    [gov.skills, gov.knowledgeDocs]
  )

  const actionHintCount =
    (gov.growth ? gov.growth.red_count + gov.growth.open_dissent_count : 0) +
    (overview?.metrics.open_retro_count ?? 0)
  const assetsAlertCount = gov.growth
    ? gov.growth.expired_card_count + gov.growth.stale_skill_count
    : 0

  return (
    <PageShell>
      <PageHeader
        title="规则与规矩"
        subtitle="管理避坑规则、执行规矩、待拍板异常与资产保鲜，保持规则少而精、始终有效。"
        actions={
          <>
            <button
              type="button"
              onClick={() => setShowCoreCard(true)}
              className="btn-secondary"
            >
              <Layers className="w-3.5 h-3.5 text-accent" />
              <span>随身速查卡{gov.coreCard ? ` (${gov.coreCard.lines}/200)` : ''}</span>
            </button>
            {tab === 'rules' && (
              <button
                type="button"
                onClick={() => setShowCreate((v) => !v)}
                aria-expanded={showCreate}
                className={
                  showCreate
                    ? 'pressable inline-flex items-center gap-1.5 h-8 px-3.5 rounded-[var(--radius-control)] border border-accent/45 bg-accent-soft text-[12.5px] font-medium text-accent-ink'
                    : 'btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12.5px]'
                }
              >
                <Plus
                  className={`w-3.5 h-3.5 transition-transform duration-200 ease-[var(--ease-out-quint)] ${
                    showCreate ? 'rotate-45' : ''
                  }`}
                />
                <span>{showCreate ? '收起表单' : '新增规则'}</span>
              </button>
            )}
          </>
        }
      />

      <UnderlineTabs
        ariaLabel="规则与规矩视图切换"
        idBase={GOV_TABS_ID}
        items={[
          { key: 'rules', label: '避坑规则', count: rulesTabCount },
          {
            key: 'guidelines',
            label: '执行规矩',
            count: gov.policies ? Object.keys(gov.policies).length : undefined,
          },
          {
            key: 'action',
            label: '待拍板',
            count: gov.loadedTabs.action ? actionRequiredCount : undefined,
            badge:
              !gov.loadedTabs.action && actionHintCount > 0 ? (
                <span
                  className="size-1.5 rounded-full bg-amber"
                  title="存在待拍板错题、分歧或异常线索"
                />
              ) : undefined,
          },
          {
            key: 'assets',
            label: '资产保鲜',
            count: gov.loadedTabs.assets ? assetsIssueCount : undefined,
            badge:
              !gov.loadedTabs.assets && assetsAlertCount > 0 ? (
                <span
                  className="size-1.5 rounded-full bg-amber"
                  title="存在待检修 Skill 或待复核笔记"
                />
              ) : undefined,
          },
        ]}
        active={tab}
        onChange={(k) => setTab(k as GovernanceTabKey)}
      />

      {tab === 'rules' && (
        <div
          key="rules-tab"
          role="tabpanel"
          id={tabPanelId(GOV_TABS_ID, 'rules')}
          aria-labelledby={tabId(GOV_TABS_ID, 'rules')}
          className="animate-tab-enter space-y-4"
        >
          <RulesSlotBar
            audit={gov.audit}
            auditError={gov.auditError}
            activeRules={activeRules}
            onSelectRuleId={(ruleId) =>
              setFocusRuleRequest((prev) => ({ ruleId, nonce: (prev?.nonce ?? 0) + 1 }))
            }
          />

          {!gov.loadedTabs.rules && gov.rules.length === 0 ? (
            <TabSkeleton />
          ) : (
            <RulesListTab
              rules={gov.rules}
              dissentsByRule={gov.dissentsByRule}
              auditById={auditById}
              isActive
              showCreate={showCreate}
              onCloseCreate={() => setShowCreate(false)}
              createDraft={ruleDraft}
              onCreateDraftChange={setRuleDraft}
              onChanged={gov.reloadActive}
              focusRuleRequest={focusRuleRequest}
            />
          )}
        </div>
      )}

      {tab === 'guidelines' && (
        <div
          key="guidelines-tab"
          role="tabpanel"
          id={tabPanelId(GOV_TABS_ID, 'guidelines')}
          aria-labelledby={tabId(GOV_TABS_ID, 'guidelines')}
          className="animate-tab-enter"
        >
          <div className="card p-3.5 md:h-[calc(100dvh-188px)] md:min-h-[540px]">
            <PolicyYamlTab
              policies={gov.policies}
              error={gov.policiesError}
              overrideCount={overridden}
              onRetry={gov.retryPolicies}
              onPolicySaved={gov.updatePolicyInCache}
            />
          </div>
        </div>
      )}

      {tab === 'action' && (
        <div
          key="action-tab"
          role="tabpanel"
          id={tabPanelId(GOV_TABS_ID, 'action')}
          aria-labelledby={tabId(GOV_TABS_ID, 'action')}
          className="animate-tab-enter"
        >
          {!gov.loadedTabs.action ? (
            <TabSkeleton />
          ) : (
            <CluesObservationsTab
              observations={gov.observations}
              dissents={gov.dissents}
              retros={gov.retros}
              initialSubView={intent?.cluesSub}
              intentNonce={intent?.nonce}
              onChanged={gov.reloadActive}
            />
          )}
        </div>
      )}

      {tab === 'assets' && (
        <div
          key="assets-tab"
          role="tabpanel"
          id={tabPanelId(GOV_TABS_ID, 'assets')}
          aria-labelledby={tabId(GOV_TABS_ID, 'assets')}
          className="animate-tab-enter"
        >
          {!gov.loadedTabs.assets ? (
            <TabSkeleton />
          ) : (
            <AssetsFreshnessTab
              skills={gov.skills}
              knowledgeDocs={gov.knowledgeDocs}
              initialDocFilter={intent?.assetsDocFilter}
              initialSkillFilter={intent?.assetsSkillFilter}
              intentNonce={intent?.nonce}
              onChanged={gov.reloadActive}
            />
          )}
        </div>
      )}

      <CoreCardModal
        open={showCoreCard}
        card={gov.coreCard}
        loading={gov.coreCardLoading}
        onClose={() => setShowCoreCard(false)}
        onRebuilt={gov.updateCoreCardInCache}
      />
    </PageShell>
  )
}
