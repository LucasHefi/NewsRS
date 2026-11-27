import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { History } from 'lucide-react'
import { apiRequest } from './api'

type Category = 'all' | 'article' | 'lyric' | 'music' | 'playlist'
type Event = { id: string; at: string; kind: 'article' | 'feed_conflict' | 'feed_assignment' | 'lyric' | 'music_job' | 'music_review' | 'playlist' | 'playback'; subject_id: string | null; action: string; sequence: number | null; title: string | null }
type Page = { events: Event[]; next_cursor: string | null }
const actions: Record<Event['kind'], Record<string, string>> = {
  article: { selected: 'Zpráva vybrána', rejected: 'Zpráva zamítnuta', deferred: 'Zpráva odložena', auto_selected: 'Zpráva vybrána pravidlem', agent_selected: 'Zpráva vybrána přes agentní API', agent_rejected: 'Zpráva zamítnuta přes agentní API', agent_deferred: 'Zpráva odložena přes agentní API' },
  feed_conflict: { skip: 'Sporná podoba přeskočena', reopen: 'Sporná podoba vrácena k prověření' },
  feed_assignment: { assigned: 'Sporná podoba přiřazena ke zprávě', created: 'Ze sporné podoby vytvořena zpráva' },
  lyric: { draft: 'Uložen návrh textu', approved: 'Text schválen', agent_draft: 'Návrh textu uložen přes agentní API', agent_approved: 'Text schválen na žádost agenta' },
  music_job: { queued: 'Hudební úloha zařazena', agent_queued: 'Hudební úloha zařazena přes agentní API', agent_cancel_requested: 'Přes agentní API požádáno o zrušení generování', agent_cancelled: 'Hudební úloha zrušena přes agentní API', started: 'Generování spuštěno', succeeded: 'Generování dokončeno',
    failed: 'Generování selhalo', cancelled: 'Generování zrušeno', cancel_requested: 'Požádáno o zrušení generování',
    interrupted: 'Generování přerušeno', cancel_unconfirmed: 'Zrušení generování nepotvrzeno', source_changed: 'Zdroj generování se změnil', vst3_rendered: 'Uložena upravená kopie VST3', vst3_recovered: 'Obnovena upravená kopie VST3' },
  music_review: { approved: 'Skladba schválena', rejected: 'Skladba zamítnuta', draft: 'Skladba vrácena mezi návrhy', agent_approved: 'Skladba schválena přes agentní API', agent_rejected: 'Skladba zamítnuta přes agentní API', agent_draft: 'Skladba vrácena mezi návrhy přes agentní API' },
  playlist: { agent_added: 'Skladba přidána přes agentní API', agent_removed: 'Skladba odebrána přes agentní API', agent_reordered: 'Playlist seřazen přes agentní API', added: 'Skladba přidána do playlistu', auto_added: 'Schválená skladba automaticky přidána do playlistu', removed: 'Skladba odebrána z playlistu', reordered: 'Pořadí playlistu změněno' },
  playback: { reported: 'Přehrávač nahlásil spuštění skladby' },
}
function isPage(value: unknown): value is Page {
  if (!value || typeof value !== 'object' || !('events' in value) || !Array.isArray(value.events) || value.events.length > 30 || !('next_cursor' in value) || !(value.next_cursor === null || typeof value.next_cursor === 'string')) return false
  return value.events.every((event: unknown) => {
    if (!event || typeof event !== 'object') return false
    const row = event as Event
    return typeof row.id === 'string' && typeof row.at === 'string' && Number.isFinite(Date.parse(row.at)) &&
      Object.hasOwn(actions, row.kind) && typeof row.action === 'string' && (row.title === null || typeof row.title === 'string') &&
      (row.subject_id === null || typeof row.subject_id === 'string') && (row.sequence === null || typeof row.sequence === 'number')
  })
}

export type ActivityDestination = 'sources' | 'prompts' | 'music' | 'playlist'
function articleTarget(event: Event): string | undefined {
  return event.kind === 'article' && event.subject_id && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(event.subject_id) ? event.subject_id : undefined
}
function destination(kind: Event['kind']): { page: ActivityDestination; label: string } {
  if (kind === 'article' || kind === 'feed_conflict' || kind === 'feed_assignment') return { page: 'sources', label: 'Otevřít zprávy' }
  if (kind === 'lyric') return { page: 'prompts', label: 'Otevřít texty' }
  if (kind === 'music_job' || kind === 'music_review') return { page: 'music', label: 'Otevřít generování a skladby' }
  return { page: 'playlist', label: 'Otevřít playlist' }
}

