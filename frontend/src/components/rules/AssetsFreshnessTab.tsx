import React, { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronRight, Sparkles } from 'lucide-react'
import {
  FRESHNESS_TIER_SHORT,
  SKILL_HEALTH_LABELS,
  SKILL_ORIGIN_LABELS,
  formatDateYMD,
  formatShanghaiTimestamp,
} from '../../lib/labels'
import type { KnowledgeDocSummary, SkillAssetRecord, SkillHealthState } from '../../types'
import { ListToolbar, PaginationBar, usePagination } from '../ListControls'
import { SegmentedFilterGroup } from '../PageLayout'
import { DocumentReaderModal } from '../ui/DocumentReaderModal'
import { SlideOverDrawer } from '../ui/SlideOverDrawer'

export type SkillAssetFilter =
  | 'all'
  | 'used'
  | 'untested'
  | 'attention'
  | 'failing'
  | 'stale'
  | 'external'
  | 'retired'

type DocFreshnessFilter = 'all' | 'expired' | 'fresh' | 'archived'

/** The health state to show: the ledger's own, or the state its counters imply before the weekly sync. */
export function skillHealthState(sk: SkillAssetRecord): SkillHealthState {
  if (sk.health_state === 'retired') return 'retired'
  if ((sk.fail_count || 0) >= 3) return 'failing'
  const known = sk.health_state
  if (
    known === 'active' ||
    known === 'failing' ||
    known === 'stale' ||
    known === 'external' ||
    known === 'untested'
  ) {
    return known
  }
  if ((sk.origin || '') === 'observed' && !(sk.source_dir || '').trim()) return 'external'
  if ((sk.origin || '').startsWith('flywheel') && (sk.invoke_count || 0) === 0) return 'stale'
  return 'active'
}

function isDocArchived(doc: KnowledgeDocSummary): boolean {
  return doc.freshness_state === 'archived' || doc.freshness_state === 'superseded'
}

function countAttentionSkills(skills: SkillAssetRecord[]): number {
  let count = 0
  for (const sk of skills) {
    const health = skillHealthState(sk)
    if (health === 'failing' || health === 'stale') count += 1
  }
  return count
}

function countExpiredDocs(knowledgeDocs: KnowledgeDocSummary[]): number {
  let count = 0
  for (const d of knowledgeDocs) {
    if (!isDocArchived(d) && d.is_expired) count += 1
  }
  return count
}

/** Exact count of attention skills (`failing` / `stale`) + expired active knowledge docs. */
export function countAssetAlerts(
  skills: SkillAssetRecord[],
  knowledgeDocs: KnowledgeDocSummary[]
): number {
  return countAttentionSkills(skills) + countExpiredDocs(knowledgeDocs)
}

const SKILL_HEALTH_DOT: Record<SkillHealthState, { dot: string; text: string }> = {
  active: { dot: 'bg-ok', text: 'text-ok-ink' },
  failing: { dot: 'bg-hot', text: 'text-hot' },
  stale: { dot: 'bg-amber', text: 'text-amber-ink' },
  external: { dot: 'bg-ink-4', text: 'text-ink-3' },
  untested: { dot: 'bg-ink-4', text: 'text-ink-4' },
  retired: { dot: 'bg-ink-4', text: 'text-ink-4' },
}

