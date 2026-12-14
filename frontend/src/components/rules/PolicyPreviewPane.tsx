import React from 'react'
import { Copy } from 'lucide-react'
import type { AntiLazinessMode } from '../../lib/policyPreview'
import { PillTabs } from '../PageLayout'
import { useToast } from '../ui/Toast'
import type { PolicyDraftPreview } from './PolicyYamlTab'
import type { PolicyId } from './policyYamlModel'

const MODES: Array<{ key: AntiLazinessMode; label: string }> = [
  { key: 'execution', label: '基线 + 执行' },
  { key: 'baseline', label: '仅基线' },
]

/** The right column of the policy editor: the text the engine injects, as the console renders the draft. */
export const PolicyPreviewPane: React.FC<{
  policyId: PolicyId
  preview: PolicyDraftPreview | null
  mode: AntiLazinessMode
  onModeChange: (mode: AntiLazinessMode) => void
}> = ({ policyId, preview, mode, onModeChange }) => {
  const toast = useToast()
  const fallbacks = preview?.fallbackPaths.length ?? 0

  const copy = async () => {
    if (!preview) return
    try {
      await navigator.clipboard.writeText(preview.text)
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
        <span className="min-w-0 truncate text-[12px] font-semibold text-ink">
          {preview?.title ?? '注入文本预览'}
        </span>
        {policyId === 'anti_laziness' && (
          <PillTabs
            className="ml-auto shrink-0"
            items={MODES}
            active={mode}
            onChange={(key) => {
              const next = MODES.find((item) => item.key === key)
              if (next) onModeChange(next.key)
            }}
          />
        )}
        <button
          type="button"
          onClick={copy}
          disabled={!preview?.text}
          title="复制预览文本"
          className={`icon-button shrink-0 ${policyId === 'anti_laziness' ? '' : 'ml-auto'}`}
        >
          <Copy className="size-3.5" />
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto p-3">
        {preview ? (
          <pre className="m-0 whitespace-pre-wrap break-words font-mono text-[12.5px] leading-5 text-ink">
            {preview.text || <span className="font-sans text-ink-3">{preview.empty}</span>}
          </pre>
        ) : (
          <p className="text-[12.5px] text-ink-3">修正语法错误后显示预览。</p>
        )}
      </div>
      {(fallbacks > 0 || Boolean(preview?.note)) && (
        <div className="shrink-0 space-y-1 border-t border-line px-3 py-2 text-[12px] leading-5">
          {fallbacks > 0 && (
            <p className="text-amber-ink">
              有 {fallbacks} 个字段将从覆盖文件里移除、回退到下层配置；控制台看不到下层的取值，保存后才能看到最终文本。
            </p>
          )}
          {preview?.note && <p className="text-ink-3">{preview.note}</p>}
        </div>
      )}
    </section>
  )
}
