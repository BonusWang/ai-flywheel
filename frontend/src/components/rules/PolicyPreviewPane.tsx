import React, { useMemo } from 'react'
import { Copy } from 'lucide-react'
import type { PolicyId, PolicyPreviewResponse } from '../../types'
import { PillTabs } from '../PageLayout'
import { useToast } from '../ui/Toast'

export type AntiLazinessMode = 'execution' | 'baseline' | 'fast' | 'deep'

const MODE_LABELS: Record<AntiLazinessMode, string> = {
  execution: '基线 + 执行',
  baseline: '仅基线',
  fast: '轻量',
  deep: '深审',
}

const MODE_TITLES: Record<AntiLazinessMode, string> = {
  execution: '注入文本 · 执行模式（基线 + 执行）',
  baseline: '注入文本 · 基线模式（仅基线）',
  fast: '注入文本 · 轻量模式',
  deep: '注入文本 · 深审模式',
}

const MODE_ORDER: readonly AntiLazinessMode[] = ['execution', 'baseline', 'fast', 'deep']

interface PolicyCopy {
  title: string
  empty: string
  note?: string
}

function policyCopy(policyId: PolicyId, mode: AntiLazinessMode): PolicyCopy {
  if (policyId === 'anti_laziness') {
    return {
      title: MODE_TITLES[mode] ?? MODE_TITLES.execution,
      empty: '当前设置下不注入文本：总开关或对应分段已关闭，或规则列表为空。',
      note: '开局按任务自动路由模式注入：未命中触发词走基线（或轻量），命中走执行（或深审）。',
    }
  }
  if (policyId === 'user_preferences') {
    return {
      title: '注入文本 · 个人协作偏好',
      empty: '当前设置下不注入文本：总开关已关闭，或四个维度都为空。',
    }
  }
  return {
    title: '不注入提示词 · 执行时直接读取',
    empty: '没有可读的硬门禁设置。',
    note: '由 Hook、回执校验与复盘建议直接读取，不进入提示词。',
  }
}

/** The right column of the policy editor: the text the engine will inject, rendered server-side. */
export const PolicyPreviewPane: React.FC<{
  policyId: PolicyId
  preview: PolicyPreviewResponse | null
  loading: boolean
  error: string | null
  mode: AntiLazinessMode
  onModeChange: (mode: AntiLazinessMode) => void
}> = ({ policyId, preview, loading, error, mode, onModeChange }) => {
  const toast = useToast()

  const availableModes = useMemo<AntiLazinessMode[]>(() => {
    if (policyId !== 'anti_laziness') return []
    const modeMap = preview?.preview_modes
    if (!modeMap) return ['execution', 'baseline']
    const present = MODE_ORDER.filter((m) => Object.prototype.hasOwnProperty.call(modeMap, m))
    return present.length > 0 ? present : ['execution', 'baseline']
  }, [policyId, preview?.preview_modes])

  const activeMode: AntiLazinessMode =
    policyId === 'anti_laziness' && availableModes.includes(mode) ? mode : 'execution'

  const copyMeta = policyCopy(policyId, activeMode)
  const displayText =
    preview && preview.ok
      ? policyId === 'anti_laziness' &&
        preview.preview_modes &&
        Object.prototype.hasOwnProperty.call(preview.preview_modes, activeMode)
        ? preview.preview_modes[activeMode]
        : preview.preview_text
      : ''

  const copy = async () => {
    if (!displayText) return
    try {
      await navigator.clipboard.writeText(displayText)
      toast.push('预览文本已复制')
    } catch {
      toast.push({ message: '浏览器没有允许访问剪贴板，请直接选中文本复制', tone: 'warn' })
    }
  }

  return (
    <section
      className="flex h-[60vh] min-h-0 flex-col overflow-hidden rounded-[var(--radius-control)] border border-line bg-bg-sunk md:h-auto"
      aria-label="注入文本预览"
    >
      {/* One row when everything fits; on narrow screens the title keeps its own row instead of squeezing the mode tabs into two. */}
      <div className="flex min-h-9 shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b border-line px-3">
        <span className="min-w-0 truncate text-[12px] font-semibold text-ink">{copyMeta.title}</span>
        {loading && <span className="text-[11px] text-ink-4">预览同步中…</span>}
        {policyId === 'anti_laziness' && (
          <PillTabs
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
          title="复制预览文本"
          className={`icon-button shrink-0 ${policyId === 'anti_laziness' ? '' : 'ml-auto'}`}
        >
          <Copy className="size-3.5" />
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto p-3">
        {error ? (
          <p className="text-[12.5px] text-hot">预览请求失败：{error}</p>
        ) : preview && preview.ok ? (
          <pre className="m-0 whitespace-pre-wrap break-words font-mono text-[12.5px] leading-5 text-ink">
            {displayText || <span className="font-sans text-ink-3">{copyMeta.empty}</span>}
          </pre>
        ) : preview && !preview.ok ? (
          <p className="text-[12.5px] text-ink-3">修正左侧校验问题后显示预览。</p>
        ) : (
          <p className="text-[12.5px] text-ink-3">{loading ? '正在向后端请求预览…' : '等待预览…'}</p>
        )}
      </div>
      {copyMeta.note && (
        <div className="shrink-0 space-y-1 border-t border-line px-3 py-2 text-[12px] leading-5">
          <p className="text-ink-3">{copyMeta.note}</p>
        </div>
      )}
    </section>
  )
}
