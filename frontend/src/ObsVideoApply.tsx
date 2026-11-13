import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Target = { width: number; height: number; fps_numerator: number; fps_denominator: number }
type Video = Target & { base_width: number; base_height: number }
type Preview = { outcome: 'preview'; profile: string; video: Video; stream_active: boolean; recording_active: boolean; supported: boolean; targetKey: string }
type Result = { outcome: string; video?: Video }

const messages: Record<string, string> = {
  applied: 'OBS potvrdilo nastavení a následné načtení odpovídá požadovaným hodnotám.',
  unchanged: 'Obrazové hodnoty již odpovídají návrhu; nic se neměnilo.',
  conflict: 'Profil nebo obrazové nastavení OBS se od náhledu změnilo. Změna nebyla odeslána; načtěte nový náhled.',
  output_active: 'Vysílání nebo nahrávání je aktivní. Změna nebyla odeslána.',
  unsupported: 'Připojené OBS nepodporuje požadavek na změnu videa.',
  rejected: 'OBS požadavek odmítlo. Zkontrolujte nastavení a další výstupy OBS.',
  mismatch: 'OBS po požadavku hlásí jiné hodnoty. Zkontrolujte je přímo v OBS; změna se neopakuje.',
  uncertain: 'Výsledek změny není známý. Před dalším pokusem zkontrolujte nastavení přímo v OBS.',
}

function validTarget(value: Target) {
  return Object.values(value).every(Number.isSafeInteger) && value.width >= 128 && value.width <= 4096 && value.width % 2 === 0 &&
    value.height >= 128 && value.height <= 4096 && value.height % 2 === 0 && value.fps_numerator >= 1 && value.fps_numerator <= 120000 &&
    value.fps_denominator >= 1 && value.fps_denominator <= 1001 && value.fps_numerator <= value.fps_denominator * 120
}

