import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api'
import { errorMessage } from '../../lib/errors'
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
  RuleAuditReport,
  RuleRecord,
  SkillAssetRecord,
} from '../../types'

export type GovernanceTabKey = 'rules' | 'clues' | 'assets' | 'outcomes' | 'guidelines'

type SliceKey = 'growth' | 'coreCard' | GovernanceTabKey

const INITIAL_LOADED_TABS: Record<GovernanceTabKey, boolean> = {
  rules: false,
  clues: false,
  assets: false,
  outcomes: false,
  guidelines: false,
}

interface UseGovernanceDataOptions {
  activeTab: GovernanceTabKey
  refreshToken: number
  coreCardOpen: boolean
  onGlobalRefresh: () => void
}

/**
 * Per-tab lazy data loader for GovernancePage.
 *
 * Replaces the previous 11-request `Promise.all` fan-out:
 * - Always fetches lightweight `growthMetrics` for the top 3-metric health bar.
 * - Fetches ONLY the active tab's endpoints on mount and caches each tab slice by epoch.
 * - Loads inactive tabs lazily on first switch (or after staleness from SSE / mutations).
 * - Fetches `coreCard` lazily when the user opens the modal.
 * - On SSE `refreshToken` bumps, marks inactive tabs stale and refreshes ONLY `growth` +
 *   the currently visible tab (plus `coreCard` if its modal is open).
 */
