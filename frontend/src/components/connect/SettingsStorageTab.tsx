import React from 'react'
import { CheckCircle2, ChevronRight, RefreshCw, Shield } from 'lucide-react'
import type { NavigateFn } from '../../App'
import { FEISHU_LISTENER_STATE_LABELS, labelOf } from '../../lib/labels'
import type { FeishuCheckStatus } from '../../types'
import { Collapse } from '../ui/Collapse'
import { Switch } from '../ui/Switch'
import type { StorageDraft } from './useSettingsForm'

interface Props {
  draft: StorageDraft
  apiKey: string
  apiKeyConfigured: boolean
  scheduleEnabled: boolean
  dailyCron: string
  feishuCheck: FeishuCheckStatus | null
  feishuCheckBusy: boolean
  feishuCheckError: string | null
  onFieldChange: <K extends keyof StorageDraft>(key: K, value: StorageDraft[K]) => void
  onApiKeyChange: (value: string) => void
  onRunFeishuCheck: () => void
  onNavigate?: NavigateFn
}

/** Tab 2 of SettingsPage: safety valves, directories, runner model, and Feishu approval settings. */
export const SettingsStorageTab: React.FC<Props> = ({
  draft,
  apiKey,
  apiKeyConfigured,
  scheduleEnabled,
  dailyCron,
  feishuCheck,
  feishuCheckBusy,
  feishuCheckError,
  onFieldChange,
  onApiKeyChange,
  onRunFeishuCheck,
  onNavigate,
}) => (
  <div key="tab-storage" className="animate-tab-enter space-y-4 text-[12.5px]">
    <section className="card p-5 space-y-3.5 border-accent/25">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Shield className="w-4 h-4 text-accent" />
          <h2 className="text-[14.5px] font-bold text-ink">1. 运行护栏与审批方式</h2>
        </div>
        <span className="chip">写入前护栏优先于自动模式</span>
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div>
          <label className="block text-ink-3 mb-1">写入审批方式</label>
          <select
            value={draft.approvalMode}
            onChange={(e) => onFieldChange('approvalMode', e.target.value)}
            className="field-input w-full px-3 py-2 text-[12.5px]"
          >
            <option value="smart">
              智能审批（推荐：常规笔记与规则自动通过，仅 Skill 或高风险变更需确认）
            </option>
            <option value="always">每次写入都要我手动确认</option>
            <option value="auto">全部自动通过并落盘</option>
          </select>
        </div>
        <div className="flex flex-col justify-center gap-3 pt-1 text-[12.5px] text-ink-2">
          <div className="flex items-center justify-between gap-3">
            <span>开启后台自动整理</span>
            <Switch
              size="sm"
              checked={draft.workflowEnabled}
              onChange={(next) => onFieldChange('workflowEnabled', next)}
              ariaLabel="开启后台自动整理"
            />
          </div>
          <div className="flex items-center justify-between gap-3">
            <span>允许审批后追加写入本地 Skill 文件</span>
            <Switch
              size="sm"
              checked={draft.skillWriteEnabled}
              onChange={(next) => onFieldChange('skillWriteEnabled', next)}
              ariaLabel="允许追加写入本地 Skill 文件"
            />
          </div>
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-control)] bg-bg-sunk/70 border border-line-soft px-3 py-2 text-[12px]">
        <span className="text-ink-3">
          后台定时调度：
          <strong className="text-ink font-medium ml-1">
            {scheduleEnabled ? `已开启（${dailyCron}）` : '已暂停'}
          </strong>
        </span>
        {onNavigate && (
          <button
            type="button"
            onClick={() => onNavigate('automations')}
            className="pressable inline-flex items-center gap-0.5 text-accent font-semibold hover:text-accent-ink"
          >
            前往「自动化调度」调整
            <ChevronRight className="w-3.5 h-3.5" />
          </button>
        )}
      </div>
    </section>

    <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
      <section className="card p-5 space-y-3">
        <h2 className="text-[14.5px] font-bold text-ink">2. 个人策略与技能目录</h2>
        <div>
          <label className="block text-ink-3 mb-1">个人规矩覆盖目录（选填）</label>
          <input
            value={draft.overrideDir}
            onChange={(e) => onFieldChange('overrideDir', e.target.value)}
            placeholder="例如：/path/to/your-home-repo/flywheel-profile"
            className="field-input mono w-full px-3 py-2 text-[12px]"
          />
        </div>
        <div>
          <label className="block text-ink-3 mb-1">本地技能目录（每行一个，只读识别）</label>
          <textarea
            rows={2}
            value={draft.skillsDirs}
            onChange={(e) => onFieldChange('skillsDirs', e.target.value)}
            placeholder="例如：/path/to/your-home-repo/skills"
            className="field-input mono w-full p-2.5 text-[12px]"
          />
        </div>
      </section>

      <section className="card p-5 space-y-3">
        <h2 className="text-[14.5px] font-bold text-ink">3. 知识笔记目录</h2>
        <div>
          <label className="block text-ink-3 mb-1">保存方式</label>
          <select
            value={draft.kbType}
            onChange={(e) => onFieldChange('kbType', e.target.value)}
            className="field-input w-full px-3 py-2 text-[12.5px]"
          >
            <option value="builtin_kb">使用自带的笔记文件夹（开箱即用）</option>
            <option value="local_markdown_wiki">保存到我自己的本地知识库目录</option>
          </select>
        </div>
        <div>
          <label className="block text-ink-3 mb-1">笔记根目录</label>
          <input
            value={draft.kbRoot}
            onChange={(e) => onFieldChange('kbRoot', e.target.value)}
            className="field-input mono w-full px-3 py-2 text-[12px]"
          />
        </div>
      </section>

      <section className="card p-5 space-y-3">
        <h2 className="text-[14.5px] font-bold text-ink">4. 后台整理模型</h2>
        <div>
          <label className="block text-ink-3 mb-1">运行方式</label>
          <select
            value={draft.runnerMode}
            onChange={(e) => onFieldChange('runnerMode', e.target.value)}
            className="field-input w-full px-3 py-2 text-[12.5px]"
          >
            <option value="api">调用模型 API（推荐：接本地网关或云端模型）</option>
            <option value="cli">调用本机命令行工具</option>
            <option value="dry_run">不调模型，仅做本地快速演练</option>
          </select>
        </div>
        <Collapse open={draft.runnerMode === 'api'}>
          <div className="space-y-2.5 pt-0.5">
            <div>
              <label className="block text-ink-3 mb-1">接口地址（Base URL）</label>
              <input
                value={draft.apiBaseUrl}
                onChange={(e) => onFieldChange('apiBaseUrl', e.target.value)}
                placeholder="http://127.0.0.1:3425/v1"
                className="field-input mono w-full px-3 py-2 text-[12px]"
              />
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label className="block text-ink-3 mb-1">模型名或路由组</label>
                <input
                  value={draft.apiModel}
                  onChange={(e) => onFieldChange('apiModel', e.target.value)}
                  placeholder="group/cheap-first"
                  className="field-input mono w-full px-3 py-2 text-[12px]"
                />
              </div>
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-ink-3">API 密钥</label>
                  {apiKeyConfigured && (
                    <span className="text-[11px] text-ok-ink font-medium">
                      已配置 · 留空不变
                    </span>
                  )}
                </div>
                <input
                  type="password"
                  value={apiKey}
                  onChange={(e) => onApiKeyChange(e.target.value)}
                  placeholder={apiKeyConfigured ? '留空即保留当前密钥' : '输入 API Key'}
                  className="field-input mono w-full px-3 py-2 text-[12px]"
                />
              </div>
            </div>
          </div>
        </Collapse>
        <Collapse open={draft.runnerMode === 'cli'}>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 pt-0.5">
            <div>
              <label className="block text-ink-3 mb-1">命令名</label>
              <input
                value={draft.cliCmd}
                onChange={(e) => onFieldChange('cliCmd', e.target.value)}
                placeholder="如 claude / codex"
                className="field-input mono w-full px-3 py-2 text-[12px]"
              />
            </div>
            <div>
              <label className="block text-ink-3 mb-1">参数模板</label>
              <input
                value={draft.cliArgs}
                onChange={(e) => onFieldChange('cliArgs', e.target.value)}
                placeholder="-p {prompt}"
                className="field-input mono w-full px-3 py-2 text-[12px]"
              />
            </div>
          </div>
        </Collapse>
      </section>

      <section className="card p-5 space-y-3">
        <h2 className="text-[14.5px] font-bold text-ink">5. 外部审批与通知（可选）</h2>
        <div className="p-3 rounded-[var(--radius-control)] bg-bg-sunk/70 border border-line-soft space-y-2.5">
          <div className="flex items-center justify-between gap-3">
            <div>
              <div className="font-medium text-ink">重要待审批通过飞书通知我</div>
              <div className="text-[11.5px] text-ink-4">
                平时自动通过不打扰，有 Skill 变更或报错才发飞书消息
              </div>
            </div>
            <Switch
              size="sm"
              checked={draft.feishuEnabled}
              onChange={(next) => onFieldChange('feishuEnabled', next)}
              ariaLabel="开启飞书通知"
            />
          </div>
          <Collapse open={draft.feishuEnabled}>
            <div className="space-y-2.5 pt-2 border-t border-line-soft/70">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 items-center">
                <input
                  value={draft.feishuUserId}
                  onChange={(e) => onFieldChange('feishuUserId', e.target.value)}
                  placeholder="飞书接收人 open_id（ou_xxx）"
                  className="field-input mono px-2.5 py-1.5 text-[12px]"
                />
                <div className="flex items-center justify-between gap-2 text-[12px] text-ink-3 px-1">
                  <span>常规自动通过时也发简报</span>
                  <Switch
                    size="sm"
                    checked={draft.feishuNotifyFyi}
                    onChange={(next) => onFieldChange('feishuNotifyFyi', next)}
                    ariaLabel="常规通过也发简报"
                  />
                </div>
              </div>
              <div className="flex items-start justify-between gap-3 pt-2 border-t border-line-soft/70">
                <div>
                  <div className="text-[12.5px] font-medium text-ink">
                    开启飞书交互审批卡片（在飞书内直接点击批准/放弃）
                  </div>
                  <div className="text-[11.5px] text-ink-4">
                    需要机器人身份与私聊 open_id，并通过下方链路自检
                  </div>
                </div>
                <Switch
                  size="sm"
                  checked={draft.feishuInteractive}
                  onChange={(next) => onFieldChange('feishuInteractive', next)}
                  ariaLabel="开启飞书交互卡片"
                />
              </div>
              <Collapse open={draft.feishuInteractive}>
                <div className="space-y-2 pt-1">
                  <input
                    value={draft.feishuApproverIds}
                    onChange={(e) => onFieldChange('feishuApproverIds', e.target.value)}
                    placeholder="额外审批人 open_id（选填，逗号分隔）"
                    className="field-input mono w-full px-2.5 py-1.5 text-[12px]"
                  />
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-control)] bg-surface border border-line-soft px-3 py-2 text-[12px]">
                    <div className="space-y-0.5">
                      <div className="flex items-center gap-1.5 text-ink-2">
                        {feishuCheck?.valid ? (
                          <CheckCircle2 className="w-3.5 h-3.5 text-ok-ink shrink-0" />
                        ) : (
                          <RefreshCw
                            className={`w-3.5 h-3.5 text-ink-4 shrink-0 ${
                              feishuCheck?.running ? 'animate-spin text-accent' : ''
                            }`}
                          />
                        )}
                        <span>
                          {feishuCheck?.running
                            ? '自检中：请到飞书点击测试卡上的「我收到了」'
                            : feishuCheck?.valid
                              ? '飞书交互审批链路已验证通过'
                              : `监听状态：${labelOf(
                                  FEISHU_LISTENER_STATE_LABELS,
                                  feishuCheck?.listener?.state || 'stopped',
                                  '未知'
                                )} · 待自检`}
                        </span>
                      </div>
                      {!feishuCheck?.running && !feishuCheck?.valid && feishuCheck?.reason && (
                        <div className="text-[11px] text-ink-4">
                          上次说明：{feishuCheck.reason}
                        </div>
                      )}
                      {feishuCheckError && (
                        <div className="text-[11px] text-hot">{feishuCheckError}</div>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={onRunFeishuCheck}
                      disabled={
                        feishuCheckBusy ||
                        Boolean(feishuCheck?.running) ||
                        !draft.feishuUserId.trim()
                      }
                      className="pressable inline-flex items-center gap-1.5 h-7 px-2.5 rounded-[var(--radius-control)] border border-line bg-bg-sunk text-ink text-[12px] font-medium hover:border-accent hover:text-accent-ink disabled:opacity-50"
                    >
                      <RefreshCw
                        className={`w-3 h-3 ${
                          feishuCheckBusy || feishuCheck?.running ? 'animate-spin' : ''
                        }`}
                      />
                      <span>
                        {feishuCheck?.running
                          ? '等待飞书点击…'
                          : feishuCheck?.valid
                            ? '重新自检'
                            : '保存并自检'}
                      </span>
                    </button>
                  </div>
                </div>
              </Collapse>
            </div>
          </Collapse>
        </div>
      </section>
    </div>
  </div>
)