export function ObsVideoApply({ target, initialPort }: { target: Target; initialPort: number }) {
  const [port, setPort] = useState(String(initialPort))
  const [password, setPassword] = useState('')
  const [preview, setPreview] = useState<Preview | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const sequence = useRef(0)
  const lock = useRef(false)
  const targetKey = JSON.stringify(target)
  const validPort = Number.isInteger(Number(port)) && Number(port) >= 1 && Number(port) <= 65535
  useEffect(() => { sequence.current++; setPreview(null); setConfirmed(false); setMessage('') }, [targetKey])
  useEffect(() => () => { sequence.current++ }, [])
  function reset() { sequence.current++; setPreview(null); setConfirmed(false); setMessage('') }

  async function submit(action: 'preview' | 'apply') {
    if (lock.current || !password || !validTarget(target) || !validPort) return
    if (action === 'apply' && (!preview || !confirmed || preview.targetKey !== targetKey)) return
    lock.current = true; setBusy(true); setMessage('')
    const current = ++sequence.current
    const data = action === 'preview' ? { port: Number(port), password } : {
      port: Number(port), password, target, expected: preview!.video, expected_profile: preview!.profile, confirmed: true,
    }
    try {
      const response = await apiRequest(`/api/v1/obs/video/${action}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })
      const value: unknown = await response.json()
      if (current !== sequence.current && action === 'preview') return
      if (!value || typeof value !== 'object' || !('outcome' in value) || typeof value.outcome !== 'string') throw new Error('Odpověď OBS není platná.')
      if (action === 'preview') {
        const raw = value as Record<string, unknown>; const video = raw.video as Record<string, unknown> | null
        if (raw.outcome !== 'preview' || typeof raw.profile !== 'string' || !raw.profile ||
            typeof raw.stream_active !== 'boolean' || typeof raw.recording_active !== 'boolean' || typeof raw.supported !== 'boolean' ||
            !video || !['width', 'height', 'base_width', 'base_height', 'fps_numerator', 'fps_denominator'].every(key => Number.isSafeInteger(video[key]) && Number(video[key]) > 0)) throw new Error('Odpověď OBS není platná.')
        setPreview({ ...(value as Omit<Preview, 'targetKey'>), targetKey }); setConfirmed(false)
      } else {
        const result = value as Result
        setPreview(null); setConfirmed(false); setPassword('')
        setMessage(messages[result.outcome] ?? messages.uncertain)
      }
    } catch (error) {
      if (current !== sequence.current && action === 'preview') return
      setPreview(null); setConfirmed(false)
      if (action === 'apply') { setPassword(''); setMessage(messages.uncertain) }
      else setMessage(error instanceof Error ? error.message : 'Náhled se nepodařilo načíst.')
    } finally { lock.current = false; setBusy(false) }
  }

  return <section className="panel articles-panel"><div className="panel-heading"><h2>Použít obrazové nastavení v OBS</h2></div>
    <div className="feed-form">
      <p>Experimentální přímé připojení změní pouze výstupní rozlišení a snímkovou frekvenci aktuálního OBS profilu. Základní plátno OBS, kodek, datový tok, zvuk, cíl ani klíč nemění. Je-li aktivní vysílání nebo nahrávání, změnu neodešle; OBS může změnu odmítnout i při jiném aktivním výstupu.</p>
      <p>Ověřte, že port patří vašemu OBS. Heslo zůstává do dokončení nebo zrušení v paměti této obrazovky a přechodně se předá místnímu backendu; aplikace jej trvale neukládá.</p>
      <label htmlFor="obs-video-port">Port OBS pro změnu obrazu</label><input id="obs-video-port" type="number" min={1} max={65535} value={port} disabled={busy} onChange={event => { reset(); setPort(event.target.value) }} />
      <label htmlFor="obs-video-password">Heslo OBS pro změnu obrazu</label><input id="obs-video-password" type="password" value={password} autoComplete="off" maxLength={1024} disabled={busy} onChange={event => { reset(); setPassword(event.target.value) }} />
      <p>Požadovaný výstup: {target.width} × {target.height} · {target.fps_numerator}/{target.fps_denominator} snímků/s. Porovnává se aktuálně zobrazený návrh včetně neuložených změn.</p>
      {!validTarget(target) && <p>Pro tento krok zadejte sudé rozměry 128–4096 pixelů a platnou snímkovou frekvenci.</p>}
      {!validPort && <p>Zadejte platné číslo portu OBS.</p>}
      <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy || !password || !validPort || !validTarget(target)} onClick={() => void submit('preview')}>Načíst náhled změny</button>
        {preview && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => { reset(); setPassword('') }}>Zrušit náhled</button>}</div>
      {preview && <div aria-live="polite"><p>Profil OBS: {preview.profile}. Dosavadní výstup {preview.video.width} × {preview.video.height} · {preview.video.fps_numerator}/{preview.video.fps_denominator} snímků/s; plátno {preview.video.base_width} × {preview.video.base_height} zůstává zachováno.</p>
        <p>Vysílání: {preview.stream_active ? 'aktivní' : 'neaktivní'}; nahrávání: {preview.recording_active ? 'aktivní' : 'neaktivní'}. Jiné aktivní výstupy rozhoduje OBS.</p>
        {!preview.supported && <p>OBS změnu prostřednictvím tohoto rozhraní nepodporuje.</p>}
        <label><input type="checkbox" checked={confirmed} disabled={busy || preview.targetKey !== targetKey || !preview.supported || preview.stream_active || preview.recording_active} onChange={event => setConfirmed(event.target.checked)} /> Potvrzuji změnu uvedených obrazových hodnot v tomto OBS profilu.</label>
        <button type="button" className="primary-button" disabled={busy || !confirmed || preview.targetKey !== targetKey || !preview.supported || preview.stream_active || preview.recording_active} onClick={() => void submit('apply')}>Použít obraz v OBS</button></div>}
      {busy && <p role="status">Ověřuji OBS…</p>}{message && <p role="status">{message}</p>}
    </div>
  </section>
}
