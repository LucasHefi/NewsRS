import { useEffect, useState } from 'react'
import { apiRequest } from './api'

type Event = { id: number; key: 'audio' | 'effect'; state: string; observed_at: string }
type Page = { events: Event[]; last_observed_at: string | null; next_before: number | null }
const labels: Record<Event['key'], Record<string, string>> = {
  audio: { stopped:'Most zastaven', unknown:'Stav není známý', idle:'Bez posluchače', starting:'Příprava', resetting:'Obnova efektu', sending:'Odesílání', waiting:'Čekání v tichu', waiting_invalid:'Nedostupné skladby', busy:'Playlist je obsazen', failed:'Selhání toku', skipped:'Přeskočené položky' },
  effect: { stopped:'Most zastaven', unknown:'Stav není známý', disabled:'Bez efektu', ready:'Efekt připraven', resetting:'Obnova efektu', active:'Efekt aktivní', clipped:'Zaznamenáno přebuzení', fallback:'Záložní přímý zvuk', failed:'Hlášeno selhání' },
}

function parse(value: unknown): Page {
  if (!value || typeof value !== 'object') throw new Error()
  const data = value as Page
  if (!Array.isArray(data.events) || data.events.length > 30 || (data.next_before !== null && (!Number.isSafeInteger(data.next_before) || data.next_before < 1)) ||
      (data.last_observed_at !== null && (typeof data.last_observed_at !== 'string' || !Number.isFinite(Date.parse(data.last_observed_at))))) throw new Error()
  for (const event of data.events) {
    if (!event || !Number.isSafeInteger(event.id) || event.id < 1 || !Object.hasOwn(labels, event.key) || !Object.hasOwn(labels[event.key], event.state) ||
        typeof event.observed_at !== 'string' || !Number.isFinite(Date.parse(event.observed_at))) throw new Error()
  }
  return data
}

export function LiveAlertHistory() {
  const [open, setOpen] = useState(false)
  const [page, setPage] = useState<Page | null>(null)
  const [before, setBefore] = useState<number | null>(null)
  const [stack, setStack] = useState<(number | null)[]>([])
  const [refresh, setRefresh] = useState(0)
  const [error, setError] = useState(false)
  const [loading, setLoading] = useState(false)
  useEffect(() => {
    if (!open || before !== null) return
    const timer = window.setInterval(() => setRefresh(value => value + 1), 10000)
    return () => window.clearInterval(timer)
  }, [open, before])
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setError(false); setLoading(true)
    const query = new URLSearchParams({limit:'30'})
    if (before !== null) query.set('before',String(before))
    void apiRequest('/api/v1/live-alert-history?' + query, {signal:AbortSignal.any([controller.signal,AbortSignal.timeout(8000)]),cache:'no-store'})
      .then(response => response.json()).then(parse).then(data => { if (!controller.signal.aborted) {setPage(data);setLoading(false)} })
      .catch(() => { if (!controller.signal.aborted) {setPage(null);setError(true);setLoading(false)} })
    return () => controller.abort()
  }, [open, before, refresh])
  function go(next: number | null, nextStack: (number | null)[]) { setPage(null);setBefore(next);setStack(nextStack) }
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Historie průběžného zvuku</summary>
    {open && <>
      <p>Při běžící aplikaci se stav mostu kontroluje přibližně po deseti sekundách a ukládá se nejvýše 2 000 změn bez názvů skladeb. Krátkou událost může kontrola minout; záznam nepotvrzuje slyšitelný zvuk ani vysílání.</p>
      {error ? <p role="alert">Historii průběžného zvuku nelze načíst.</p> : !page ? <p role="status">Načítám historii průběžného zvuku…</p> : <>
        {loading && <p role="status">Obnovuji historii průběžného zvuku…</p>}
        <p>Poslední zapsaná kontrola: {page.last_observed_at ? new Date(page.last_observed_at).toLocaleString('cs-CZ') : 'zatím žádná'}.</p>
        {page.last_observed_at && (Date.now() - Date.parse(page.last_observed_at) > 45000 || Date.parse(page.last_observed_at) - Date.now() > 5000) && <p role="status">Poslední kontrola průběžného zvuku není aktuální; sledování nemusí fungovat.</p>}
        {page.events.length ? <ol>{page.events.map(event => <li key={event.id}><strong>{event.key === 'audio' ? 'Zvukový tok' : 'VST3 efekt'}: {labels[event.key][event.state]}</strong><br /><time dateTime={event.observed_at}>{new Date(event.observed_at).toLocaleString('cs-CZ')}</time></li>)}</ol> : <p>Žádné zaznamenané změny.</p>}
        <button type="button" disabled={!stack.length || loading} onClick={() => go(stack[stack.length-1], stack.slice(0,-1))}>Novější</button>{' '}
        <button type="button" disabled={page.next_before === null || loading} onClick={() => go(page.next_before, [...stack,before])}>Starší</button>{' '}
      </>}
      <button type="button" onClick={() => {setBefore(null);setStack([]);setRefresh(n => n + 1)}}>Obnovit historii zvuku</button>
    </>}
  </details>
}
