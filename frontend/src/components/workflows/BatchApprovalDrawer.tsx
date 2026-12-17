import React, { useEffect, useState } from 'react'
import { AlertTriangle, Check, FileText, Loader2 } from 'lucide-react'
import { formatDateYMD, formatRunnerMode } from '../../lib/labels'
import { isTextEditableTarget } from '../../lib/useListKeyboardNav'
import type { PlannedWrite, WorkflowRunRecord } from '../../types'
import { CopyButton } from '../CodeBlock'
import { MarkdownView } from '../MarkdownView'
import { ConfirmButton } from '../ui/ConfirmButton'
import { SlideOverDrawer } from '../ui/SlideOverDrawer'
import { RunStatusPill } from './RunStatusPill'
import { SkillUpdatePanel } from './SkillUpdatePanel'

const SENSITIVE_ACTIONS = new Set(['delete', 'overwrite', 'replace', 'remove'])

function targetKindLabel(pw: PlannedWrite): string {
  if (pw.target_kind === 'skill_improvement') {
    return pw.action === 'update' ? '优化 Skill' : '新建 Skill'
  }
  if (pw.target_kind === 'flywheel_rule') {
    return '避坑规则'
  }
  return '知识笔记'
}

function isSensitivePlannedWrite(pw: PlannedWrite): boolean {
  return (
    Boolean(pw.approval_reason) ||
    pw.target_kind === 'skill_improvement' ||
    SENSITIVE_ACTIONS.has((pw.action || '').toLowerCase())
  )
}

/**
 * Focused split-pane batch approval workbench built on `SlideOverDrawer` (`max-w-[980px]`).
 * Left column lists planned writes with select-all + sensitivity markers;
 * right column renders full-height Markdown preview, copyable path, side effects,
 * and SkillUpdatePanel without cramped scroll caps.
 */
