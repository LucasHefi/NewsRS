import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Key = 'encoder' | 'video_codec' | 'video_kbps' | 'audio_codec' | 'audio_kbps' | 'audio_sample_rate' | 'audio_channels' | 'audio_track'
type Target = Record<Key, string | number>
type Snapshot = { supported: true; mode: 'simple' | 'advanced' | 'unknown'; observed_at: string; multitrack_video: boolean | null } & Record<Key, string | number | null>
const fields: { key: Key; label: string; unit?: string }[] = [
  { key: 'encoder', label: 'Video enkodér' }, { key: 'video_codec', label: 'Video kodek' },
  { key: 'video_kbps', label: 'Video datový tok', unit: ' kb/s' }, { key: 'audio_codec', label: 'Audio kodek' },
  { key: 'audio_kbps', label: 'Audio datový tok', unit: ' kb/s' }, { key: 'audio_sample_rate', label: 'Vzorkovací frekvence', unit: ' Hz' },
  { key: 'audio_channels', label: 'Počet kanálů' }, { key: 'audio_track', label: 'Nastavená audio stopa' },
]
const labels: Record<string, string> = { x264: 'x264', nvenc: 'NVENC', other: 'Jiný', unknown: 'Neznámý', h264: 'H.264', hevc: 'HEVC', av1: 'AV1', aac: 'AAC', opus: 'Opus', mp3: 'MP3' }
function display(value: string | number | null, unit = '') {
  if (value === null || value === 'unknown') return 'Neznámé'
  return (typeof value === 'string' ? labels[value] ?? 'Neznámé' : String(value)) + unit
}
function validSnapshot(raw: unknown): raw is Snapshot {
  if (!raw || typeof raw !== 'object') return false
  const x = raw as Record<string, unknown>
  const numeric = ['video_kbps', 'audio_kbps', 'audio_sample_rate', 'audio_channels', 'audio_track']
  const enums: Record<string, string[]> = { encoder: ['x264', 'nvenc', 'other'], video_codec: ['h264', 'hevc', 'av1'], audio_codec: ['aac', 'opus'] }
  return x.supported === true && ['simple', 'advanced', 'unknown'].includes(String(x.mode)) &&
    typeof x.observed_at === 'string' && !Number.isNaN(Date.parse(x.observed_at)) &&
    (x.multitrack_video === null || typeof x.multitrack_video === 'boolean') &&
    numeric.every(key => x[key] === null || (Number.isSafeInteger(x[key]) && Number(x[key]) > 0)) &&
    Object.entries(enums).every(([key, values]) => x[key] === null || (typeof x[key] === 'string' && values.includes(x[key] as string)))
}

export function ObsOutputInspect({ target, initialPort }: { target: Target; initialPort: number }) {
  const [port, setPort] = useState(String(initialPort))
  const [password, setPassword] = useState('')
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const validPort = /^\d+$/.test(port) && Number(port) >= 1 && Number(port) <= 65535
  useEffect(() => () => { controller.current?.abort() }, [])
  function reset() { setSnapshot(null); setMessage('') }
  async function inspect() {
    if (controller.current || !validPort || !password) return
    const current = new AbortController(); controller.current = current; setBusy(true); reset()
    try {
      const response = await apiRequest('/api/v1/obs/output/inspect', { method: 'POST', cache: 'no-store', signal: current.signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ port: Number(port), password }) })
      const result: unknown = await response.json()
      if (current.signal.aborted) return
      if (result && typeof result === 'object' && 'supported' in result && result.supported === false) {
        setMessage('Tato verze OBS neposkytuje čtení nastavení profilu.')
      } else if (validSnapshot(result)) setSnapshot(result)
      else throw new Error('Odpověď OBS není platná.')
    } catch (error) {
      if (!current.signal.aborted) setMessage(error instanceof Error ? error.message : 'Nastavení OBS nelze načíst.')
    } finally {
      if (controller.current === current) { controller.current = null; if (!current.signal.aborted) { setBusy(false); setPassword('') } }
    }
  }
  return <section className="panel articles-panel"><div className="panel-heading"><h2>Porovnat kvalitu s profilem OBS</h2></div>
    <div className="feed-form">
      <p>Načtou se vybrané hodnoty aktuálního profilu OBS a porovnají se s právě zobrazeným návrhem, včetně neuložených úprav. Do OBS se nic nezapisuje.</p>
      <p>Jde o konfiguraci profilu, která sama nepotvrzuje skutečně použitý enkodér, datový tok ani kvalitu vysílání. Služba může hodnoty změnit; některé hodnoty OBS tímto způsobem neposkytuje. Profil OBS se po načtení může změnit. Při změně hodnot v profilu během vysílání může běžící přenos nadále používat předchozí hodnoty.</p>
      <label htmlFor="obs-output-port">Port OBS pro porovnání kvality</label><input id="obs-output-port" type="number" min={1} max={65535} value={port} disabled={busy} onChange={event => { reset(); setPort(event.target.value) }} />
      <label htmlFor="obs-output-password">Heslo OBS pro porovnání kvality</label><input id="obs-output-password" type="password" autoComplete="off" maxLength={1024} value={password} disabled={busy} onChange={event => { reset(); setPassword(event.target.value) }} />
      <p>Heslo se předá místní aplikaci a po dokončení načítání se z formuláře vymaže. Ověřte, že zadaný port patří vašemu OBS.</p>
      {!validPort && <p>Zadejte platné číslo portu OBS.</p>}
      <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy || !password || !validPort} onClick={() => void inspect()}>Načíst kvalitu z OBS</button></div>
      {busy && <p role="status">Načítám profil OBS…</p>}{message && <p role="status">{message}</p>}
      {snapshot && <div aria-live="polite">
        <p>Načteno {new Date(snapshot.observed_at).toLocaleString('cs-CZ')}; režim {snapshot.mode === 'simple' ? 'jednoduchý' : snapshot.mode === 'advanced' ? 'pokročilý' : 'neznámý'}.</p>
        <ul>{fields.map(({ key, label, unit }) => {
          const actual = snapshot[key]; const expected = target[key]
          const status = actual === null || expected === 'unknown' ? 'Nelze porovnat' : actual === expected ? 'Shoda' : 'Liší se'
          return <li key={key}>{label}: návrh {display(expected, unit)}; profil OBS {display(actual, unit)} — {status}.</li>
        })}</ul>
        {snapshot.mode === 'advanced' && <p>Datový tok videa v pokročilém režimu tímto rozhraním nelze zjistit. Uvedená audio stopa a její datový tok jsou hodnoty profilu; skutečné směrování závisí i na výstupu a službě.</p>}
        <p>Více video stop: {snapshot.multitrack_video === null ? 'nastavení není známé' : snapshot.multitrack_video ? 'v profilu povoleno' : 'v profilu vypnuto'}.</p>
      </div>}
    </div>
  </section>
}
