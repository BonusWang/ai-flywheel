import React, { createContext, useContext, useEffect, useState } from 'react'
import { api } from '../api'
import type { DictItem } from '../types'

export type DictMap = Record<string, DictItem[]>

const EMPTY_DICTS: DictMap = {}

const DictsContext = createContext<DictMap>(EMPTY_DICTS)

/**
 * Resolve one display label from the unified backend dictionary (`sys_dict_items`),
 * falling back to `fallback` (typically a map entry from `labels.ts`) or the raw code.
 */
export function dictLabel(
  dicts: DictMap | null | undefined,
  dictType: string,
  code: string | null | undefined,
  fallback?: string
): string {
  if (!code) return fallback ?? '—'
  const items = dicts?.[dictType]
  if (items) {
    const match = items.find((entry) => entry.code === code)
    if (match?.label_zh) return match.label_zh
  }
  return fallback ?? code
}

/**
 * Fetches `/api/site/dicts` once at app startup and shares the dictionary across
 * the console. Silently falls back to an empty map if unavailable so consumers
 * render cleanly using `labels.ts` defaults.
 */
export const DictsProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [dicts, setDicts] = useState<DictMap>(EMPTY_DICTS)

  useEffect(() => {
    let active = true
    api
      .listDicts()
      .then((res) => {
        if (active && res?.dicts) {
          setDicts(res.dicts)
        }
      })
      .catch(() => {
        // Silent fallback to `labels.ts` tables when the dictionary endpoint is unavailable.
      })
    return () => {
      active = false
    }
  }, [])

  return <DictsContext.Provider value={dicts}>{children}</DictsContext.Provider>
}

export function useDicts(): DictMap {
  return useContext(DictsContext)
}
