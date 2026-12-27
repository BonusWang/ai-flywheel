import { useCallback, useEffect, useRef, useState } from 'react'
import type { HomeData, HomeDeskStore, HomeLoadState } from './deskTypes'
import { isEmptyHomeData, loadHomeDataWithTimeout } from './homeLoad'

interface HomeDataState {
  loadState: HomeLoadState
  data: HomeData | null
  lastSuccessfulLoadAt: string | null
}

const INITIAL_STATE: HomeDataState = {
  loadState: { status: 'loading' },
  data: null,
  lastSuccessfulLoadAt: null,
}

/**
 * The app-level home data store. One load reads the whole home bundle with one
 * timeout; the result is exactly one of loading / ready / empty / failed.
 *
 * - A first load or a retry from `failed` shows `loading` (the skeleton).
 * - A refresh while data is on screen keeps the current data visible until the
 *   request settles; if it fails, the old data is cleared and the error page shows.
 * - `lastSuccessfulLoadAt` survives failures for the session so the error page can
 *   say when the last good load happened.
 * - Concurrent reload requests coalesce: one in-flight load plus at most one
 *   trailing reload (SSE bursts fire several events in a row).
 */
export function useHomeData(active: boolean): HomeDeskStore {
  const [state, setState] = useState<HomeDataState>(INITIAL_STATE)
  const inFlightRef = useRef(false)
  const queuedRef = useRef(false)
  const mountedRef = useRef(true)
  const requestSeqRef = useRef(0)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const runLoad = useCallback(async (): Promise<void> => {
    if (inFlightRef.current) {
      queuedRef.current = true
      return
    }
    inFlightRef.current = true
    const seq = ++requestSeqRef.current
    setState((prev) =>
      prev.data === null ? { ...prev, loadState: { status: 'loading' } } : prev
    )
    const outcome = await loadHomeDataWithTimeout()
    inFlightRef.current = false
    if (mountedRef.current && seq === requestSeqRef.current) {
      if (outcome.ok) {
        const loadedAt = new Date().toISOString()
        setState({
          data: outcome.data,
          lastSuccessfulLoadAt: loadedAt,
          loadState: isEmptyHomeData(outcome.data)
            ? { status: 'empty' }
            : { status: 'ready', data: outcome.data, loadedAt },
        })
      } else {
        setState((prev) => ({
          data: null,
          lastSuccessfulLoadAt: prev.lastSuccessfulLoadAt,
          loadState: {
            status: 'failed',
            reason: outcome.reason,
            message: outcome.message,
            failedAt: new Date().toISOString(),
          },
        }))
      }
    }
    if (mountedRef.current && queuedRef.current) {
      queuedRef.current = false
      void runLoad()
    }
  }, [])

  // Coming back to the home page refreshes the desk (skip the very first mount:
  // the app's own mount effect already starts the first load).
  const prevActiveRef = useRef(active)
  useEffect(() => {
    if (active && !prevActiveRef.current) {
      void runLoad()
    }
    prevActiveRef.current = active
  }, [active, runLoad])

  return {
    loadState: state.loadState,
    data: state.data,
    lastSuccessfulLoadAt: state.lastSuccessfulLoadAt,
    reload: runLoad,
  }
}
