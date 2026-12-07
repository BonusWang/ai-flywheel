/** Extract a human-readable message from an unknown caught value. */
export function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return err.message
  if (typeof err === 'object' && err !== null && 'message' in err) {
    const msg = (err as { message?: unknown }).message
    if (typeof msg === 'string' && msg.trim()) return msg
  }
  if (typeof err === 'string' && err.trim()) return err
  return fallback
}

/**
 * A failed API call: the HTTP status, so a caller can tell a rejected request
 * (422: nothing was written) from a transport or server failure, plus the
 * server's own reason when it sent one.
 */
export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

/** The sentence to show for a failed policy write, keyed on what the status says happened. */
export function requestFailureMessage(err: unknown, fallback: string): string {
  const reason = errorMessage(err, fallback)
  if (err instanceof ApiError && err.status === 422) {
    return `校验未通过（422），后端未写入：${reason}`
  }
  return reason
}
