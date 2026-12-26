import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Loader2, RefreshCw, Save, X } from 'lucide-react'
import type { NavigateFn, PageKey, RouteIntent } from '../App'
import { ConnectClientsTab } from '../components/connect/ConnectClientsTab'
import {
  SettingsScheduleTab,
  type ScheduleTabActions,
  type ScheduleTabStatus,
} from '../components/connect/SettingsScheduleTab'
import { SettingsStorageTab } from '../components/connect/SettingsStorageTab'
import { useSettingsForm } from '../components/connect/useSettingsForm'
import { useScheduleDrafts } from '../components/connect/useScheduleDrafts'
import { PageHeader, PageShell, UnderlineTabs, tabId, tabPanelId } from '../components/PageLayout'
import { Collapse } from '../components/ui/Collapse'

interface Props {
  intent?: RouteIntent
  refreshToken?: number
  queuedCount?: number
  onNavigate?: NavigateFn
  onGlobalRefresh?: () => void
}

type SettingsTabKey = 'schedule' | 'storage' | 'connect'

const SETTINGS_TABS_ID = 'settings-tabs'

const INITIAL_SCHEDULE_STATUS: ScheduleTabStatus = {
  dirty: false,
  saving: false,
  canSave: true,
  refreshing: false,
  missedToday: false,
  running: false,
  humanSchedule: '',
}

