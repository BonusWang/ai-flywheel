import { useCallback, useEffect, useMemo, useReducer } from 'react'
import { api } from '../../api'
import { errorMessage } from '../../lib/errors'
import type { ConnectPayload, FeishuCheckStatus } from '../../types'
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
  approvalMode: string
  workflowEnabled: boolean
  skillWriteEnabled: boolean
  feishuEnabled: boolean
  feishuUserId: string
  feishuNotifyFyi: boolean
  feishuInteractive: boolean
  feishuApproverIds: string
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
  approvalMode: 'smart',
  workflowEnabled: true,
  skillWriteEnabled: true,
  feishuEnabled: false,
  feishuUserId: '',
  feishuNotifyFyi: false,
  feishuInteractive: false,
  feishuApproverIds: '',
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
  'approvalMode',
  'workflowEnabled',
  'skillWriteEnabled',
  'feishuEnabled',
  'feishuUserId',
  'feishuNotifyFyi',
  'feishuInteractive',
  'feishuApproverIds',
]

interface SettingsFormState {
  connectData: ConnectPayload | null
  draft: StorageDraft
  baseline: StorageDraft | null
  apiKey: string
  apiKeyConfigured: boolean
  scheduleEnabled: boolean
  dailyCron: string
  saving: boolean
  restartNotice: string[]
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
  scheduleEnabled: false,
  dailyCron: '0 20 * * *',
  saving: false,
  restartNotice: [],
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
      scheduleEnabled: boolean
      dailyCron: string
    }
  | FieldAction
  | { type: 'set_api_key'; value: string }
  | { type: 'discard' }
  | { type: 'set_saving'; saving: boolean }
  | { type: 'set_restart_notice'; reasons: string[] }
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
        scheduleEnabled: action.scheduleEnabled,
        dailyCron: action.dailyCron,
      }
    case 'set_field':
      return {
        ...state,
        draft: { ...state.draft, [action.key]: action.value },
      }
    case 'set_api_key':
      return { ...state, apiKey: action.value }
    case 'discard':
      return state.baseline
        ? { ...state, draft: state.baseline, apiKey: '' }
        : { ...state, apiKey: '' }
    case 'set_saving':
      return { ...state, saving: action.saving }
    case 'set_restart_notice':
      return { ...state, restartNotice: action.reasons }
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

function draftFromConnectConfig(cfg: ConnectPayload['config']): {
  draft: StorageDraft
  apiKeyConfigured: boolean
  scheduleEnabled: boolean
  dailyCron: string
} {
  const configuredMode = String(cfg.workflow?.approval_mode || 'always')
  const workflowAuto = Boolean(cfg.workflow?.auto_approve_writes)
  const valveAuto = Boolean(cfg.safety_valves?.auto_approve_writes)
  const resolvedMode =
    configuredMode === 'auto'
      ? valveAuto
        ? 'auto'
        : 'smart'
      : workflowAuto && valveAuto
        ? 'auto'
        : configuredMode

  return {
    apiKeyConfigured: Boolean(cfg.runner?.api?.api_key_configured),
    scheduleEnabled: Boolean(cfg.workflow?.schedule_enabled),
    dailyCron: String(cfg.workflow?.daily_cron || '0 20 * * *'),
    draft: {
      overrideDir: cfg.profile?.override_dir || '',
      skillsDirs: (cfg.capabilities?.skills_dirs || []).join('\n'),
      kbType: cfg.knowledge_sink?.type || 'builtin_kb',
      kbRoot: cfg.knowledge_sink?.root || './data/knowledge',
      runnerMode: cfg.runner?.mode || 'dry_run',
      apiBaseUrl: cfg.runner?.api?.base_url || '',
      apiModel: cfg.runner?.api?.model || '',
      cliCmd: cfg.runner?.cli?.command || '',
      cliArgs: (cfg.runner?.cli?.args || []).join(' '),
      approvalMode: resolvedMode,
      workflowEnabled: cfg.safety_valves?.workflow_enabled !== false,
      skillWriteEnabled: cfg.safety_valves?.skill_write_enabled !== false,
      feishuEnabled: Boolean(cfg.delivery?.feishu_cli?.enabled),
      feishuUserId: cfg.delivery?.feishu_cli?.user_id || '',
      feishuNotifyFyi: Boolean(cfg.delivery?.feishu_cli?.notify_on_fyi),
      feishuInteractive: Boolean(cfg.delivery?.feishu_cli?.interactive),
      feishuApproverIds: (cfg.delivery?.feishu_cli?.approver_open_ids || []).join(', '),
    },
  }
}

/**
 * Structured state and persistence hook for SettingsPage.
 *
 * Replaces the loose per-field `useState` hooks with a typed reducer for the
 * storage / runner / safety-valves / Feishu settings form and self-check lifecycle.
 */
export function useSettingsForm(onGlobalRefresh: () => void) {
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
          if (!status.running) onGlobalRefresh()
        })
        .catch(() => {})
    }, 2000)
    return () => window.clearInterval(timer)
  }, [state.feishuCheck?.running, onGlobalRefresh])

  const isDirty = useMemo(() => {
    const { baseline, draft, apiKey } = state
    if (!baseline) return false
    if (apiKey.trim()) return true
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

  const discardChanges = useCallback(() => {
    dispatch({ type: 'discard' })
    toast.push({ tone: 'info', message: '已还原未保存的设置' })
  }, [toast])

  const saveSettings = useCallback(async () => {
    if (state.saving || !isDirty) return
    dispatch({ type: 'set_saving', saving: true })
    try {
      const { draft, apiKey } = state
      const apiPatch: Record<string, string> = {
        base_url: draft.apiBaseUrl.trim(),
        model: draft.apiModel.trim(),
      }
      if (apiKey.trim()) apiPatch.api_key = apiKey.trim()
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
        workflow: {
          approval_mode: draft.approvalMode,
          auto_approve_writes: draft.approvalMode === 'auto',
        },
        delivery: {
          feishu_cli: buildFeishuConfigPatch(draft),
        },
        safety_valves: {
          workflow_enabled: draft.workflowEnabled,
          skill_write_enabled: draft.skillWriteEnabled,
          auto_approve_writes: draft.approvalMode === 'auto',
        },
      })
      await loadAll()
      onGlobalRefresh()
      if (saved.restart_required) {
        dispatch({ type: 'set_restart_notice', reasons: saved.restart_reasons || [] })
        toast.push({ tone: 'warn', message: '设置已保存，部分项需重启服务后生效' })
      } else {
        dispatch({ type: 'set_restart_notice', reasons: [] })
        toast.push('设置已保存并立即生效')
      }
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '保存设置失败') })
    } finally {
      dispatch({ type: 'set_saving', saving: false })
    }
  }, [state, isDirty, loadAll, onGlobalRefresh, toast])

  const runFeishuCheck = useCallback(async () => {
    if (state.feishuCheckBusy || state.feishuCheck?.running) return
    dispatch({ type: 'set_feishu_check_error', error: null })
    dispatch({ type: 'set_feishu_check_busy', busy: true })
    try {
      await api.updateConfig({
        delivery: {
          feishu_cli: buildFeishuConfigPatch(state.draft),
        },
      })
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
  }, [state.draft, state.feishuCheck?.running, state.feishuCheckBusy, toast])

  return {
    ...state,
    isDirty,
    setField,
    setApiKey,
    discardChanges,
    saveSettings,
    runFeishuCheck,
  }
}
