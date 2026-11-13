export type MusicJobSubmission = {
  job_id: string
  status: 'queued' | 'running' | 'cancel_requested' | 'interrupted' | 'failed' | 'cancelled' | 'succeeded'
  created: boolean
  worker_started: boolean
  worker_mode: 'local' | 'external'
}

/** A missing, malformed or server-error reply cannot confirm a write's outcome. */
export async function submitMusicJob(path: string, payload: unknown, cancel?: AbortSignal): Promise<MusicJobSubmission> {
  const timeout=AbortSignal.timeout(180000)
  const response = await fetch(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload), signal: cancel ? AbortSignal.any([cancel,timeout]) : timeout,
  })
  if (!response.ok) {
    if (response.status === 408 || response.status >= 500) throw new TypeError('Neznámý výsledek.')
    const body: unknown = await response.json().catch(() => null)
    const detail = body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string' ? body.detail : 'Požadavek se nepodařilo dokončit.'
    throw new Error(detail)
  }
  const value: unknown = await response.json().catch(() => { throw new TypeError('Neznámý výsledek.') })
  if (!value || typeof value !== 'object') throw new TypeError('Neznámý výsledek.')
  const data = value as Record<string, unknown>
  if (typeof data.job_id !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(data.job_id)
      || typeof data.status !== 'string' || !['queued', 'running', 'cancel_requested', 'interrupted', 'failed', 'cancelled', 'succeeded'].includes(data.status)
      || typeof data.created !== 'boolean' || typeof data.worker_started !== 'boolean'
      || (data.worker_mode !== 'local' && data.worker_mode !== 'external')) throw new TypeError('Neznámý výsledek.')
  return data as MusicJobSubmission
}

export function musicSubmissionUncertain(error: unknown): boolean {
  return error instanceof TypeError || error instanceof DOMException && (error.name === 'TimeoutError' || error.name === 'AbortError')
}
