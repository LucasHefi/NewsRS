import { useState } from 'react'
import { apiRequest } from './api'

type Action = 'start' | 'stop'
type Preview = { profile: string; collection: string; scene: string | null; active: boolean; reconnecting: boolean; supported: boolean; destination_checked: boolean | null; ticket?: string; expires_in_seconds?: number }
const messages: Record<string, string> = {
  conflict: 'Stav OBS, profil, kolekce scén, aktivní scéna nebo nastavení cíle se změnily. Příkaz nebyl odeslán; zkontrolujte OBS a načtěte nový náhled.',
  unsupported: 'Tato verze OBS požadavek nepodporuje.',
  expired: 'Náhled vypršel ještě před odesláním příkazu. Zkontrolujte OBS znovu.',
  pending: 'OBS přijalo požadavek, ale požadovaný stav se zatím nepotvrdil. Zkontrolujte stav přímo v OBS.',
  uncertain: 'Výsledek není známý. Před dalším pokusem zkontrolujte stav přímo v OBS.',
}

function validPreview(value: unknown): value is Preview {
  if (!value || typeof value !== 'object') return false
  const v = value as Record<string, unknown>
  return typeof v.profile === 'string' && v.profile.length > 0 && typeof v.collection === 'string' && v.collection.length > 0 && (v.scene === null || typeof v.scene === 'string') &&
    typeof v.active === 'boolean' && typeof v.reconnecting === 'boolean' && typeof v.supported === 'boolean' &&
    (v.destination_checked === null || typeof v.destination_checked === 'boolean') &&
    (v.ticket === undefined || (typeof v.ticket === 'string' && /^[A-Za-z0-9_-]{43}$/.test(v.ticket))) &&
    (v.expires_in_seconds === undefined || (Number.isInteger(v.expires_in_seconds) && Number(v.expires_in_seconds) > 0))
}

