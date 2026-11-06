export type Generation = { id: string; status: 'running' | 'uncertain' | 'completed' | 'failed' | 'interrupted'; failure_code: string | null; document_id: string | null }
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/

export function parseGeneration(value: unknown): Generation {
  if (!value || typeof value !== 'object') throw new TypeError('Neplatná odpověď.')
  const item = value as Record<string, unknown>
  if (typeof item.id !== 'string' || !uuid.test(item.id) || typeof item.status !== 'string' ||
      !['running', 'uncertain', 'completed', 'failed', 'interrupted'].includes(item.status) ||
      !(item.failure_code === null || typeof item.failure_code === 'string') ||
      !(item.document_id === null || typeof item.document_id === 'string' && uuid.test(item.document_id)) ||
      (item.status === 'completed' && item.document_id === null)) throw new TypeError('Neplatná odpověď.')
  return item as Generation
}

export async function sendTextGeneration(path: string, payload: unknown): Promise<Generation> {
  const response = await fetch(path, { method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(payload), signal:AbortSignal.timeout(150000) })
  if (!response.ok) {
    if (response.status === 408 || response.status >= 500) throw new TypeError('Neznámý výsledek.')
    const body: unknown = await response.json().catch(() => null)
    const detail = body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string' ? body.detail : 'Požadavek se nepodařilo dokončit.'
    throw new Error(detail)
  }
  const value: unknown = await response.json().catch(() => { throw new TypeError('Neznámý výsledek.') })
  return parseGeneration(value)
}

export function textGenerationUncertain(error: unknown): boolean {
  return error instanceof TypeError || error instanceof DOMException && error.name === 'TimeoutError'
}