export const AssetsFreshnessTab: React.FC<{
  skills: SkillAssetRecord[]
  knowledgeDocs: KnowledgeDocSummary[]
  initialDocFilter?: DocFreshnessFilter
  initialSkillFilter?: SkillAssetFilter
  intentNonce?: number
  onChanged?: () => void
}> = ({
  skills,
  knowledgeDocs,
  initialDocFilter,
  initialSkillFilter,
  intentNonce,
  onChanged,
}) => {
  const [skillQuery, setSkillQuery] = useState('')
  const [skillFilter, setSkillFilter] = useState<SkillAssetFilter>(
    () => initialSkillFilter || (countAttentionSkills(skills) > 0 ? 'attention' : 'all')
  )
  const [docQuery, setDocQuery] = useState('')
  const [docFilter, setDocFilter] = useState<DocFreshnessFilter>(
    () => initialDocFilter || (countExpiredDocs(knowledgeDocs) > 0 ? 'expired' : 'all')
  )
  const [readingDoc, setReadingDoc] = useState<KnowledgeDocSummary | null>(null)
  const [selectedSkillName, setSelectedSkillName] = useState<string | null>(null)
  const prevIntentNonceRef = useRef(intentNonce)

  const skillCounts = useMemo(() => {
    const c = { all: 0, used: 0, untested: 0, attention: 0, failing: 0, stale: 0, external: 0, retired: 0 }
    for (const sk of skills) {
      const health = skillHealthState(sk)
      const inv = sk.invoke_count || 0
      if (health === 'retired') {
        c.retired += 1
        continue
      }
      c.all += 1
      if (inv > 0) c.used += 1
      else c.untested += 1
      if (health === 'failing') c.failing += 1
      if (health === 'stale') c.stale += 1
      if (health === 'failing' || health === 'stale') c.attention += 1
      if (health === 'external') c.external += 1
    }
    return c
  }, [skills])

  const defaultSkillFilter: SkillAssetFilter = skillCounts.attention > 0 ? 'attention' : 'all'

  const skillSegmentItems = useMemo(() => {
    const items: Array<{ key: SkillAssetFilter; label: string; count: number }> = []
    if (skillCounts.attention > 0 || skillFilter === 'attention') {
      items.push({ key: 'attention', label: '待检修', count: skillCounts.attention })
    }
    items.push(
      { key: 'all', label: '全部', count: skillCounts.all },
      { key: 'used', label: '已调用', count: skillCounts.used },
      { key: 'untested', label: '待实测', count: skillCounts.untested }
    )
    if (skillCounts.failing > 0 || skillFilter === 'failing') {
      items.push({ key: 'failing', label: '连续失败', count: skillCounts.failing })
    }
    if (skillCounts.stale > 0 || skillFilter === 'stale') {
      items.push({ key: 'stale', label: '闲置', count: skillCounts.stale })
    }
    if (skillCounts.external > 0 || skillFilter === 'external') {
      items.push({ key: 'external', label: '外部观测', count: skillCounts.external })
    }
    if (skillCounts.retired > 0 || skillFilter === 'retired') {
      items.push({ key: 'retired', label: '已下架', count: skillCounts.retired })
    }
    return items
  }, [skillCounts, skillFilter])

  const filteredSkills = useMemo(() => {
    const q = skillQuery.trim().toLowerCase()
    return skills
      .filter((sk) => {
        const health = skillHealthState(sk)
        const inv = sk.invoke_count || 0
        if (skillFilter === 'used') return inv > 0 && health !== 'retired'
        if (skillFilter === 'untested') return inv === 0 && health !== 'retired'
        if (skillFilter === 'attention') return health === 'failing' || health === 'stale'
        if (skillFilter === 'failing') return health === 'failing'
        if (skillFilter === 'stale') return health === 'stale'
        if (skillFilter === 'external') return health === 'external'
        if (skillFilter === 'retired') return health === 'retired'
        return health !== 'retired'
      })
      .filter((sk) =>
        !q
          ? true
          : `${sk.skill_name} ${sk.description || ''} ${sk.origin || ''}`.toLowerCase().includes(q)
      )
      .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
  }, [skills, skillQuery, skillFilter])

  const { expiredCount, freshCount, archivedCount } = useMemo(() => {
    let exp = 0
    let fr = 0
    let arc = 0
    for (const d of knowledgeDocs) {
      if (isDocArchived(d)) arc++
      else if (d.is_expired) exp++
      else fr++
    }
    return { expiredCount: exp, freshCount: fr, archivedCount: arc }
  }, [knowledgeDocs])

  const defaultDocFilter: DocFreshnessFilter = expiredCount > 0 ? 'expired' : 'all'

  const docSegmentItems = useMemo(() => {
    const items: Array<{ key: DocFreshnessFilter; label: string; count: number }> =
      expiredCount > 0 || docFilter === 'expired'
        ? [
            { key: 'expired', label: '待复核', count: expiredCount },
            { key: 'all', label: '全部', count: knowledgeDocs.length },
            { key: 'fresh', label: '有效', count: freshCount },
            { key: 'archived', label: '已归档', count: archivedCount },
          ]
        : [
            { key: 'all', label: '全部', count: knowledgeDocs.length },
            { key: 'expired', label: '待复核', count: expiredCount },
            { key: 'fresh', label: '有效', count: freshCount },
            { key: 'archived', label: '已归档', count: archivedCount },
          ]
    return items
  }, [expiredCount, docFilter, knowledgeDocs.length, freshCount, archivedCount])

  const filteredDocs = useMemo(() => {
    const q = docQuery.trim().toLowerCase()
    return knowledgeDocs
      .filter((d) => {
        const isArchived = isDocArchived(d)
        if (docFilter === 'expired') return !isArchived && Boolean(d.is_expired)
        if (docFilter === 'fresh') return !d.is_expired && !isArchived
        if (docFilter === 'archived') return isArchived
        return true
      })
      .filter((d) =>
        !q
          ? true
          : `${d.title} ${d.doc_path} ${d.freshness_tier || ''}`.toLowerCase().includes(q)
      )
      .sort((a, b) => {
        const aScore = a.is_expired && !isDocArchived(a) ? 0 : isDocArchived(a) ? 2 : 1
        const bScore = b.is_expired && !isDocArchived(b) ? 0 : isDocArchived(b) ? 2 : 1
        return aScore - bScore
      })
  }, [knowledgeDocs, docQuery, docFilter])

  const skillPager = usePagination(filteredSkills, 10)
  const docPager = usePagination(filteredDocs, 10)

  useEffect(() => {
    if (!intentNonce || intentNonce === prevIntentNonceRef.current) return
    prevIntentNonceRef.current = intentNonce
    if (initialDocFilter) {
      setDocFilter(initialDocFilter)
      docPager.resetPage()
    }
    if (initialSkillFilter) {
      setSkillFilter(initialSkillFilter)
      skillPager.resetPage()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intentNonce, initialDocFilter, initialSkillFilter])

  const selectedSkill = useMemo(
    () =>
      selectedSkillName
        ? skills.find((sk) => sk.skill_name === selectedSkillName) ?? null
        : null,
    [skills, selectedSkillName]
  )

  useEffect(() => {
    if (selectedSkillName && !selectedSkill) {
      setSelectedSkillName(null)
    }
  }, [selectedSkillName, selectedSkill])

  const activeSkillPageIndex = useMemo(
    () =>
      selectedSkillName
        ? skillPager.pageItems.findIndex((sk) => sk.skill_name === selectedSkillName)
        : -1,
    [skillPager.pageItems, selectedSkillName]
  )

  const selectedSkillHealth = selectedSkill ? skillHealthState(selectedSkill) : null
  const totalAlerts = skillCounts.attention + expiredCount
  const isShowingAllAssets =
    skillFilter === 'all' && docFilter === 'all' && !skillQuery.trim() && !docQuery.trim()

  const showAllAssets = () => {
    setSkillFilter('all')
    setDocFilter('all')
    setSkillQuery('')
    setDocQuery('')
    skillPager.resetPage()
    docPager.resetPage()
  }

  const focusExceptions = () => {
    setSkillFilter(defaultSkillFilter)
    setDocFilter(defaultDocFilter)
    setSkillQuery('')
    setDocQuery('')
    skillPager.resetPage()
    docPager.resetPage()
  }

  return (
    <div className="space-y-4">
      {(skills.length > 0 || knowledgeDocs.length > 0) && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-ink-3 px-0.5">
          <div className="flex items-center gap-2 min-w-0">
            <Sparkles className="w-3.5 h-3.5 text-accent shrink-0" />
            {totalAlerts > 0 ? (
              <span>
                {isShowingAllAssets ? '正在查看全部资产' : '默认聚焦待处理资产'}：
                <strong className="text-ink font-medium num">
                  待检修 Skill {skillCounts.attention}
                </strong>{' '}
                ·{' '}
                <strong className="text-ink font-medium num">待复核笔记 {expiredCount}</strong>
              </span>
            ) : (
              <span>
                所有 Skill 与知识笔记状态良好，当前展示全部资产（
                <span className="num">{skillCounts.all}</span> 个 Skill ·{' '}
                <span className="num">{knowledgeDocs.length}</span> 篇笔记）。
              </span>
            )}
          </div>
          {!isShowingAllAssets ? (
            <button
              type="button"
              onClick={showAllAssets}
              className="btn-secondary !h-7 !px-2.5 text-[12px] shrink-0"
            >
              查看全部资产
            </button>
          ) : totalAlerts > 0 ? (
            <button
              type="button"
              onClick={focusExceptions}
              className="btn-secondary !h-7 !px-2.5 text-[12px] shrink-0"
            >
              仅看待处理 ({totalAlerts})
            </button>
          ) : null}
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6 items-start">
        {/* ==================== Left: Skill 实效账本 ==================== */}
        <section className="space-y-3 min-w-0">
          <div className="flex items-baseline justify-between gap-2 px-0.5">
            <div>
              <h2 className="text-[14.5px] font-semibold text-ink">Skill 使用效果</h2>
              <p className="text-[12px] text-ink-4 mt-0.5">
                汇总本地 Skill 与任务回执，自动识别零调用闲置与连续失败技能。
              </p>
            </div>
            <span className="text-[12px] text-ink-4 num shrink-0">
              待检修{' '}
              <strong
                className={skillCounts.attention > 0 ? 'text-amber-ink font-semibold' : 'text-ink-3'}
              >
                {skillCounts.attention}
              </strong>{' '}
              / {skillCounts.all}
            </span>
          </div>

          {skills.length > 0 && (
            <div className="space-y-2">
              <SegmentedFilterGroup
                size="sm"
                ariaLabel="Skill 状态筛选"
                items={skillSegmentItems}
                active={skillFilter}
                onChange={(k) => {
                  setSkillFilter(k as SkillAssetFilter)
                  skillPager.resetPage()
                }}
              />
              <ListToolbar
                query={skillQuery}
                onQueryChange={(q) => {
                  setSkillQuery(q)
                  skillPager.resetPage()
                }}
                placeholder="搜索 Skill 名称或描述…"
                hasActiveFilters={Boolean(skillQuery.trim()) || skillFilter !== defaultSkillFilter}
                onResetFilters={() => {
                  setSkillQuery('')
                  setSkillFilter(defaultSkillFilter)
                  skillPager.resetPage()
                }}
              />
            </div>
          )}

          {filteredSkills.length === 0 ? (
            <div className="wb-list py-10 px-5 text-center space-y-3">
              <p className="text-[13px] text-ink-4">
                {skills.length === 0
                  ? '暂无已探测的 Skill，可在「设置 → 目录、模型与通道」指定本地技能目录。'
                  : skillFilter === 'attention' && !skillQuery.trim()
                    ? '当前没有待检修或闲置的 Skill。'
                    : '没有匹配当前筛选条件的 Skill。'}
              </p>
              {skills.length > 0 && (skillFilter !== 'all' || Boolean(skillQuery.trim())) && (
                <button
                  type="button"
                  onClick={() => {
                    setSkillQuery('')
                    setSkillFilter('all')
                    skillPager.resetPage()
                  }}
                  className="btn-secondary"
                >
                  查看全部 Skill ({skillCounts.all})
                </button>
              )}
            </div>
          ) : (
            <div className="wb-list divide-y divide-line-soft">
              {skillPager.pageItems.map((sk) => {
                const health = skillHealthState(sk)
                const tone = SKILL_HEALTH_DOT[health]
                const isActive = selectedSkillName === sk.skill_name
                const originLabel =
                  SKILL_ORIGIN_LABELS[sk.origin || 'manual'] || sk.origin || '手动登记'

                return (
                  <div
                    key={sk.skill_name}
                    data-active={isActive ? 'true' : undefined}
                    onClick={() => setSelectedSkillName(sk.skill_name)}
                    className="wb-row group flex items-center justify-between gap-3 px-4 py-2.5 cursor-pointer"
                  >
                    <div
                      className={`min-w-0 flex-1 space-y-0.5 ${
                        health === 'retired' ? 'opacity-65' : ''
                      }`}
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className={`inline-flex shrink-0 items-center gap-1.5 text-[11.5px] font-medium ${tone.text}`}
                        >
                          <span className={`size-1.5 rounded-full shrink-0 ${tone.dot}`} />
                          <span>{SKILL_HEALTH_LABELS[health]}</span>
                        </span>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            setSelectedSkillName(sk.skill_name)
                          }}
                          className={`mono text-[13px] font-medium text-ink truncate text-left group-hover:text-accent-ink transition-colors duration-150 ${
                            health === 'retired' ? 'line-through' : ''
                          }`}
                        >
                          {sk.skill_name}
                        </button>
                      </div>
                      <div className="wb-meta">
                        <span>{originLabel}</span>
                        {sk.description && (
                          <span className="wb-dot-sep truncate max-w-[260px]">
                            {sk.description}
                          </span>
                        )}
                        {sk.last_used_at && (
                          <span className="wb-dot-sep num">
                            {formatDateYMD(sk.last_used_at)}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="num text-[11.5px] text-ink-4 whitespace-nowrap">
                        调用 {sk.invoke_count || 0} · 成功回执 {sk.verified_pass_count || 0}
                        {(sk.fail_count || 0) > 0 && (
                          <span className="text-hot font-medium"> · 失败 {sk.fail_count}</span>
                        )}
                      </span>
                      <ChevronRight className="w-3.5 h-3.5 text-ink-4 opacity-0 group-hover:opacity-100 transition-opacity duration-150" />
                    </div>
                  </div>
                )
              })}
            </div>
          )}

          <PaginationBar
            total={skillPager.total}
            page={skillPager.page}
            pageSize={skillPager.pageSize}
            totalPages={skillPager.totalPages}
            onPageChange={skillPager.setPage}
            onPageSizeChange={skillPager.setPageSize}
          />
        </section>

        {/* ==================== Right: 知识笔记保鲜期 ==================== */}
        <section className="space-y-3 min-w-0">
          <div className="flex items-baseline justify-between gap-2 px-0.5">
            <div>
              <h2 className="text-[14.5px] font-semibold text-ink">知识笔记保鲜期</h2>
              <p className="text-[12px] text-ink-4 mt-0.5">
                按 30 / 90 / 180 天管理复核期，点击可阅读全文并执行台账复核或归档。
              </p>
            </div>
            <span className="text-[12px] text-ink-4 num shrink-0">
              待复核{' '}
              <strong className={expiredCount > 0 ? 'text-amber-ink font-semibold' : 'text-ink-3'}>
                {expiredCount}
              </strong>{' '}
              / {knowledgeDocs.length}
            </span>
          </div>

          {knowledgeDocs.length > 0 && (
            <div className="space-y-2">
              <SegmentedFilterGroup
                size="sm"
                ariaLabel="笔记保鲜状态筛选"
                items={docSegmentItems}
                active={docFilter}
                onChange={(k) => {
                  setDocFilter(k as DocFreshnessFilter)
                  docPager.resetPage()
                }}
              />
              <ListToolbar
                query={docQuery}
                onQueryChange={(q) => {
                  setDocQuery(q)
                  docPager.resetPage()
                }}
                placeholder="搜索笔记标题或路径…"
                hasActiveFilters={Boolean(docQuery.trim()) || docFilter !== defaultDocFilter}
                onResetFilters={() => {
                  setDocQuery('')
                  setDocFilter(defaultDocFilter)
                  docPager.resetPage()
                }}
              />
            </div>
          )}

          {filteredDocs.length === 0 ? (
            <div className="wb-list py-10 px-5 text-center space-y-3">
              <p className="text-[13px] text-ink-4">
                {knowledgeDocs.length === 0
                  ? '暂无知识笔记记录。'
                  : docFilter === 'expired' && !docQuery.trim()
                    ? '所有知识笔记都在保鲜期内，当前没有待复核项。'
                    : '没有符合条件的知识笔记。'}
              </p>
              {knowledgeDocs.length > 0 && (docFilter !== 'all' || Boolean(docQuery.trim())) && (
                <button
                  type="button"
                  onClick={() => {
                    setDocQuery('')
                    setDocFilter('all')
                    docPager.resetPage()
                  }}
                  className="btn-secondary"
                >
                  查看全部笔记 ({knowledgeDocs.length})
                </button>
              )}
            </div>
          ) : (
            <div className="wb-list divide-y divide-line-soft">
              {docPager.pageItems.map((doc) => {
                const tierKey = doc.freshness_tier || 'evolving'
                const tierLabel = FRESHNESS_TIER_SHORT[tierKey] || tierKey
                const isArchived = isDocArchived(doc)
                const stateDot = isArchived
                  ? { dot: 'bg-ink-4', text: 'text-ink-4', label: '已归档' }
                  : doc.is_expired
                    ? { dot: 'bg-amber', text: 'text-amber-ink', label: '待复核' }
                    : { dot: 'bg-ok', text: 'text-ok-ink', label: '有效' }

                return (
                  <div
                    key={doc.doc_path}
                    onClick={() => setReadingDoc(doc)}
                    className="wb-row group flex items-center justify-between gap-3 px-4 py-2.5 cursor-pointer"
                  >
                    <div
                      className={`min-w-0 flex-1 space-y-0.5 ${isArchived ? 'opacity-70' : ''}`}
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className={`inline-flex shrink-0 items-center gap-1.5 text-[11.5px] font-medium ${stateDot.text}`}
                        >
                          <span className={`size-1.5 rounded-full shrink-0 ${stateDot.dot}`} />
                          <span>{stateDot.label}</span>
                        </span>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            setReadingDoc(doc)
                          }}
                          className="min-w-0 text-left text-[13.5px] font-medium text-ink truncate group-hover:text-accent-ink transition-colors duration-150"
                        >
                          {doc.title}
                        </button>
                      </div>
                      <div className="wb-meta">
                        <span className="mono truncate max-w-[260px]" title={doc.doc_path}>
                          {doc.doc_path}
                        </span>
                        <span className="wb-dot-sep">{tierLabel}</span>
                        {doc.valid_until && (
                          <span className="wb-dot-sep num">至 {doc.valid_until}</span>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="num text-[11.5px] text-ink-4 whitespace-nowrap">
                        曝光 {doc.surface_count ?? 0} · 助益 {doc.helped_count ?? 0}
                      </span>
                      <ChevronRight className="w-3.5 h-3.5 text-ink-4 opacity-0 group-hover:opacity-100 transition-opacity duration-150" />
                    </div>
                  </div>
                )
              })}
            </div>
          )}

          <PaginationBar
            total={docPager.total}
            page={docPager.page}
            pageSize={docPager.pageSize}
            totalPages={docPager.totalPages}
            onPageChange={docPager.setPage}
            onPageSizeChange={docPager.setPageSize}
          />
        </section>
      </div>

      {/* Knowledge Document Reader Modal (full freshness ledger actions preserved) */}
      <DocumentReaderModal
        docPath={readingDoc?.doc_path ?? null}
        title={readingDoc?.title}
        freshness={readingDoc}
        onFreshnessUpdated={(updated) => {
          setReadingDoc(updated)
          onChanged?.()
        }}
        onClose={() => setReadingDoc(null)}
      />

      {/* Skill Detail Drawer */}
      <SlideOverDrawer
        open={Boolean(selectedSkill)}
        onClose={() => setSelectedSkillName(null)}
        widthClass="max-w-[540px]"
        nav={
          activeSkillPageIndex >= 0
            ? {
                index: activeSkillPageIndex,
                total: skillPager.pageItems.length,
                onNavigate: (nextIdx) => {
                  const next = skillPager.pageItems[nextIdx]
                  if (next) setSelectedSkillName(next.skill_name)
                },
              }
            : undefined
        }
        badges={
          selectedSkill && selectedSkillHealth ? (
            <>
              <span
                className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full border border-line bg-bg-sunk text-[11.5px] font-medium ${SKILL_HEALTH_DOT[selectedSkillHealth].text}`}
              >
                <span
                  className={`size-1.5 rounded-full ${SKILL_HEALTH_DOT[selectedSkillHealth].dot}`}
                />
                {SKILL_HEALTH_LABELS[selectedSkillHealth]}
              </span>
              <span className="chip">
                {SKILL_ORIGIN_LABELS[selectedSkill.origin || 'manual'] ||
                  selectedSkill.origin ||
                  '手动登记'}
              </span>
              <span className="chip num">v{selectedSkill.version || 1}</span>
            </>
          ) : undefined
        }
        title={
          selectedSkill ? (
            <span className="mono">{selectedSkill.skill_name}</span>
          ) : (
            ''
          )
        }
        subtitle={
          selectedSkill?.last_used_at ? (
            <span className="num">
              最近使用：{formatShanghaiTimestamp(selectedSkill.last_used_at)}
            </span>
          ) : (
            '尚未记录任务回执使用'
          )
        }
      >
        {selectedSkill && (
          <div className="space-y-5 text-[13px]">
            <div className="wb-kpi-strip grid-cols-3 divide-x divide-line text-center">
              <div className="px-3 py-3">
                <div className="text-[11px] text-ink-4">总调用</div>
                <div className="mt-0.5 text-[18px] font-semibold text-ink num">
                  {selectedSkill.invoke_count || 0}
                </div>
              </div>
              <div className="px-3 py-3">
                <div className="text-[11px] text-ink-4">成功回执</div>
                <div className="mt-0.5 text-[18px] font-semibold text-ok-ink num">
                  {selectedSkill.verified_pass_count || 0}
                </div>
              </div>
              <div className="px-3 py-3">
                <div className="text-[11px] text-ink-4">显式失败</div>
                <div
                  className={`mt-0.5 text-[18px] font-semibold num ${
                    (selectedSkill.fail_count || 0) > 0 ? 'text-hot' : 'text-ink-3'
                  }`}
                >
                  {selectedSkill.fail_count || 0}
                </div>
              </div>
            </div>

            {selectedSkill.description && (
              <section className="space-y-1.5">
                <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
                  功能说明
                </h3>
                <p className="rounded-[var(--radius-tile)] bg-bg-sunk/65 border border-line-soft p-3 text-ink-2 leading-relaxed whitespace-pre-wrap break-words">
                  {selectedSkill.description}
                </p>
              </section>
            )}

            <section className="space-y-2 pt-4 border-t border-line-soft">
              <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
                资产元数据
              </h3>
              <dl className="space-y-2.5 text-[12px]">
                {selectedSkill.path && (
                  <div>
                    <dt className="text-[11px] text-ink-4">SKILL.md 位置</dt>
                    <dd className="mono text-ink-2 break-all mt-0.5">{selectedSkill.path}</dd>
                  </div>
                )}
                {selectedSkill.source_dir && (
                  <div>
                    <dt className="text-[11px] text-ink-4">来源目录</dt>
                    <dd className="mono text-ink-2 break-all mt-0.5">
                      {selectedSkill.source_dir}
                    </dd>
                  </div>
                )}
                {selectedSkill.sha256 && (
                  <div>
                    <dt className="text-[11px] text-ink-4">内容指纹 (SHA-256)</dt>
                    <dd className="mono text-ink-3 break-all mt-0.5">{selectedSkill.sha256}</dd>
                  </div>
                )}
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <dt className="text-[11px] text-ink-4">登记时间</dt>
                    <dd className="num text-ink-3 mt-0.5">
                      {formatShanghaiTimestamp(selectedSkill.created_at)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[11px] text-ink-4">更新时间</dt>
                    <dd className="num text-ink-3 mt-0.5">
                      {formatShanghaiTimestamp(selectedSkill.updated_at)}
                    </dd>
                  </div>
                </div>
              </dl>
            </section>
          </div>
        )}
      </SlideOverDrawer>
    </div>
  )
}
