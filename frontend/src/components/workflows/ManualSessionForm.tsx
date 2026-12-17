import React, { useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { dictLabel, useDicts } from '../../lib/DictsContext'
import { CLIENT_LABELS } from '../../lib/labels'

export interface ManualSessionInput {
  client: string
  title: string
  summary: string
}

const CLIENT_OPTIONS = ['codex', 'claude-code', 'claude', 'antigravity', 'generic'] as const
const LAST_CLIENT_STORAGE_KEY = 'flywheel-manual-client'

/**
 * Self-contained manual session quick-entry form.
 * Auto-focuses the title input when opened, closes on Escape, and preserves draft text
 * while collapsed.
 */
export const ManualSessionForm: React.FC<{
  open?: boolean
  busy: boolean
  onClose?: () => void
  onSubmit: (data: ManualSessionInput) => Promise<boolean> | boolean
}> = ({ open = true, busy, onClose, onSubmit }) => {
  const dicts = useDicts()
  const titleRef = useRef<HTMLInputElement>(null)
  const [client, setClient] = useState(() => {
    try {
      return localStorage.getItem(LAST_CLIENT_STORAGE_KEY) || 'claude-code'
    } catch {
      return 'claude-code'
    }
  })
  const [title, setTitle] = useState('')
  const [summary, setSummary] = useState('')

  useEffect(() => {
    if (!open) return
    const timer = window.setTimeout(() => titleRef.current?.focus(), 140)
    return () => window.clearTimeout(timer)
  }, [open])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    const cleanTitle = title.trim()
    if (!cleanTitle) return
    const ok = await onSubmit({ client, title: cleanTitle, summary: summary.trim() })
    if (ok) {
      setTitle('')
      setSummary('')
      onClose?.()
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && onClose) {
          e.stopPropagation()
          onClose()
        }
      }}
      className="card p-4 grid grid-cols-1 md:grid-cols-12 gap-3"
    >
      <div className="md:col-span-2">
        <label className="block text-[11.5px] text-ink-4 mb-1">来源工具</label>
        <select
          value={client}
          onChange={(e) => setClient(e.target.value)}
          className="field-input w-full h-8 px-2.5 text-[12px]"
        >
          {CLIENT_OPTIONS.map((key) => (
            <option key={key} value={key}>
              {dictLabel(dicts, 'client_type', key, CLIENT_LABELS[key] || key)}
            </option>
          ))}
        </select>
      </div>
      <div className="md:col-span-4">
        <label className="block text-[11.5px] text-ink-4 mb-1">这件事的标题</label>
        <input
          ref={titleRef}
          required
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="例如：排查接口超时并加上重试机制"
          className="field-input w-full h-8 px-2.5 text-[12px]"
        />
      </div>
      <div className="md:col-span-4">
        <label className="block text-[11.5px] text-ink-4 mb-1">关键结论（选填）</label>
        <input
          value={summary}
          onChange={(e) => setSummary(e.target.value)}
          placeholder="一句话记下踩坑原因和有效解法"
          className="field-input w-full h-8 px-2.5 text-[12px]"
        />
      </div>
      <div className="md:col-span-2 flex items-end">
        <button
          type="submit"
          disabled={busy || !title.trim()}
          className="pressable inline-flex items-center justify-center gap-1.5 w-full h-8 rounded-[var(--radius-control)] bg-accent text-accent-contrast text-[12px] font-medium hover:bg-accent-ink disabled:opacity-50"
        >
          {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
          <span>加入待整理</span>
        </button>
      </div>
    </form>
  )
}
