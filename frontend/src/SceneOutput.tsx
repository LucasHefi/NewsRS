import { useEffect, useRef, useState } from 'react'

type Item = { asset_id: string; title: string; media_type: string; duration_seconds: number; fit: 'contain' | 'cover'; caption: string }
type Scene = { id: string; revision: number; items: Item[] }
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const types = new Set(['image/png', 'image/jpeg', 'image/webp', 'video/mp4', 'video/webm'])

function validScene(value: unknown, id: string): value is Scene {
  if (!value || typeof value !== 'object') return false
  const scene = value as Record<string, unknown>
  if (scene.id !== id || !Number.isSafeInteger(scene.revision) || Number(scene.revision) < 1 || !Array.isArray(scene.items) || scene.items.length > 100) return false
  return scene.items.every((value: unknown) => {
    if (!value || typeof value !== 'object') return false
    const item = value as Record<string, unknown>
    return typeof item.asset_id === 'string' && uuid.test(item.asset_id) && typeof item.title === 'string' && item.title.length <= 200 &&
      typeof item.media_type === 'string' && types.has(item.media_type) && Number.isInteger(item.duration_seconds) && Number(item.duration_seconds) >= 2 && Number(item.duration_seconds) <= 600 &&
      (item.fit === 'contain' || item.fit === 'cover') && typeof item.caption === 'string' && item.caption.length <= 300
  })
}

function Slide({ scene }: { scene: Scene }) {
  const [index, setIndex] = useState(0)
  const [failedIndex, setFailedIndex] = useState<number | null>(null)
  const video = useRef<HTMLVideoElement>(null)
  const item = scene.items.length ? scene.items[index % scene.items.length] : undefined
  const failed = failedIndex === index
  useEffect(() => {
    if (!item) return
    const timer = window.setTimeout(() => setIndex(current => current + 1), item.duration_seconds * 1000)
    return () => window.clearTimeout(timer)
  }, [index, item])
  useEffect(() => {
    let current = true
    if (item?.media_type.startsWith('video/') && video.current) void video.current.play().catch(() => { if (current) setFailedIndex(index) })
    return () => { current = false }
  }, [index, item])
  if (!item) return <div className="scene-output-fallback" role="status">Obraz není k dispozici.</div>
  // A new address on each pass prevents an already decoded image from being
  // reused after the underlying file was removed or replaced.
  const url = `/api/v1/visual/assets/${encodeURIComponent(item.asset_id)}/content?cycle=${index}`
  return <>
    {failed ? <div className="scene-output-fallback" role="status">Obraz není k dispozici.</div> : item.media_type.startsWith('image/')
      ? <img key={`${index}-${url}`} src={url} alt={item.title} style={{ objectFit: item.fit }} onError={() => setFailedIndex(index)} />
      : <video ref={video} key={`${index}-${url}`} src={url} muted autoPlay loop playsInline style={{ objectFit: item.fit }} onError={() => setFailedIndex(index)} />}
    {!failed && item.caption && <div className="scene-output-caption">{item.caption}</div>}
  </>
}

/** A presentation-only view; no editor or OBS control is loaded into this view. */
export function SceneOutput({ id, showCurrent = false }: { id: string; showCurrent?: boolean }) {
  const [scene, setScene] = useState<Scene | null>(null)
  const [currentTrack, setCurrentTrack] = useState<{ title: string; source: string } | null>(null)
  useEffect(() => {
    const originalTitle = document.title
    document.title = 'NewsRS — Obrazová scéna'
    return () => { document.title = originalTitle }
  }, [])
  useEffect(() => {
    setScene(null)
    if (!uuid.test(id)) return
    let stopped = false
    let timer: number | undefined
    let active: AbortController | undefined
    async function refresh() {
      const controller = new AbortController(); active = controller
      const timeout = window.setTimeout(() => controller.abort(), 5000)
      try {
        const response = await fetch(`/api/v1/visual/scenes/${encodeURIComponent(id)}`, { cache: 'no-store', signal: controller.signal })
        if (!response.ok) throw new Error('unavailable')
        const value: unknown = await response.json()
        if (!validScene(value, id)) throw new Error('invalid')
        if (!stopped) setScene(current => current?.id === value.id && current.revision === value.revision ? current : value)
      } catch {
        if (!stopped) setScene(null)
      } finally {
        window.clearTimeout(timeout)
        if (!stopped) timer = window.setTimeout(refresh, 5000)
      }
    }
    void refresh()
    return () => { stopped = true; active?.abort(); if (timer !== undefined) window.clearTimeout(timer) }
  }, [id])
  useEffect(() => {
    setCurrentTrack(null)
    if (!showCurrent) return
    let stopped = false
    let timer: number | undefined
    let active: AbortController | undefined
    async function refresh() {
      const controller = new AbortController(); active = controller
      const timeout = window.setTimeout(() => controller.abort(), 3000)
      try {
        const response = await fetch('/api/v1/playback/lease/current', { cache: 'no-store', signal: controller.signal })
        if (!response.ok) throw new Error('unavailable')
        const value: unknown = await response.json()
        if (!value || typeof value !== 'object' || !('reported' in value)) throw new Error('invalid')
        const report = value.reported
        if (report === null) { if (!stopped) setCurrentTrack(null) }
        else if (report && typeof report === 'object' && 'title' in report && 'source_title' in report &&
                 typeof report.title === 'string' && report.title.length > 0 && report.title.length <= 200 &&
                 typeof report.source_title === 'string' && report.source_title.length <= 300) {
          if (!stopped) setCurrentTrack({ title: report.title, source: report.source_title })
        } else throw new Error('invalid')
      } catch { if (!stopped) setCurrentTrack(null) }
      finally {
        window.clearTimeout(timeout)
        if (!stopped) timer = window.setTimeout(refresh, 2000)
      }
    }
    void refresh()
    return () => { stopped = true; active?.abort(); if (timer !== undefined) window.clearTimeout(timer) }
  }, [showCurrent])
  return <main className="scene-output" aria-label="Obrazová scéna">
    {scene ? <Slide key={`${scene.id}-${scene.revision}`} scene={scene} /> : <div className="scene-output-fallback" role="status">Obraz není k dispozici.</div>}
    {scene && currentTrack && <div className="scene-output-current">{currentTrack.title}{currentTrack.source && ` · ${currentTrack.source}`}</div>}
  </main>
}
