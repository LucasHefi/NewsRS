import { useEffect, useState } from 'react'

export type SceneOverlay = { asset_id: string; title: string; media_type: string; x_percent: number; y_percent: number; width_percent: number; opacity_percent: number }

function Overlay({ overlay, cycle }: { overlay: SceneOverlay; cycle: number }) {
  const [failed, setFailed] = useState(false)
  const style = { left: `${overlay.x_percent}%`, top: `${overlay.y_percent}%`, width: `${overlay.width_percent}%`, opacity: overlay.opacity_percent / 100 }
  return <div className="scene-image-layer" style={style}>
    {failed ? <span role="status">Obrazová vrstva není dostupná.</span> :
      <img src={`/api/v1/visual/assets/${encodeURIComponent(overlay.asset_id)}/content?cycle=${cycle}`} alt={overlay.title} onError={() => setFailed(true)} />}
  </div>
}

/** Layers sit above the slideshow, and are periodically reloaded to detect missing media. */
export function SceneOverlays({ overlays }: { overlays: SceneOverlay[] }) {
  const [cycle, setCycle] = useState(0)
  useEffect(() => {
    if (!overlays.length) return
    const timer = window.setInterval(() => setCycle(current => current + 1), 30000)
    return () => window.clearInterval(timer)
  }, [overlays.length])
  return <>{overlays.map((overlay, index) => <Overlay key={`${index}-${overlay.asset_id}-${cycle}`} overlay={overlay} cycle={cycle} />)}</>
}
