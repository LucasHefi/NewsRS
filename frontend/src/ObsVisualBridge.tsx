import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Status = { status: 'running'; port: number; scene_id: string; allow_current: boolean } |
  { status: 'stopped'; port: null; scene_id: null; allow_current: null }

/** The operator explicitly starts a local presentation-only bridge. */
export function ObsVisualBridge({ sceneId, showCurrent, onPort }: { sceneId: string; showCurrent: boolean; onPort: (port: number | null) => void }) {
  const [status, setStatus] = useState<Status | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const active = useRef(false)
  const mounted = useRef(false)
  const sequence = useRef(0)
  const lastPort = useRef<number | null>(null)
  const onPortRef = useRef(onPort)
  onPortRef.current = onPort

  useEffect(() => {
    mounted.current = true
    // Do not keep a previously selected port while the scene or permission
    // changes and the service's configuration is being checked again.
    if (lastPort.current !== null) { lastPort.current = null; onPortRef.current(null) }
    function accept(value: unknown) {
      if (!value || typeof value !== 'object' || !('status' in value) || !('port' in value) || !('scene_id' in value) || !('allow_current' in value)) throw new Error('Neplatný stav.')
      const next = value as Record<string, unknown>
      if (next.status === 'running') {
        if (!Number.isInteger(next.port) || Number(next.port) < 1 || Number(next.port) > 65535 ||
          typeof next.scene_id !== 'string' || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(next.scene_id) || typeof next.allow_current !== 'boolean') throw new Error('Neplatný stav.')
      } else if (next.status !== 'stopped' || next.port !== null || next.scene_id !== null || next.allow_current !== null) throw new Error('Neplatný stav.')
      const state = next as Status
      setStatus(state)
      const port = state.status === 'running' && state.scene_id === sceneId && state.allow_current === showCurrent ? state.port : null
      if (port !== lastPort.current) { lastPort.current = port; onPortRef.current(port) }
    }
    async function refresh() {
      if (active.current) return
      const request = ++sequence.current
      try {
        const response = await apiRequest('/api/v1/obs/visual-bridge', { cache: 'no-store' })
        const value: unknown = await response.json()
        if (mounted.current && request === sequence.current) { accept(value); setError(previous => previous === 'Stav obrazového mostu není dostupný.' ? '' : previous) }
      } catch {
        if (mounted.current && request === sequence.current) {
          setStatus(null); setError('Stav obrazového mostu není dostupný.')
          if (lastPort.current !== null) { lastPort.current = null; onPortRef.current(null) }
        }
      }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 5000)
    return () => { mounted.current = false; sequence.current++; window.clearInterval(timer) }
  }, [sceneId, showCurrent, refreshKey])

  async function change(action: 'start' | 'stop') {
    if (active.current) return
    active.current = true; sequence.current++; setBusy(true); setError('')
    try {
      await apiRequest(`/api/v1/obs/visual-bridge/${action}`, action === 'start'
        ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ scene_id: sceneId, allow_current: showCurrent, allow_local_clients: true }) }
        : { method: 'POST' })
    } catch (err) {
      if (mounted.current) setError(err instanceof Error ? `${err.message} Stav mostu se znovu ověří.` : 'Most se nepodařilo ovládat.')
    } finally {
      active.current = false
      if (mounted.current) { setBusy(false); setRefreshKey(value => value + 1) }
    }
  }

  const matching = status?.status === 'running' && status.scene_id === sceneId && status.allow_current === showCurrent
  return <div>
    <p>Obrazový most zpřístupní vybranou scénu a její média místním procesům bez dalšího přihlášení. Po zavření aplikace se ukončí. OBS musí mít přístup ke stejnému síťovému prostoru.</p>
    <p role="status">{status?.status === 'running' ? matching ? `Obrazový most běží na portu ${status.port} pro tuto scénu.` : 'Obrazový most běží pro jinou scénu nebo jiné nastavení titulku. Pro změnu jej nejprve ukončete.' : status?.status === 'stopped' ? 'Obrazový most není spuštěný.' : 'Stav obrazového mostu není známý.'}</p>
    <button type="button" className="subtle-button enabled-button" disabled={busy || !status} onClick={() => void change(status?.status === 'running' ? 'stop' : 'start')}>{status?.status === 'running' ? 'Ukončit obrazový most' : 'Spustit obrazový most'}</button>
    {busy && <p role="status">Měním stav obrazového mostu…</p>}{error && <p role="alert" className="error-message">{error}</p>}
  </div>
}
