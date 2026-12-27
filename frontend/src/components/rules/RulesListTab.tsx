import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  CheckCircle2,
  Eye,
  Loader2,
  MessageSquarePlus,
  Pause,
  PowerOff,
  RefreshCcw,
} from 'lucide-react'
import { api } from '../../api'
import { dictLabel, useDicts } from '../../lib/DictsContext'
import { errorMessage } from '../../lib/errors'
import { DOMAIN_LABELS, RULE_STATUS_LABELS } from '../../lib/labels'
import type { DissentRecord, RuleAuditItem, RuleRecord } from '../../types'
import { ListToolbar, PaginationBar, usePagination } from '../ListControls'
import { SegmentedFilterGroup } from '../PageLayout'
import { StatusBadge } from '../StatusBadge'
import { ActionMenu, type ActionMenuItem } from '../ui/ActionMenu'
import { Collapse } from '../ui/Collapse'
import { useToast } from '../ui/Toast'
import { RuleDetailDrawer } from './RuleDetailDrawer'

type RuleStatusFilter = 'active_focus' | 'active' | 'parked' | 'dormant' | 'retired' | 'all'

const ACTIVE_EFFECTIVE_STATUSES = new Set<RuleRecord['status']>([
  'verified_active',
  'unverified_active',
  'needs_revision',
])

const ACTIVE_FOCUS_STATUSES = new Set<RuleRecord['status']>([
  'verified_active',
  'unverified_active',
  'needs_revision',
  'parked',
])

const RULE_FILTER_OPTIONS: ReadonlyArray<{ key: RuleStatusFilter; label: string }> = [
  { key: 'active_focus', label: '活跃与观察' },
  { key: 'active', label: '生效中' },
  { key: 'parked', label: '停靠待核' },
  { key: 'dormant', label: '休眠' },
  { key: 'retired', label: '已停用' },
  { key: 'all', label: '全部' },
]

function matchesRuleStatusFilter(status: RuleRecord['status'], filter: RuleStatusFilter): boolean {
  if (filter === 'all') return true
  if (filter === 'active_focus') return ACTIVE_FOCUS_STATUSES.has(status)
  if (filter === 'active') return ACTIVE_EFFECTIVE_STATUSES.has(status)
  return status === filter
}

const AUDIT_INLINE_CLASS: Record<RuleAuditItem['action'], string> = {
  keep: 'text-ink-3 border-line-soft bg-bg-sunk',
  merge: 'text-accent-ink border-accent/30 bg-accent-softer',
  demote_to_card: 'text-ink-2 border-line bg-bg-sunk',
  suggest_park: 'text-amber-ink border-amber/35 bg-amber-soft/70',
  graduate_to_code: 'text-accent-ink border-accent/30 bg-accent-softer',
}

/** Unsaved fields of the new-rule form; owned by GovernancePage so a tab switch keeps them. */
export interface CreateRuleDraft {
  title: string
  triggers: string
  checklist: string
  forbidden: string
}

export const EMPTY_CREATE_RULE_DRAFT: CreateRuleDraft = {
  title: '',
  triggers: '',
  checklist: '',
  forbidden: '',
}

