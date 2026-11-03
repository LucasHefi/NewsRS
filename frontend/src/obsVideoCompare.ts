import type { ObsSnapshot } from './obsMonitor'

type Video = { width: number; height: number; fps_numerator: number; fps_denominator: number }
type Comparison = 'same' | 'different' | 'unknown'

const positive = (value: number) => Number.isSafeInteger(value) && value > 0

/** Compare only the fields present in an OBS snapshot, without rounding FPS. */
export function compareObsVideo(draft: Video, snapshot: ObsSnapshot | null): { resolution: Comparison; fps: Comparison } {
  if (!snapshot) return { resolution: 'unknown', fps: 'unknown' }
  const resolution = ![draft.width, draft.height, snapshot.width, snapshot.height].every(positive) ? 'unknown'
    : draft.width === snapshot.width && draft.height === snapshot.height ? 'same' : 'different'
  const fps = ![draft.fps_numerator, draft.fps_denominator, snapshot.fps_numerator, snapshot.fps_denominator].every(positive) ? 'unknown'
    : BigInt(draft.fps_numerator) * BigInt(snapshot.fps_denominator) === BigInt(snapshot.fps_numerator) * BigInt(draft.fps_denominator) ? 'same' : 'different'
  return { resolution, fps }
}
