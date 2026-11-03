import { useEffect, useRef, useState } from 'react'

export type SceneOverlay = { asset_id: string; title: string; media_type: string; x_percent: number; y_percent: number; width_percent: number; opacity_percent: number }

function Overlay({ overlay }: { overlay: SceneOverlay }) {
  const [failed, setFailed] = useState(false)
  const [cycle, setCycle] = useState(0)
  const video = useRef<HTMLVideoElement>(null)
  const isVideo = overlay.media_type.startsWith('video/')
  const style = { left: `${overlay.x_percent}%`, top: `${overlay.y_percent}%`, width: `${overlay.width_percent}%`, opacity: overlay.opacity_percent / 100 }
  const url = `/api/v1/visual/assets/${encodeURIComponent(overlay.asset_id)}/content?cycle=${cycle}`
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
    const timer = window.setInterval(() => { setFailed(false); setCycle(current => current + 1) }, 30000)
    return () => window.clearInterval(timer)
  }, [isVideo, failed])
  return <div className="scene-image-layer" style={style}>
    {failed ? <span role="status">Obrazová vrstva není dostupná.</span> : isVideo
      ? <video ref={video} src={url} aria-label={overlay.title} muted autoPlay loop playsInline onError={() => setFailed(true)} />
      : <img src={url} alt={overlay.title} onError={() => setFailed(true)} />}
  </div>
}

/** Layers sit above the slideshow. Images reload periodically; failed media are retried. */
export function SceneOverlays({ overlays }: { overlays: SceneOverlay[] }) {
  return <>{overlays.map((overlay, index) => <Overlay key={`${index}-${overlay.asset_id}`} overlay={overlay} />)}</>
}
