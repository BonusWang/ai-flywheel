import React from 'react'
import type { PolicySet } from '../../types'
import { PolicyEditableList } from './PolicyEditableList'
import { PolicySourceMark } from './PolicySourceMark'
import { filledCount, type PolicyDraftUpdater, type StudioDraft } from './policyStudioModel'

const SegmentHeader: React.FC<{ title: string; hint: string; count: number; mark?: React.ReactNode }> = ({
  title,
  hint,
  count,
  mark,
}) => (
  <div className="flex items-baseline justify-between gap-3 pb-1">
    <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
      <h3 className="text-[15.5px] font-semibold text-ink sm:text-[13.5px]">{title}</h3>
      <span className="text-xs text-ink-4">{hint}</span>
      {mark}
    </div>
    <span className="num shrink-0 text-xs text-ink-4">{count} 条</span>
  </div>
)

/**
 * Sub-view 2, "协作方式": the personal collaboration preferences on one sheet.
 * The address sits in the header because everything else is written to that
 * person. The left column holds how the AI should speak and think; the right
 * column holds the red lines, each marked with a 2px warm-red rule that lines
 * up with the column title and the "add" link.
 *
 * A section the web layer holds says so beside its title; the others keep
 * following the configuration files without a word.
 */
export const PolicyCollabView: React.FC<{
  draft: StudioDraft
  update: PolicyDraftUpdater
  policies: PolicySet
  addressInputRef: React.RefObject<HTMLInputElement | null>
  addressError: boolean
  onAddressEdit: () => void
  /** A reset that replaces the whole form is in flight: nothing may be edited until it answers. */
  locked?: boolean
}> = ({ draft, update, policies, addressInputRef, addressError, onAddressEdit, locked = false }) => {
  const preferences = draft.user_preferences
  const doc = policies.user_preferences
  const disabled = doc?.enabled === false

  return (
    <section
      role="tabpanel"
      id="studio-panel-collab"
      aria-labelledby="studio-tab-collab"
      className="card animate-tab-enter overflow-hidden"
    >
      <header className="flex flex-wrap items-center justify-between gap-x-5 gap-y-3 border-b border-line-soft px-5 py-4 sm:px-6">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
          <h2 className="text-[16px] leading-tight font-semibold text-ink sm:text-[15.5px]">
            个人协作偏好
          </h2>
          <span className="text-xs text-ink-4">
            定义称呼、表达习惯、思考方式与协作红线 · 点击条文直接修改
          </span>
        </div>
        <label className="inline-flex shrink-0 items-center gap-2.5">
          <span className="inline-flex items-center gap-1.5">
            <span className="text-xs text-ink-3">AI 称呼我为</span>
            <PolicySourceMark doc={doc} fields={['address_as']} />
          </span>
          <input
            ref={addressInputRef}
            type="text"
            value={preferences.addressAs}
            disabled={locked}
            onChange={(event) => {
              update('user_preferences', { addressAs: event.target.value })
              onAddressEdit()
            }}
            placeholder="例如：Developer"
            aria-invalid={addressError || undefined}
            title={preferences.addressAs}
            className={`field-input w-40 px-3 py-1.5 text-[13px] font-medium disabled:opacity-60 sm:w-36 ${
              addressError ? 'field-input-error' : ''
            }`}
          />
        </label>
      </header>

      {disabled && (
        <p className="border-t border-line-soft bg-bg-sunk/60 px-5 py-2 text-xs text-ink-3 sm:px-6">
          协作偏好已在配置文件中整体关闭：开局不再注入以下内容，修改仍会保存。
        </p>
      )}

      <div className="grid grid-cols-1 divide-y divide-line-soft lg:grid-cols-2 lg:divide-x lg:divide-y-0">
        <div className="divide-y divide-line-soft">
          <section className="p-5 sm:p-6">
            <SegmentHeader
              title="沟通表达"
              hint="开局自动注入"
              count={filledCount(preferences.expressionStyle)}
              mark={<PolicySourceMark doc={doc} fields={['expression_style']} />}
            />
            <div className="mt-1">
              <PolicyEditableList
                items={preferences.expressionStyle}
                onChange={(expressionStyle) => update('user_preferences', { expressionStyle })}
                ariaLabel="沟通表达"
                addLabel="添加一条沟通表达"
                placeholder="输入一条表达习惯，如：结论先行…"
                disabled={locked}
              />
            </div>
          </section>
          <section className="p-5 sm:p-6">
            <SegmentHeader
              title="思考判断"
              hint="遇到对应情形时照此判断"
              count={filledCount(preferences.thinkingFramework)}
              mark={<PolicySourceMark doc={doc} fields={['thinking_framework']} />}
            />
            <div className="mt-1">
              {/* The structure each row came in as travels with the row, so an untouched
                  row is saved back as the object it is. */}
              <PolicyEditableList
                items={preferences.thinkingFramework}
                trail={preferences.thinkingSources}
                onChange={(thinkingFramework, thinkingSources) =>
                  update('user_preferences', {
                    thinkingFramework,
                    thinkingSources: thinkingSources.map((source) => source ?? null),
                  })
                }
                ariaLabel="思考判断"
                addLabel="添加一条思考判断"
                placeholder="输入一条，如：排障时先定位根因再动手（收口：记下证据）…"
                disabled={locked}
              />
            </div>
          </section>
        </div>

        <section className="p-5 sm:p-6">
          <SegmentHeader
            title="协作红线"
            hint="真正不能碰的边界与必须先问的情形"
            count={filledCount(preferences.nonNegotiables)}
            mark={<PolicySourceMark doc={doc} fields={['non_negotiables']} />}
          />
          <div className="mt-1">
            <PolicyEditableList
              items={preferences.nonNegotiables}
              onChange={(nonNegotiables) => update('user_preferences', { nonNegotiables })}
              ariaLabel="协作红线"
              addLabel="添加一条协作红线"
              placeholder="输入一条不能碰的边界…"
              redline
              disabled={locked}
            />
          </div>
        </section>
      </div>
    </section>
  )
}
