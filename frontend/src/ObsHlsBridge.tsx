import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Status = { status: 'running' | 'stopped'; port: number | null }

/** Explicitly start a local service; it is not started on page load. */
export function ObsHlsBridge({ onPort }: { onPort: (port: number | null) => void }) {
  const [status, setStatus] = useState<Status | null>(null)
  const [ffmpeg, setFfmpeg] = useState('')
  const [ffmpegSource, setFfmpegSource] = useState<'system' | 'flatpak_runtime'>('system')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const active = useRef(false)
  const mounted = useRef(false)
  const sequence = useRef(0)
  const lastPort = useRef<number | null>(null)
  const onPortRef = useRef(onPort)
  onPortRef.current = onPort

  function invalidate() {
    setStatus(null)
    if (lastPort.current !== null) { lastPort.current = null; onPortRef.current(null) }
  }

  function accept(value: unknown) {
    if (!value || typeof value !== 'object' || !('status' in value) || !('port' in value) ||
      (value.status !== 'running' && value.status !== 'stopped') ||
      (value.status === 'running' && (!Number.isInteger(value.port) || Number(value.port) < 1 || Number(value.port) > 65535)) ||
      (value.status === 'stopped' && value.port !== null)) throw new Error('Stav mostu není platný.')
    const next = value as Status
    setStatus(next)
    if (next.port !== lastPort.current) { lastPort.current = next.port; onPortRef.current(next.port) }
  }

  useEffect(() => {
    mounted.current = true
    const refresh = async () => {
      if (active.current) return
      const request = ++sequence.current
      try {
        const response = await apiRequest('/api/v1/obs/hls-bridge')
        const value: unknown = await response.json()
        if (mounted.current && request === sequence.current) { accept(value); setError('') }
      } catch {
        if (mounted.current && request === sequence.current) { invalidate(); setError('Stav místního mostu není dostupný.') }
      }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 5000)
    return () => { mounted.current = false; sequence.current++; window.clearInterval(timer) }
  }, [])

  async function change(action: 'start' | 'stop') {
    if (active.current) return
    active.current = true; sequence.current++; setBusy(true); setError('')
    try {
      const response = await apiRequest(`/api/v1/obs/hls-bridge/${action}`, action === 'start'
        ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ allow_local_clients: true, ffmpeg_source: ffmpegSource, ffmpeg_path: ffmpegSource === 'system' ? ffmpeg.trim() || null : null }) }
        : { method: 'POST' })
      const value: unknown = await response.json()
      if (mounted.current) accept(value)
    } catch (err) {
      if (mounted.current) {
        invalidate()
        setError(err instanceof Error ? `${err.message} Stav mostu se znovu ověří.` : 'Most se nepodařilo ovládat. Stav mostu se znovu ověří.')
      }
    } finally { active.current = false; if (mounted.current) setBusy(false) }
  }

  return <div>
    <p>Místní most zpřístupní schválené skladby procesům na tomto počítači. Po zavření backendu se ukončí. Jeho síťový prostor musí být dostupný z OBS.</p>
    <p role="status">{status?.status === 'running' ? `Most běží na portu ${status.port}.` : status?.status === 'stopped' ? 'Most není spuštěný.' : 'Stav mostu není známý.'}</p>
    {status?.status !== 'running' && <><label htmlFor="hls-ffmpeg-source">Zdroj FFmpegu</label><select id="hls-ffmpeg-source" value={ffmpegSource} disabled={busy} onChange={event => setFfmpegSource(event.target.value as 'system' | 'flatpak_runtime')}><option value="system">Systémový FFmpeg</option><option value="flatpak_runtime">Nainstalovaný Flatpak runtime 26.08 (Linux x86_64)</option></select>
      {ffmpegSource === 'system' ? <><label htmlFor="hls-ffmpeg-path">Úplná cesta k FFmpegu (volitelná)</label><input id="hls-ffmpeg-path" value={ffmpeg} maxLength={4096} disabled={busy} onChange={event => setFfmpeg(event.target.value)} /><p>Pokud je FFmpeg dostupný v systému, pole ponechte prázdné.</p></> : <p>Spustí FFmpeg přímo v místním systému ze souborů nainstalovaného prostředí freedesktop 26.08. Tento způsob je experimentální a vyžaduje dostupný Flatpak runtime.</p>}
      <p>Před spuštěním se ověří převod krátkého umělého stereo zvuku.</p></>}
    <button type="button" className="subtle-button enabled-button" disabled={busy || !status} onClick={() => void change(status?.status === 'running' ? 'stop' : 'start')}>{status?.status === 'running' ? 'Ukončit místní most' : 'Spustit místní most'}</button>
    {busy && <p role="status">Měním stav mostu…</p>}{error && <p role="alert" className="error-message">{error}</p>}
  </div>
}
