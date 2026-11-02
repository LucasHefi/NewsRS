export async function apiRequest(path: string, options?: RequestInit): Promise<Response> {
  const response = await fetch(path, options)
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null)
    const detail = typeof body === 'object' && body !== null && 'detail' in body && typeof body.detail === 'string' ? body.detail : 'Požadavek se nepodařilo dokončit.'
    throw new Error(detail)
  }
  return response
}
