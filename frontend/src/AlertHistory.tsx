import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Event = { id: number; key: 'disk' | 'feeds' | 'jobs' | 'gpu_temperature'; state: 'normal' | 'warning' | 'critical' | 'unknown'; coverage: 'available' | 'partial' | 'unknown'; observed_at: string }
type Page = { events: Event[]; last_observed_at: string | null; next_before: number | null }
const names: Record<Event['key'], string> = { disk:'Úložiště', feeds:'RSS zdroje', jobs:'Hudební úlohy', gpu_temperature:'Teplota NVIDIA GPU' }
const states: Record<Event['state'], string> = { normal:'Bez aktuálního upozornění', warning:'Upozornění', critical:'Kritický stav', unknown:'Stav není známý' }

function parse(value: unknown): Page {
  if (!value || typeof value !== 'object') throw new Error()
  const data = value as Page
  if (!Array.isArray(data.events) || data.events.length > 30 || (data.next_before !== null && (!Number.isSafeInteger(data.next_before) || data.next_before < 1)) || (data.last_observed_at !== null && (typeof data.last_observed_at !== 'string' || !Number.isFinite(Date.parse(data.last_observed_at))))) throw new Error()
  for (const event of data.events) {
    if (!event || !Number.isSafeInteger(event.id) || event.id < 1 || !Object.hasOwn(names, event.key) || !Object.hasOwn(states, event.state) || !['available','partial','unknown'].includes(event.coverage) || typeof event.observed_at !== 'string' || !Number.isFinite(Date.parse(event.observed_at))) throw new Error()
  }
  return data
}

export function AlertHistory() {
  const [open, setOpen] = useState(false)
  const [page, setPage] = useState<Page | null>(null)
  const [before, setBefore] = useState<number | null>(null)
  const [stack, setStack] = useState<(number | null)[]>([])
  const [refresh, setRefresh] = useState(0)
  const [error, setError] = useState(false)
  const [loading, setLoading] = useState(false)
  const previousBefore = useRef<number | null>(null)
  useEffect(() => {
    if (!open || before !== null) return
    const timer = window.setInterval(() => setRefresh(value => value + 1), 30000)
    return () => window.clearInterval(timer)
  }, [open, before])
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    if (previousBefore.current !== before) setPage(null)
    previousBefore.current = before
    setError(false); setLoading(true)
    const query = new URLSearchParams({ limit:'30' })
    if (before !== null) query.set('before', String(before))
    void apiRequest('/api/v1/alert-history?' + query, { signal:AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]), cache:'no-store' })
      .then(response => response.json()).then(parse).then(data => { if (!controller.signal.aborted) { setPage(data); setLoading(false) } })
      .catch(() => { if (!controller.signal.aborted) { setPage(null); setError(true); setLoading(false) } })
    return () => controller.abort()
  }, [open, before, refresh])
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Historie upozornění</summary>
    {open && <>
      <p>Historie uchovává nejvýše 2 000 změn sledovaných stavů při běžící aplikaci. Kontroly probíhají přibližně po 30 sekundách; krátký výpadek mohou minout. OBS zde není zahrnuto. Záznam bez upozornění nepotvrzuje, že byla odstraněna příčina.</p>
      {error ? <p role="alert">Historii nelze načíst.</p> : !page ? <p role="status">Načítám historii…</p> : <>
        {loading && <p role="status">Obnovuji historii…</p>}
        <p>Poslední zapsaná kontrola: {page.last_observed_at ? new Date(page.last_observed_at).toLocaleString('cs-CZ') : 'zatím žádná'}.</p>
        {page.last_observed_at && (Date.now() - Date.parse(page.last_observed_at) > 90000 || Date.parse(page.last_observed_at) - Date.now() > 5000) && <p role="status">Poslední kontrola není aktuální nebo nesouhlasí systémový čas. Sledování nemusí fungovat.</p>}
        {page.events.length ? <ol>{page.events.map(event => <li key={event.id}><strong>{names[event.key]}: {states[event.state]}</strong>{event.coverage === 'partial' ? ' · jen část údajů' : event.coverage === 'unknown' ? ' · měření nedostupné' : ''}<br /><time dateTime={event.observed_at}>{new Date(event.observed_at).toLocaleString('cs-CZ')}</time></li>)}</ol> : <p>Žádné zaznamenané změny.</p>}
        <button type="button" disabled={!stack.length} onClick={() => { setBefore(stack[stack.length-1]); setStack(stack.slice(0,-1)) }}>Novější</button>{' '}
        <button type="button" disabled={page.next_before === null} onClick={() => { setStack([...stack,before]); setBefore(page.next_before) }}>Starší</button>{' '}
      </>}
      <button type="button" onClick={() => { setBefore(null); setStack([]); setRefresh(n => n + 1) }}>Obnovit historii</button>
    </>}
  </details>
}
