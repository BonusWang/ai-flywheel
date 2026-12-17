import { useCallback, useEffect, useMemo, useReducer } from 'react'
import { api } from '../../api'
import { errorMessage } from '../../lib/errors'
import type { ConnectConfigSnapshot, ConnectPayload, FeishuCheckStatus } from '../../types'
import { useToast } from '../ui/Toast'

export interface StorageDraft {
  overrideDir: string
  skillsDirs: string
  kbType: string
  kbRoot: string
  runnerMode: string
  apiBaseUrl: string
  apiModel: string
  cliCmd: string
  cliArgs: string
  feishuEnabled: boolean
  feishuUserId: string
  feishuNotifyFyi: boolean
  feishuInteractive: boolean
  feishuApproverIds: string
  webhookEnabled: boolean
  webhookUrl: string
  webhookNotifyFyi: boolean
  webhookTimeoutSeconds: string
}

interface WebhookDeliveryRuntime {
  enabled?: boolean
  url?: string
  secret_configured?: boolean
  timeout_seconds?: number
  notify_on_fyi?: boolean
}

interface ExtendedConnectConfig extends ConnectConfigSnapshot {
  delivery?: ConnectConfigSnapshot['delivery'] & {
    webhook?: WebhookDeliveryRuntime
  }
}

const INITIAL_DRAFT: StorageDraft = {
  overrideDir: '',
  skillsDirs: '',
  kbType: 'builtin_kb',
  kbRoot: './data/knowledge',
  runnerMode: 'dry_run',
  apiBaseUrl: '',
  apiModel: '',
  cliCmd: '',
  cliArgs: '',
  feishuEnabled: false,
  feishuUserId: '',
  feishuNotifyFyi: false,
  feishuInteractive: false,
  feishuApproverIds: '',
  webhookEnabled: false,
  webhookUrl: '',
  webhookNotifyFyi: false,
  webhookTimeoutSeconds: '10',
}

const DRAFT_KEYS: ReadonlyArray<keyof StorageDraft> = [
  'overrideDir',
  'skillsDirs',
  'kbType',
  'kbRoot',
  'runnerMode',
  'apiBaseUrl',
  'apiModel',
  'cliCmd',
  'cliArgs',
  'feishuEnabled',
  'feishuUserId',
  'feishuNotifyFyi',
  'feishuInteractive',
  'feishuApproverIds',
  'webhookEnabled',
  'webhookUrl',
  'webhookNotifyFyi',
  'webhookTimeoutSeconds',
]

interface SettingsFormState {
  connectData: ConnectPayload | null
  draft: StorageDraft
  baseline: StorageDraft | null
  apiKey: string
  apiKeyConfigured: boolean
  webhookSecret: string
  webhookSecretConfigured: boolean
  saving: boolean
  feishuCheck: FeishuCheckStatus | null
  feishuCheckBusy: boolean
  feishuCheckError: string | null
}

const INITIAL_STATE: SettingsFormState = {
  connectData: null,
  draft: INITIAL_DRAFT,
  baseline: null,
  apiKey: '',
  apiKeyConfigured: false,
  webhookSecret: '',
  webhookSecretConfigured: false,
  saving: false,
  feishuCheck: null,
  feishuCheckBusy: false,
  feishuCheckError: null,
}

type FieldAction = {
  [K in keyof StorageDraft]: { type: 'set_field'; key: K; value: StorageDraft[K] }
}[keyof StorageDraft]

type SettingsFormAction =
  | {
      type: 'hydrated'
      connectData: ConnectPayload
      draft: StorageDraft
      apiKeyConfigured: boolean
      webhookSecretConfigured: boolean
    }
  | {
      type: 'refresh_connect_only'
      connectData: ConnectPayload
    }
  | FieldAction
  | { type: 'set_api_key'; value: string }
  | { type: 'set_webhook_secret'; value: string }
  | { type: 'discard' }
  | { type: 'set_saving'; saving: boolean }
  | { type: 'sync_feishu_baseline' }
  | { type: 'set_feishu_check'; status: FeishuCheckStatus | null }
  | { type: 'set_feishu_check_busy'; busy: boolean }
  | { type: 'set_feishu_check_error'; error: string | null }

