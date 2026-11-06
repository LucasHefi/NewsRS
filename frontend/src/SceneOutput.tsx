import { useEffect, useState } from 'react'
import { SceneSlideshow, type SceneItem, type SceneTransition } from './SceneSlideshow'
import { SceneOverlays, type SceneOverlay } from './SceneOverlays'
import { SceneTextLayers, type SceneTextLayer } from './SceneTextLayers'
import { parseCurrentTrack, type CurrentTrackReport } from './sceneTrackReport'

type Scene = { id: string; revision: number; transition: SceneTransition; items: SceneItem[]; overlays: SceneOverlay[]; text_layers?: SceneTextLayer[] }
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const types = new Set(['image/png', 'image/jpeg', 'image/webp', 'video/mp4', 'video/webm'])

function validScene(value: unknown, id: string): value is Scene {
  if (!value || typeof value !== 'object') return false
  const scene = value as Record<string, unknown>
  if ((scene.transition !== 'cut' && scene.transition !== 'fade') || scene.id !== id || !Number.isSafeInteger(scene.revision) || Number(scene.revision) < 1 || !Array.isArray(scene.items) || scene.items.length > 100) return false
  if (!Array.isArray(scene.overlays) || scene.overlays.length > 10 || !scene.overlays.every((value: unknown) => {
    if (!value || typeof value !== 'object') return false
    const layer = value as Record<string, unknown>
    const valid = (key: string, min: number) => Number.isInteger(layer[key]) && Number(layer[key]) >= min && Number(layer[key]) <= 100
    return typeof layer.asset_id === 'string' && uuid.test(layer.asset_id) && typeof layer.title === 'string' && layer.title.length <= 200 &&
      typeof layer.media_type === 'string' && types.has(layer.media_type) &&
      valid('x_percent', 0) && valid('y_percent', 0) && valid('width_percent', 1) && valid('opacity_percent', 1)
  })) return false
  const textLayers = scene.text_layers ?? []
  if (!Array.isArray(textLayers) || textLayers.length > 10 || !textLayers.every((value: unknown) => {
    if (!value || typeof value !== 'object') return false
    const layer = value as Record<string, unknown>
    const valid = (key: string, min: number, max: number) => Number.isInteger(layer[key]) && Number(layer[key]) >= min && Number(layer[key]) <= max
    return typeof layer.content === 'string' && !!layer.content.trim() && Array.from(layer.content).length <= 300 && !layer.content.includes('\0') &&
      typeof layer.color === 'string' && /^#[0-9A-F]{6}$/.test(layer.color) && (layer.background === 'none' || layer.background === 'dark') &&
      (layer.alignment === 'left' || layer.alignment === 'center' || layer.alignment === 'right') &&
      valid('x_percent', 0, 100) && valid('y_percent', 0, 100) && valid('width_percent', 1, 100) &&
      valid('size_percent', 1, 12) && valid('opacity_percent', 1, 100)
  })) return false
  return scene.items.every((value: unknown) => {
    if (!value || typeof value !== 'object') return false
    const item = value as Record<string, unknown>
    return typeof item.asset_id === 'string' && uuid.test(item.asset_id) && typeof item.title === 'string' && item.title.length <= 200 &&
      typeof item.media_type === 'string' && types.has(item.media_type) && Number.isInteger(item.duration_seconds) && Number(item.duration_seconds) >= 2 && Number(item.duration_seconds) <= 600 &&
      (item.fit === 'contain' || item.fit === 'cover') && typeof item.caption === 'string' && item.caption.length <= 300
  })
}

/** A presentation-only view; no editor or OBS control is loaded into this view. */
export function SceneOutput({ id, showCurrent = false }: { id: string; showCurrent?: boolean }) {
  const [scene, setScene] = useState<Scene | null>(null)
  const [currentTrack, setCurrentTrack] = useState<CurrentTrackReport | null>(null)
  useEffect(() => {
    if (!currentTrack) return
    const timer = window.setTimeout(() => setCurrentTrack(current => current === currentTrack ? null : current),
      Math.max(0, currentTrack.expiresAt - Date.now()))
    return () => window.clearTimeout(timer)
  }, [currentTrack])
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
        else {
          const current = parseCurrentTrack(report, Date.now())
          if (!current) throw new Error('invalid or stale report')
          if (!stopped) setCurrentTrack(current)
        }
      } catch { if (!stopped) setCurrentTrack(null) }
      finally {
        window.clearTimeout(timeout)
        if (!stopped) timer = window.setTimeout(refresh, 2000)
      }
    }
    void refresh()
    const visible = () => { if (document.visibilityState === 'visible') setCurrentTrack(null) }
    document.addEventListener('visibilitychange', visible)
    return () => { stopped = true; active?.abort(); if (timer !== undefined) window.clearTimeout(timer); document.removeEventListener('visibilitychange', visible) }
  }, [showCurrent])
  return <main className="scene-output" aria-label="Obrazová scéna">
    {scene ? <>{(scene.items.length > 0 || (!scene.overlays.length && !(scene.text_layers?.length))) && <SceneSlideshow key={`${scene.id}-${scene.revision}`} items={scene.items} transition={scene.transition} output />}<SceneOverlays key={`${scene.id}-${scene.revision}-layers`} overlays={scene.overlays} /><SceneTextLayers layers={scene.text_layers ?? []} /></> : <div className="scene-output-fallback" role="status">Obraz není k dispozici.</div>}
    {scene && currentTrack && <div className="scene-output-current">{currentTrack.title}{currentTrack.source && ` · ${currentTrack.source}`}</div>}
  </main>
}
