import React, { useEffect, useMemo, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { api } from '../../api'
import { ApiError, errorMessage } from '../../lib/errors'
import { diffLines, type DiffLine } from '../../lib/lineDiff'
import type { PlannedWrite } from '../../types'
import { skillSlugOf } from '../workflows/SkillUpdatePanel'

export const WRITE_KIND_LABELS: Record<PlannedWrite['target_kind'], string> = {
  knowledge_doc: '知识笔记',
  flywheel_rule: '避坑规则',
  skill_improvement: 'Skill',
}

const FRONTMATTER_RE = /^(?:\uFEFF)?---[ \t]*\r?\n(.*?)\r?\n?---[\t]*(?:\r?\n|$)/s
const SENSITIVITY_LINE_RE = /^\s*sensitivity:\s*["']?([A-Za-z0-9_-]+)/m
const CREDENTIALS_LINE_RE = /^\s*contains_credentials:\s*["']?(?:true|yes|on|1)\b/im

/** Whether a draft's leading frontmatter declares it a private page; mirrors the engine's own check. */
export function declaresPrivatePage(contentPreview: string | null | undefined): boolean {
  const block = FRONTMATTER_RE.exec(contentPreview ?? '')
  if (!block) return false
  const sensitivity = SENSITIVITY_LINE_RE.exec(block[1])
  return (
    Boolean(sensitivity && sensitivity[1].toLowerCase() === 'private_sensitive') ||
    CREDENTIALS_LINE_RE.test(block[1])
  )
}

/**
 * Why the engine will hold this write for a person, read off the planned write the way
 * `models.is_sensitive_write` reads it. It is a prediction for reading: the gate itself
 * runs in the pipeline, and a Wiki contract can hold a write for a reason only it knows.
 */
export function writeGateReasons(write: PlannedWrite): string[] {
  const routeType = String(write.wiki_route?.page_type ?? '')
    .trim()
    .toLowerCase()
  const path = (write.relative_path ?? '').replace(/\\/g, '/').toLowerCase()
  const reasons: string[] = []
  if (write.target_kind === 'skill_improvement') reasons.push('Skill 改动：只追加小节，原内容逐字保留')
  if (routeType === 'incident' || path.includes('ai-incidents')) {
    reasons.push('事故卡属于敏感写入，需人工确认后才会落盘')
  }
  if (routeType === 'project-config') reasons.push('项目配置页：可能含实例名、范围或凭据')
  if (declaresPrivatePage(write.content_preview)) reasons.push('草稿声明自己含私密内容或凭据')
  if (!reasons.length) reasons.push(write.approval_reason || '按当前审批模式，写入前需要你确认')
  return reasons
}

interface DiffRow {
  kind: DiffLine['kind'] | 'gap'
  text: string
  oldNo?: number
  newNo?: number
  /** How many unchanged lines a `gap` row stands for. */
  count?: number
}

/** Unchanged lines kept on each side of a change, as `diff -U3` does. */
const CONTEXT = 3
/** The most rows one write shows; the rest is summarised in one row. */
const MAX_ROWS = 800

const keepWith = (lines: DiffLine[], mark: (index: number) => void) => {
  const keep: boolean[] = new Array(lines.length).fill(false)
  lines.forEach((line, index) => {
    if (line.kind === 'same') return
    for (let j = Math.max(0, index - CONTEXT); j <= Math.min(lines.length - 1, index + CONTEXT); j += 1) {
      keep[j] = true
    }
  })
  keep.forEach((value, index) => {
    if (value) mark(index)
  })
}

const trim = (lines: DiffLine[]): DiffRow[] => {
  const indexes: number[] = []
  keepWith(lines, (index) => indexes.push(index))
  const rows: DiffRow[] = []
  let gap: DiffRow | null = null
  let cursor = 0
  for (const index of indexes) {
    if (index > cursor) {
      gap = { kind: 'gap', text: '', count: index - cursor }
      rows.push(gap)
    } else {
      gap = null
    }
    rows.push(lines[index])
    cursor = index + 1
  }
  if (cursor < lines.length) rows.push({ kind: 'gap', text: '', count: lines.length - cursor })
  return rows
}

const text = (value: unknown): string => (typeof value === 'string' ? value : value == null ? '' : String(value))
const list = (value: unknown): string[] =>
  Array.isArray(value) ? value.map(text).filter((entry) => entry.trim() !== '') : []

/** A rule as the lines a person reads: its reasoning first, then what to do and not do. */
function ruleText(write: PlannedWrite): string {
  if (write.content_preview.trim()) return write.content_preview
  const payload = write.rule_payload ?? {}
  const lines = [`# ${text(payload.title)}`]
  for (const key of ['why', 'apply_when', 'sunset_condition']) {
    if (text(payload[key]).trim()) lines.push(`${key}: ${text(payload[key])}`)
  }
  if (list(payload.triggers).length) lines.push(`触发词：${list(payload.triggers).join('、')}`)
  for (const item of list(payload.checklist)) lines.push(`- ${item}`)
  for (const item of list(payload.forbidden_routes)) lines.push(`- 禁止：${item}`)
  return lines.join('\n')
}

const ROW_CLASS: Record<DiffRow['kind'], string> = {
  add: 'bg-accent/10 text-ink',
  del: 'bg-hot/12 text-ink-2',
  same: 'text-ink-3',
  gap: 'text-ink-4',
}
const SIGN: Record<DiffRow['kind'], string> = { add: '+', del: '-', same: '', gap: '···' }

/**
 * What one planned write will change, as a line diff against the file it lands in.
 *
 * A new document, a new Skill and a rule are shown whole. An update of a knowledge
 * document is compared with the document on disk; an update of a Skill with the Skill
 * on disk, which only ever gains the new section at its end. Unchanged lines far from a
 * change are folded, and a document too long to compare is shown as added lines.
 */
export const WriteDiff: React.FC<{ write: PlannedWrite }> = ({ write }) => {
  /** What is on disk now; `null` when there is nothing to compare with. */
  const [existing, setExisting] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    setExisting(null)
    setLoadError(null)
    const take = (content: string | null) => {
      if (cancelled) return
      setExisting(content)
      setLoading(false)
    }
    const fail = (e: unknown) => {
      if (cancelled) return
      // A document that is not there yet is a new document, not a failure.
      if (!(e instanceof ApiError && e.status === 404)) setLoadError(errorMessage(e, '读取现有文件失败'))
      setLoading(false)
    }
    if (write.target_kind === 'knowledge_doc' && write.relative_path) {
      setLoading(true)
      api.readKnowledgeDoc(write.relative_path).then((doc) => take(doc.content), fail)
    } else if (write.target_kind === 'skill_improvement' && write.action === 'update') {
      const slug = skillSlugOf(write)
      if (slug) {
        setLoading(true)
        api.skillPreview(slug).then((preview) => take(preview.exists ? preview.content : null), fail)
      }
    }
    return () => {
      cancelled = true
    }
  }, [write])

  const { rows, added, removed, rest, tooLong } = useMemo(() => {
    const appends = write.target_kind === 'skill_improvement' && write.action === 'update'
    const next =
      appends && existing !== null
        ? `${existing.replace(/\n?$/, '\n')}\n${write.content_preview}`
        : write.target_kind === 'flywheel_rule'
          ? ruleText(write)
          : write.content_preview
    const diff = existing === null ? null : diffLines(existing, next)
    // Nothing to compare with, or too long to compare: the text to be written, as added lines.
    if (!diff) {
      const lines = next.split('\n').map((line, index): DiffRow => ({ kind: 'add', text: line, newNo: index + 1 }))
      return { rows: lines.slice(0, MAX_ROWS), added: lines.length, removed: 0, rest: lines.length - MAX_ROWS, tooLong: existing !== null }
    }
    const folded = trim(diff)
    const count = (kind: DiffLine['kind']) => diff.filter((line) => line.kind === kind).length
    return {
      rows: folded.slice(0, MAX_ROWS),
      added: count('add'),
      removed: count('del'),
      rest: folded.length - MAX_ROWS,
      tooLong: false,
    }
  }, [write, existing])

  const label = WRITE_KIND_LABELS[write.target_kind]
  const compared = existing !== null && !tooLong

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-[var(--radius-control)] border border-line bg-bg-sunk">
      <div className="flex h-7 shrink-0 items-center gap-2 border-b border-line bg-bg-muted px-2.5 text-[11.5px] text-ink-3">
        <span className="font-medium text-ink-2">{label}</span>
        <span className="min-w-0 truncate">
          {write.action === 'update' ? '更新' : write.action === 'create' ? '新建' : write.action || '写入'}
          {write.relative_path && <span className="mono ml-1.5 text-accent-ink">{write.relative_path}</span>}
        </span>
        <span className="num ml-auto shrink-0">
          {loading ? (
            <span className="inline-flex items-center gap-1">
              <Loader2 className="size-3 animate-spin" />
              读取现有文件…
            </span>
          ) : compared ? (
            <>
              <span className="text-ok-ink">+{added}</span>
              <span className="mx-1 text-ink-4">/</span>
              <span className="text-hot">-{removed}</span>
              <span className="ml-2 text-ink-4">与磁盘上的文件对比</span>
            </>
          ) : tooLong ? (
            '文件过长，未逐行对比；显示的是写入后的全文'
          ) : (
            <span className="text-ink-4">{write.target_kind === 'flywheel_rule' ? '规则全文' : '新文件全文'}</span>
          )}
        </span>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {loadError && (
          <div className="px-3 py-2 text-[12px] text-hot">{loadError}；下面只显示将要写入的内容。</div>
        )}
        {compared && added + removed === 0 && (
          <div className="px-3 py-2 text-[12px] text-ink-3">与磁盘上的文件逐行相同，这次写入不改变内容。</div>
        )}
        <div className="mono py-1 text-[12px] leading-5">
          {rows.map((row, index) => (
            <div key={index} className={`flex ${ROW_CLASS[row.kind]}`}>
              <span className="w-10 shrink-0 select-none pr-2 text-right text-ink-4">{row.oldNo ?? ''}</span>
              <span className="w-5 shrink-0 select-none text-center text-ink-4">{SIGN[row.kind]}</span>
              <span className="min-w-0 flex-1 whitespace-pre-wrap break-words pr-3">
                {row.kind === 'gap' ? `省略 ${row.count} 行未改动` : row.text}
              </span>
            </div>
          ))}
          {rest > 0 && <div className="px-3 py-1 text-ink-4">其余 {rest} 行未展示</div>}
        </div>
      </div>
    </div>
  )
}
