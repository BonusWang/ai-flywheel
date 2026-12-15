import React, { useEffect, useState } from 'react'
import { Loader2, Save } from 'lucide-react'
import type { NavigateFn, RouteIntent } from '../App'
import { ConnectClientsTab } from '../components/connect/ConnectClientsTab'
import { ConnectSandboxTab } from '../components/connect/ConnectSandboxTab'
import { SettingsStorageTab } from '../components/connect/SettingsStorageTab'
import { useSettingsForm } from '../components/connect/useSettingsForm'
import { PillTabs } from '../components/PageLayout'
import { Collapse } from '../components/ui/Collapse'

interface Props {
  intent?: RouteIntent
  onNavigate?: NavigateFn
  onGlobalRefresh: () => void
}

type SettingsTabKey = 'connect' | 'storage' | 'test'

export const SettingsPage: React.FC<Props> = ({
  intent,
  onNavigate,
  onGlobalRefresh,
}) => {
  const [tab, setTab] = useState<SettingsTabKey>(intent?.settingsTab || 'connect')
  const {
    connectData,
    draft,
    apiKey,
    apiKeyConfigured,
    scheduleEnabled,
    dailyCron,
    saving,
    restartNotice,
    feishuCheck,
    feishuCheckBusy,
    feishuCheckError,
    isDirty,
    setField,
    setApiKey,
    discardChanges,
    saveSettings,
    runFeishuCheck,
  } = useSettingsForm(onGlobalRefresh)

  useEffect(() => {
    if (!intent?.nonce || !intent.settingsTab) return
    setTab(intent.settingsTab)
  }, [intent?.nonce, intent?.settingsTab])

  return (
    <div
      onKeyDown={(e) => {
        if (tab === 'storage' && (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
          e.preventDefault()
          void saveSettings()
        }
      }}
      className="mx-auto max-w-[var(--page-max-wide)] space-y-5"
    >
      <header className="flex flex-wrap items-end justify-between gap-3 pb-4 border-b border-line">
        <div>
          <h1 className="text-[24px] font-semibold leading-[1.3] text-ink">接入与设置</h1>
          <p className="text-[13.5px] text-ink-3 mt-1">
            连接你的 AI 工具、指定笔记目录与后台整理模型，配好一次即可长期运行。
          </p>
        </div>
        {tab === 'storage' && (
          <div className="flex items-center gap-2">
            {isDirty && (
              <button
                type="button"
                disabled={saving}
                onClick={discardChanges}
                className="pressable h-8 px-3 rounded-[var(--radius-control)] border border-line bg-surface text-[12.5px] text-ink-3 hover:text-ink"
              >
                放弃修改
              </button>
            )}
            <button
              type="button"
              disabled={!isDirty || saving}
              onClick={saveSettings}
              className="pressable inline-flex items-center gap-1.5 h-8 px-3.5 rounded-[var(--radius-control)] bg-accent text-accent-contrast text-[12.5px] font-medium hover:bg-accent-ink disabled:opacity-45"
            >
              {saving ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Save className="w-3.5 h-3.5" />
              )}
              <span>{saving ? '保存中…' : isDirty ? '保存设置' : '已同步'}</span>
            </button>
          </div>
        )}
      </header>

      <PillTabs
        items={[
          { key: 'connect', label: '连接 AI 工具' },
          { key: 'storage', label: '目录与模型' },
          { key: 'test', label: '模拟测试' },
        ]}
        active={tab}
        onChange={(k) => setTab(k as SettingsTabKey)}
      />

      <Collapse open={restartNotice.length > 0}>
        <div className="rounded-[var(--radius-card)] border border-amber/40 bg-amber-soft/55 px-4 py-3 text-[12.5px] text-ink-2">
          <div className="font-semibold text-ink">
            设置已保存，以下几项需重启后台服务后生效：
          </div>
          <ul className="mt-1.5 list-disc pl-5 space-y-0.5 text-ink-3">
            {restartNotice.map((reason) => (
              <li key={reason} className="mono text-[11.5px]">
                {reason}
              </li>
            ))}
          </ul>
        </div>
      </Collapse>

      {/* Tab 1: Connect AI Clients (kept mounted per ADR-012 so selectedClient persists across tab switches) */}
      <div hidden={tab !== 'connect'} className={tab === 'connect' ? undefined : 'hidden'}>
        <ConnectClientsTab connectData={connectData} />
      </div>

      {/* Tab 2: Safety Valves, Directories, Model & Channels (kept mounted per ADR-012 so unsaved inputs survive tab switches) */}
      <div hidden={tab !== 'storage'} className={tab === 'storage' ? undefined : 'hidden'}>
        <SettingsStorageTab
          draft={draft}
          apiKey={apiKey}
          apiKeyConfigured={apiKeyConfigured}
          scheduleEnabled={scheduleEnabled}
          dailyCron={dailyCron}
          feishuCheck={feishuCheck}
          feishuCheckBusy={feishuCheckBusy}
          feishuCheckError={feishuCheckError}
          onFieldChange={setField}
          onApiKeyChange={setApiKey}
          onRunFeishuCheck={runFeishuCheck}
          onNavigate={onNavigate}
        />
      </div>

      {/* Tab 3: Self-Test Sandbox (kept mounted per ADR-012 so sandbox inputs & preview persist across tab switches) */}
      <div hidden={tab !== 'test'} className={tab === 'test' ? undefined : 'hidden'}>
        <ConnectSandboxTab onGlobalRefresh={onGlobalRefresh} />
      </div>
    </div>
  )
}