export const SettingsPage: React.FC<Props> = ({
  intent,
  refreshToken = 0,
  queuedCount,
  onNavigate,
  onGlobalRefresh,
}) => {
  const [tab, setTab] = useState<SettingsTabKey>(intent?.settingsTab || 'schedule')
  const [restartNotice, setRestartNotice] = useState<string[]>([])
  const [scheduleStatus, setScheduleStatus] = useState<ScheduleTabStatus>(INITIAL_SCHEDULE_STATUS)
  const scheduleActionsRef = useRef<ScheduleTabActions | null>(null)
  // Unsaved schedule drafts live here so unmounting the tab keeps them.
  const scheduleDrafts = useScheduleDrafts()

  const handleRestartNotice = useCallback((reasons: string[]) => {
    if (reasons.length === 0) return
    setRestartNotice((prev) => Array.from(new Set([...prev, ...reasons])))
  }, [])

  const {
    connectData,
    draft,
    apiKey,
    apiKeyConfigured,
    webhookSecret,
    webhookSecretConfigured,
    webhookTimeoutValid,
    saving,
    feishuCheck,
    feishuCheckBusy,
    feishuCheckError,
    isDirty,
    setField,
    setApiKey,
    setWebhookSecret,
    discardChanges,
    saveSettings,
    runFeishuCheck,
    refreshConnectMeta,
  } = useSettingsForm(onGlobalRefresh, handleRestartNotice)

  // Honor deep-link intent from App.tsx (e.g. /settings?tab=storage, /automations -> schedule)
  useEffect(() => {
    if (!intent?.nonce || !intent.settingsTab) return
    setTab(intent.settingsTab)
  }, [intent?.nonce, intent?.settingsTab])

  // Unified Ctrl/Cmd+S shortcut for Tab 1 (schedule) and Tab 2 (storage)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== 's') return
      if (tab === 'storage') {
        e.preventDefault()
        void saveSettings()
      } else if (tab === 'schedule') {
        e.preventDefault()
        void scheduleActionsRef.current?.saveAll()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [tab, saveSettings])

  // Allow child tabs (e.g. Watchdogs "前往配置飞书") to switch settings sub-tabs even without external router
  const handleNavigate: NavigateFn = useCallback(
    (page: PageKey, nextIntent?: RouteIntent) => {
      if (page === 'settings' && nextIntent?.settingsTab) {
        setTab(nextIntent.settingsTab)
      }
      onNavigate?.(page, nextIntent)
    },
    [onNavigate]
  )

  const headerActions = (() => {
    if (tab === 'storage') {
      return (
        <>
          {isDirty && (
            <button
              type="button"
              disabled={saving}
              onClick={discardChanges}
              className="btn-secondary"
            >
              放弃修改
            </button>
          )}
          <button
            type="button"
            disabled={!isDirty || saving || !webhookTimeoutValid}
            onClick={() => void saveSettings()}
            className="btn-primary-action h-8 rounded-[var(--radius-control)] px-3.5 text-[12.5px]"
          >
            {saving ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Save className="w-3.5 h-3.5" />
            )}
            <span>{saving ? '保存中…' : isDirty ? '保存设置' : '已同步'}</span>
          </button>
        </>
      )
    }
    if (tab === 'schedule') {
      return (
        <>
          {scheduleStatus.dirty ? (
            <>
              <button
                type="button"
                disabled={scheduleStatus.saving}
                onClick={() => scheduleActionsRef.current?.discardAll()}
                className="btn-secondary"
              >
                放弃修改
              </button>
              <button
                type="button"
                disabled={scheduleStatus.saving || !scheduleStatus.canSave}
                onClick={() => void scheduleActionsRef.current?.saveAll()}
                className="btn-primary-action h-8 rounded-[var(--radius-control)] px-3.5 text-[12.5px]"
              >
                {scheduleStatus.saving ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Save className="w-3.5 h-3.5" />
                )}
                <span>{scheduleStatus.saving ? '保存中…' : '保存修改'}</span>
              </button>
            </>
          ) : (
            <button
              type="button"
              disabled={scheduleStatus.refreshing}
              onClick={() => void scheduleActionsRef.current?.refresh()}
              className="btn-secondary"
            >
              <RefreshCw
                className={`w-3.5 h-3.5 ${scheduleStatus.refreshing ? 'animate-spin' : ''}`}
              />
              <span>刷新状态</span>
            </button>
          )}
        </>
      )
    }
    return undefined
  })()

  const tabRightSlot = (() => {
    if (tab === 'schedule') {
      if (scheduleStatus.dirty) {
        return (
          <span className="wb-meta hidden sm:inline-flex">
            <span>有未保存修改 · Ctrl / Cmd + S 保存</span>
          </span>
        )
      }
      return (
        <span className="wb-meta hidden sm:inline-flex">
          <span
            className={
              scheduleStatus.running
                ? 'status-dot-live bg-ok shrink-0'
                : 'size-1.5 rounded-full bg-ink-4 shrink-0'
            }
          />
          <span>
            {scheduleStatus.running
              ? `定时运行中 · ${scheduleStatus.humanSchedule}`
              : '自动调度已暂停'}
          </span>
        </span>
      )
    }
    if (tab === 'storage') {
      return (
        <span className="wb-meta hidden sm:inline-flex">
          <span>{isDirty ? '有未保存修改 · Ctrl / Cmd + S 保存' : '与当前配置同步'}</span>
        </span>
      )
    }
    return undefined
  })()

  return (
    <PageShell className="pb-12">
      <PageHeader
        title="设置"
        subtitle="管理定时调度、审批分层与安全阀、笔记目录、整理模型、通知通道及客户端接入。"
        actions={headerActions}
      />

      <UnderlineTabs
        ariaLabel="设置视图切换"
        idBase={SETTINGS_TABS_ID}
        items={[
          {
            key: 'schedule',
            label: '调度与审批',
            badge:
              scheduleStatus.missedToday || scheduleStatus.dirty ? (
                <span
                  className="size-1.5 rounded-full bg-amber shrink-0"
                  title={scheduleStatus.missedToday ? '今日定时已错过' : '有未保存修改'}
                />
              ) : undefined,
          },
          {
            key: 'storage',
            label: '目录、模型与通道',
            badge: isDirty ? (
              <span className="size-1.5 rounded-full bg-amber shrink-0" title="有未保存修改" />
            ) : undefined,
          },
          { key: 'connect', label: '客户端接入' },
        ]}
        active={tab}
        onChange={(k) => setTab(k as SettingsTabKey)}
        rightSlot={tabRightSlot}
      />

      <Collapse open={restartNotice.length > 0}>
        <div
          role="status"
          className="rounded-[var(--radius-card)] border border-amber/40 bg-amber-soft/55 px-4 py-3 text-[12.5px] text-ink-2 flex items-start justify-between gap-3"
        >
          <div className="min-w-0">
            <div className="font-semibold text-ink">
              设置已保存，以下启动项需重启后台服务后生效：
            </div>
            <ul className="mt-1.5 list-disc pl-5 space-y-0.5 text-ink-3">
              {restartNotice.map((reason) => (
                <li key={reason} className="mono text-[11.5px]">
                  {reason}
                </li>
              ))}
            </ul>
          </div>
          <button
            type="button"
            aria-label="关闭重启提示"
            onClick={() => setRestartNotice([])}
            className="icon-button shrink-0"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </Collapse>

      {/* Tab 1: Scheduler, Approval Stratification, Safety Valves, Weekly Dream & Watchdogs */}
      {tab === 'schedule' && (
        <div
          key="schedule-tab"
          role="tabpanel"
          id={tabPanelId(SETTINGS_TABS_ID, 'schedule')}
          aria-labelledby={tabId(SETTINGS_TABS_ID, 'schedule')}
          className="animate-tab-enter"
        >
          <SettingsScheduleTab
            refreshToken={refreshToken}
            queuedCount={queuedCount}
            connectConfig={connectData?.config}
            onNavigate={handleNavigate}
            onGlobalRefresh={onGlobalRefresh}
            onConfigSynced={refreshConnectMeta}
            onRestartNotice={handleRestartNotice}
            onStatusChange={setScheduleStatus}
            actionsRef={scheduleActionsRef}
            drafts={scheduleDrafts}
          />
        </div>
      )}

      {/* Tab 2: Directories, Runner Model & Notification Channels */}
      {tab === 'storage' && (
        <div
          key="storage-tab"
          role="tabpanel"
          id={tabPanelId(SETTINGS_TABS_ID, 'storage')}
          aria-labelledby={tabId(SETTINGS_TABS_ID, 'storage')}
          className="animate-tab-enter"
        >
          <SettingsStorageTab
            draft={draft}
            apiKey={apiKey}
            apiKeyConfigured={apiKeyConfigured}
            webhookSecret={webhookSecret}
            webhookSecretConfigured={webhookSecretConfigured}
            webhookTimeoutValid={webhookTimeoutValid}
            feishuCheck={feishuCheck}
            feishuCheckBusy={feishuCheckBusy}
            feishuCheckError={feishuCheckError}
            onFieldChange={setField}
            onApiKeyChange={setApiKey}
            onWebhookSecretChange={setWebhookSecret}
            onRunFeishuCheck={() => void runFeishuCheck()}
          />

          {isDirty && (
            <div className="sticky bottom-4 z-20 mt-5 flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-line-strong bg-surface/95 px-4 py-2.5 shadow-[var(--shadow-soft)] backdrop-blur-md">
              <span className="inline-flex items-center gap-2 text-[12.5px] font-medium text-ink">
                <span className="size-2 rounded-full bg-amber shrink-0" />
                <span>有未保存的设置修改</span>
                <span className="hidden sm:inline text-[12px] font-normal text-ink-4">
                  （支持 Ctrl / Cmd + S 快捷保存）
                </span>
              </span>
              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  disabled={saving}
                  onClick={discardChanges}
                  className="btn-secondary"
                >
                  放弃修改
                </button>
                <button
                  type="button"
                  disabled={saving || !webhookTimeoutValid}
                  onClick={() => void saveSettings()}
                  className="btn-primary-action h-8 rounded-[var(--radius-control)] px-3.5 text-[12.5px]"
                >
                  {saving ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Save className="w-3.5 h-3.5" />
                  )}
                  <span>{saving ? '保存中…' : '保存设置'}</span>
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Tab 3: AI Client Connection Guides */}
      {tab === 'connect' && (
        <div
          key="connect-tab"
          role="tabpanel"
          id={tabPanelId(SETTINGS_TABS_ID, 'connect')}
          aria-labelledby={tabId(SETTINGS_TABS_ID, 'connect')}
          className="animate-tab-enter"
        >
          <ConnectClientsTab connectData={connectData} />
        </div>
      )}
    </PageShell>
  )
}