function settingsFormReducer(
  state: SettingsFormState,
  action: SettingsFormAction
): SettingsFormState {
  switch (action.type) {
    case 'hydrated':
      return {
        ...state,
        connectData: action.connectData,
        draft: action.draft,
        baseline: action.draft,
        apiKey: '',
        apiKeyConfigured: action.apiKeyConfigured,
        webhookSecret: '',
        webhookSecretConfigured: action.webhookSecretConfigured,
      }
    case 'refresh_connect_only':
      return {
        ...state,
        connectData: action.connectData,
      }
    case 'set_field':
      return {
        ...state,
        draft: { ...state.draft, [action.key]: action.value },
      }
    case 'set_api_key':
      return { ...state, apiKey: action.value }
    case 'set_webhook_secret':
      return { ...state, webhookSecret: action.value }
    case 'discard':
      return state.baseline
        ? { ...state, draft: state.baseline, apiKey: '', webhookSecret: '' }
        : { ...state, apiKey: '', webhookSecret: '' }
    case 'set_saving':
      return { ...state, saving: action.saving }
    case 'sync_feishu_baseline': {
      const trimmedUserId = state.draft.feishuUserId.trim()
      const nextDraft: StorageDraft = { ...state.draft, feishuUserId: trimmedUserId }
      return {
        ...state,
        draft: nextDraft,
        baseline: state.baseline
          ? {
              ...state.baseline,
              feishuEnabled: nextDraft.feishuEnabled,
              feishuUserId: trimmedUserId,
              feishuNotifyFyi: nextDraft.feishuNotifyFyi,
              feishuInteractive: nextDraft.feishuInteractive,
              feishuApproverIds: nextDraft.feishuApproverIds,
            }
          : state.baseline,
      }
    }
    case 'set_feishu_check':
      return { ...state, feishuCheck: action.status }
    case 'set_feishu_check_busy':
      return { ...state, feishuCheckBusy: action.busy }
    case 'set_feishu_check_error':
      return { ...state, feishuCheckError: action.error }
  }
}

function buildFeishuConfigPatch(draft: StorageDraft) {
  return {
    enabled: draft.feishuEnabled,
    user_id: draft.feishuUserId.trim(),
    notify_on_fyi: draft.feishuNotifyFyi,
    interactive: draft.feishuInteractive,
    approver_open_ids: draft.feishuApproverIds
      .split(/[\s,，]+/)
      .map((s) => s.trim())
      .filter(Boolean),
  }
}

export function parseWebhookTimeout(raw: string): number | null {
  const trimmed = raw.trim()
  if (!/^\d+$/.test(trimmed)) return null
  const value = Number.parseInt(trimmed, 10)
  if (!Number.isInteger(value) || value < 1 || value > 120) return null
  return value
}

function draftFromConnectConfig(cfg: ConnectPayload['config']): {
  draft: StorageDraft
  apiKeyConfigured: boolean
  webhookSecretConfigured: boolean
} {
  const ext: ExtendedConnectConfig = cfg
  const webhook = ext.delivery?.webhook

  return {
    apiKeyConfigured: Boolean(ext.runner?.api?.api_key_configured),
    webhookSecretConfigured: Boolean(webhook?.secret_configured),
    draft: {
      overrideDir: ext.profile?.override_dir || '',
      skillsDirs: (ext.capabilities?.skills_dirs || []).join('\n'),
      kbType: ext.knowledge_sink?.type || 'builtin_kb',
      kbRoot: ext.knowledge_sink?.root || './data/knowledge',
      runnerMode: ext.runner?.mode || 'dry_run',
      apiBaseUrl: ext.runner?.api?.base_url || '',
      apiModel: ext.runner?.api?.model || '',
      cliCmd: ext.runner?.cli?.command || '',
      cliArgs: (ext.runner?.cli?.args || []).join(' '),
      feishuEnabled: Boolean(ext.delivery?.feishu_cli?.enabled),
      feishuUserId: ext.delivery?.feishu_cli?.user_id || '',
      feishuNotifyFyi: Boolean(ext.delivery?.feishu_cli?.notify_on_fyi),
      feishuInteractive: Boolean(ext.delivery?.feishu_cli?.interactive),
      feishuApproverIds: (ext.delivery?.feishu_cli?.approver_open_ids || []).join(', '),
      webhookEnabled: Boolean(webhook?.enabled),
      webhookUrl: webhook?.url || '',
      webhookNotifyFyi: Boolean(webhook?.notify_on_fyi),
      webhookTimeoutSeconds: String(webhook?.timeout_seconds ?? 10),
    },
  }
}

