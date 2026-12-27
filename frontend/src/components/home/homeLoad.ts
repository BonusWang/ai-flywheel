import { api } from '../../api'
import { errorMessage } from '../../lib/errors'
import type { HomeData } from './deskTypes'

/** The one timeout of a home load. Past it the state fails with reason `timeout`. */
export const HOME_LOAD_TIMEOUT_MS = 10_000

/** Dead-lettered queue items read per home load; their payload can carry whole conversations. */
export const HOME_DEAD_LETTER_LIMIT = 10

/** Reads the whole home bundle: the three read-only endpoints, all or nothing. */
export async function fetchHomeData(): Promise<HomeData> {
  const [overview, automations, deadLetterPage] = await Promise.all([
    api.overview(),
    api.automations(),
    api.listQueue({ status: 'dead_letter', limit: HOME_DEAD_LETTER_LIMIT }),
  ])
  const deadLetters = deadLetterPage.items ?? []
  return {
    overview,
    automations,
    deadLetters,
    deadLetterTotal: deadLetterPage.total ?? deadLetters.length,
  }
}

/** No run data at all: the engine has never recorded a run for the desk to show. */
export function isEmptyHomeData(data: HomeData): boolean {
  return data.overview.latest_run === null
}

export type HomeLoadOutcome =
  | { ok: true; data: HomeData }
  | { ok: false; reason: 'error' | 'timeout'; message: string }

/**
 * One load with the single timeout. A timeout or a rejected request both come back
 * as `{ ok: false }` — there is no partial success and no silent fallback: the caller
 * fails the whole state and clears the old data.
 */
export async function loadHomeDataWithTimeout(
  timeoutMs: number = HOME_LOAD_TIMEOUT_MS
): Promise<HomeLoadOutcome> {
  let timer: ReturnType<typeof setTimeout> | null = null
  const timedOut = new Promise<HomeLoadOutcome>((resolve) => {
    timer = setTimeout(() => {
      resolve({
        ok: false,
        reason: 'timeout',
        message: `请求超过 ${Math.round(timeoutMs / 1000)} 秒仍未完成`,
      })
    }, timeoutMs)
  })
  const attempt = fetchHomeData().then(
    (data): HomeLoadOutcome => ({ ok: true, data }),
    (err: unknown): HomeLoadOutcome => ({
      ok: false,
      reason: 'error',
      message: errorMessage(err, '加载今日状态失败'),
    })
  )
  try {
    return await Promise.race([attempt, timedOut])
  } finally {
    if (timer) clearTimeout(timer)
  }
}
