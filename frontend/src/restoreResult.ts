export type RestoreResult = { restore_id: string; directory: string; artifacts: number; visual_assets: number; music_jobs_interrupted: number; lyric_requests_interrupted: number }

/** A partial success response cannot establish which restore completed. */
export function parseRestoreResult(value: unknown): RestoreResult {
  if (!value || typeof value !== 'object') throw new Error('Odpověď obnovy není platná.')
  const item = value as Record<string, unknown>
  if (typeof item.restore_id !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(item.restore_id) ||
      typeof item.directory !== 'string' || item.directory.split(/[\\/]/).at(-1) !== item.restore_id ||
      !['artifacts', 'visual_assets', 'music_jobs_interrupted', 'lyric_requests_interrupted'].every(key => Number.isSafeInteger(item[key]) && Number(item[key]) >= 0)) {
    throw new Error('Odpověď obnovy není platná.')
  }
  return item as RestoreResult
}
