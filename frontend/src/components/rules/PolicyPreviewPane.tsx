import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Check, Copy } from 'lucide-react'
import type { PolicyId, PolicyPreviewResponse } from '../../types'
import { SegmentedControl, tabId, tabPanelId } from '../PageLayout'
import { useToast } from '../ui/Toast'

export type AntiLazinessMode = 'execution' | 'baseline' | 'fast' | 'deep'

const MODE_LABELS: Record<AntiLazinessMode, string> = {
  execution: '基线+执行',
  baseline: '仅基线',
  fast: '轻量',
  deep: '深审',
}

const MODE_ORDER: readonly AntiLazinessMode[] = ['execution', 'baseline', 'fast', 'deep']

const PREVIEW_MODE_TABS_ID = 'policy-preview-mode-tabs'

interface PolicyCopy {
  title: string
  empty: string
  note?: string
}

interface PreviewBlock {
  tag: string | null
  body: string
  clauses: string[]
}

function policyCopy(policyId: PolicyId): PolicyCopy {
  if (policyId === 'anti_laziness') {
    return {
      title: '注入预览',
      empty: '当前设置下不注入文本：总开关或对应分段已关闭，或规则列表为空。',
      note: '开局按任务自动路由模式注入：未命中触发词走基线（或轻量），命中走执行（或深审）。',
    }
  }
  if (policyId === 'user_preferences') {
    return {
      title: '注入预览 · 协作偏好',
      empty: '当前设置下不注入文本：总开关已关闭，或四个维度都为空。',
    }
  }
  return {
    title: '执行读取摘要',
    empty: '没有可读的硬门禁设置。',
    note: '由 Hook、回执校验与复盘建议直接读取，不进入提示词。',
  }
}

/**
 * Split a Chinese semicolon-delimited rule line into individual readable clauses
 * without breaking inside parenthetical notes `（...）` or `(...)`.
 */
function splitTopLevelClauses(body: string): string[] {
  const result: string[] = []
  let depth = 0
  let start = 0
  for (let i = 0; i < body.length; i++) {
    const ch = body[i]
    if (ch === '（' || ch === '(') {
      depth += 1
    } else if ((ch === '）' || ch === ')') && depth > 0) {
      depth -= 1
    } else if (ch === '；' && depth === 0) {
      const part = body.slice(start, i).trim()
      if (part) result.push(part)
      start = i + 1
    }
  }
  const tail = body.slice(start).trim()
  if (tail) result.push(tail)
  return result
}

/**
 * Parse `[标签]`-prefixed server preview lines into structured blocks.
 * Returns `null` when the text does not use bracketed tags so callers fall back
 * cleanly to readable plain pre-wrap rendering.
 */
function parseTaggedBlocks(text: string): PreviewBlock[] | null {
  const rawLines = text.split('\n').filter((line) => line.trim().length > 0)
  if (rawLines.length === 0) return null

  const tagRe = /^(\[[^\]]+\])\s*(.*)$/
  if (!rawLines.some((line) => tagRe.test(line))) return null

  const blocks: PreviewBlock[] = []
  for (const line of rawLines) {
    const match = line.match(tagRe)
    if (match) {
      const body = match[2].trim()
      blocks.push({
        tag: match[1],
        body,
        clauses: splitTopLevelClauses(body),
      })
    } else if (blocks.length > 0) {
      const current = blocks[blocks.length - 1]
      current.body = current.body ? `${current.body}\n${line}` : line
      current.clauses = splitTopLevelClauses(current.body)
    } else {
      blocks.push({
        tag: null,
        body: line,
        clauses: [line],
      })
    }
  }
  return blocks
}

