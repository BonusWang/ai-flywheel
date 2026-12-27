import { useRef, useState, type Dispatch, type MutableRefObject, type SetStateAction } from 'react'
import type { CronPreset } from '../../lib/cronVisual'

export interface SafetyValvesDraft {
  workflowEnabled: boolean
  autoApproveWrites: boolean
  modelExecutionEnabled: boolean
  skillWriteEnabled: boolean
}

export const INITIAL_SAFETY_VALVES: SafetyValvesDraft = {
  workflowEnabled: true,
  autoApproveWrites: false,
  modelExecutionEnabled: true,
  skillWriteEnabled: true,
}

export interface SafetyValvesState {
  baseline: SafetyValvesDraft | null
  draft: SafetyValvesDraft
}

export interface ScheduleDraftsState {
  cronDraft: string
  setCronDraft: Dispatch<SetStateAction<string>>
  preset: CronPreset
  setPreset: Dispatch<SetStateAction<CronPreset>>
  hour: string
  setHour: Dispatch<SetStateAction<string>>
  minute: string
  setMinute: Dispatch<SetStateAction<string>>
  approvalModeDraft: string
  setApprovalModeDraft: Dispatch<SetStateAction<string>>
  smartIncidentsDraft: boolean
  setSmartIncidentsDraft: Dispatch<SetStateAction<boolean>>
  smartProjectConfigDraft: boolean
  setSmartProjectConfigDraft: Dispatch<SetStateAction<boolean>>
  splitRoutineDraft: boolean
  setSplitRoutineDraft: Dispatch<SetStateAction<boolean>>
  thresholdDraft: string
  setThresholdDraft: Dispatch<SetStateAction<string>>
  valvesState: SafetyValvesState
  setValvesState: Dispatch<SetStateAction<SafetyValvesState>>
  cronDirtyRef: MutableRefObject<boolean>
  approvalDirtyRef: MutableRefObject<boolean>
}

/**
 * Unsaved drafts of the `调度与审批` tab. Owned by SettingsPage so that switching to
 * another settings tab unmounts the schedule panel without silently losing edits.
 */
export function useScheduleDrafts(): ScheduleDraftsState {
  const [cronDraft, setCronDraft] = useState('0 20 * * *')
  const [preset, setPreset] = useState<CronPreset>('daily')
  const [hour, setHour] = useState('20')
  const [minute, setMinute] = useState('00')
  const [approvalModeDraft, setApprovalModeDraft] = useState('smart')
  const [smartIncidentsDraft, setSmartIncidentsDraft] = useState(false)
  const [smartProjectConfigDraft, setSmartProjectConfigDraft] = useState(false)
  const [splitRoutineDraft, setSplitRoutineDraft] = useState(false)
  const [thresholdDraft, setThresholdDraft] = useState('6')
  const [valvesState, setValvesState] = useState<SafetyValvesState>({
    baseline: null,
    draft: INITIAL_SAFETY_VALVES,
  })
  const cronDirtyRef = useRef(false)
  const approvalDirtyRef = useRef(false)

  return {
    cronDraft,
    setCronDraft,
    preset,
    setPreset,
    hour,
    setHour,
    minute,
    setMinute,
    approvalModeDraft,
    setApprovalModeDraft,
    smartIncidentsDraft,
    setSmartIncidentsDraft,
    smartProjectConfigDraft,
    setSmartProjectConfigDraft,
    splitRoutineDraft,
    setSplitRoutineDraft,
    thresholdDraft,
    setThresholdDraft,
    valvesState,
    setValvesState,
    cronDirtyRef,
    approvalDirtyRef,
  }
}
