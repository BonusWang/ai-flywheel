import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Check, Copy } from 'lucide-react'
import { errorMessage } from '../../lib/errors'
import type { PolicySet } from '../../types'
import { Modal } from '../ui/Modal'
import {
  buildPreview,
  countCharacters,
  type AntiLazinessMode,
  type PreviewSegment,
  type StudioDraft,
} from './policyStudioModel'

const MODES: Array<{ key: AntiLazinessMode; label: string; note: string }> = [
  { key: 'baseline', label: '基线模式', note: '每次对话都注入：对话基线与协作偏好' },
  { key: 'execution', label: '执行模式', note: '任务命中触发词时，在基线之外追加执行规矩' },
]

const TAG_TONE: Record<PreviewSegment['tone'], string> = {
  accent: 'text-accent-ink',
  ink: 'text-ink',
  hot: 'text-hot',
}

/** Copy through the Clipboard API, falling back to a selection copy on an older or stricter browser. */
async function copyToClipboard(text: string): Promise<void> {
  let refusal = ''
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return
    } catch (error: unknown) {
      refusal = errorMessage(error, '')
    }
  }
  const holder = document.createElement('textarea')
  holder.value = text
  holder.setAttribute('readonly', '')
  holder.style.position = 'fixed'
  holder.style.opacity = '0'
  document.body.appendChild(holder)
  holder.select()
  const copied = document.execCommand('copy')
  holder.remove()
  if (!copied) {
    throw new Error(
      refusal
        ? `浏览器拒绝访问剪贴板（${refusal}）`
        : '浏览器不支持自动复制'
    )
  }
}

/**
 * "预览注入文本": what the engine will actually send to the model for the
 * chosen mode, assembled from the form as it stands now (unsaved edits
 * included) with the same renderers the backend uses, so what is read here is
 * what gets injected there.
 */
export const PolicyPreviewModal: React.FC<{
  open: boolean
  onClose: () => void
  draft: StudioDraft
  base: PolicySet
}> = ({ open, onClose, draft, base }) => {
  const [mode, setMode] = useState<AntiLazinessMode>('execution')
  const [notice, setNotice] = useState<{ tone: 'ok' | 'error'; text: string } | null>(null)
  const noticeTimer = useRef<number | null>(null)

  useEffect(() => {
    if (!open) return
    setNotice(null)
    return () => {
      if (noticeTimer.current) window.clearTimeout(noticeTimer.current)
    }
  }, [open])

  const preview = useMemo(() => buildPreview(draft, base, mode), [draft, base, mode])
  const characters = countCharacters(preview.text)

  const copy = async () => {
    try {
      await copyToClipboard(preview.text)
      setNotice({ tone: 'ok', text: '已复制到剪贴板' })
      if (noticeTimer.current) window.clearTimeout(noticeTimer.current)
      noticeTimer.current = window.setTimeout(() => setNotice(null), 1800)
    } catch (error: unknown) {
      setNotice({
        tone: 'error',
        text: `复制失败：${errorMessage(error, '浏览器未允许写入剪贴板')}，请手动选中文本复制。`,
      })
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="预览注入文本"
      subtitle="按当前内容实时拼装（含未保存修改），格式与开局注入给模型的文本一致"
      maxWidthClass="max-w-2xl"
      footer={
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2.5">
          <span
            role="status"
            className={`min-w-0 text-xs ${
              notice?.tone === 'error' ? 'break-words text-hot' : 'num text-ink-4'
            }`}
          >
            {notice ? notice.text : `约 ${characters} 字 · ${preview.segments.length} 段注入`}
          </span>
          <div className="flex items-center gap-2 sm:ml-auto">
            <button
              type="button"
              onClick={onClose}
              className="pressable h-8 rounded-[var(--radius-control)] border border-line bg-surface px-3.5 text-[12.5px] font-medium text-ink-2 hover:border-line-strong hover:text-ink"
            >
              关闭
            </button>
            <button
              type="button"
              onClick={copy}
              disabled={preview.segments.length === 0}
              className="btn-primary-action h-8 rounded-[var(--radius-control)] px-3.5 text-[12.5px]"
            >
              {notice?.tone === 'ok' ? (
                <Check className="h-3.5 w-3.5 animate-check-pop" />
              ) : (
                <Copy className="h-3.5 w-3.5" />
              )}
              <span>{notice?.tone === 'ok' ? '已复制' : '复制文本'}</span>
            </button>
          </div>
        </div>
      }
    >
      <div
        role="group"
        aria-label="注入模式"
        className="inline-flex items-center rounded-[var(--radius-control)] border border-line bg-bg-sunk p-0.5"
      >
        {MODES.map((option) => {
          const active = option.key === mode
          return (
            <button
              key={option.key}
              type="button"
              aria-pressed={active}
              onClick={() => setMode(option.key)}
              className={`pressable-sm h-7 rounded-[var(--radius-mark)] px-3 text-xs font-medium ${
                active ? 'bg-surface text-ink shadow-[var(--shadow-card)]' : 'text-ink-3 hover:text-ink'
              }`}
            >
              {option.label}
            </button>
          )
        })}
      </div>
      <p className="mt-2 text-xs text-ink-4">{MODES.find((option) => option.key === mode)?.note}</p>

      <div className="mt-3.5 rounded-[var(--radius-tile)] bg-bg-sunk p-4">
        {preview.segments.length === 0 ? (
          <p className="text-xs leading-relaxed text-ink-4">
            当前模式下没有可注入的内容：行为契约或协作偏好已关闭，或者条文都是空的。
          </p>
        ) : (
          <div className="space-y-2.5">
            {preview.segments.map((segment, index) => (
              <p key={`${index}:${segment.tag}`} className="mono break-words text-[12.5px] leading-relaxed">
                <span className={`font-semibold ${TAG_TONE[segment.tone]}`}>{segment.tag}</span>{' '}
                <span className="text-ink-2">{segment.body}</span>
              </p>
            ))}
          </div>
        )}
      </div>
    </Modal>
  )
}
