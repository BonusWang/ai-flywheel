import React, { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronRight, Sparkles } from 'lucide-react'
import { FRESHNESS_TIER_SHORT } from '../../lib/labels'
import type { KnowledgeDocSummary } from '../../types'
import { ListToolbar, PaginationBar, usePagination } from '../ListControls'
import { SegmentedFilterGroup } from '../PageLayout'
import { DocumentReaderModal } from '../ui/DocumentReaderModal'

type DocFreshnessFilter = 'all' | 'expired' | 'fresh' | 'archived'

function isDocArchived(doc: KnowledgeDocSummary): boolean {
  return doc.freshness_state === 'archived' || doc.freshness_state === 'superseded'
}

function countExpiredDocs(knowledgeDocs: KnowledgeDocSummary[]): number {
  let count = 0
  for (const d of knowledgeDocs) {
    if (!isDocArchived(d) && d.is_expired) count += 1
  }
  return count
}

/** Exact count of pending-review knowledge notes (expired and not archived). */
export function countPendingKnowledgeDocs(knowledgeDocs: KnowledgeDocSummary[]): number {
  return countExpiredDocs(knowledgeDocs)
}

export const KnowledgeFreshnessTab: React.FC<{
  knowledgeDocs: KnowledgeDocSummary[]
  initialDocFilter?: DocFreshnessFilter
  intentNonce?: number
  onChanged?: () => void
}> = ({ knowledgeDocs, initialDocFilter, intentNonce, onChanged }) => {
  const [docQuery, setDocQuery] = useState('')
  const [docFilter, setDocFilter] = useState<DocFreshnessFilter>(
    () => initialDocFilter || (countExpiredDocs(knowledgeDocs) > 0 ? 'expired' : 'all')
  )
  const [readingDoc, setReadingDoc] = useState<KnowledgeDocSummary | null>(null)
  const prevIntentNonceRef = useRef(intentNonce)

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

  const docPager = usePagination(filteredDocs, 10)

  useEffect(() => {
    if (!intentNonce || intentNonce === prevIntentNonceRef.current) return
    prevIntentNonceRef.current = intentNonce
    if (initialDocFilter) {
      setDocFilter(initialDocFilter)
      docPager.resetPage()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intentNonce, initialDocFilter])

  const isShowingAllDocs = docFilter === 'all' && !docQuery.trim()

  const showAllDocs = () => {
    setDocFilter('all')
    setDocQuery('')
    docPager.resetPage()
  }

  const focusPending = () => {
    setDocFilter(defaultDocFilter)
    setDocQuery('')
    docPager.resetPage()
  }

  return (
    <div className="space-y-4">
      {knowledgeDocs.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-ink-3 px-0.5">
          <div className="flex items-center gap-2 min-w-0">
            <Sparkles className="w-3.5 h-3.5 text-accent shrink-0" />
            {expiredCount > 0 ? (
              <span>
                {isShowingAllDocs ? '正在查看全部知识笔记' : '默认聚焦待复核知识笔记'}：
                <strong className="text-ink font-medium num">待复核笔记 {expiredCount}</strong>
              </span>
            ) : (
              <span>
                所有知识笔记状态良好，当前展示全部笔记（
                <span className="num">{knowledgeDocs.length}</span> 篇）。
              </span>
            )}
          </div>
          {!isShowingAllDocs ? (
            <button
              type="button"
              onClick={showAllDocs}
              className="btn-secondary !h-7 !px-2.5 text-[12px] shrink-0"
            >
              查看全部笔记
            </button>
          ) : expiredCount > 0 ? (
            <button
              type="button"
              onClick={focusPending}
              className="btn-secondary !h-7 !px-2.5 text-[12px] shrink-0"
            >
              仅看待复核 ({expiredCount})
            </button>
          ) : null}
        </div>
      )}

      {/* ==================== 知识笔记保鲜期（单栏满宽） ==================== */}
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
    </div>
  )
}