export function ObsStreamControl() {
  const [port, setPort] = useState('4455')
  const [password, setPassword] = useState('')
  const [action, setAction] = useState<Action>('start')
  const [preview, setPreview] = useState<Preview | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const validPort = Number.isInteger(Number(port)) && Number(port) >= 1 && Number(port) <= 65535
  function reset() { setPreview(null); setConfirmed(false); setMessage('') }
  async function check() {
    if (busy || !password || !validPort) return
    setBusy(true); reset()
    const signal = AbortSignal.timeout(25000)
    try {
      const response = await apiRequest('/api/v1/obs/stream-control/preview', {method:'POST',signal,headers:{'Content-Type':'application/json'},body:JSON.stringify({port:Number(port),password,action})})
      const value: unknown = await response.json()
      signal.throwIfAborted()
      if (!validPreview(value) || (action === 'start' && value.ticket && value.destination_checked !== true))
        throw new Error('Odpověď OBS není platná.')
      setPreview(value)
    } catch (error) { setMessage(error instanceof DOMException && error.name === 'TimeoutError' ? 'Kontrola OBS trvala příliš dlouho. Zkontrolujte spojení a zkuste nový náhled.' : error instanceof Error ? error.message : 'Stav OBS nelze načíst.') }
    finally { setBusy(false) }
  }
  async function execute() {
    if (busy || !confirmed || !preview?.ticket || !password) return
    setBusy(true); setMessage('')
    const signal = AbortSignal.timeout(25000)
    try {
      const response = await apiRequest('/api/v1/obs/stream-control/execute', {method:'POST',signal,headers:{'Content-Type':'application/json'},body:JSON.stringify({port:Number(port),password,action,ticket:preview.ticket,confirmed:true})})
      const value: unknown = await response.json()
      signal.throwIfAborted()
      if (!value || typeof value !== 'object' || !('outcome' in value) || typeof value.outcome !== 'string') throw new Error('unknown')
      setMessage(value.outcome === 'observed'
        ? action === 'start' ? 'OBS nyní hlásí aktivní vysílání. Příjem na cílové platformě není tímto ověřen.' : 'OBS nyní hlásí zastavené vysílání.'
        : messages[value.outcome] ?? messages.uncertain)
    } catch { setMessage(messages.uncertain) }
    finally { setPreview(null); setConfirmed(false); setPassword(''); setBusy(false) }
  }

  return <section className="panel articles-panel"><div className="panel-heading"><h2>Ovládání vysílání OBS</h2></div><div className="feed-form">
    <p>Experimentální přímé ovládání používá cíl, klíč, scénu a zdroje nastavené v OBS. Spuštění může zahájit skutečné vysílání; před potvrzením ověřte v OBS správný účet, cíl, obraz a zvuk. Před příkazem se porovná nastavení cíle vrácené OBS. Kontrola není současná se spuštěním a nemusí zachytit změnu účtu mimo tato nastavení ani obsah zdrojů.</p>
    <p>Heslo WebSocketu se přechodně předá místnímu backendu a do dokončení nebo zrušení zůstává v paměti této obrazovky; aplikace ho trvale neukládá. Ověřte, že port patří vašemu OBS.</p>
    <label htmlFor="obs-stream-port">Port OBS pro vysílání</label><input id="obs-stream-port" type="number" min={1} max={65535} value={port} disabled={busy} onChange={e=>{reset();setPort(e.target.value)}} />
    <label htmlFor="obs-stream-password">Heslo OBS pro vysílání</label><input id="obs-stream-password" type="password" autoComplete="off" maxLength={1024} value={password} disabled={busy} onChange={e=>{reset();setPassword(e.target.value)}} />
    <fieldset disabled={busy}><legend>Požadovaná akce</legend>
      <label><input type="radio" name="stream-action" checked={action==='start'} onChange={()=>{reset();setAction('start')}} /> Zahájit vysílání</label>
      <label><input type="radio" name="stream-action" checked={action==='stop'} onChange={()=>{reset();setAction('stop')}} /> Zastavit vysílání</label>
    </fieldset>
    {!validPort && <p>Zadejte platné číslo portu OBS.</p>}
    <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy || !password || !validPort} onClick={()=>void check()}>Zkontrolovat před akcí</button>
      {preview && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={()=>{reset();setPassword('')}}>Zrušit akci</button>}</div>
    {preview && <div aria-live="polite"><p>Profil OBS: {preview.profile} · kolekce scén: {preview.collection} · aktivní scéna: {preview.scene ?? 'nezjištěna'} · vysílání: {preview.active ? preview.reconnecting ? 'aktivní, opětovně se připojuje' : 'aktivní' : 'neaktivní'}.</p>
      {!preview.supported ? <p>OBS tento příkaz nepodporuje.</p> : action === 'start' && preview.destination_checked === false ? <p>OBS neposkytuje kontrolu nastavení cíle. Vysílání lze případně zahájit přímo v OBS.</p> : !preview.ticket ? <p>Požadovanou akci nelze podle aktuálního stavu provést. Zkontrolujte OBS.</p> : <>
        <p>Náhled platí nejvýše {preview.expires_in_seconds} sekund a slouží pro jeden pokus. Před příkazem se stav znovu ověří.{action === 'start' && ' Zjištěná změna nastavení cíle zruší tento náhled.'}</p>
        <label><input type="checkbox" checked={confirmed} disabled={busy} onChange={e=>setConfirmed(e.target.checked)} /> {action==='start' ? 'Potvrzuji zahájení skutečného vysílání podle nastavení OBS.' : 'Potvrzuji zastavení aktuálního vysílání v OBS.'}</label>
        <button type="button" className="primary-button" disabled={busy || !confirmed} onClick={()=>void execute()}>{action==='start' ? 'Zahájit vysílání' : 'Zastavit vysílání'}</button>
      </>}</div>}
    {busy && <p role="status">Ověřuji OBS…</p>}{message && <p role="status">{message}</p>}
  </div></section>
}