export function ActivityPanel({ onOpen }: { onOpen?: (page: ActivityDestination, articleId?: string) => void } = {}) {
  const contentId = useId()
  const [open, setOpen] = useState(false)
  const [category, setCategory] = useState<Category>('all')
  const [events, setEvents] = useState<Event[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [changed, setChanged] = useState(false)
  const [monitorError, setMonitorError] = useState(false)
  const refreshRef = useRef<HTMLButtonElement>(null)
  const request = useRef<AbortController | null>(null)
  const sequence = useRef(0)
  const loadedCategory = useRef<Category | null>(null)
  const load = useCallback(async (next: string | null, append: boolean) => {
    request.current?.abort()
    const controller = new AbortController(); request.current = controller
    const serial = ++sequence.current
    setLoading(true); setError('')
    if (!append && loadedCategory.current !== category) { setEvents([]); setCursor(null) }
    try {
      const params = new URLSearchParams({ category, limit: '30' })
      if (next) params.set('cursor', next)
      const response = await apiRequest(`/api/v1/activity?${params}`, { signal: controller.signal, cache: 'no-store' })
      const data: unknown = await response.json()
      if (!isPage(data)) throw new Error('Odpověď serveru není platná.')
      if (!controller.signal.aborted && serial === sequence.current) {
        setEvents(previous => append ? [...previous, ...data.events] : data.events)
        loadedCategory.current = category
        if (!append) { setChanged(false); setMonitorError(false) }
        setCursor(data.next_cursor)
      }
    } catch (err) {
      if (!controller.signal.aborted && serial === sequence.current) setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Historii nelze načíst.')
    } finally { if (!controller.signal.aborted && serial === sequence.current) { setLoading(false); request.current = null } }
  }, [category])
  useEffect(() => {
    if (open) void load(null, false)
    return () => { sequence.current++; request.current?.abort(); request.current = null }
  }, [open, load])
  const shownEvents = loadedCategory.current === category ? events : []
  useEffect(() => {
    if (!open || loadedCategory.current !== category || loading) return
    const controller = new AbortController()
    let timer: number | undefined
    const baseline = events[0] ? `${events[0].kind}:${events[0].id}:${events[0].at}` : ''
    async function check() {
      if (document.hidden) { timer = window.setTimeout(check, 15000); return }
      try {
        const params = new URLSearchParams({ category, limit: '1' })
        const response = await apiRequest(`/api/v1/activity?${params}`, { cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]) })
        const data: unknown = await response.json()
        if (!isPage(data)) throw new Error('Neplatná odpověď')
        if (!controller.signal.aborted) {
          const first = data.events[0]
          const latest = first ? `${first.kind}:${first.id}:${first.at}` : ''
          if (latest !== baseline) setChanged(true)
          setMonitorError(false)
        }
      } catch { if (!controller.signal.aborted) setMonitorError(true) }
      finally { if (!controller.signal.aborted) timer = window.setTimeout(check, 15000) }
    }
    timer = window.setTimeout(check, 15000)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [open, category, events, loading])
  return <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><History size={20} aria-hidden /><h2>Historie práce</h2></div><button type="button" className="subtle-button enabled-button" aria-expanded={open} aria-controls={open ? contentId : undefined} aria-label={open ? 'Skrýt historii práce' : 'Zobrazit historii práce'} onClick={() => setOpen(value => !value)}>{open ? 'Skrýt' : 'Zobrazit'}</button></div>
    {open && <div id={contentId} className="article-content"><p>Historie není úplný bezpečnostní audit a nepotvrzuje slyšitelný zvuk ani vysílání.</p><details><summary>Co historie obsahuje</summary><p>Uložená rozhodnutí o zprávách včetně sporných podob, rozhodnutí o skladbách, verze textů, události hudebních úloh, změny playlistu a spuštění nahlášená místním přehrávačem. Hlášení nemusí zachytit každé spuštění. U změn playlistu provedených přes agentní API se původ zaznamenává až od této verze. Aplikace nezaznamenává identity uživatelů ani všechny přístupy a změny nastavení. Přihlášení sdíleným heslem má samostatnou historii v části Přihlášení. Údaje vycházejí z místní databáze a mohou obsahovat názvy zpráv a textů.</p></details>
      <label htmlFor="activity-category">Zobrazit</label> <select id="activity-category" value={category} onChange={event => setCategory(event.target.value as Category)}><option value="all">Všechny události</option><option value="article">Rozhodnutí o zprávách</option><option value="lyric">Texty</option><option value="music">Generování a schvalování skladeb</option><option value="playlist">Playlist</option></select>{' '}
      <button ref={refreshRef} type="button" className="subtle-button enabled-button activity-history-refresh" aria-disabled={loading} onClick={() => { if (!loading) void load(null, false) }}>Obnovit historii</button>
      <div className="activity-update" role="status">{loading && <span>{shownEvents.length ? 'Aktualizuji historii; zobrazené události mohou být zastaralé.' : 'Načítání historie…'}</span>}{error && <span role="alert" className="error-message">{error}{shownEvents.length > 0 && ' Zobrazeny jsou poslední známé události.'}</span>}{!loading && !error && changed && <>Poslední událost se změnila; zobrazené údaje mohou být starší. <button type="button" className="subtle-button enabled-button" onClick={() => { refreshRef.current?.focus({ preventScroll: true }); void load(null, false) }}>Načíst změny</button></>}{!loading && !error && monitorError && <span> Aktuálnost historie nelze ověřit.</span>}</div>
      {!loading && !error && !shownEvents.length ? <p>Zatím nejsou zaznamenány žádné události v této kategorii.</p> : <ol className="article-list">{shownEvents.map(event => <li key={`${event.kind}:${event.id}`}><strong>{actions[event.kind][event.action] ?? 'Další uložená událost'}</strong>{event.title && <> · {event.title}</>}<br /><time dateTime={event.at}>{new Date(event.at).toLocaleString('cs-CZ')}</time>{event.sequence !== null && <> · pořadí {event.sequence}</>}{event.subject_id && <> · ID {event.subject_id.slice(0, 8)}</>}{event.kind === 'article' && event.title === null && <> · původní znění není známo</>}{onOpen && <div><button type="button" className="subtle-button enabled-button" aria-label={`${articleTarget(event) ? "Otevřít konkrétní zprávu" : destination(event.kind).label}: ${actions[event.kind][event.action] ?? 'uložená událost'}${event.title ? ` · ${event.title}` : ''}`} onClick={() => onOpen(destination(event.kind).page, articleTarget(event))}>{articleTarget(event) ? "Otevřít konkrétní zprávu" : destination(event.kind).label}</button></div>}</li>)}</ol>}
      {cursor && loadedCategory.current === category && <button type="button" className="subtle-button enabled-button" disabled={loading || !!error} onClick={() => void load(cursor, true)}>Načíst starší události</button>}
    </div>}
  </section>
}
