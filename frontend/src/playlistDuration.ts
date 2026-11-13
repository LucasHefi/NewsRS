import type { Entry } from './playlistValidation'

export type RemainingResult = { seconds: number; skipped: number } | null

/** Estimate one remaining pass only when the local player and queue are known. */
export function remainingPlaylist(entries: Entry[], currentId: string | null, position: number,
  duration: number | null, skipInvalid: boolean): RemainingResult {
  const index = entries.findIndex(entry => entry.id === currentId)
  if (index < 0 || duration === null || !Number.isFinite(duration) || duration <= 0 ||
      !Number.isFinite(position) || position < 0 || position > duration + 1) return null
  const current = entries[index]
  if (!current.approved || !current.file_present || !current.source_current || !current.lyric_current) return null
  let seconds = Math.max(0, duration - position), skipped = 0
  for (const entry of entries.slice(index + 1)) {
    if (!entry.approved || !entry.file_present || !entry.source_current || !entry.lyric_current) {
      if (!skipInvalid) return null
      skipped++
    } else {
      // A zero or malformed recorded duration cannot predict playback time.
      if (!Number.isFinite(entry.duration_seconds) || entry.duration_seconds <= 0) return null
      seconds += entry.duration_seconds
    }
  }
  return Number.isFinite(seconds) ? { seconds, skipped } : null
}

/** A zero or invalid recorded duration cannot prove the length of an entry. */
export function playlistDuration(entries: Entry[]): number | null {
  let total = 0
  for (const entry of entries) {
    if (!Number.isFinite(entry.duration_seconds) || entry.duration_seconds <= 0) return null
    total += entry.duration_seconds
  }
  return Number.isSafeInteger(Math.round(total)) ? total : null
}
