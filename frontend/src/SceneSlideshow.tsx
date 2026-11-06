import { useCallback, useEffect, useRef, useState } from 'react'

export type SceneItem = { asset_id: string; title: string; media_type: string; duration_seconds: number; fit: 'contain' | 'cover'; caption: string }
export type SceneTransition = 'cut' | 'fade'

function Frame({ item, cycle, output, transition, onSettled }: { item: SceneItem; cycle: number; output: boolean; transition: SceneTransition; onSettled: () => void }) {
  const [failed, setFailed] = useState(false)
  const [ready, setReady] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const video = useRef<HTMLVideoElement>(null)
  // The restricted visual bridge permits only a numeric cycle parameter.
  // A slide can retry at most 20 times during its maximum 600-second duration.
  const url = `/api/v1/visual/assets/${encodeURIComponent(item.asset_id)}/content?cycle=${cycle * 100 + attempt}`
  useEffect(() => {
    let current = true
    if (!failed && item.media_type.startsWith('video/') && video.current) void video.current.play().catch(() => { if (current) setFailed(true) })
    return () => { current = false }
  }, [item.media_type, failed, attempt])
  useEffect(() => {
    if (ready || failed) return
    const timer = window.setTimeout(() => setFailed(true), 15000)
    return () => window.clearTimeout(timer)
  }, [ready, failed, attempt])
  useEffect(() => { if (ready || failed) onSettled() }, [ready, failed, onSettled])
  useEffect(() => {
    const element = video.current
    if (!ready || failed || !item.media_type.startsWith('video/') || !element) return
    let lastTick = performance.now(), lastProgress = lastTick, previousTime = element.currentTime
    const observeProgress = () => {
      const time = element.currentTime
      if (!document.hidden && Number.isFinite(time) && time !== previousTime) lastProgress = performance.now()
      previousTime = time
    }
    element.addEventListener('timeupdate', observeProgress)
    const timer = window.setInterval(() => {
      const now = performance.now()
      // A hidden or heavily throttled page cannot reliably judge playback.
      if (document.hidden || now - lastTick > 5000) {
        lastProgress = now
        previousTime = element.currentTime
      } else {
        observeProgress()
        if (now - lastProgress >= 15000) { setReady(false); setFailed(true) }
      }
      lastTick = now
    }, 1000)
    return () => { window.clearInterval(timer); element.removeEventListener('timeupdate', observeProgress) }
  }, [ready, failed, attempt, item.media_type])
  useEffect(() => {
    if (!failed) return
    const timer = window.setTimeout(() => { setReady(false); setAttempt(value => value + 1); setFailed(false) }, 30000)
    return () => window.clearTimeout(timer)
  }, [failed])
  const fadeClass = transition !== 'fade' || failed ? '' : ready ? ' scene-slide-fade' : ' scene-slide-pending'
  return <div className={`scene-slide${fadeClass}`}>
    {failed ? <div className={output ? 'scene-output-fallback' : 'visual-fallback'} role="status">Médium není k dispozici nebo jej prohlížeč nepodporuje.</div>
      : item.media_type.startsWith('image/')
        ? <img src={url} alt={item.title} style={{ objectFit: item.fit }} onLoad={() => setReady(true)} onError={() => setFailed(true)} />
        : <video ref={video} src={url} muted autoPlay loop playsInline style={{ objectFit: item.fit }} onCanPlay={() => setReady(true)} onError={() => setFailed(true)} />}
    {!failed && item.caption && <div className={output ? 'scene-output-caption' : 'visual-caption'}>{item.caption}</div>}
  </div>
}

/** Shared preview/output timing. Fade means fade in from dark, not a crossfade. */
export function SceneSlideshow({ items, transition, output = false }: { items: SceneItem[]; transition: SceneTransition; output?: boolean }) {
  const [cycle, setCycle] = useState(0)
  const [settled, setSettled] = useState<string | null>(null)
  const item = items.length ? items[cycle % items.length] : undefined
  const frameKey = item ? `${cycle}-${item.asset_id}-${item.media_type}` : null
  const duration = item?.duration_seconds
  const onSettled = useCallback(() => setSettled(frameKey), [frameKey])
  useEffect(() => {
    if (duration === undefined || settled !== frameKey) return
    const timer = window.setTimeout(() => setCycle(current => current + 1), duration * 1000)
    return () => window.clearTimeout(timer)
  }, [cycle, duration, frameKey, settled])
  if (!item) return <div className={output ? 'scene-output-fallback' : 'visual-fallback'} role="status">Scéna neobsahuje žádné médium.</div>
  return <Frame key={frameKey} item={item} cycle={cycle} output={output} transition={transition} onSettled={onSettled} />
}
