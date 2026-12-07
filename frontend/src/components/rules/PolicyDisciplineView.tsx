import React, { useState } from 'react'
import { ChevronDown, Lock } from 'lucide-react'
import type { PolicySet } from '../../types'
import { Collapse } from '../ui/Collapse'
import { Switch } from '../ui/Switch'
import { PolicyEditableList } from './PolicyEditableList'
import { PolicySourceMark } from './PolicySourceMark'
import { PolicyTagList } from './PolicyTagList'
import {
  ALERT_ATTEMPT_RANGE,
  filledCount,
  guardrailFacts,
  storedStrings,
  switchedOn,
  type PolicyDraftUpdater,
  type StudioDraft,
} from './policyStudioModel'

/** The fixed invariants of the receipt gate: read by the engine, whatever any configuration says. */
const ALWAYS_ENFORCED = '空证据不得宣称 real 通过 · 必填检查项未通过不得标成功 · 写盘后强制回读比对'

/** The guardrail settings the web layer may hold, in the order they are shown. */
const GUARDRAIL_FIELDS = [
  'enabled',
  'retry_breaker.enabled',
  'retry_breaker.alert_at_attempt',
  'outcome_gate.require_evidence_for_applied_rules',
  'high_risk_patterns',
] as const

const ColumnHeader: React.FC<{
  title: string
  hint: string
  count: number
  /** The segment is switched off in the configuration files and is not injected. */
  dormant: boolean
  /** Shown when the web layer holds this column. */
  mark?: React.ReactNode
}> = ({ title, hint, count, dormant, mark }) => (
  <div className="flex items-baseline justify-between gap-3 pb-1">
    <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
      <h3 className="text-[15.5px] font-semibold text-ink sm:text-[13.5px]">{title}</h3>
      <span className="text-xs text-ink-4">{hint}</span>
      {mark}
      {dormant && (
        <span
          className="chip text-hot"
          title="这一段在配置文件里被停用，开局不会注入；网页端不提供它的开关。"
        >
          已在配置中停用 · 不注入
        </span>
      )}
    </div>
    <span className="num shrink-0 text-xs text-ink-4">{count} 条</span>
  </div>
)

/** One guardrail setting: what it does on the left, its control on the right. */
const SettingRow: React.FC<{
  title: string
  hint: React.ReactNode
  /** Switched off by the master switch, so the row's own setting is not in force. */
  ineffective?: boolean
  /** Shown when the web layer holds this setting. */
  mark?: React.ReactNode
  children: React.ReactNode
}> = ({ title, hint, ineffective, mark, children }) => (
  <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2.5 py-3.5">
    <div className="min-w-0 flex-1 basis-56">
      <div className="text-[13px] font-medium text-ink">
        {title}
        {mark && <span className="ml-2">{mark}</span>}
        {ineffective && (
          <span className="ml-2 text-xs font-normal text-amber-ink">总开关已关，暂不生效</span>
        )}
      </div>
      <p className="mt-0.5 text-xs leading-relaxed text-ink-4">{hint}</p>
    </div>
    <div className="flex shrink-0 items-center gap-2">{children}</div>
  </div>
)

/** A value between two bounds: buttons only, so the field can never hold a half-typed number. */
const Stepper: React.FC<{
  value: number
  onChange: (next: number) => void
  min: number
  max: number
  disabled?: boolean
}> = ({ value, onChange, min, max, disabled = false }) => {
  const button =
    'pressable-sm inline-flex h-full w-8 items-center justify-center text-ink-3 hover:bg-bg-sunk hover:text-ink disabled:opacity-30'
  return (
    <div
      role="group"
      aria-label="重复提醒阈值"
      className="inline-flex h-8 items-center overflow-hidden rounded-[var(--radius-control)] border border-line bg-surface"
    >
      <button
        type="button"
        aria-label="调低提醒阈值"
        disabled={disabled || value <= min}
        onClick={() => onChange(value - 1)}
        className={button}
      >
        <span aria-hidden="true" className="text-[15px] leading-none">
          −
        </span>
      </button>
      <span
        aria-live="polite"
        className="num w-9 border-x border-line-soft text-center text-[13px] font-medium leading-[30px] text-ink"
      >
        {value}
      </span>
      <button
        type="button"
        aria-label="调高提醒阈值"
        disabled={disabled || value >= max}
        onClick={() => onChange(value + 1)}
        className={button}
      >
        <span aria-hidden="true" className="text-[15px] leading-none">
          +
        </span>
      </button>
    </div>
  )
}

