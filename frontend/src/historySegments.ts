export type HistorySample = { observed_at: string; cpu: number | null; ram: number | null; gpu: number | null }
export function isHistorySampleSeries(value: unknown): value is HistorySample[] {
  if (!Array.isArray(value) || value.length > 8641) return false
  let previous = -Infinity
  for (const sample of value) {
    if (!sample || typeof sample !== 'object' || Array.isArray(sample) || typeof sample.observed_at !== 'string') return false
    const time = Date.parse(sample.observed_at)
    if (!Number.isFinite(time) || time <= previous) return false
    if (!(['cpu', 'ram', 'gpu'] as const).every(key => sample[key] === null || (typeof sample[key] === 'number' && Number.isFinite(sample[key]) && sample[key] >= 0 && sample[key] <= 100))) return false
    previous = time
  }
  return true
}
export function historySegments(samples: HistorySample[], metric: 'cpu' | 'ram' | 'gpu'): string[][] {
  if (!samples.length) return []
  const first = Date.parse(samples[0].observed_at), last = Date.parse(samples[samples.length - 1].observed_at)
  const span = Math.max(last - first, 1000)
  const segments: string[][] = []
  let previous = -Infinity
  for (const sample of samples) {
    const time = Date.parse(sample.observed_at), value = sample[metric]
    if (value === null) { previous = -Infinity; continue }
    if (!segments.length || time - previous > 17000) segments.push([])
    segments[segments.length - 1].push(`${((time - first) / span * 300).toFixed(1)},${(100 - value).toFixed(1)}`)
    previous = time
  }
  return segments
}
