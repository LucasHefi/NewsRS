import { useEffect, useRef, useState, type FormEvent } from 'react'
import { apiRequest } from './api'

type Ready = { outcome: 'ready'; input_uuid: string; settings_hash: string; playlist_revision: number; previous_count: number; new_count: number }
type Prefill = { name: string; audioPort: number }

/** User-initiated preflight and one-shot update; OBS and SQLite cannot be locked together. */
export function ObsPlaylistSync({ prefill }: { prefill: Prefill | null }) {
  const [name, setName] = useState(prefill?.name ?? '')
  const [audioPort, setAudioPort] = useState(prefill ? String(prefill.audioPort) : '')
  const [port, setPort] = useState('4455')
  const [password, setPassword] = useState('')
  const [ready, setReady] = useState<Ready | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const active = useRef(false)
  useEffect(() => {
    if (prefill) { setName(prefill.name); setAudioPort(String(prefill.audioPort)); setReady(null); setMessage(''); setError('') }
  }, [prefill])
  function reset() { setReady(null); setMessage(''); setError('') }
  async function run(phase: 'inspect' | 'apply', event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault()
    if (active.current || !password || (phase === 'apply' && !ready)) return
    active.current = true; setBusy(true); setMessage(''); setError('')
    const evidence = ready
    if (phase === 'apply') setReady(null)
    const secret = password; setPassword('')
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 18000)
    try {
      const response = await apiRequest('/api/v1/obs/sync-playlist', {
        method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ phase, port: Number(port), password: secret, input_name: name, audio_port: Number(audioPort),
          ...(phase === 'apply' && evidence ? { expected_input_uuid: evidence.input_uuid, expected_settings_hash: evidence.settings_hash, expected_playlist_revision: evidence.playlist_revision } : {}) }),
      })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('outcome' in value) || typeof value.outcome !== 'string') throw new Error('Odpověď OBS není platná.')
      if (value.outcome === 'ready' && phase === 'inspect' && 'input_uuid' in value && typeof value.input_uuid === 'string' && 'settings_hash' in value && typeof value.settings_hash === 'string' && 'playlist_revision' in value && typeof value.playlist_revision === 'number' && 'previous_count' in value && typeof value.previous_count === 'number' && 'new_count' in value && typeof value.new_count === 'number') {
        setReady(value as Ready); setMessage('Kontrola prošla. Pro aktualizaci zadejte heslo znovu a potvrďte zápis.')
      } else {
        setReady(null)
        const messages: Record<string, string> = {
          applied: 'OBS potvrdilo nové pořadí a následná kontrola jej přečetla. Před vysíláním ověřte zvuk v OBS.',
          changed: 'Playlist nebo zdroj se mezitím změnil. Proveďte novou kontrolu.',
          active: 'Zdroj OBS je právě aktivní, zobrazený nebo není zastavený. Aktualizace neproběhla.',
          not_found: 'Zvukový zdroj se zadaným názvem nebyl v OBS nalezen.',
          unsupported: 'Zdroj není podporovaný VLC vstup nebo OBS neposkytlo jeho identifikátor.',
          unrecognized_settings: 'Zdroj obsahuje jiné než očekávané místní adresy NewsRS. Aktualizace neproběhla.',
          rejected: 'OBS zápis odmítlo. Před dalším pokusem ověřte zdroj v OBS.',
          unknown: 'Výsledek zápisu není známý. Zkontrolujte nastavení v OBS a teprve potom proveďte novou kontrolu.',
        }
        setMessage(messages[value.outcome] ?? 'Odpověď není známá. Zkontrolujte stav zdroje v OBS.')
      }
    } catch (err) {
      const detail = err instanceof Error ? err.message : 'Spojení se nezdařilo.'
      setError(phase === 'apply' ? `${detail} Výsledek zápisu může být neznámý; zkontrolujte OBS před dalším pokusem.` : detail)
      setReady(null)
    } finally { window.clearTimeout(timeout); active.current = false; setBusy(false) }
  }
  return <form className="feed-form" onSubmit={event => void run('inspect', event)}>
    <h3>Aktualizovat playlist zvukového zdroje v OBS</h3>
    <p>Experimentální ruční aktualizace dříve připraveného zdroje VLC. Zdroj musí být zastavený a nesmí být zobrazený v OBS. Změna může ovlivnit všechny scény, které zdroj používají; před použitím ji ověřte v OBS. Kontrola a zápis nejsou současné a jiná změna v OBS může proběhnout mezi nimi. Skutečné OBS a přehrávání zatím nebyly ověřeny.</p>
    <label htmlFor="obs-sync-name">Název zvukového zdroje NewsRS</label><input id="obs-sync-name" required value={name} maxLength={44} disabled={busy} onChange={event => { setName(event.target.value); reset() }} />
    <label htmlFor="obs-sync-audio-port">Port audio mostu použitého zdrojem</label><input id="obs-sync-audio-port" type="number" required min={1} max={65535} value={audioPort} disabled={busy} onChange={event => { setAudioPort(event.target.value); reset() }} />
    <label htmlFor="obs-sync-port">Port WebSocketu OBS</label><input id="obs-sync-port" type="number" required min={1} max={65535} value={port} disabled={busy} onChange={event => { setPort(event.target.value); reset() }} />
    <label htmlFor="obs-sync-password">Heslo WebSocketu OBS</label><input id="obs-sync-password" type="password" required maxLength={1024} autoComplete="off" spellCheck={false} value={password} disabled={busy} onChange={event => setPassword(event.target.value)} />
    <div className="feed-actions"><button type="submit" className="subtle-button enabled-button" disabled={busy || !password}>Zkontrolovat zdroj a playlist</button>
      {ready && <button type="button" className="primary-button" disabled={busy || !password} onClick={() => void run('apply')}>Aktualizovat playlist v OBS</button>}</div>
    {ready && <p>Počet položek v OBS: {ready.previous_count}; v playlistu NewsRS: {ready.new_count}. Verze playlistu: {ready.playlist_revision}.</p>}
    {busy && <p role="status">Kontroluji spojení s OBS…</p>}{message && <p role="status">{message}</p>}{error && <p role="alert" className="error-message">{error}</p>}
  </form>
}