export function useGovernanceData({
  activeTab,
  refreshToken,
  coreCardOpen,
  onGlobalRefresh,
}: UseGovernanceDataOptions) {
  const [growth, setGrowth] = useState<GrowthMetricsLive | null>(null)
  const [growthLoaded, setGrowthLoaded] = useState(false)

  const [rules, setRules] = useState<RuleRecord[]>([])
  const [dissentsByRule, setDissentsByRule] = useState<Record<string, DissentRecord[]>>({})
  const [audit, setAudit] = useState<RuleAuditReport | null>(null)
  const [auditError, setAuditError] = useState<string | null>(null)

  const [observations, setObservations] = useState<MistakeObservation[]>([])
  const [dissents, setDissents] = useState<DissentRecord[]>([])
  const [retros, setRetros] = useState<RetroItem[]>([])

  const [skills, setSkills] = useState<SkillAssetRecord[]>([])
  const [knowledgeDocs, setKnowledgeDocs] = useState<KnowledgeDocSummary[]>([])

  const [outcomes, setOutcomes] = useState<OutcomeRecord[]>([])

  const [policies, setPolicies] = useState<PolicySet | null>(null)
  const [policiesError, setPoliciesError] = useState<string | null>(null)

  const [coreCard, setCoreCard] = useState<CoreCardPayload | null>(null)
  const [coreCardLoading, setCoreCardLoading] = useState(false)

  const [loadedTabs, setLoadedTabs] = useState<Record<GovernanceTabKey, boolean>>(INITIAL_LOADED_TABS)

  const epochRef = useRef(0)
  const seqRef = useRef<Record<SliceKey, number>>({
    growth: 0,
    coreCard: 0,
    rules: 0,
    clues: 0,
    assets: 0,
    outcomes: 0,
    guidelines: 0,
  })
  const loadedEpochRef = useRef<Partial<Record<SliceKey, number>>>({})
  const inflightEpochRef = useRef<Partial<Record<SliceKey, number>>>({})
  const activeTabRef = useRef<GovernanceTabKey>(activeTab)
  const coreCardOpenRef = useRef<boolean>(coreCardOpen)
  const prevRefreshTokenRef = useRef<number>(refreshToken)
  const selfTriggeredRefreshRef = useRef<number>(0)

  activeTabRef.current = activeTab
  coreCardOpenRef.current = coreCardOpen

  const loadGrowth = useCallback(async (targetEpoch: number, force = false) => {
    if (
      !force &&
      (loadedEpochRef.current.growth === targetEpoch ||
        inflightEpochRef.current.growth === targetEpoch)
    ) {
      return
    }
    const seq = (seqRef.current.growth += 1)
    inflightEpochRef.current.growth = targetEpoch
    try {
      const res = await api.growthMetrics()
      if (seq !== seqRef.current.growth) return
      setGrowth(res.live)
      setGrowthLoaded(true)
      loadedEpochRef.current.growth = targetEpoch
    } catch {
      if (seq !== seqRef.current.growth) return
      setGrowthLoaded(true)
    } finally {
      if (seq === seqRef.current.growth) {
        delete inflightEpochRef.current.growth
      }
    }
  }, [])

  const loadCoreCard = useCallback(async (targetEpoch: number, force = false) => {
    if (
      !force &&
      (loadedEpochRef.current.coreCard === targetEpoch ||
        inflightEpochRef.current.coreCard === targetEpoch)
    ) {
      return
    }
    const seq = (seqRef.current.coreCard += 1)
    inflightEpochRef.current.coreCard = targetEpoch
    setCoreCardLoading(true)
    try {
      const res = await api.coreCard()
      if (seq !== seqRef.current.coreCard) return
      setCoreCard(res)
      loadedEpochRef.current.coreCard = targetEpoch
    } catch {
      // Leave existing cached card (if any) intact on transient error.
    } finally {
      if (seq === seqRef.current.coreCard) {
        delete inflightEpochRef.current.coreCard
        setCoreCardLoading(false)
      }
    }
  }, [])

  const loadTab = useCallback(async (tabKey: GovernanceTabKey, targetEpoch: number, force = false) => {
    if (
      !force &&
      (loadedEpochRef.current[tabKey] === targetEpoch ||
        inflightEpochRef.current[tabKey] === targetEpoch)
    ) {
      return
    }
    const seq = (seqRef.current[tabKey] += 1)
    inflightEpochRef.current[tabKey] = targetEpoch
    try {
      if (tabKey === 'rules') {
        let auditFailure: unknown = null
        const [rRes, aRes] = await Promise.all([
          api.listRules(),
          api.auditRules().catch((e: unknown) => {
            auditFailure = e
            return null
          }),
        ])
        if (seq !== seqRef.current.rules) return
        setRules(rRes.rules)
        setDissentsByRule(rRes.dissents_by_rule || {})
        setAudit(aRes)
        setAuditError(aRes ? null : auditFailure ? errorMessage(auditFailure, '规则审计不可用') : null)
      } else if (tabKey === 'clues') {
        const [oRes, dRes, qRes] = await Promise.all([
          api.listObservations(),
          api.listDissents().catch(() => ({ dissents: [] })),
          api.listRetro(),
        ])
        if (seq !== seqRef.current.clues) return
        setObservations(oRes.observations)
        setDissents(dRes.dissents || [])
        setRetros(qRes.items)
      } else if (tabKey === 'assets') {
        const [sRes, kRes] = await Promise.all([
          api.listSkills().catch(() => ({ skills: [], probed_count: 0 })),
          api.listKnowledge().catch(() => ({ sink_type: '', root: '', documents: [] })),
        ])
        if (seq !== seqRef.current.assets) return
        setSkills(sRes.skills)
        setKnowledgeDocs(kRes.documents)
      } else if (tabKey === 'outcomes') {
        const outRes = await api.listOutcomes().catch(() => ({ outcomes: [] }))
        if (seq !== seqRef.current.outcomes) return
        setOutcomes(outRes.outcomes)
      } else if (tabKey === 'guidelines') {
        let policyFailure: unknown = null
        const pRes = await api.listPolicies().catch((e: unknown) => {
          policyFailure = e
          return { policies: null }
        })
        if (seq !== seqRef.current.guidelines) return
        setPolicies(pRes.policies)
        setPoliciesError(policyFailure ? errorMessage(policyFailure, '加载策略失败') : null)
        if (policyFailure) {
          setLoadedTabs((prev) => (prev.guidelines ? prev : { ...prev, guidelines: true }))
          return
        }
      }
      loadedEpochRef.current[tabKey] = targetEpoch
      setLoadedTabs((prev) => (prev[tabKey] ? prev : { ...prev, [tabKey]: true }))
    } catch {
      if (seq !== seqRef.current[tabKey]) return
      setLoadedTabs((prev) => (prev[tabKey] ? prev : { ...prev, [tabKey]: true }))
    } finally {
      if (seq === seqRef.current[tabKey]) {
        delete inflightEpochRef.current[tabKey]
      }
    }
  }, [])

  // Initial load + lazy load whenever the user switches to an uncached or stale tab.
  useEffect(() => {
    const epoch = epochRef.current
    void loadGrowth(epoch)
    void loadTab(activeTab, epoch)
  }, [activeTab, loadGrowth, loadTab])

  // Lazy-load the core card only when its modal is opened.
  useEffect(() => {
    if (!coreCardOpen) return
    void loadCoreCard(epochRef.current)
  }, [coreCardOpen, loadCoreCard])

  // On SSE `refreshToken` bumps, mark inactive tabs stale and refresh ONLY growth + active tab.
  useEffect(() => {
    const prev = prevRefreshTokenRef.current
    if (refreshToken === prev) return
    prevRefreshTokenRef.current = refreshToken

    const delta = Math.max(0, refreshToken - prev)
    if (selfTriggeredRefreshRef.current > 0 && delta > 0) {
      const consumed = Math.min(selfTriggeredRefreshRef.current, delta)
      selfTriggeredRefreshRef.current -= consumed
      if (consumed >= delta) return
    }

    // Skip the AppShell initial mount `0 -> 1` bootstrap bump if our mount fetch is already in flight.
    if (
      prev === 0 &&
      refreshToken === 1 &&
      epochRef.current === 0 &&
      inflightEpochRef.current[activeTabRef.current] === 0
    ) {
      return
    }

    const nextEpoch = (epochRef.current += 1)
    void loadGrowth(nextEpoch, true)
    void loadTab(activeTabRef.current, nextEpoch, true)
    if (coreCardOpenRef.current) {
      void loadCoreCard(nextEpoch, true)
    }
  }, [refreshToken, loadGrowth, loadTab, loadCoreCard])

  /**
   * Reload after a user mutation inside the active tab.
   * Marks inactive tabs & coreCard stale (for next open/switch) and refreshes ONLY
   * `growth` + the active tab, avoiding the old 11-request storm and self-refresh double-fetch.
   */
  const reloadActive = useCallback(async () => {
    const nextEpoch = (epochRef.current += 1)
    await Promise.all([
      loadGrowth(nextEpoch, true),
      loadTab(activeTabRef.current, nextEpoch, true),
    ])
    selfTriggeredRefreshRef.current += 1
    onGlobalRefresh()
  }, [loadGrowth, loadTab, onGlobalRefresh])

  const retryPolicies = useCallback(() => {
    void loadTab('guidelines', epochRef.current, true)
  }, [loadTab])

  const updatePolicyInCache = useCallback((policy: PolicyItem) => {
    setPolicies((prev) =>
      policy.policy_id && prev ? { ...prev, [policy.policy_id]: policy } : prev
    )
  }, [])

  const updateCoreCardInCache = useCallback((updated: CoreCardPayload) => {
    setCoreCard(updated)
    loadedEpochRef.current.coreCard = epochRef.current
  }, [])

  return {
    growth,
    growthLoaded,
    rules,
    dissentsByRule,
    audit,
    auditError,
    observations,
    dissents,
    retros,
    skills,
    knowledgeDocs,
    outcomes,
    policies,
    policiesError,
    coreCard,
    coreCardLoading,
    loadedTabs,
    reloadActive,
    retryPolicies,
    updatePolicyInCache,
    updateCoreCardInCache,
  }
}
