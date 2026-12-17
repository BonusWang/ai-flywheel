import React from 'react'
import { ArrowUpRight, CheckCheck } from 'lucide-react'
import { dictLabel, useDicts } from '../../lib/DictsContext'
import {
  CLIENT_LABELS,
  DISSENT_STATUS_LABELS,
  RETRO_KIND_LABELS,
  RULE_STATUS_LABELS,
  formatShanghaiTimestamp,
  labelOf,
} from '../../lib/labels'
import type { DissentRecord, MistakeObservation, RetroItem } from '../../types'
import { StatusBadge } from '../StatusBadge'
import { SlideOverDrawer, type DrawerNavProps } from '../ui/SlideOverDrawer'
import { DISSENT_TARGET_LABELS, type RetroGroup } from './cluesUtils'

export type ClueDetailTarget =
  | { kind: 'observation'; obs: MistakeObservation }
  | { kind: 'dissent'; dissent: DissentRecord }
  | { kind: 'retro'; group: RetroGroup }

/** Safely reads backend-enriched `target_status` via a narrow type intersection. */
export function getDissentTargetStatus(d: DissentRecord): string {
  const rec = d as DissentRecord & { target_status?: unknown }
  return typeof rec.target_status === 'string' ? rec.target_status : ''
}

export const ClueDetailDrawer: React.FC<{
  target: ClueDetailTarget | null
  open: boolean
  onClose: () => void
  nav?: DrawerNavProps
  busy?: boolean
  onPromoteObservation?: (obsId: string) => void
  onArchiveObservation?: (obsId: string) => void
  onDissentStatus?: (dissentId: string, status: 'merged' | 'dismissed') => void
  onPromoteRetroGroup?: (ids: string[]) => void
  onRetroGroupStatus?: (ids: string[], status: RetroItem['status']) => void
}> = ({
  target,
  open,
  onClose,
  nav,
  busy = false,
  onPromoteObservation,
  onArchiveObservation,
  onDissentStatus,
  onPromoteRetroGroup,
  onRetroGroupStatus,
}) => {
  const dicts = useDicts()

  if (!target) {
    return (
      <SlideOverDrawer open={false} onClose={onClose} title="">
        {null}
      </SlideOverDrawer>
    )
  }

  if (target.kind === 'observation') {
    const { obs } = target
    const highPriority = obs.severity_grade === 'red_silent' || obs.occurrence_count >= 3
    return (
      <SlideOverDrawer
        open={open}
        onClose={onClose}
        nav={nav}
        widthClass="max-w-[580px]"
        badges={
          <>
            <StatusBadge status={obs.severity_grade} />
            <StatusBadge status={obs.status} />
            <span className="chip num">复现 {obs.occurrence_count}/3</span>
          </>
        }
        title={obs.title}
        subtitle={
          <div className="wb-meta num">
            <span>创建于 {formatShanghaiTimestamp(obs.created_at)}</span>
            {obs.updated_at && (
              <span className="wb-dot-sep">更新于 {formatShanghaiTimestamp(obs.updated_at)}</span>
            )}
          </div>
        }
        footer={
          obs.status === 'observing' && (onPromoteObservation || onArchiveObservation) ? (
            <div className="flex flex-wrap items-center justify-end gap-2">
              {onArchiveObservation && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onArchiveObservation(obs.obs_id)}
                  title="归档为一次性噪音（5秒内可撤销）"
                  className="btn-secondary !h-8 !px-3"
                >
                  归档
                </button>
              )}
              {onPromoteObservation && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onPromoteObservation(obs.obs_id)}
                  className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12.5px]"
                >
                  <ArrowUpRight className="w-3.5 h-3.5" />
                  <span>{highPriority ? '升为规则' : '提前升规则'}</span>
                </button>
              )}
            </div>
          ) : undefined
        }
      >
        <div className="space-y-5 text-[13px]">
          <section className="space-y-2">
            <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
              根因与正确做法
            </h3>
            <div className="rounded-[var(--radius-tile)] bg-bg-sunk/65 border border-line-soft p-3.5 space-y-3">
              <div>
                <div className="text-[11px] text-ink-4">根因标识</div>
                <div className="mono text-[12px] text-ink-2 mt-0.5 break-all">
                  {obs.root_cause_key}
                </div>
              </div>
              <div>
                <div className="text-[11px] text-ink-4">思维根因</div>
                <p className="text-ink-2 mt-0.5 leading-relaxed whitespace-pre-wrap break-words">
                  {obs.thinking_root_cause || '暂未填写'}
                </p>
              </div>
              <div>
                <div className="text-[11px] text-ink-4">正确做法</div>
                <p className="text-ink mt-0.5 leading-relaxed whitespace-pre-wrap break-words">
                  {obs.truth || '暂未填写'}
                </p>
              </div>
            </div>
          </section>

          <section className="space-y-2 pt-4 border-t border-line-soft">
            <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
              关联会话与记录信息
            </h3>
            <dl className="space-y-2.5 text-[12px]">
              <div>
                <dt className="text-[11px] text-ink-4">关联会话 ({obs.session_keys.length})</dt>
                <dd className="mt-1 flex flex-wrap gap-1.5">
                  {obs.session_keys.length > 0 ? (
                    obs.session_keys.map((sk) => (
                      <span key={sk} className="chip mono text-[11px] text-ink-2">
                        {sk}
                      </span>
                    ))
                  ) : (
                    <span className="text-ink-4">无记录</span>
                  )}
                </dd>
              </div>
              <div>
                <dt className="text-[11px] text-ink-4">错题 ID</dt>
                <dd className="mono text-ink-3 break-all">{obs.obs_id}</dd>
              </div>
            </dl>
          </section>
        </div>
      </SlideOverDrawer>
    )
  }

  if (target.kind === 'dissent') {
    const { dissent: d } = target
    const targetTypeLabel = dictLabel(
      dicts,
      'entity_type',
      d.target_type,
      DISSENT_TARGET_LABELS[d.target_type] || d.target_type
    )
    const targetStatus = getDissentTargetStatus(d)
    return (
      <SlideOverDrawer
        open={open}
        onClose={onClose}
        nav={nav}
        widthClass="max-w-[580px]"
        badges={
          <>
            <StatusBadge status={d.status} />
            <span className="chip">{targetTypeLabel}</span>
            {targetStatus && (
              <span className="chip">
                目标状态：
                {dictLabel(
                  dicts,
                  'rule_status',
                  targetStatus,
                  RULE_STATUS_LABELS[targetStatus] || targetStatus
                )}
              </span>
            )}
          </>
        }
        title={d.counter_claim}
        subtitle={
          <div className="wb-meta">
            <span>
              {targetTypeLabel}：{d.target_title || d.target_id}
            </span>
            <span className="wb-dot-sep num">{formatShanghaiTimestamp(d.created_at)}</span>
          </div>
        }
        footer={
          d.status === 'open' && onDissentStatus ? (
            <div className="flex flex-wrap items-center justify-end gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => onDissentStatus(d.dissent_id, 'dismissed')}
                className="btn-secondary !h-8 !px-3"
              >
                忽略
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => onDissentStatus(d.dissent_id, 'merged')}
                className="pressable inline-flex items-center gap-1.5 h-8 px-3.5 rounded-[var(--radius-control)] bg-ok-soft text-ok-ink border border-ok/25 text-[12.5px] font-medium hover:opacity-90 disabled:opacity-50"
              >
                <CheckCheck className="w-3.5 h-3.5" />
                已纳入规则
              </button>
            </div>
          ) : undefined
        }
      >
        <div className="space-y-5 text-[13px]">
          <section className="space-y-2">
            <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
              反例与适用边界
            </h3>
            <div className="rounded-[var(--radius-tile)] bg-bg-sunk/65 border border-line-soft p-3.5 space-y-3">
              <div>
                <div className="text-[11px] text-ink-4">完整反例说明</div>
                <p className="text-ink mt-0.5 leading-relaxed whitespace-pre-wrap break-words">
                  {d.counter_claim}
                </p>
              </div>
              <div>
                <div className="text-[11px] text-ink-4">适用边界</div>
                <p className="text-ink-2 mt-0.5 leading-relaxed whitespace-pre-wrap break-words">
                  {d.condition_scope || '未限定特定边界'}
                </p>
              </div>
            </div>
          </section>

          <section className="space-y-2 pt-4 border-t border-line-soft">
            <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
              关联目标与证据
            </h3>
            <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-5 gap-y-2.5 text-[12px]">
              <div className="sm:col-span-2">
                <dt className="text-[11px] text-ink-4">关联目标</dt>
                <dd className="mt-0.5 text-ink-2 flex flex-wrap items-center gap-2">
                  <span>{d.target_title || d.target_id}</span>
                  {targetStatus && (
                    <StatusBadge status={targetStatus} dictType="rule_status" variant="dot" />
                  )}
                </dd>
              </div>
              <div>
                <dt className="text-[11px] text-ink-4">目标 ID</dt>
                <dd className="mono text-ink-3 break-all">{d.target_id}</dd>
              </div>
              <div>
                <dt className="text-[11px] text-ink-4">处理状态</dt>
                <dd className="text-ink-2">{DISSENT_STATUS_LABELS[d.status] || d.status}</dd>
              </div>
              {d.evidence_pointer && (
                <div className="sm:col-span-2">
                  <dt className="text-[11px] text-ink-4">证据指针</dt>
                  <dd className="mono text-ink-2 break-all">{d.evidence_pointer}</dd>
                </div>
              )}
              {d.session_key && (
                <div className="sm:col-span-2">
                  <dt className="text-[11px] text-ink-4">来源会话</dt>
                  <dd className="mono text-ink-2 break-all">{d.session_key}</dd>
                </div>
              )}
              <div>
                <dt className="text-[11px] text-ink-4">分歧 ID</dt>
                <dd className="mono text-ink-3 break-all">{d.dissent_id}</dd>
              </div>
            </dl>
          </section>
        </div>
      </SlideOverDrawer>
    )
  }

  // Retro group
  const { group } = target
  const item = group.latest
  const isOpen = item.status === 'open' || item.status === 'in_review'
  const detailEntries = item.detail ? Object.entries(item.detail) : []

  return (
    <SlideOverDrawer
      open={open}
      onClose={onClose}
      nav={nav}
      widthClass="max-w-[580px]"
      badges={
        <>
          <StatusBadge status={item.status} />
          {isOpen &&
            (group.hasQueuedSession ? (
              <span
                className="px-1.5 py-0.5 rounded bg-ok-soft text-ok-ink text-[11px] font-medium"
                title="关联会话当前在待提炼队列中，下次批次 P05 结算时将自动结案"
              >
                随下次沉淀自动结算
              </span>
            ) : (
              <span
                className="px-1.5 py-0.5 rounded bg-bg-sunk border border-line-soft text-ink-3 text-[11px] font-medium"
                title="关联会话不在待提炼队列中，不会自动结算，需人工处置"
              >
                无关联待审会话
              </span>
            ))}
          <span className="chip">
            {dictLabel(dicts, 'signal_kind', item.kind, labelOf(RETRO_KIND_LABELS, item.kind))}
          </span>
          {group.count > 1 && (
            <span className="px-1.5 py-0.5 rounded bg-amber-soft text-amber-ink text-[11px] font-semibold num">
              同类 ×{group.count}
            </span>
          )}
        </>
      }
      title={group.advisory?.normalized_summary || item.summary}
      subtitle={
        <div className="wb-meta num">
          <span>最近上报 {formatShanghaiTimestamp(item.created_at)}</span>
          {group.maxAttempt > 0 && (
            <span className="wb-dot-sep">最高连试 {group.maxAttempt} 次</span>
          )}
        </div>
      }
      footer={
        isOpen && (onPromoteRetroGroup || onRetroGroupStatus) ? (
          <div className="flex flex-wrap items-center justify-end gap-2">
            {onRetroGroupStatus && (
              <button
                type="button"
                disabled={busy}
                onClick={() => onRetroGroupStatus(group.ids, 'dismissed')}
                className="btn-secondary !h-8 !px-3"
              >
                {group.count > 1 ? `整组忽略 (${group.count})` : '忽略'}
              </button>
            )}
            {onRetroGroupStatus && (
              <button
                type="button"
                disabled={busy}
                title="仅标记已处理并结案，不再送入下次沉淀"
                onClick={() => onRetroGroupStatus(group.ids, 'resolved')}
                className="pressable inline-flex items-center gap-1 h-8 px-3 rounded-[var(--radius-control)] bg-ok-soft text-ok-ink border border-ok/25 text-[12px] font-medium hover:opacity-90 disabled:opacity-50"
              >
                <CheckCheck className="w-3.5 h-3.5" />
                {group.count > 1 ? `整组已处理 (${group.count})` : '已人工处理'}
              </button>
            )}
            {onPromoteRetroGroup && (
              <button
                type="button"
                disabled={busy}
                onClick={() => onPromoteRetroGroup(group.ids)}
                className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12px]"
              >
                <ArrowUpRight className="w-3.5 h-3.5" />
                {group.count > 1 ? `整组转入错题池 (${group.count})` : '转入错题观察池'}
              </button>
            )}
          </div>
        ) : undefined
      }
    >
      <div className="space-y-5 text-[13px]">
        {group.advisory && (
          <div
            className={`rounded-[var(--radius-tile)] border px-3.5 py-2.5 text-[12.5px] space-y-1 ${
              group.advisory.verdict === 'keep'
                ? 'bg-accent-softer border-accent/25 text-ink-2'
                : group.advisory.verdict === 'ignore'
                  ? 'bg-bg-sunk/70 border-line text-ink-3'
                  : 'bg-amber-soft/50 border-amber/30 text-ink-2'
            }`}
          >
            <div className="font-semibold text-ink">系统建议：{group.advisory.verdict_label}</div>
            <p className="text-[12px]">{group.advisory.reason}</p>
          </div>
        )}

        <section className="space-y-2">
          <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
            原始异常摘要
          </h3>
          <p className="rounded-[var(--radius-tile)] bg-bg-sunk/65 border border-line-soft p-3.5 text-ink-2 leading-relaxed whitespace-pre-wrap break-words">
            {item.summary}
          </p>
        </section>

        <section className="space-y-2 pt-4 border-t border-line-soft">
          <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
            上报上下文
          </h3>
          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-5 gap-y-2.5 text-[12px]">
            <div>
              <dt className="text-[11px] text-ink-4">来源工具 / 客户端</dt>
              <dd className="text-ink-2 mt-0.5">
                {group.clients
                  .map((c) => dictLabel(dicts, 'client_type', c, labelOf(CLIENT_LABELS, c)))
                  .join('、')}
              </dd>
            </div>
            <div>
              <dt className="text-[11px] text-ink-4">合并条数</dt>
              <dd className="num text-ink-2 mt-0.5">{group.count} 条</dd>
            </div>
            {item.tool_name && (
              <div>
                <dt className="text-[11px] text-ink-4">触发工具名</dt>
                <dd className="mono text-ink-2 mt-0.5 break-all">{item.tool_name}</dd>
              </div>
            )}
            {item.rule_id && (
              <div>
                <dt className="text-[11px] text-ink-4">关联规则 ID</dt>
                <dd className="mono text-ink-2 mt-0.5 break-all">{item.rule_id}</dd>
              </div>
            )}
            <div className="sm:col-span-2">
              <dt className="text-[11px] text-ink-4">涉及会话 ({group.sessions.length})</dt>
              <dd className="mt-1 flex flex-wrap gap-1.5">
                {group.sessions.length > 0 ? (
                  group.sessions.map((s) => (
                    <span key={s} className="chip mono text-[11px] text-ink-2">
                      {s}
                    </span>
                  ))
                ) : (
                  <span className="text-ink-4">无关联会话</span>
                )}
              </dd>
            </div>
          </dl>
        </section>

        {detailEntries.length > 0 && (
          <section className="space-y-2 pt-4 border-t border-line-soft">
            <h3 className="text-[11.5px] font-semibold text-ink-4 uppercase tracking-wide">
              详细载荷 (detail)
            </h3>
            <pre className="rounded-[var(--radius-tile)] bg-bg-sunk border border-line-soft p-3 mono text-[11.5px] text-ink-2 overflow-x-auto leading-relaxed">
              {JSON.stringify(item.detail, null, 2)}
            </pre>
          </section>
        )}
      </div>
    </SlideOverDrawer>
  )
}