/** The right column of the policy workbench: the real text the engine will inject, rendered server-side. */
export const PolicyPreviewPane: React.FC<{
  policyId: PolicyId
  preview: PolicyPreviewResponse | null
  loading: boolean
  error: string | null
  mode: AntiLazinessMode
  onModeChange: (mode: AntiLazinessMode) => void
}> = ({ policyId, preview, loading, error, mode, onModeChange }) => {
  const toast = useToast()
  const [copied, setCopied] = useState(false)
  const copiedTimerRef = useRef<number | null>(null)

  useEffect(() => {
    return () => {
      if (copiedTimerRef.current !== null) window.clearTimeout(copiedTimerRef.current)
    }
  }, [])

  const availableModes = useMemo<AntiLazinessMode[]>(() => {
    if (policyId !== 'anti_laziness') return []
    const modeMap = preview?.preview_modes
    if (!modeMap) return ['execution', 'baseline']
    const present = MODE_ORDER.filter((m) => Object.prototype.hasOwnProperty.call(modeMap, m))
    return present.length > 0 ? present : ['execution', 'baseline']
  }, [policyId, preview?.preview_modes])

  const activeMode: AntiLazinessMode =
    policyId === 'anti_laziness' && availableModes.includes(mode) ? mode : 'execution'

  const copyMeta = policyCopy(policyId)
  const displayText =
    preview && preview.ok
      ? policyId === 'anti_laziness' &&
        preview.preview_modes &&
        Object.prototype.hasOwnProperty.call(preview.preview_modes, activeMode)
        ? preview.preview_modes[activeMode]
        : preview.preview_text
      : ''

  const taggedBlocks = useMemo(
    () => (displayText ? parseTaggedBlocks(displayText) : null),
    [displayText]
  )

  const modePanelProps =
    policyId === 'anti_laziness'
      ? {
          role: 'tabpanel' as const,
          id: tabPanelId(PREVIEW_MODE_TABS_ID, activeMode),
          'aria-labelledby': tabId(PREVIEW_MODE_TABS_ID, activeMode),
        }
      : {}

  const copy = async () => {
    if (!displayText) return
    try {
      await navigator.clipboard.writeText(displayText)
      setCopied(true)
      if (copiedTimerRef.current !== null) window.clearTimeout(copiedTimerRef.current)
      copiedTimerRef.current = window.setTimeout(() => setCopied(false), 1500)
      toast.push('预览文本已复制')
    } catch {
      toast.push({ message: '浏览器没有允许访问剪贴板，请直接选中文本复制', tone: 'warn' })
    }
  }

  return (
    <section
      className="flex h-[56vh] min-h-0 flex-col overflow-hidden rounded-[var(--radius-control)] border border-line bg-bg-sunk md:h-auto"
      aria-label="注入文本预览"
    >
      <div className="flex min-h-10 shrink-0 flex-wrap items-center gap-x-2 gap-y-1.5 border-b border-line px-3.5 py-1.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate text-[12px] font-semibold text-ink">{copyMeta.title}</span>
          {loading && <span className="shrink-0 text-[11px] text-ink-4">同步中…</span>}
        </div>
        {policyId === 'anti_laziness' && (
          <SegmentedControl
            size="sm"
            ariaLabel="反偷懒注入模式"
            idBase={PREVIEW_MODE_TABS_ID}
            className="ml-auto shrink-0"
            items={availableModes.map((m) => ({ key: m, label: MODE_LABELS[m] }))}
            active={activeMode}
            onChange={(key) => {
              const next = availableModes.find((m) => m === key)
              if (next) onModeChange(next)
            }}
          />
        )}
        <button
          type="button"
          onClick={copy}
          disabled={!displayText}
          title="复制原文"
          aria-label="复制预览原文"
          className={`icon-button shrink-0 ${policyId === 'anti_laziness' ? '' : 'ml-auto'}`}
        >
          {copied ? <Check className="size-3.5 text-ok" /> : <Copy className="size-3.5" />}
        </button>
      </div>

      <div
        {...modePanelProps}
        className="min-h-0 flex-1 overflow-auto p-3.5"
      >
        {error ? (
          <div className="rounded-[var(--radius-control)] border border-hot/30 bg-hot-soft px-3 py-2.5 text-[12.5px] leading-relaxed text-hot">
            预览请求失败：{error}
          </div>
        ) : preview && preview.ok ? (
          !displayText ? (
            <p className="text-[13px] leading-relaxed text-ink-3">{copyMeta.empty}</p>
          ) : taggedBlocks ? (
            <div className="space-y-2.5">
              {taggedBlocks.map((block, idx) => (
                <article
                  key={`${block.tag ?? 'plain'}-${idx}`}
                  className="rounded-[var(--radius-control)] border border-line bg-surface px-3.5 py-2.5 dark:bg-surface-2"
                >
                  {block.tag && (
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center rounded-[var(--radius-mark)] border border-accent/25 bg-accent-softer px-1.5 py-0.5 font-mono text-[11.5px] font-semibold text-accent-ink">
                        {block.tag}
                      </span>
                      {block.clauses.length > 1 && (
                        <span className="num text-[11px] text-ink-4">
                          {block.clauses.length} 条
                        </span>
                      )}
                    </div>
                  )}
                  {block.clauses.length > 1 ? (
                    <ul className="mt-2 space-y-1.5">
                      {block.clauses.map((clause, cIdx) => (
                        <li
                          key={cIdx}
                          className="flex items-start gap-2 text-[13px] leading-relaxed text-ink"
                        >
                          <span
                            aria-hidden="true"
                            className="mt-[9px] size-1 shrink-0 rounded-full bg-accent/65"
                          />
                          <span className="min-w-0 break-words">{clause}</span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p
                      className={`break-words text-[13px] leading-relaxed text-ink ${
                        block.tag ? 'mt-2' : ''
                      }`}
                    >
                      {block.body}
                    </p>
                  )}
                </article>
              ))}
            </div>
          ) : (
            <div className="rounded-[var(--radius-control)] border border-line bg-surface px-3.5 py-3 dark:bg-surface-2">
              <pre className="m-0 whitespace-pre-wrap break-words font-sans text-[13px] leading-relaxed text-ink">
                {displayText}
              </pre>
            </div>
          )
        ) : preview && !preview.ok ? (
          <p className="text-[13px] leading-relaxed text-ink-3">修正左侧校验问题后显示预览。</p>
        ) : (
          <p className="text-[13px] leading-relaxed text-ink-3">
            {loading ? '正在向后端请求预览…' : '等待预览…'}
          </p>
        )}
      </div>

      {copyMeta.note && (
        <div className="shrink-0 border-t border-line px-3.5 py-2 text-[11.5px] leading-5 text-ink-3">
          <p>{copyMeta.note}</p>
        </div>
      )}
    </section>
  )
}
