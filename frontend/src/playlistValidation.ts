export type Entry = { id: string; artifact_id: string; title: string; source_title: string; image_url?: string | null; style_name?: string | null; article_title: string; duration_seconds: number; approved: boolean; file_present: boolean; source_current: boolean; lyric_current: boolean }
export type Playlist = { revision: number; entries: Entry[] }

export function entryNeedsReview(entry: Pick<Entry, 'approved' | 'file_present' | 'source_current' | 'lyric_current' | 'duration_seconds'>): boolean {
  return !entry.approved || !entry.file_present || !entry.source_current || !entry.lyric_current ||
    !Number.isFinite(entry.duration_seconds) || entry.duration_seconds <= 0
}

export const canonicalId = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(value)

export function isPlaylist(value: unknown): value is Playlist {
  if (!value || typeof value !== 'object') return false
  const row = value as Playlist
  if (!Number.isSafeInteger(row.revision) || row.revision < 0 || !Array.isArray(row.entries) || row.entries.length > 1000) return false
  const ids = new Set<string>(), artifacts = new Set<string>()
  for (const entry of row.entries) {
    if (!entry || !canonicalId(entry.id) || !canonicalId(entry.artifact_id) || ids.has(entry.id) || artifacts.has(entry.artifact_id) ||
        typeof entry.title !== 'string' || typeof entry.source_title !== 'string' || typeof entry.article_title !== 'string' ||
        typeof entry.duration_seconds !== 'number' || !Number.isFinite(entry.duration_seconds) || entry.duration_seconds < 0 ||
        ![entry.approved, entry.file_present, entry.source_current, entry.lyric_current].every(value => typeof value === 'boolean')) return false
    ids.add(entry.id); artifacts.add(entry.artifact_id)
  }
  return true
}