/**
 * Structured state and persistence hook for Tab 2 (`目录、模型与通道`) of SettingsPage.
 *
 * Strictly owns directories (`profile`, `capabilities`, `knowledge_sink`),
 * `runner`, and `delivery` (`feishu_cli` & `webhook`) — never writes `workflow` or
 * `safety_valves`, preventing cross-tab stale overwrites with Tab 1 (`调度与审批`).
 */
export function useSettingsForm(
  onGlobalRefresh?: () => void,
  onRestartNotice?: (reasons: string[]) => void
) {
  const toast = useToast()
  const [state, dispatch] = useReducer(settingsFormReducer, INITIAL_STATE)

  const loadAll = useCallback(async () => {
    const cRes = await api.connectInfo()
    const parsed = draftFromConnectConfig(cRes.config || {})
    dispatch({
      type: 'hydrated',
      connectData: cRes,
      ...parsed,
    })

    api
      .feishuCheckStatus()
      .then((status) => dispatch({ type: 'set_feishu_check', status }))
      .catch(() => dispatch({ type: 'set_feishu_check', status: null }))
  }, [])

  /**
   * Refreshes the shared `connectData` snapshot (used by Tab 1 safety valves & Tab 3 guides)
   * without touching any unsaved edits in Tab 2's form draft.
   */
  const refreshConnectMeta = useCallback(async () => {
    try {
      const cRes = await api.connectInfo()
      dispatch({ type: 'refresh_connect_only', connectData: cRes })
    } catch {
      // Keep existing snapshot on transient refresh failure.
    }
  }, [])

  useEffect(() => {
    loadAll().catch(() => {})
  }, [loadAll])

  useEffect(() => {
    if (!state.feishuCheck?.running) return
    const timer = window.setInterval(() => {
      api
        .feishuCheckStatus()
        .then((status) => {
          dispatch({ type: 'set_feishu_check', status })
          if (!status.running) onGlobalRefresh?.()
        })
        .catch(() => {})
    }, 2000)
    return () => window.clearInterval(timer)
  }, [state.feishuCheck?.running, onGlobalRefresh])

  const parsedWebhookTimeout = useMemo(
    () => parseWebhookTimeout(state.draft.webhookTimeoutSeconds),
    [state.draft.webhookTimeoutSeconds]
  )

  const webhookTimeoutValid = !state.draft.webhookEnabled || parsedWebhookTimeout !== null

  const isDirty = useMemo(() => {
    const { baseline, draft, apiKey, webhookSecret } = state
    if (!baseline) return false
    if (apiKey.trim() || webhookSecret.trim()) return true
    return DRAFT_KEYS.some((key) => draft[key] !== baseline[key])
  }, [state])

  const setField = useCallback(
    <K extends keyof StorageDraft>(key: K, value: StorageDraft[K]) => {
      dispatch({ type: 'set_field', key, value } as FieldAction)
    },
    []
  )

  const setApiKey = useCallback((value: string) => {
    dispatch({ type: 'set_api_key', value })
  }, [])

  const setWebhookSecret = useCallback((value: string) => {
    dispatch({ type: 'set_webhook_secret', value })
  }, [])

  const discardChanges = useCallback(() => {
    dispatch({ type: 'discard' })
    toast.push({ tone: 'info', message: '已还原未保存的目录、模型与通道设置' })
  }, [toast])

  const saveSettings = useCallback(async () => {
    if (state.saving || !isDirty) return
    if (state.draft.webhookEnabled && parsedWebhookTimeout === null) {
      toast.push({ tone: 'error', message: 'Webhook 超时时间须为 1 至 120 之间的整数秒' })
      return
    }
    dispatch({ type: 'set_saving', saving: true })
    try {
      const { draft, apiKey, webhookSecret } = state
      const apiPatch: Record<string, string> = {
        base_url: draft.apiBaseUrl.trim(),
        model: draft.apiModel.trim(),
      }
      if (apiKey.trim()) apiPatch.api_key = apiKey.trim()

      const webhookPatch: Record<string, unknown> = {
        enabled: draft.webhookEnabled,
        url: draft.webhookUrl.trim(),
        notify_on_fyi: draft.webhookNotifyFyi,
        timeout_seconds: parsedWebhookTimeout ?? 10,
      }
      if (webhookSecret.trim()) webhookPatch.secret = webhookSecret.trim()

      const saved = await api.updateConfig({
        profile: { override_dir: draft.overrideDir.trim() || null },
        capabilities: {
          skills_dirs: draft.skillsDirs
            .split('\n')
            .map((s) => s.trim())
            .filter(Boolean),
        },
        knowledge_sink: {
          type: draft.kbType,
          root: draft.kbRoot.trim() || './data/knowledge',
        },
        runner: {
          mode: draft.runnerMode,
          api: apiPatch,
          cli: {
            command: draft.cliCmd.trim(),
            args: draft.cliArgs.trim() ? draft.cliArgs.trim().split(/\s+/) : [],
          },
        },
        delivery: {
          feishu_cli: buildFeishuConfigPatch(draft),
          webhook: webhookPatch,
        },
      })
      await loadAll()
      onGlobalRefresh?.()
      if (saved.restart_required) {
        const reasons =
          saved.restart_reasons && saved.restart_reasons.length > 0
            ? saved.restart_reasons
            : ['flywheel.yaml（请重启后台服务使启动项生效）']
        onRestartNotice?.(reasons)
        toast.push({ tone: 'warn', message: '设置已保存，部分项需重启服务后生效' })
      } else {
        toast.push('设置已保存并立即生效')
      }
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '保存设置失败') })
    } finally {
      dispatch({ type: 'set_saving', saving: false })
    }
  }, [state, isDirty, parsedWebhookTimeout, loadAll, onGlobalRefresh, onRestartNotice, toast])

  const runFeishuCheck = useCallback(async () => {
    if (state.feishuCheckBusy || state.feishuCheck?.running) return
    dispatch({ type: 'set_feishu_check_error', error: null })
    dispatch({ type: 'set_feishu_check_busy', busy: true })
    try {
      const saved = await api.updateConfig({
        delivery: {
          feishu_cli: buildFeishuConfigPatch(state.draft),
        },
      })
      if (saved.restart_required) {
        const reasons =
          saved.restart_reasons && saved.restart_reasons.length > 0
            ? saved.restart_reasons
            : ['delivery.feishu_cli']
        onRestartNotice?.(reasons)
      }
      dispatch({ type: 'sync_feishu_baseline' })
      await api.startFeishuCheck(120)
      const st = await api.feishuCheckStatus()
      dispatch({ type: 'set_feishu_check', status: { ...st, running: true } })
      toast.push({ tone: 'info', message: '已发出飞书测试卡片，请在飞书点击「我收到了」' })
    } catch (err: unknown) {
      dispatch({
        type: 'set_feishu_check_error',
        error: errorMessage(err, '飞书链路自检失败'),
      })
    } finally {
      dispatch({ type: 'set_feishu_check_busy', busy: false })
    }
  }, [state.draft, state.feishuCheck?.running, state.feishuCheckBusy, onRestartNotice, toast])

  return {
    ...state,
    isDirty,
    webhookTimeoutValid,
    setField,
    setApiKey,
    setWebhookSecret,
    discardChanges,
    saveSettings,
    runFeishuCheck,
    refreshConnectMeta,
  }
}
