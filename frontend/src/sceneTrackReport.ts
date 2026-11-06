export type CurrentTrackReport = { title: string; source: string; expiresAt: number }
const maxAgeMs = 9000

/** The server and presentation share a local clock; uncertain timestamps hide the title. */
export function parseCurrentTrack(report: unknown, now: number): CurrentTrackReport | null {
  if (!report || typeof report !== 'object' || !Number.isFinite(now)) return null
  const value = report as Record<string, unknown>
  if (typeof value.title !== 'string' || !value.title.length || value.title.length > 200 ||
      typeof value.source_title !== 'string' || value.source_title.length > 300 ||
      typeof value.reported_at !== 'number' || !Number.isFinite(value.reported_at)) return null
  const timestamp = value.reported_at * 1000
  if (!Number.isFinite(timestamp) || timestamp > now + 1000 || now - timestamp >= maxAgeMs) return null
  return { title: value.title, source: value.source_title, expiresAt: timestamp + maxAgeMs }
}
