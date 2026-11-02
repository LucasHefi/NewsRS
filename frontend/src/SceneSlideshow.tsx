import { useEffect, useRef, useState } from 'react'

export type SceneItem = { asset_id: string; title: string; media_type: string; duration_seconds: number; fit: 'contain' | 'cover'; caption: string }
export type SceneTransition = 'cut' | 'fade'

function Frame({ item, cycle, output, transition }: { item: SceneItem; cycle: number; output: boolean; transition: SceneTransition }) {
  const [failed, setFailed] = useState(false)
  const [ready, setReady] = useState(false)
  const video = useRef<HTMLVideoElement>(null)
  const url = `/api/v1/visual/assets/${encodeURIComponent(item.asset_id)}/content?cycle=${cycle}`
  useEffect(() => {
    let current = true
    if (item.media_type.startsWith('video/') && video.current) void video.current.play().catch(() => { if (current) setFailed(true) })
    return () => { current = false }
  }, [item.media_type])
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
  const item = items.length ? items[cycle % items.length] : undefined
  useEffect(() => {
    if (!item) return
    const timer = window.setTimeout(() => setCycle(current => current + 1), item.duration_seconds * 1000)
    return () => window.clearTimeout(timer)
  }, [cycle, item])
  if (!item) return <div className={output ? 'scene-output-fallback' : 'visual-fallback'} role="status">Scéna neobsahuje žádné médium.</div>
  return <Frame key={cycle} item={item} cycle={cycle} output={output} transition={transition} />
}