export const RulesListTab: React.FC<{
  rules: RuleRecord[]
  dissentsByRule: Record<string, DissentRecord[]>
  /** The audit's verdict on each rule, by rule id; absent until the audit has loaded. */
  auditById?: Readonly<Record<string, RuleAuditItem>>
  isActive?: boolean
  showCreate: boolean
  onCloseCreate: () => void
  createDraft: CreateRuleDraft
  onCreateDraftChange: (next: CreateRuleDraft) => void
  onChanged: () => Promise<void>
  focusRuleRequest?: { ruleId: string; nonce: number } | null
}> = ({
  rules,
  dissentsByRule,
  auditById,
  isActive = true,
  showCreate,
  onCloseCreate,
  createDraft,
  onCreateDraftChange,
  onChanged,
  focusRuleRequest,
}) => {
  const toast = useToast()
  const dicts = useDicts()

  const [statusFilter, setStatusFilter] = useState<RuleStatusFilter>('active_focus')
  const [ruleQuery, setRuleQuery] = useState('')
  const [busyId, setBusyId] = useState<string | null>(null)

  const { title, triggers, checklist, forbidden } = createDraft
  const setCreateField = (key: keyof CreateRuleDraft, value: string) => {
    onCreateDraftChange({ ...createDraft, [key]: value })
  }
  const [creating, setCreating] = useState(false)

  const [selectedRuleId, setSelectedRuleId] = useState<string | null>(null)
  const [openDissentOnDrawer, setOpenDissentOnDrawer] = useState(false)

  const createTitleRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!showCreate) return
    const timer = window.setTimeout(() => createTitleRef.current?.focus(), 140)
    return () => window.clearTimeout(timer)
  }, [showCreate])

  useEffect(() => {
    if (!isActive) setSelectedRuleId(null)
  }, [isActive])

  useEffect(() => {
    if (!focusRuleRequest?.ruleId) return
    setOpenDissentOnDrawer(false)
    setSelectedRuleId(focusRuleRequest.ruleId)
  }, [focusRuleRequest])

  const filterCounts = useMemo(() => {
    const counts: Record<RuleStatusFilter, number> = {
      active_focus: 0,
      active: 0,
      parked: 0,
      dormant: 0,
      retired: 0,
      all: rules.length,
    }
    for (const r of rules) {
      if (ACTIVE_FOCUS_STATUSES.has(r.status)) counts.active_focus += 1
      if (ACTIVE_EFFECTIVE_STATUSES.has(r.status)) counts.active += 1
      if (r.status === 'parked') counts.parked += 1
      else if (r.status === 'dormant') counts.dormant += 1
      else if (r.status === 'retired') counts.retired += 1
    }
    return counts
  }, [rules])

  const visibleStatusItems = useMemo(
    () =>
      RULE_FILTER_OPTIONS.map((opt) => ({
        key: opt.key,
        label: opt.label,
        count: filterCounts[opt.key],
      })),
    [filterCounts]
  )

  const visibleRules = useMemo(() => {
    const q = ruleQuery.trim().toLowerCase()
    return rules
      .filter((r) => matchesRuleStatusFilter(r.status, statusFilter))
      .filter((r) =>
        !q
          ? true
          : `${r.title} ${r.domain} ${r.triggers.join(' ')} ${r.checklist.join(' ')}`
              .toLowerCase()
              .includes(q)
      )
      .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
  }, [rules, statusFilter, ruleQuery])

  const rulesPager = usePagination(visibleRules, 10)
  const hasFilters = Boolean(ruleQuery.trim()) || statusFilter !== 'active_focus'

  const selectedRule = useMemo(
    () => (selectedRuleId ? rules.find((r) => r.rule_id === selectedRuleId) ?? null : null),
    [rules, selectedRuleId]
  )

  useEffect(() => {
    if (selectedRuleId && !selectedRule) {
      setSelectedRuleId(null)
    }
  }, [selectedRuleId, selectedRule])

  const activePageIndex = useMemo(
    () =>
      selectedRuleId
        ? rulesPager.pageItems.findIndex((r) => r.rule_id === selectedRuleId)
        : -1,
    [rulesPager.pageItems, selectedRuleId]
  )

  const openRuleDrawer = (ruleId: string, withDissentForm = false) => {
    setOpenDissentOnDrawer(withDissentForm)
    setSelectedRuleId(ruleId)
  }

  const handleTransition = async (rule: RuleRecord, nextStatus: RuleRecord['status']) => {
    const prevStatus = rule.status
    setBusyId(rule.rule_id)
    try {
      await api.transitionRule(rule.rule_id, nextStatus, '人工调整规则状态')
      await onChanged()
      const statusLabel = dictLabel(dicts, 'rule_status', nextStatus, RULE_STATUS_LABELS[nextStatus])
      const msg =
        nextStatus === 'retired'
          ? `已停用规则：「${rule.title}」`
          : `已设为「${statusLabel}」：「${rule.title}」`
      toast.push({
        message: msg,
        onUndo: async () => {
          await api.transitionRule(rule.rule_id, prevStatus, '撤销状态调整')
          await onChanged()
          toast.push('已撤销规则状态调整')
        },
      })
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '更新规则状态失败') })
    } finally {
      setBusyId(null)
    }
  }

  const handlePark = async (rule: RuleRecord) => {
    setBusyId(rule.rule_id)
    try {
      await api.parkRule(rule.rule_id, '人工停放，进入盲测观察')
      await onChanged()
      toast.push({
        message: `已停放规则：「${rule.title}」（盲测隔离，暂停提醒）`,
        onUndo: async () => {
          await api.unparkRule(rule.rule_id, '撤销停放')
          await onChanged()
          toast.push('已取消停放，规则恢复为已生效')
        },
      })
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '停放规则失败') })
    } finally {
      setBusyId(null)
    }
  }

  const handleUnpark = async (rule: RuleRecord) => {
    setBusyId(rule.rule_id)
    try {
      await api.unparkRule(rule.rule_id, '人工取消停放')
      await onChanged()
      toast.push({
        message: `已恢复规则为已生效：「${rule.title}」`,
        onUndo: async () => {
          await api.parkRule(rule.rule_id, '撤销恢复')
          await onChanged()
          toast.push('已重新停放该规则')
        },
      })
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '恢复规则失败') })
    } finally {
      setBusyId(null)
    }
  }

  const handleAddDissent = async (
    ruleId: string,
    claim: string,
    scope: string
  ): Promise<boolean> => {
    if (!claim.trim()) return false
    setBusyId(ruleId)
    try {
      await api.createDissent({
        target_type: 'rule',
        target_id: ruleId,
        counter_claim: claim.trim(),
        condition_scope: scope.trim(),
      })
      await onChanged()
      toast.push('已记下例外场景，下次命中规则时会一并提醒')
      return true
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '保存例外失败') })
      return false
    } finally {
      setBusyId(null)
    }
  }

  const handleDissentStatus = async (dissentId: string, status: 'merged' | 'dismissed') => {
    setBusyId(dissentId)
    try {
      await api.updateDissentStatus(dissentId, status)
      await onChanged()
      toast.push({
        message: status === 'merged' ? '已标记为纳入规则' : '已忽略该例外分歧',
        onUndo: async () => {
          await api.updateDissentStatus(dissentId, 'open')
          await onChanged()
          toast.push('已撤销，恢复为待处理分歧')
        },
      })
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '更新分歧状态失败') })
    } finally {
      setBusyId(null)
    }
  }

  const submitRule = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!title.trim() || creating) return
    setCreating(true)
    try {
      await api.createRule({
        title: title.trim(),
        domain: 'engineering',
        triggers: triggers
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean),
        checklist: checklist
          .split('\n')
          .map((s) => s.trim())
          .filter(Boolean),
        forbidden_routes: forbidden
          .split('\n')
          .map((s) => s.trim())
          .filter(Boolean),
      })
      onCreateDraftChange(EMPTY_CREATE_RULE_DRAFT)
      onCloseCreate()
      await onChanged()
      toast.push('已新增一条试运行避坑规则')
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '新增规则失败') })
    } finally {
      setCreating(false)
    }
  }

  const buildMenuItems = (rule: RuleRecord, idle: boolean): ActionMenuItem[] => {
    const items: ActionMenuItem[] = [
      {
        key: 'view',
        label: '查看详情',
        icon: <Eye className="w-3.5 h-3.5" />,
        onSelect: () => openRuleDrawer(rule.rule_id, false),
      },
    ]
    if (rule.status === 'unverified_active') {
      items.push({
        key: 'verify',
        label: '设为生效',
        icon: <CheckCircle2 className="w-3.5 h-3.5" />,
        disabled: !idle,
        onSelect: () => void handleTransition(rule, 'verified_active'),
      })
    }
    if (rule.status === 'parked') {
      items.push({
        key: 'unpark',
        label: '恢复生效',
        icon: <RefreshCcw className="w-3.5 h-3.5" />,
        disabled: !idle,
        onSelect: () => void handleUnpark(rule),
      })
    } else if (
      rule.status === 'needs_revision' ||
      rule.status === 'dormant' ||
      rule.status === 'retired'
    ) {
      items.push({
        key: 'revive',
        label: rule.status === 'dormant' ? '唤醒启用' : '重新启用',
        icon: <RefreshCcw className="w-3.5 h-3.5" />,
        disabled: !idle,
        onSelect: () => void handleTransition(rule, 'unverified_active'),
      })
    }
    if (rule.status !== 'parked' && rule.status !== 'retired') {
      items.push({
        key: 'park',
        label: '停放观察',
        icon: <Pause className="w-3.5 h-3.5" />,
        disabled: !idle,
        onSelect: () => void handlePark(rule),
      })
    }
    items.push({
      key: 'dissent',
      label: '记下例外',
      icon: <MessageSquarePlus className="w-3.5 h-3.5" />,
      onSelect: () => openRuleDrawer(rule.rule_id, true),
    })
    if (rule.status !== 'retired') {
      items.push({
        key: 'retire',
        label: '停用',
        icon: <PowerOff className="w-3.5 h-3.5" />,
        danger: true,
        disabled: !idle,
        onSelect: () => void handleTransition(rule, 'retired'),
      })
    }
    return items
  }

  return (
    <div className="space-y-3">
      <Collapse open={showCreate}>
        <form
          onSubmit={submitRule}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.stopPropagation()
              onCloseCreate()
            }
          }}
          className="card p-3.5 grid grid-cols-1 md:grid-cols-2 gap-3 text-[12.5px]"
        >
          <input
            ref={createTitleRef}
            required
            value={title}
            onChange={(e) => setCreateField('title', e.target.value)}
            placeholder="一句话规则（例如：发布前先核对环境配置）"
            className="field-input px-3 py-2"
          />
          <input
            value={triggers}
            onChange={(e) => setCreateField('triggers', e.target.value)}
            placeholder="遇到哪些词时提醒（逗号分隔，例如：发布, 构建, 部署）"
            className="field-input px-3 py-2"
          />
          <textarea
            rows={2}
            value={checklist}
            onChange={(e) => setCreateField('checklist', e.target.value)}
            placeholder="要做什么（每行一条）"
            className="field-input px-3 py-2"
          />
          <textarea
            rows={2}
            value={forbidden}
            onChange={(e) => setCreateField('forbidden', e.target.value)}
            placeholder="不要做什么（每行一条，选填）"
            className="field-input px-3 py-2"
          />
          <div className="md:col-span-2 flex justify-end gap-2">
            <button type="button" onClick={onCloseCreate} className="btn-secondary">
              取消
            </button>
            <button
              type="submit"
              disabled={creating || !title.trim()}
              className="btn-primary-action h-8 px-4 rounded-[var(--radius-control)] text-[12.5px]"
            >
              {creating && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>保存规则</span>
            </button>
          </div>
        </form>
      </Collapse>

      {/* Filter strip + search toolbar inside the rules workspace */}
      {(rules.length > 0 || ruleQuery) && (
        <div className="space-y-2.5">
          {rules.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <SegmentedFilterGroup
                size="sm"
                ariaLabel="按规则状态筛选"
                items={visibleStatusItems}
                active={statusFilter}
                onChange={(k) => {
                  setStatusFilter(k as RuleStatusFilter)
                  rulesPager.resetPage()
                }}
              />
            </div>
          )}

          <ListToolbar
            query={ruleQuery}
            onQueryChange={(q) => {
              setRuleQuery(q)
              rulesPager.resetPage()
            }}
            placeholder="搜索规则标题、触发词或检查项…"
            enableSlashShortcut={isActive}
            hasActiveFilters={hasFilters}
            onResetFilters={() => {
              setRuleQuery('')
              setStatusFilter('active_focus')
              rulesPager.resetPage()
            }}
          />
        </div>
      )}

      {/* Flat scannable workbench list */}
      {visibleRules.length === 0 ? (
        <div className="wb-list py-12 px-6 text-center space-y-3">
          <p className="text-[13px] text-ink-4">
            {rules.length === 0
              ? '暂无避坑规则，点击右上角「新增规则」可手动添加。'
              : !ruleQuery.trim() && statusFilter === 'active_focus'
                ? `当前没有活跃或观察中的避坑规则（共有 ${rules.length} 条休眠或已停用规则）。`
                : '没有符合条件的避坑规则。'}
          </p>
          {rules.length > 0 && (Boolean(ruleQuery.trim()) || statusFilter !== 'all') && (
            <button
              type="button"
              onClick={() => {
                setRuleQuery('')
                setStatusFilter('all')
                rulesPager.resetPage()
              }}
              className="btn-secondary"
            >
              查看全部规则
            </button>
          )}
        </div>
      ) : (
        <div className="wb-list divide-y divide-line-soft">
          {rulesPager.pageItems.map((rule) => {
            const audit = auditById?.[rule.rule_id]
            const openDissents = dissentsByRule[rule.rule_id] || []
            const idle = busyId !== rule.rule_id
            const isActive = selectedRuleId === rule.rule_id
            const topTriggers = rule.triggers.slice(0, 3)
            const extraTriggers = Math.max(0, rule.triggers.length - 3)
            const domainLabel = dictLabel(
              dicts,
              'rule_domain',
              rule.domain,
              DOMAIN_LABELS[rule.domain] || rule.domain
            )
            const canRevive =
              rule.status === 'needs_revision' ||
              rule.status === 'dormant' ||
              rule.status === 'retired'

            return (
              <div
                key={rule.rule_id}
                data-active={isActive ? 'true' : undefined}
                onClick={() => openRuleDrawer(rule.rule_id, false)}
                className="wb-row group flex items-center justify-between gap-3 px-4 py-2.5 cursor-pointer"
              >
                <div
                  className={`min-w-0 flex-1 space-y-0.5 ${
                    rule.status === 'parked' ||
                    rule.status === 'dormant' ||
                    rule.status === 'retired'
                      ? 'opacity-70'
                      : ''
                  }`}
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <StatusBadge status={rule.status} dictType="rule_status" variant="dot" />
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        openRuleDrawer(rule.rule_id, false)
                      }}
                      className="min-w-0 text-left text-[13.5px] font-medium text-ink truncate group-hover:text-accent-ink transition-colors duration-150"
                    >
                      {rule.title}
                    </button>

                    {/* Subtle inline tags ONLY when actionable */}
                    {audit && audit.action !== 'keep' && (
                      <span
                        className={`shrink-0 px-1.5 py-0.5 rounded-[var(--radius-mark)] border text-[11px] font-medium ${
                          AUDIT_INLINE_CLASS[audit.action] ?? ''
                        }`}
                      >
                        审计：{audit.action_label}
                      </span>
                    )}
                    {audit && audit.missing_fields.length > 0 && (
                      <span
                        title={`缺少：${audit.missing_fields.join('、')}`}
                        className="shrink-0 px-1.5 py-0.5 rounded-[var(--radius-mark)] border border-amber/35 bg-amber-soft/60 text-amber-ink text-[11px] font-medium"
                      >
                        缺三件套
                      </span>
                    )}
                    {openDissents.length > 0 && (
                      <span className="shrink-0 px-1.5 py-0.5 rounded-[var(--radius-mark)] border border-amber/35 bg-amber-soft/60 text-amber-ink text-[11px] font-medium num">
                        {openDissents.length} 条例外
                      </span>
                    )}
                  </div>

                  <div className="wb-meta pl-0.5">
                    <span>{domainLabel}</span>
                    {topTriggers.length > 0 && (
                      <span className="wb-dot-sep truncate max-w-[460px]">
                        触发：{topTriggers.join(' · ')}
                        {extraTriggers > 0 ? ` +${extraTriggers}` : ''}
                      </span>
                    )}
                  </div>
                </div>

                {/* Right: tabular stats + hover-reveal quick action + overflow menu */}
                <div
                  className="flex items-center gap-2 shrink-0"
                  onClick={(e) => e.stopPropagation()}
                >
                  <span className="hidden sm:inline text-[11.5px] text-ink-4 num whitespace-nowrap">
                    提醒 {rule.hit_count} · 实测 {rule.natural_pass_count}
                  </span>

                  <div className="wb-row-actions flex items-center gap-1">
                    {rule.status === 'unverified_active' && (
                      <button
                        type="button"
                        disabled={!idle}
                        onClick={() => void handleTransition(rule, 'verified_active')}
                        className="pressable h-7 px-2 rounded-[var(--radius-mark)] bg-ok-soft text-ok-ink text-[11.5px] font-medium hover:opacity-90 disabled:opacity-50"
                      >
                        设为生效
                      </button>
                    )}
                    {rule.status === 'parked' && (
                      <button
                        type="button"
                        disabled={!idle}
                        onClick={() => void handleUnpark(rule)}
                        className="pressable h-7 px-2 rounded-[var(--radius-mark)] bg-accent-soft text-accent-ink text-[11.5px] font-medium hover:bg-accent/20 disabled:opacity-50"
                      >
                        恢复生效
                      </button>
                    )}
                    {canRevive && (
                      <button
                        type="button"
                        disabled={!idle}
                        onClick={() => void handleTransition(rule, 'unverified_active')}
                        className="pressable h-7 px-2 rounded-[var(--radius-mark)] bg-accent-soft text-accent-ink text-[11.5px] font-medium hover:bg-accent/20 disabled:opacity-50"
                      >
                        {rule.status === 'dormant' ? '唤醒启用' : '重新启用'}
                      </button>
                    )}
                    {rule.status === 'verified_active' && (
                      <button
                        type="button"
                        disabled={!idle}
                        onClick={() => void handlePark(rule)}
                        className="pressable h-7 px-2 rounded-[var(--radius-mark)] border border-line bg-surface text-ink-3 text-[11.5px] hover:border-amber/50 hover:text-amber-ink disabled:opacity-50"
                      >
                        停放观察
                      </button>
                    )}
                  </div>

                  <ActionMenu
                    ariaLabel={`更多操作：${rule.title}`}
                    items={buildMenuItems(rule, idle)}
                    disabled={!idle}
                  />
                </div>
              </div>
            )
          })}
        </div>
      )}

      <PaginationBar
        total={rulesPager.total}
        page={rulesPager.page}
        pageSize={rulesPager.pageSize}
        totalPages={rulesPager.totalPages}
        onPageChange={rulesPager.setPage}
        onPageSizeChange={rulesPager.setPageSize}
      />

      <RuleDetailDrawer
        rule={selectedRule}
        open={Boolean(selectedRule)}
        onClose={() => setSelectedRuleId(null)}
        nav={
          activePageIndex >= 0
            ? {
                index: activePageIndex,
                total: rulesPager.pageItems.length,
                onNavigate: (nextIdx) => {
                  const target = rulesPager.pageItems[nextIdx]
                  if (target) {
                    setOpenDissentOnDrawer(false)
                    setSelectedRuleId(target.rule_id)
                  }
                },
              }
            : undefined
        }
        audit={selectedRule ? auditById?.[selectedRule.rule_id] : undefined}
        dissents={selectedRule ? dissentsByRule[selectedRule.rule_id] || [] : []}
        busyId={busyId}
        initialDissentFormOpen={openDissentOnDrawer}
        onTransition={handleTransition}
        onPark={handlePark}
        onUnpark={handleUnpark}
        onAddDissent={handleAddDissent}
        onDissentStatus={handleDissentStatus}
      />
    </div>
  )
}
