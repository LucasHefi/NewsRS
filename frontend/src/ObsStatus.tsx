import { useEffect, useRef, useState, type FormEvent } from 'react'
import { apiRequest } from './api'

export type ObsSnapshot = {
  port: number; obs_version: string; websocket_version: string; active: boolean; reconnecting: boolean; duration_ms: number
  output_bytes: number; skipped_frames: number; total_frames: number; current_scene: string | null; scenes: string[]
  scenes_truncated: boolean; width: number; height: number; fps_numerator: number; fps_denominator: number; checked_at: string
}

export function ObsStatus({ snapshot, onSnapshot }: { snapshot: ObsSnapshot | null; onSnapshot: (snapshot: ObsSnapshot | null) => void }) {
  const [port, setPort] = useState(() => snapshot ? String(snapshot.port) : '4455')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const inFlight = useRef(false)
  const pending = useRef<AbortController | null>(null)
  useEffect(() => () => { pending.current?.abort() }, [])
  async function check(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (inFlight.current || !password) return
    const secret = password
    const controller = new AbortController()
    pending.current = controller
    setPassword(''); setError(''); onSnapshot(null); setBusy(true); inFlight.current = true
    try {
      const response = await apiRequest('/api/v1/obs/check', { method: 'POST', cache: 'no-store', signal: controller.signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ port: Number(port), password: secret }) })
      const data: unknown = await response.json()
      if (!data || typeof data !== 'object' || !('active' in data) || typeof data.active !== 'boolean' || !('scenes' in data) || !Array.isArray(data.scenes)) throw new Error('Odpověď OBS není platná.')
      if (!controller.signal.aborted) onSnapshot(data as ObsSnapshot)
    } catch (err) { if (!controller.signal.aborted) setError(err instanceof TypeError ? 'Spojení s aplikací selhalo. Stav OBS není známý.' : err instanceof Error ? err.message : 'Stav OBS nelze zjistit.') }
    finally { if (pending.current === controller) pending.current = null; inFlight.current = false; if (!controller.signal.aborted) setBusy(false) }
  }
  return <section className="panel articles-panel"><div className="panel-heading"><h2>Jednorázové zjištění stavu OBS</h2></div>
    <form className="feed-form" onSubmit={event => void check(event)}>
      <p>Spusťte OBS sami a zapněte v něm WebSocket s ověřováním heslem. Aplikace se připojí pouze k místnímu počítači, zjistí stav a scény a spojení ukončí. Heslo se neukládá; při dalším zjištění je zadáte znovu. Ověřte, že zadaný port patří vašemu OBS: jiná místní služba se za něj může vydávat. Propojení zatím není ověřené se skutečným OBS v této aplikaci.</p>
      <label htmlFor="obs-port">Port WebSocketu OBS</label><input id="obs-port" type="number" required min={1} max={65535} disabled={busy} value={port} onChange={event => { setPort(event.target.value); onSnapshot(null) }} />
      <label htmlFor="obs-password">Heslo WebSocketu OBS</label><input id="obs-password" type="password" required maxLength={1024} autoComplete="off" spellCheck={false} disabled={busy} value={password} onChange={event => setPassword(event.target.value)} />
      <button type="submit" className="primary-button" disabled={busy || !password}>Zjistit stav OBS</button>
      {busy && <p role="status">Zjišťuji stav…</p>}{error && <p role="alert" className="error-message">{error}</p>}
    </form>
    {snapshot && <div className="article-content" aria-live="polite"><h3>Údaje z poslední kontroly</h3><p>Port {snapshot.port}; ověřeno {new Date(snapshot.checked_at).toLocaleString('cs-CZ')}; stav se sám neaktualizuje.</p>
      <p>Vysílání: {snapshot.active ? snapshot.reconnecting ? 'probíhalo s opětovným připojováním' : 'probíhalo' : 'neprobíhalo'} · aktivní scéna: {snapshot.current_scene || 'nezjištěna'}.</p>
      <p>Nastavený výstup OBS: {snapshot.width} × {snapshot.height} · {snapshot.fps_numerator}/{snapshot.fps_denominator} snímků/s · OBS {snapshot.obs_version} · WebSocket {snapshot.websocket_version}.</p>
      <p>Odesláno při kontrole: {snapshot.output_bytes.toLocaleString('cs-CZ')} B celkem · vynechané snímky {snapshot.skipped_frames.toLocaleString('cs-CZ')} z {snapshot.total_frames.toLocaleString('cs-CZ')}. Hodnota zahrnuje celý výstup; nejde o video bitrate.</p>
      <h3>Scény</h3>{snapshot.scenes.length ? <ul>{snapshot.scenes.map((scene, index) => <li key={`${index}-${scene}`}>{scene}</li>)}</ul> : <p>OBS nevrátilo žádné scény.</p>}{snapshot.scenes_truncated && <p>Zobrazuje se prvních 200 scén.</p>}
    </div>}
  </section>
}
