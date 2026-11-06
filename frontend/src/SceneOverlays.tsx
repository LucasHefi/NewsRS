import { useEffect, useRef, useState } from 'react'

export type SceneOverlay = { asset_id: string; title: string; media_type: string; x_percent: number; y_percent: number; width_percent: number; opacity_percent: number }

function Overlay({ overlay }: { overlay: SceneOverlay }) {
  const [failed, setFailed] = useState(false)
  const [ready, setReady] = useState(false)
  const [cycle, setCycle] = useState(0)
  const video = useRef<HTMLVideoElement>(null)
  const isVideo = overlay.media_type.startsWith('video/')
  const style = { left: `${overlay.x_percent}%`, top: `${overlay.y_percent}%`, width: `${overlay.width_percent}%`, opacity: overlay.opacity_percent / 100 }
  const url = `/api/v1/visual/assets/${encodeURIComponent(overlay.asset_id)}/content?cycle=${cycle}`
  useEffect(() => {
    if (ready || failed) return
    const timer = window.setTimeout(() => setFailed(true), 15000)
    return () => window.clearTimeout(timer)
  }, [ready, failed, cycle])
  useEffect(() => {
    const element = video.current
    if (!isVideo || !ready || failed || !element) return
    let lastTick = performance.now(), lastProgress = lastTick, previousTime = element.currentTime
    const observeProgress = () => {
      const time = element.currentTime
      if (!document.hidden && Number.isFinite(time) && time !== previousTime) lastProgress = performance.now()
      previousTime = time
    }
    element.addEventListener('timeupdate', observeProgress)
    const timer = window.setInterval(() => {
      const now = performance.now()
      if (document.hidden || now - lastTick > 5000) {
        lastProgress = now; previousTime = element.currentTime
      } else {
        observeProgress()
        if (now - lastProgress >= 15000) { setReady(false); setFailed(true) }
      }
      lastTick = now
    }, 1000)
    return () => { window.clearInterval(timer); element.removeEventListener('timeupdate', observeProgress) }
  }, [isVideo, ready, failed, cycle])
  useEffect(() => {
    if (isVideo && !failed && video.current) {
      let current = true
      void video.current.play().catch(() => { if (current) setFailed(true) })
      return () => { current = false }
    }
  }, [isVideo, failed, cycle])
  useEffect(() => {
    // Reload images to detect missing files; retry video only after failure so a
    // healthy long-running video isn't restarted every 30 seconds.
    if (isVideo && !failed) return
    const timer = window.setInterval(() => { setReady(false); setFailed(false); setCycle(current => current + 1) }, 30000)
    return () => window.clearInterval(timer)
  }, [isVideo, failed])
  return <div className="scene-image-layer" style={style}>
    {failed ? <span role="status">Obrazová vrstva není dostupná.</span> : isVideo
      ? <video ref={video} src={url} aria-label={overlay.title} muted autoPlay loop playsInline onCanPlay={() => setReady(true)} onError={() => setFailed(true)} />
      : <img src={url} alt={overlay.title} onLoad={() => setReady(true)} onError={() => setFailed(true)} />}
  </div>
}

/** Layers sit above the slideshow. Images reload periodically; failed media are retried. */
export function SceneOverlays({ overlays }: { overlays: SceneOverlay[] }) {
  return <>{overlays.map((overlay, index) => <Overlay key={`${index}-${overlay.asset_id}`} overlay={overlay} />)}</>
}
