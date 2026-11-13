import type { ObsState } from './obsMonitor'

export type LiveSample = { time:number; bitrate:number|null }

/** Never extend a stale observation across a monitoring outage. */
export function updateLiveSamples(previous:LiveSample[], state:Pick<ObsState,'phase'|'snapshot'|'bitrateKbps'>, now:number, fresh:boolean):LiveSample[] {
  if (state.phase === 'idle') return []
  const snapshot=state.snapshot
  if (state.phase !== 'watching' || !snapshot || !fresh) {
    const last=previous.at(-1)
    return last && last.bitrate !== null ? [...previous,{time:Math.max(now,last.time),bitrate:null}].slice(-60) : previous
  }
  const time=Date.parse(snapshot.checked_at)
  if (previous.at(-1)?.time===time) return previous
  // A backwards clock or delayed response starts a new local series.
  if (previous.length && time<previous[previous.length-1].time) return [{time,bitrate:state.bitrateKbps}]
  const last=previous.at(-1)
  // The tab can be suspended long enough to miss every intermediate render.
  // A current valid estimate does not prove continuity with the last drawn point.
  const gap=last && last.bitrate!==null && state.bitrateKbps!==null && time-last.time>15000
    ? [{time:last.time+1,bitrate:null}] : []
  return [...previous,...gap,{time,bitrate:state.bitrateKbps}].slice(-60)
}

/** The aggregate has no intra-bucket timing: don't draw competing segments as a continuous interval. */
export function ambiguousBucketStarts<T extends {start:string}>(samples:T[]):Set<string> {
  const seen=new Set<string>(), ambiguous=new Set<string>()
  for (const sample of samples) {
    const key=String(Date.parse(sample.start))
    if (seen.has(key)) ambiguous.add(key)
    seen.add(key)
  }
  return ambiguous
}

/** Place a marker within the visible part of an interval without implying coverage. */
export function bucketMarkerX(bucketStart:number, bucketMs:number, start:number, end:number):number {
  const left=Math.max(start,bucketStart), right=Math.min(end,bucketStart+bucketMs)
  return Math.max(0,Math.min(600,((left+right)/2-start)/(end-start)*600))
}

/** Server selects samples in the requested window, with five seconds of clock tolerance. */
export function historyBucketsWithinWindow(samples:{start:string}[], observedUntil:string, minutes:number, bucketSeconds:number):boolean {
  const end=Date.parse(observedUntil), bucket=bucketSeconds*1000
  if (!Number.isFinite(end) || !Number.isFinite(bucket) || bucket <= 0 || !Number.isFinite(minutes) || minutes <= 0) return false
  const earliest=Math.floor((end-minutes*60000)/bucket)*bucket
  const latest=Math.floor((end+5000)/bucket)*bucket
  return samples.every(sample=>{const time=Date.parse(sample.start);return Number.isFinite(time)&&time>=earliest&&time<=latest})
}