/**
 * Sub-view 1, "执行纪律": the behavior contract as one sheet. The baseline and
 * execution rules sit in two ruled columns; the guardrails (hard gates) rest
 * folded in a single quiet strip underneath, because they are set up once and
 * then left alone.
 *
 * Every control here writes a setting the engine really reads: the master
 * switch, the retry threshold and the rule-evidence gate are the three
 * configurable guardrails. What is fixed is stated as fixed, never drawn as a
 * switch that would change nothing.
 *
 * A setting the web layer holds says so beside its title; the others keep
 * following the configuration files without a word.
 */
export const PolicyDisciplineView: React.FC<{
  draft: StudioDraft
  update: PolicyDraftUpdater
  policies: PolicySet
  guardrailsOpen: boolean
  onGuardrailsOpenChange: (open: boolean) => void
  /** A reset that replaces the whole form is in flight: nothing may be edited until it answers. */
  locked?: boolean
}> = ({ draft, update, policies, guardrailsOpen, onGuardrailsOpenChange, locked = false }) => {
  const behavior = draft.anti_laziness
  const gates = draft.hard_gates
  const base = policies.anti_laziness
  const gatesDoc = policies.hard_gates
  const facts = guardrailFacts(draft)
  const [toolsOpen, setToolsOpen] = useState(false)

  const commandTools = storedStrings(policies.hard_gates?.command_tool_patterns)
  const ignoredTools = storedStrings(policies.hard_gates?.retry_breaker?.ignore_tools)

  return (
    <section
      role="tabpanel"
      id="studio-panel-discipline"
      aria-labelledby="studio-tab-discipline"
      className="card animate-tab-enter overflow-hidden"
    >
      <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 border-b border-line-soft px-5 py-4 sm:px-6">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
          <h2 className="text-[16px] leading-tight font-semibold text-ink sm:text-[15.5px]">行为契约</h2>
          <span className="text-xs text-ink-4">按任务类型开局自动注入 · 点击任意条文直接修改</span>
        </div>
        <div className="inline-flex shrink-0 items-center gap-2.5">
          <span className="text-xs text-ink-3">{behavior.enabled ? '已开启' : '已关闭'}</span>
          <PolicySourceMark doc={base} fields={['enabled']} subject="总开关" />
          <Switch
            size="sm"
            checked={behavior.enabled}
            disabled={locked}
            onChange={(next) => update('anti_laziness', { enabled: next })}
            ariaLabel="开启行为契约"
          />
        </div>
      </header>

      {!behavior.enabled && (
        <p className="border-t border-line-soft bg-bg-sunk/60 px-5 py-2 text-xs text-ink-3 sm:px-6">
          行为契约已关闭：开局不再注入以下条文。修改仍会保存，重新开启后生效。
        </p>
      )}

      <div className="grid grid-cols-1 divide-y divide-line-soft lg:grid-cols-2 lg:divide-x lg:divide-y-0">
        <section className="p-5 sm:p-6">
          <ColumnHeader
            title="每次对话基线"
            hint="全场景常驻"
            count={filledCount(behavior.baselineRules)}
            dormant={!switchedOn(base?.baseline?.enabled)}
            mark={<PolicySourceMark doc={base} fields={['baseline.rules']} />}
          />
          <div className="mt-1">
            <PolicyEditableList
              items={behavior.baselineRules}
              onChange={(baselineRules) => update('anti_laziness', { baselineRules })}
              ariaLabel="对话基线"
              addLabel="添加一条基线规矩"
              placeholder="输入一条每次对话都要遵守的规矩…"
              disabled={locked}
            />
          </div>
        </section>
        <section className="p-5 sm:p-6">
          <ColumnHeader
            title="写代码 · 排障 · 部署"
            hint="命中触发词追加"
            count={filledCount(behavior.executionRules)}
            dormant={!switchedOn(base?.execution?.enabled)}
            mark={<PolicySourceMark doc={base} fields={['execution.rules']} />}
          />
          <div className="mt-1">
            <PolicyEditableList
              items={behavior.executionRules}
              onChange={(executionRules) => update('anti_laziness', { executionRules })}
              ariaLabel="执行规矩"
              addLabel="添加一条执行规矩"
              placeholder="输入一条写代码、排障、部署时要遵守的规矩…"
              disabled={locked}
            />
          </div>
        </section>
      </div>

      {/* Guardrails: one quiet line, folded until asked for. */}
      <div className="border-t border-line-soft bg-bg-sunk/50">
        <button
          type="button"
          aria-expanded={guardrailsOpen}
          aria-controls="studio-guardrails"
          onClick={() => onGuardrailsOpenChange(!guardrailsOpen)}
          className="pressable flex w-full flex-wrap items-center justify-between gap-x-3 gap-y-1 px-5 py-3.5 text-left sm:px-6"
        >
          <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-0.5 text-xs">
            <span className="font-medium text-ink-2">运行护栏与触发词</span>
            <PolicySourceMark doc={gatesDoc} fields={GUARDRAIL_FIELDS} subject="运行护栏" block />
            {!GUARDRAIL_FIELDS.some((f) => (gatesDoc?._override_fields ?? []).includes(f) || (gatesDoc?._ui_override_fields ?? []).includes(f)) && (
              <PolicySourceMark doc={base} fields={['execution.trigger_keywords']} subject="触发词" block />
            )}
            {!gates.enabled && (
              <span className="rounded-full border border-amber/35 bg-amber-soft px-2 py-px text-[11.5px] text-amber-ink">
                总开关已关
              </span>
            )}
            <span className="num text-ink-4">
              {facts.map((fact, index) => (
                <React.Fragment key={fact.text}>
                  {index > 0 && <span aria-hidden="true"> · </span>}
                  <span>{fact.text}</span>
                </React.Fragment>
              ))}
            </span>
          </span>
          <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-accent-ink">
            <span>{guardrailsOpen ? '收起配置' : '展开配置'}</span>
            <ChevronDown
              className={`h-3.5 w-3.5 transition-transform duration-[var(--dur-expand)] ease-[var(--ease-out-quint)] ${
                guardrailsOpen ? 'rotate-180' : ''
              }`}
            />
          </span>
        </button>

        <Collapse open={guardrailsOpen} className="border-t border-line-soft">
          <div id="studio-guardrails" className="space-y-5 px-5 py-5 sm:px-6">
            <p className="text-xs leading-relaxed text-ink-4">
              以下设置由工具调用 Hook 与完工回执门禁实时读取，一律只提醒、不拦截，不影响工具执行。
            </p>

            {/* 1. Execution-mode trigger words */}
            <div>
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                <div>
                  <span className="text-[13px] font-medium text-ink">执行模式触发词</span>
                  <span className="ml-2">
                    <PolicySourceMark doc={base} fields={['execution.trigger_keywords']} subject="触发词" />
                  </span>
                  <span className="ml-2 text-xs text-ink-4">任务文本命中任一词，就在基线之外追加执行规矩</span>
                </div>
                <span className="num text-xs text-ink-4">
                  {filledCount(behavior.triggerKeywords)} 个
                </span>
              </div>
              <div className="mt-2.5">
                <PolicyTagList
                  items={behavior.triggerKeywords}
                  onChange={(triggerKeywords) => update('anti_laziness', { triggerKeywords })}
                  ariaLabel="执行模式触发词"
                  addPlaceholder="输入关键词后回车添加，如：迁移"
                  disabled={locked}
                />
              </div>
            </div>

            <div className="divide-y divide-line-soft">
              {/* 2. Master switch: the one switch the other guardrails hang on. */}
              <SettingRow
                title="运行护栏总开关"
                mark={<PolicySourceMark doc={gatesDoc} fields={['enabled']} subject="总开关" />}
                hint="关闭后，高危观察、重复调用提醒与规则证据门禁一并暂停；下方「始终生效」的三条不受影响。"
              >
                <span className="text-xs text-ink-3">{gates.enabled ? '已开启' : '已关闭'}</span>
                <Switch
                  size="sm"
                  checked={gates.enabled}
                  disabled={locked}
                  onChange={(enabled) => update('hard_gates', { enabled })}
                  ariaLabel="运行护栏总开关"
                />
              </SettingRow>

              {/* 3. Retry alert */}
              <SettingRow
                title="重复调用提醒"
                mark={<PolicySourceMark doc={gatesDoc} fields={['retry_breaker.enabled', 'retry_breaker.alert_at_attempt']} />}
                ineffective={!gates.enabled}
                hint={
                  gates.enabled && gates.retryEnabled ? (
                    <>
                      同一轮相同工具输入第 <span className="num text-ink-3">{gates.alertAtAttempt}</span>{' '}
                      次触发告警，仅观察提醒不阻断
                    </>
                  ) : (
                    '已关闭：同一轮反复调用相同工具输入时不再提醒。'
                  )
                }
              >
                <Switch
                  size="sm"
                  checked={gates.retryEnabled}
                  disabled={locked}
                  onChange={(retryEnabled) => update('hard_gates', { retryEnabled })}
                  ariaLabel="重复调用提醒"
                />
                <Stepper
                  value={gates.alertAtAttempt}
                  min={ALERT_ATTEMPT_RANGE[0]}
                  max={ALERT_ATTEMPT_RANGE[1]}
                  disabled={locked}
                  onChange={(alertAtAttempt) => update('hard_gates', { alertAtAttempt })}
                />
              </SettingRow>

              {/* 4. Evidence gate: one real switch, plus what is fixed and stays fixed. */}
              <SettingRow
                title="结案证据门禁"
                mark={<PolicySourceMark doc={gatesDoc} fields={['outcome_gate.require_evidence_for_applied_rules']} />}
                ineffective={!gates.enabled}
                hint={
                  <>
                    回执声明命中了规则时，对应检查项必须附上证据。
                    <span className="mt-1.5 flex items-start gap-1.5 text-ink-3">
                      <Lock className="mt-px h-3 w-3 shrink-0" aria-hidden="true" />
                      <span>
                        <span className="font-medium">始终生效、不可关闭：</span>
                        {ALWAYS_ENFORCED}
                      </span>
                    </span>
                  </>
                }
              >
                <span className="text-xs text-ink-3">
                  {!gates.enabled
                    ? '已暂停'
                    : gates.requireRuleEvidence
                      ? '要求证据'
                      : '不强制'}
                </span>
                <Switch
                  size="sm"
                  checked={gates.requireRuleEvidence}
                  disabled={locked}
                  onChange={(requireRuleEvidence) => update('hard_gates', { requireRuleEvidence })}
                  ariaLabel="结案证据门禁：命中规则须附证据"
                />
              </SettingRow>

              {/* 5. High-risk command patterns */}
              <div className="py-3.5">
                <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                  <div className="min-w-0">
                    <div className="text-[13px] font-medium text-ink">
                      高危命令观察模式
                      <span className="ml-2">
                        <PolicySourceMark doc={gatesDoc} fields={['high_risk_patterns']} />
                      </span>
                    </div>
                    <p className="mt-0.5 text-xs leading-relaxed text-ink-4">
                      命令类工具的输入命中任一片段时，记一条高危观察信号{!gates.enabled && '（总开关已关，暂不生效）'}
                    </p>
                  </div>
                  <span className="num text-xs text-ink-4">{filledCount(gates.highRiskPatterns)} 项</span>
                </div>
                <div className="mt-2.5">
                  <PolicyTagList
                    items={gates.highRiskPatterns}
                    onChange={(highRiskPatterns) => update('hard_gates', { highRiskPatterns })}
                    ariaLabel="高危命令观察模式"
                    addPlaceholder="输入命令片段后回车添加，如：rm -rf"
                    mono
                    disabled={locked}
                  />
                </div>
              </div>

              {/* 6. Name lists that only the configuration files may change. */}
              <div className="py-3.5">
                <div className="rounded-[var(--radius-tile)] bg-bg-sunk p-3.5">
                  <button
                    type="button"
                    aria-expanded={toolsOpen}
                    aria-controls="studio-tool-lists"
                    onClick={() => setToolsOpen((open) => !open)}
                    className="pressable-sm flex w-full items-center justify-between gap-2 rounded-[var(--radius-mark)] text-left text-xs"
                  >
                    <span className="inline-flex items-center gap-1.5 font-medium text-ink-3">
                      <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                      底层工具匹配名单（只读）
                    </span>
                    <span className="inline-flex items-center gap-1 text-ink-4">
                      {toolsOpen ? '收起' : `${commandTools.length + ignoredTools.length} 项`}
                      <ChevronDown
                        className={`h-3.5 w-3.5 transition-transform duration-[var(--dur-expand)] ease-[var(--ease-out-quint)] ${
                          toolsOpen ? 'rotate-180' : ''
                        }`}
                      />
                    </span>
                  </button>
                  <Collapse open={toolsOpen}>
                    <div id="studio-tool-lists" className="mt-3 space-y-3 border-t border-line pt-3 text-xs">
                      <p className="leading-relaxed text-ink-4">
                        两份名单按子串匹配工具名：短词会误伤无关工具，所以只在配置文件里维护并由测试把关，网页端只读展示。
                      </p>
                      <div className="space-y-1.5">
                        <div className="text-ink-3">
                          纳入高危观察的命令类工具 <span className="mono">command_tool_patterns</span>
                        </div>
                        <PolicyTagList
                          items={commandTools}
                          ariaLabel="纳入高危观察的命令类工具"
                          mono
                          onSunken
                          emptyHint="未配置，使用引擎内置的默认名单"
                        />
                      </div>
                      <div className="space-y-1.5">
                        <div className="text-ink-3">
                          重复提醒豁免的只读观测工具 <span className="mono">retry_breaker.ignore_tools</span>
                        </div>
                        <PolicyTagList
                          items={ignoredTools}
                          ariaLabel="重复提醒豁免的只读观测工具"
                          mono
                          onSunken
                        />
                      </div>
                    </div>
                  </Collapse>
                </div>
              </div>
            </div>
          </div>
        </Collapse>
      </div>
    </section>
  )
}
