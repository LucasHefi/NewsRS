export type ExpectedLyricResult = {
  documentId?: string
  sourceRevisionId?: string
  status?: 'draft' | 'approved'
}

/** A malformed success response cannot establish whether the server committed. */
export function lyricMutationConfirmed(value: unknown, expected: ExpectedLyricResult): boolean {
  if (!value || typeof value !== 'object') return false
  const item = value as Record<string, unknown>
  if (typeof item.id !== 'string' || !item.id || (expected.documentId && item.id !== expected.documentId)) return false
  if (!item.current || typeof item.current !== 'object') return false
  const revision = item.current as Record<string, unknown>
  if (typeof revision.id !== 'string' || !revision.id || !Number.isSafeInteger(revision.sequence) || Number(revision.sequence) < 1 ||
      typeof revision.title !== 'string' || typeof revision.body !== 'string' ||
      (revision.status !== 'draft' && revision.status !== 'approved') || (expected.status && revision.status !== expected.status)) return false
  if (expected.sourceRevisionId) {
    if (!item.source || typeof item.source !== 'object' || (item.source as Record<string, unknown>).article_revision_id !== expected.sourceRevisionId) return false
  }
  return true
}

export const lyricMutationKey = 'newsrs-local-lyric-mutation'
export type PendingLyricMutation = {
  requestId: string
  operation: 'create' | 'edit' | 'approve'
  documentId: string | null
  expectedRevisionId: string | null
}

const isId = (value: unknown): value is string =>
  typeof value === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value)

export function readLyricMutation(): PendingLyricMutation | null {
  try {
    const entry = JSON.parse(sessionStorage.getItem(lyricMutationKey) ?? 'null') as PendingLyricMutation | null
    if (!entry || !isId(entry.requestId)) return null
    if (entry.operation === 'create' && entry.documentId === null && entry.expectedRevisionId === null) return entry
    if ((entry.operation === 'edit' || entry.operation === 'approve') &&
        isId(entry.documentId) && isId(entry.expectedRevisionId)) return entry
  } catch { /* Legacy manual review remains available. */ }
  return null
}

export function verifiedLyricReceipt(value: unknown, pending: PendingLyricMutation): { documentId: string; revisionId: string } | null {
  if (!value || typeof value !== 'object') return null
  const receipt = value as Record<string, unknown>
  if (receipt.request_id !== pending.requestId || receipt.operation !== pending.operation ||
      receipt.expected_revision_id !== pending.expectedRevisionId ||
      !isId(receipt.document_id) || (pending.documentId !== null && receipt.document_id !== pending.documentId) ||
      !isId(receipt.result_revision_id)) return null
  return { documentId: receipt.document_id, revisionId: receipt.result_revision_id }
}