export const BatchApprovalDrawer: React.FC<{
  run: WorkflowRunRecord | null
  open: boolean
  approvedIndices: number[]
  busy: boolean
  feishuLabel: string
  onClose: () => void
  onToggleIndex: (idx: number) => void
  onSelectAll: (selectAll: boolean) => void
  onApprove: () => void
  onReject: () => void
}> = ({
  run,
  open,
  approvedIndices,
  busy,
  feishuLabel,
  onClose,
  onToggleIndex,
  onSelectAll,
  onApprove,
  onReject,
}) => {
  const [activeIdx, setActiveIdx] = useState(0)

  const total = run?.planned_writes.length ?? 0
  const selectedCount = approvedIndices.length
  const allSelected = total > 0 && selectedCount === total
  const noneSelected = selectedCount === 0

  useEffect(() => {
    setActiveIdx(0)
  }, [run?.run_id])

  useEffect(() => {
    if (total > 0 && activeIdx >= total) {
      setActiveIdx(total - 1)
    }
  }, [total, activeIdx])

  useEffect(() => {
    if (!open || !run) return
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && !busy && !noneSelected) {
        if (isTextEditableTarget(e.target)) return
        e.preventDefault()
        onApprove()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, run, busy, noneSelected, onApprove])

  if (!run) {
    return (
      <SlideOverDrawer
        open={false}
        onClose={onClose}
        title=""
        widthClass="max-w-[980px]"
        bodyClassName="p-0"
      >
        {null}
      </SlideOverDrawer>
    )
  }

  const batchDate = run.batch_date || formatDateYMD(run.started_at)
  const safeActiveIdx = total > 0 ? Math.min(activeIdx, total - 1) : 0
  const activePw = run.planned_writes[safeActiveIdx] ?? null
  const activeChecked = activePw ? approvedIndices.includes(safeActiveIdx) : false
  const isActiveSkillUpdate =
    activePw?.target_kind === 'skill_improvement' && activePw.action === 'update'

  const footer = (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div
        className="text-[12px] text-ink-3 min-w-0 truncate"
        data-testid={open ? 'feishu-link-status' : undefined}
      >
        <span className="text-ink-4">飞书审批：</span>
        <span>{feishuLabel}</span>
      </div>

      <div className="flex flex-wrap items-center gap-2 ml-auto">
        <ConfirmButton
          label="整批放弃"
          confirmLabel="确认整批放弃？"
          disabled={busy}
          onConfirm={onReject}
          title="放弃本批所有写入计划，会话将退回待整理队列"
          className="h-8 px-3 rounded-[var(--radius-control)] border border-line-strong bg-surface text-[12px] font-medium text-ink-2 hover:border-hot/50 hover:text-hot disabled:opacity-50"
          confirmClassName="h-8 px-3 rounded-[var(--radius-control)] border border-hot bg-hot text-hot-contrast text-[12px] font-semibold"
        />
        <button
          type="button"
          onClick={onApprove}
          disabled={busy || noneSelected}
          title={noneSelected ? '请至少勾选 1 项写入建议' : '快捷键 Cmd/Ctrl + Enter'}
          className="pressable inline-flex items-center gap-1.5 h-8 px-3.5 rounded-[var(--radius-control)] bg-ok text-ok-contrast text-[12.5px] font-semibold hover:opacity-90 disabled:opacity-45"
        >
          {busy ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <Check className="w-3.5 h-3.5" />
          )}
          <span className="num">
            {busy
              ? '正在写入…'
              : noneSelected
                ? '请至少勾选 1 项'
                : `同意并写入 (${selectedCount}/${total})`}
          </span>
          {!busy && !noneSelected && (
            <kbd className="hidden sm:inline-flex items-center rounded bg-black/15 px-1 py-0.5 font-mono text-[10px] font-normal">
              ⌘↵
            </kbd>
          )}
        </button>
      </div>
    </div>
  )

  return (
    <SlideOverDrawer
      open={open}
      onClose={onClose}
      widthClass="max-w-[980px]"
      bodyClassName="p-0"
      badges={
        <>
          <RunStatusPill status={run.status} />
          <span className="chip num">
            {batchDate}
            {run.batch_seq ? ` #${String(run.batch_seq).padStart(2, '0')}` : ''}
          </span>
          <span className="text-[11.5px] text-ink-4">
            {formatRunnerMode(run.runner_mode)}
          </span>
        </>
      }
      title={`批次写入审批（共 ${total} 项建议）`}
      subtitle="逐项审阅拟落盘的知识笔记、避坑规则与 Skill 变更；勾选同意后才会执行写入核验。"
      nav={
        total > 1
          ? {
              index: safeActiveIdx,
              total,
              onNavigate: setActiveIdx,
            }
          : undefined
      }
      footer={footer}
    >
      {total === 0 ? (
        <div className="p-10 text-center text-[13px] text-ink-4">
          本批没有待审批的写入建议。
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-[340px_minmax(0,1fr)] lg:h-full">
          {/* Left column: select-all header + scrollable checklist */}
          <div className="flex flex-col border-b lg:border-b-0 lg:border-r border-line bg-surface-2/65 lg:min-h-0">
            <div className="shrink-0 flex items-center justify-between gap-2 border-b border-line-soft px-4 py-2.5">
              <label className="inline-flex items-center gap-2 text-[12px] font-medium text-ink-2 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={allSelected}
                  ref={(el) => {
                    if (el) el.indeterminate = selectedCount > 0 && !allSelected
                  }}
                  onChange={() => onSelectAll(!allSelected)}
                  className="size-3.5 accent-accent cursor-pointer"
                />
                <span className="num">
                  已勾选 {selectedCount} / {total}
                </span>
              </label>
              {total > 1 && (
                <button
                  type="button"
                  onClick={() => onSelectAll(!allSelected)}
                  className="pressable text-[11.5px] font-medium text-accent-ink hover:underline"
                >
                  {allSelected ? '取消全选' : '全部勾选'}
                </button>
              )}
            </div>

            <div className="divide-y divide-line-soft lg:flex-1 lg:overflow-y-auto overscroll-contain">
              {run.planned_writes.map((pw, pIdx) => {
                const checked = approvedIndices.includes(pIdx)
                const isActive = pIdx === safeActiveIdx
                const sensitive = isSensitivePlannedWrite(pw)
                return (
                  <div
                    key={`${pw.target_kind}-${pw.relative_path || pw.title}-${pIdx}`}
                    data-active={isActive ? 'true' : undefined}
                    onClick={() => setActiveIdx(pIdx)}
                    className={`wb-row px-4 py-3 flex items-start gap-2.5 cursor-pointer ${
                      checked ? '' : 'opacity-65'
                    }`}
                  >
                    <input
                      type="checkbox"
                      aria-label={`勾选写入：${pw.title}`}
                      checked={checked}
                      onClick={(e) => e.stopPropagation()}
                      onChange={() => onToggleIndex(pIdx)}
                      className="mt-1 size-3.5 shrink-0 accent-accent cursor-pointer"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span
                          className={`inline-flex shrink-0 items-center rounded-[var(--radius-mark)] px-1.5 py-0.5 text-[10.5px] font-medium ${
                            pw.target_kind === 'skill_improvement'
                              ? 'bg-accent-soft text-accent-ink'
                              : pw.target_kind === 'flywheel_rule'
                                ? 'bg-amber-soft text-amber-ink'
                                : 'bg-bg-sunk text-ink-3'
                          }`}
                        >
                          {targetKindLabel(pw)}
                        </span>
                        {sensitive && (
                          <span
                            title={pw.approval_reason || '敏感写入，需人工确认'}
                            className="inline-flex size-2 shrink-0 rounded-full bg-amber"
                          />
                        )}
                      </div>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          setActiveIdx(pIdx)
                        }}
                        className="mt-1 block w-full text-left text-[13px] font-medium leading-snug text-ink line-clamp-2 hover:text-accent focus-visible:outline-none"
                      >
                        {pw.title}
                      </button>
                      {pw.relative_path && (
                        <div className="mono mt-0.5 truncate text-[11px] text-ink-4">
                          {pw.relative_path}
                        </div>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </div>

          {/* Right column: generous full-height preview pane */}
          <div className="bg-surface px-5 sm:px-6 py-5 lg:min-h-0 lg:overflow-y-auto overscroll-contain">
            {activePw && (
              <div key={safeActiveIdx} className="animate-tab-enter space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-3 pb-3.5 border-b border-line-soft">
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={`chip ${
                          activePw.target_kind === 'skill_improvement'
                            ? 'bg-accent-soft text-accent-ink border-accent/30 font-semibold'
                            : activePw.target_kind === 'flywheel_rule'
                              ? 'bg-amber-soft text-amber-ink border-amber/35 font-medium'
                              : ''
                        }`}
                      >
                        {targetKindLabel(activePw)}
                      </span>
                      {activePw.action && (
                        <span className="chip mono">{activePw.action}</span>
                      )}
                      {isSensitivePlannedWrite(activePw) && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-amber-soft px-2 py-0.5 text-[11px] font-medium text-amber-ink">
                          <span className="size-1.5 rounded-full bg-amber" />
                          需确认
                        </span>
                      )}
                    </div>
                    <h3 className="text-[16.5px] font-semibold leading-snug text-ink break-words">
                      {activePw.title}
                    </h3>
                  </div>

                  <label className="pressable inline-flex shrink-0 items-center gap-2 rounded-[var(--radius-control)] border border-line bg-surface-2 px-3 py-1.5 text-[12px] font-medium text-ink-2 cursor-pointer hover:border-line-strong">
                    <input
                      type="checkbox"
                      checked={activeChecked}
                      onChange={() => onToggleIndex(safeActiveIdx)}
                      className="size-3.5 accent-accent cursor-pointer"
                    />
                    <span>{activeChecked ? '已同意写入' : '本次跳过'}</span>
                  </label>
                </div>

                {activePw.relative_path && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-control)] border border-line-soft bg-bg-sunk/60 px-3 py-2">
                    <span className="mono min-w-0 flex-1 break-all text-[12px] text-accent-ink">
                      {activePw.relative_path}
                    </span>
                    <CopyButton
                      text={activePw.relative_path}
                      label="复制路径"
                      className="shrink-0 !h-6 !text-[11px]"
                    />
                  </div>
                )}

                {activePw.approval_reason && (
                  <div className="flex items-start gap-2 rounded-[var(--radius-tile)] border border-amber/40 bg-amber-soft/75 px-3.5 py-2.5 text-[12.5px] text-amber-ink">
                    <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                    <div>
                      <span className="font-semibold">需确认原因：</span>
                      <span>{activePw.approval_reason}</span>
                    </div>
                  </div>
                )}

                {activePw.summary && (
                  <p className="text-[13px] leading-relaxed text-ink-2">
                    {activePw.summary}
                  </p>
                )}

                {(activePw.side_effects ?? []).length > 0 && (
                  <div className="space-y-2">
                    {(activePw.side_effects ?? []).map((effect, effectIdx) => (
                      <div
                        key={`${effect.target_path}-${effectIdx}`}
                        className="rounded-[var(--radius-control)] border border-accent/25 bg-accent-softer px-3.5 py-2.5 space-y-1"
                      >
                        <div className="text-[11.5px] font-semibold text-accent-ink">
                          {effect.status === 'already_present'
                            ? '索引已登记，本次无新增'
                            : '随本次批准同步项目笔记索引'}
                        </div>
                        <div className="mono text-[11px] text-ink-3 break-all">
                          {effect.target_path}
                        </div>
                        {effect.entry_preview && (
                          <div className="mono text-[11px] text-ink-2 break-words pt-0.5">
                            {effect.entry_preview}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {activePw.content_preview && (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-ink-2">
                        <FileText className="w-3.5 h-3.5 text-ink-4" />
                        <span>
                          {isActiveSkillUpdate
                            ? '新增小节（追加到文件末尾，原有内容不动）'
                            : '拟写入内容预览'}
                        </span>
                      </span>
                      <CopyButton
                        text={activePw.content_preview}
                        label="复制内容"
                        className="!h-6 !text-[11px]"
                      />
                    </div>
                    <div className="rounded-[var(--radius-tile)] border border-line bg-bg-sunk/40 p-4">
                      <MarkdownView content={activePw.content_preview} />
                    </div>
                  </div>
                )}

                {isActiveSkillUpdate && <SkillUpdatePanel pw={activePw} />}
              </div>
            )}
          </div>
        </div>
      )}
    </SlideOverDrawer>
  )
}
