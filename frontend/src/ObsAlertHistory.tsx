import { useEffect, useState } from 'react'
import { apiRequest } from './api'

type State = 'disabled' | 'starting' | 'active' | 'inactive' | 'inactive_after_active' | 'reconnecting' | 'unavailable'
export type ObsHistoryPage = { enabled: boolean; revision: number; state: State; broker_configured: boolean; last_attempt_at: string | null; last_success_at: string | null; next_before: number | null; events: { id: number; state: State; observed_at: string }[] }
type Page = ObsHistoryPage
const labels: Record<State,string> = { disabled:'Vypnuto', starting:'Čeká na první kontrolu', active:'OBS hlásí aktivní výstup', inactive:'OBS hlásí neaktivní výstup', inactive_after_active:'Výstup je nyní neaktivní, dříve byl aktivní', reconnecting:'OBS hlásí opětovné připojování', unavailable:'Stav OBS není dostupný' }

export function parseObsHistory(value: unknown): Page {
  if (!value || typeof value !== 'object') throw new Error()
  const p = value as Page
  const stamp = (s: unknown) => s === null || typeof s === 'string' && Number.isFinite(Date.parse(s))
  if (typeof p.enabled !== 'boolean' || typeof p.broker_configured !== 'boolean' || !Number.isSafeInteger(p.revision) || p.revision < 0 || !Object.hasOwn(labels,p.state) || !stamp(p.last_attempt_at) || !stamp(p.last_success_at) || !(p.next_before === null || Number.isSafeInteger(p.next_before) && p.next_before > 0) || !Array.isArray(p.events) || p.events.length > 30 || !p.events.every(e => e && Number.isSafeInteger(e.id) && e.id > 0 && Object.hasOwn(labels,e.state) && typeof e.observed_at === 'string' && Number.isFinite(Date.parse(e.observed_at)))) throw new Error()
  if ((p.state === 'disabled') === p.enabled || (p.enabled && p.revision < 1)) throw new Error()
  return p
}

export function ObsAlertHistory() {
  const [open,setOpen] = useState(false), [page,setPage] = useState<Page | null>(null), [before,setBefore] = useState<number | null>(null)
  const [stack,setStack] = useState<(number | null)[]>([]), [refresh,setRefresh] = useState(0), [error,setError] = useState(''), [busy,setBusy] = useState(false)
  const [actionError,setActionError] = useState('')
  useEffect(() => { if (!open || before !== null) return; const timer=window.setInterval(() => setRefresh(n=>n+1),10000); return () => clearInterval(timer) },[open,before])
  useEffect(() => {
    if (!open) return
    const controller=new AbortController(); const q=new URLSearchParams({limit:'30'}); if (before !== null) q.set('before',String(before))
    void apiRequest('/api/v1/obs-alert-history?'+q,{signal:AbortSignal.any([controller.signal,AbortSignal.timeout(8000)]),cache:'no-store'}).then(r=>r.json()).then(parseObsHistory).then(p=>{if(!controller.signal.aborted){setPage(p);setError('')}}).catch(()=>{if(!controller.signal.aborted){setPage(null);setError('Stav sledování OBS nelze načíst.')}})
    return () => controller.abort()
  },[open,before,refresh])
  async function change(enabled: boolean) {
    if (!page || busy) return
    setBusy(true); setActionError('')
    try { await apiRequest('/api/v1/obs-alert-history/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled,expected_revision:page.revision})}) }
    catch { setActionError('Změnu se nepodařilo potvrdit. Ověřte aktuální stav.') }
    finally { setBusy(false);setBefore(null);setStack([]);setRefresh(n=>n+1) }
  }
  const obsTimestamp = page?.state === 'starting' ? (before === null ? page.events[0]?.observed_at : null) : page?.last_attempt_at
  const stale = page?.enabled && !(page.state === 'starting' && before !== null) && (!obsTimestamp || Date.now()-Date.parse(obsTimestamp)>35000 || Date.parse(obsTimestamp)-Date.now()>5000)
  return <details onToggle={e=>setOpen(e.currentTarget.open)}><summary>Historie sledování OBS</summary>{open && <>
    <p>Volitelné sledování běží pouze za chodu aplikace přes samostatnou místní čtecí službu. Kontroluje přibližně každých 10 sekund; krátké změny může minout. Neověřuje dostupnost vysílací platformy ani příčinu zastavení.</p>
    {error && <p role="alert">{error}</p>}{actionError && <p role="alert">{actionError}</p>}{!page ? <p role="status">Načítání…</p> : <>
      <p>Stav: {stale ? 'Poslední kontrola není aktuální; stav není známý.' : labels[page.state]}</p>
      {!page.broker_configured && <p>Čtecí služba OBS není nastavena; postup je v dokumentaci.</p>}
      {page.last_success_at && <p>Poslední úspěšná kontrola: {new Date(page.last_success_at).toLocaleString('cs-CZ')}.</p>}
      <button type="button" disabled={busy} onClick={()=>void change(!page.enabled)}>{page.enabled ? 'Vypnout sledování OBS' : 'Zapnout sledování OBS'}</button>
      {page.events.length ? <ol>{page.events.map(e=><li key={e.id}>{labels[e.state]} · <time dateTime={e.observed_at}>{new Date(e.observed_at).toLocaleString('cs-CZ')}</time></li>)}</ol> : <p>Zatím nejsou zaznamenány žádné změny.</p>}
      <button type="button" disabled={!stack.length} onClick={()=>{setBefore(stack[stack.length-1]);setStack(stack.slice(0,-1));setPage(null)}}>Novější</button>{' '}
      <button type="button" disabled={page.next_before===null} onClick={()=>{setStack([...stack,before]);setBefore(page.next_before);setPage(null)}}>Starší</button>
    </>}
  </>}</details>
}
