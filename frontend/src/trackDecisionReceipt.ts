type TrackStatus = 'draft' | 'approved' | 'rejected'

export type PendingTrackDecision = {
  requestId: string
  artifactId: string
  title: string
  sequence: number
  decision: TrackStatus
  area: 'jobs' | 'library'
}

export const trackDecisionKey = 'newsrs-track-decision-needs-check'

export function readPendingTrackDecision(): PendingTrackDecision | 'legacy' | null {
  try {
    const saved = sessionStorage.getItem(trackDecisionKey)
    if (saved === null) return null
    const value = JSON.parse(saved) as Partial<PendingTrackDecision> | null
    const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/
    if (value && typeof value.requestId === 'string' && uuid.test(value.requestId) &&
      typeof value.artifactId === 'string' && uuid.test(value.artifactId) && typeof value.title === 'string' &&
      typeof value.sequence === 'number' && Number.isSafeInteger(value.sequence) && value.sequence >= 0 &&
      (value.decision === 'draft' || value.decision === 'approved' || value.decision === 'rejected') &&
      (value.area === 'jobs' || value.area === 'library')) return value as PendingTrackDecision
    return 'legacy'
  } catch { return 'legacy' }
}

export function matchesTrackDecision(value: unknown, pending: PendingTrackDecision) {
  if (!value || typeof value !== 'object') return false
  const receipt = value as Record<string, unknown>
  return receipt.request_id === pending.requestId && receipt.artifact_id === pending.artifactId &&
    receipt.sequence === pending.sequence + 1 && receipt.decision === pending.decision
}
