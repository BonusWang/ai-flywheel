import React from 'react'
import { CheckCircle2, RefreshCw } from 'lucide-react'
import { FEISHU_LISTENER_STATE_LABELS, labelOf } from '../../lib/labels'
import type { FeishuCheckStatus } from '../../types'
import { Collapse } from '../ui/Collapse'
import { Switch } from '../ui/Switch'
import type { StorageDraft } from './useSettingsForm'

interface Props {
  draft: StorageDraft
  apiKey: string
  apiKeyConfigured: boolean
  webhookSecret: string
  webhookSecretConfigured: boolean
  webhookTimeoutValid: boolean
  feishuCheck: FeishuCheckStatus | null
  feishuCheckBusy: boolean
  feishuCheckError: string | null
  onFieldChange: <K extends keyof StorageDraft>(key: K, value: StorageDraft[K]) => void
  onApiKeyChange: (value: string) => void
  onWebhookSecretChange: (value: string) => void
  onRunFeishuCheck: () => void
}

/** Tab 2 of SettingsPage: knowledge sink, external profile/skills directories, runner model, and notification channels (Feishu & Webhook). */
export const SettingsStorageTab: React.FC<Props> = ({
  draft,
  apiKey,
  apiKeyConfigured,
  webhookSecret,
  webhookSecretConfigured,
  webhookTimeoutValid,
  feishuCheck,
  feishuCheckBusy,
  feishuCheckError,
  onFieldChange,
  onApiKeyChange,
  onWebhookSecretChange,
  onRunFeishuCheck,
}) => (
  <div key="tab-storage" className="animate-tab-enter space-y-5 text-[12.5px]">
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
      {/* Section 1: Knowledge Sink */}
      <section className="card p-5 space-y-3.5">
        <div className="border-b border-line-soft pb-3">
          <h2 className="text-[14.5px] font-semibold text-ink">1. 知识笔记目录</h2>
          <p className="mt-0.5 text-[12px] text-ink-4">
            沉淀产出与增量 FTS5 索引所指向的本地 Markdown 知识库。
          </p>
        </div>
        <div>
          <label className="block text-[12px] font-medium text-ink-3 mb-1">保存方式</label>
          <select
            value={draft.kbType}
            onChange={(e) => onFieldChange('kbType', e.target.value)}
            className="field-input h-9 w-full px-3 text-[12.5px]"
          >
            <option value="builtin_kb">使用自带的笔记文件夹（开箱即用）</option>
            <option value="local_markdown_wiki">保存到我自己的本地知识库目录</option>
          </select>
        </div>
        <div>
          <label className="block text-[12px] font-medium text-ink-3 mb-1">笔记根目录</label>
          <input
            value={draft.kbRoot}
            onChange={(e) => onFieldChange('kbRoot', e.target.value)}
            className="field-input mono h-9 w-full px-3 text-[12px]"
          />
        </div>
      </section>

      {/* Section 2: External Profile & Skills */}
      <section className="card p-5 space-y-3.5">
        <div className="border-b border-line-soft pb-3">
          <h2 className="text-[14.5px] font-semibold text-ink">2. 个人策略与技能目录</h2>
          <p className="mt-0.5 text-[12px] text-ink-4">
            外部个人配置按只读挂载，Skill 目录用于本地探测与审批后追加。
          </p>
        </div>
        <div>
          <label className="block text-[12px] font-medium text-ink-3 mb-1">
            个人规矩覆盖目录（选填）
          </label>
          <input
            value={draft.overrideDir}
            onChange={(e) => onFieldChange('overrideDir', e.target.value)}
            placeholder="例如：/path/to/your-home-repo/flywheel-profile"
            className="field-input mono h-9 w-full px-3 text-[12px]"
          />
        </div>
        <div>
          <label className="block text-[12px] font-medium text-ink-3 mb-1">
            本地技能目录（每行一个，只读识别）
          </label>
          <textarea
            rows={2}
            value={draft.skillsDirs}
            onChange={(e) => onFieldChange('skillsDirs', e.target.value)}
            placeholder="例如：/path/to/your-home-repo/skills"
            className="field-input mono w-full p-2.5 text-[12px]"
          />
        </div>
      </section>

      {/* Section 3: Runner Model */}
      <section className="card p-5 space-y-3.5">
        <div className="border-b border-line-soft pb-3">
          <h2 className="text-[14.5px] font-semibold text-ink">3. 后台整理模型</h2>
          <p className="mt-0.5 text-[12px] text-ink-4">
            驱动 P02 审查与 P03 规划的执行通道，无静默降级。
          </p>
        </div>
        <div>
          <label className="block text-[12px] font-medium text-ink-3 mb-1">运行方式</label>
          <select
            value={draft.runnerMode}
            onChange={(e) => onFieldChange('runnerMode', e.target.value)}
            className="field-input h-9 w-full px-3 text-[12.5px]"
          >
            <option value="api">调用模型 API（推荐：接本地网关或云端模型）</option>
            <option value="cli">调用本机命令行工具</option>
            <option value="dry_run">不调模型，仅做本地快速演练</option>
          </select>
        </div>
        <Collapse open={draft.runnerMode === 'api'}>
          <div className="space-y-3 pt-1">
            <div>
              <label className="block text-[12px] font-medium text-ink-3 mb-1">
                接口地址（Base URL）
              </label>
              <input
                value={draft.apiBaseUrl}
                onChange={(e) => onFieldChange('apiBaseUrl', e.target.value)}
                placeholder="http://127.0.0.1:3425/v1"
                className="field-input mono h-9 w-full px-3 text-[12px]"
              />
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[12px] font-medium text-ink-3 mb-1">
                  模型名或路由组
                </label>
                <input
                  value={draft.apiModel}
                  onChange={(e) => onFieldChange('apiModel', e.target.value)}
                  placeholder="group/cheap-first"
                  className="field-input mono h-9 w-full px-3 text-[12px]"
                />
              </div>
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-[12px] font-medium text-ink-3">API 密钥</label>
                  {apiKeyConfigured && (
                    <span className="text-[11px] text-ok-ink font-medium">已配置 · 留空不变</span>
                  )}
                </div>
                <input
                  type="password"
                  value={apiKey}
                  onChange={(e) => onApiKeyChange(e.target.value)}
                  placeholder={apiKeyConfigured ? '留空即保留当前密钥' : '输入 API Key'}
                  className="field-input mono h-9 w-full px-3 text-[12px]"
                />
              </div>
            </div>
          </div>
        </Collapse>
        <Collapse open={draft.runnerMode === 'cli'}>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
            <div>
              <label className="block text-[12px] font-medium text-ink-3 mb-1">命令名</label>
              <input
                value={draft.cliCmd}
                onChange={(e) => onFieldChange('cliCmd', e.target.value)}
                placeholder="如 claude / codex"
                className="field-input mono h-9 w-full px-3 text-[12px]"
              />
            </div>
            <div>
              <label className="block text-[12px] font-medium text-ink-3 mb-1">参数模板</label>
              <input
                value={draft.cliArgs}
                onChange={(e) => onFieldChange('cliArgs', e.target.value)}
                placeholder="-p {prompt}"
                className="field-input mono h-9 w-full px-3 text-[12px]"
              />
            </div>
          </div>
        </Collapse>
      </section>

      {/* Section 4: External Approval & Notification Channels (Feishu + Generic Webhook) */}
      <section className="card p-5 space-y-3.5">
        <div className="border-b border-line-soft pb-3">
          <h2 className="text-[14.5px] font-semibold text-ink">4. 外部审批与通知通道（可选）</h2>
          <p className="mt-0.5 text-[12px] text-ink-4">
            平时自动通过不打扰，有 Skill 变更、敏感项或报错时通过飞书或 Webhook 触达。
          </p>
        </div>

        <div className="divide-y divide-line-soft">
          {/* Channel A: Feishu CLI & Interactive Card */}
          <div className="pb-3.5">
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="text-[13px] font-medium text-ink">飞书审批与私聊通知</div>
                <div className="text-[11.5px] text-ink-4 mt-0.5">
                  开启后将敏感审批或异常推送至指定飞书私聊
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
              <div className="mt-3 border-t border-line-soft divide-y divide-line-soft">
                <div className="py-3 grid grid-cols-1 sm:grid-cols-2 gap-3 items-center">
                  <div>
                    <label className="block text-[11.5px] font-medium text-ink-3 mb-1">
                      飞书接收人 open_id
                    </label>
                    <input
                      value={draft.feishuUserId}
                      onChange={(e) => onFieldChange('feishuUserId', e.target.value)}
                      placeholder="ou_xxx"
                      className="field-input mono h-8 w-full px-2.5 text-[12px]"
                    />
                  </div>
                  <div className="flex items-center justify-between gap-2 text-[12.5px] text-ink-2 sm:pt-4">
                    <span>常规自动通过时也发简报</span>
                    <Switch
                      size="sm"
                      checked={draft.feishuNotifyFyi}
                      onChange={(next) => onFieldChange('feishuNotifyFyi', next)}
                      ariaLabel="常规通过也发简报"
                    />
                  </div>
                </div>

                <div className="py-3 flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="text-[13px] font-medium text-ink">
                      开启飞书交互审批卡片（在飞书内直接点击批准 / 放弃）
                    </div>
                    <div className="text-[11.5px] text-ink-4 mt-0.5">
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
                  <div className="pt-3 space-y-3">
                    <div>
                      <label className="block text-[11.5px] font-medium text-ink-3 mb-1">
                        额外审批人 open_id（选填，逗号分隔）
                      </label>
                      <input
                        value={draft.feishuApproverIds}
                        onChange={(e) => onFieldChange('feishuApproverIds', e.target.value)}
                        placeholder="ou_aaa, ou_bbb"
                        className="field-input mono h-8 w-full px-2.5 text-[12px]"
                      />
                    </div>

                    <div className="border-t border-line-soft pt-3 flex flex-wrap items-center justify-between gap-2.5 text-[12px]">
                      <div className="space-y-0.5 min-w-0">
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
                          <div className="text-[11.5px] text-ink-4">
                            上次说明：{feishuCheck.reason}
                          </div>
                        )}
                        {feishuCheckError && (
                          <div className="text-[11.5px] text-hot">{feishuCheckError}</div>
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
                        className="btn-secondary shrink-0"
                      >
                        <RefreshCw
                          className={`w-3.5 h-3.5 ${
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

          {/* Channel B: Vendor-Neutral Sanitized Webhook */}
          <div className="pt-3.5">
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="text-[13px] font-medium text-ink">通用 Webhook 通知</div>
                <div className="text-[11.5px] text-ink-4 mt-0.5">
                  推送待审批与异常 JSON 事件；正文自动经隐私脱敏，可选 HMAC-SHA256 签名
                </div>
              </div>
              <Switch
                size="sm"
                checked={draft.webhookEnabled}
                onChange={(next) => onFieldChange('webhookEnabled', next)}
                ariaLabel="开启通用 Webhook 通知"
              />
            </div>

            <Collapse open={draft.webhookEnabled}>
              <div className="mt-3 border-t border-line-soft pt-3 space-y-3">
                <div>
                  <label className="block text-[11.5px] font-medium text-ink-3 mb-1">
                    Webhook 接收地址（POST JSON）
                  </label>
                  <input
                    value={draft.webhookUrl}
                    onChange={(e) => onFieldChange('webhookUrl', e.target.value)}
                    placeholder="https://example.com/hooks/flywheel"
                    className="field-input mono h-8 w-full px-2.5 text-[12px]"
                  />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <div className="flex items-center justify-between mb-1">
                      <label className="text-[11.5px] font-medium text-ink-3">
                        签名密钥（选填）
                      </label>
                      {webhookSecretConfigured && (
                        <span className="text-[11px] text-ok-ink font-medium">
                          已配置 · 留空不变
                        </span>
                      )}
                    </div>
                    <input
                      type="password"
                      value={webhookSecret}
                      onChange={(e) => onWebhookSecretChange(e.target.value)}
                      placeholder={
                        webhookSecretConfigured
                          ? '留空即保留当前签名密钥'
                          : '配置后附带 X-Flywheel-Signature'
                      }
                      className="field-input mono h-8 w-full px-2.5 text-[12px]"
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="settings-webhook-timeout"
                      className="block text-[11.5px] font-medium text-ink-3 mb-1"
                    >
                      请求超时（1–120 秒）
                    </label>
                    <input
                      id="settings-webhook-timeout"
                      type="number"
                      min={1}
                      max={120}
                      step={1}
                      value={draft.webhookTimeoutSeconds}
                      onChange={(e) => onFieldChange('webhookTimeoutSeconds', e.target.value)}
                      className={`field-input mono h-8 w-full px-2.5 text-[12px] ${
                        webhookTimeoutValid ? '' : 'field-input-error'
                      }`}
                    />
                    {!webhookTimeoutValid && (
                      <p className="mt-1 text-[11px] text-hot">请输入 1 至 120 之间的整数秒</p>
                    )}
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2 pt-0.5 text-[12.5px] text-ink-2">
                  <span>常规自动通过时也发送 Webhook 简报</span>
                  <Switch
                    size="sm"
                    checked={draft.webhookNotifyFyi}
                    onChange={(next) => onFieldChange('webhookNotifyFyi', next)}
                    ariaLabel="常规通过时也发送 Webhook 简报"
                  />
                </div>
              </div>
            </Collapse>
          </div>
        </div>
      </section>
    </div>
  </div>
)
