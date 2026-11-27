import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { apiRequest } from './api'
import { CatalogDeleteButton } from './CatalogDeleteButton'
import { HistoryPager } from './HistoryPager'
import { duplicateName } from './duplicateName'
import { ChevronRight, Plus } from 'lucide-react'

export type MusicStyle = { id: string; style_id: string; sequence: number; name: string; description: string; instruction: string; enabled: boolean; created_at: string }
type Draft = Pick<MusicStyle, 'name' | 'description' | 'instruction' | 'enabled'>
const empty: Draft = { name: '', description: '', instruction: '', enabled: true }
const valid = (value: unknown): value is MusicStyle => {
  if (!value || typeof value !== 'object') return false
  const x = value as MusicStyle
  const id = (s: unknown) => typeof s === 'string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(s)
  return id(x.id) && id(x.style_id) && Number.isSafeInteger(x.sequence) && x.sequence > 0 &&
    typeof x.name === 'string' && typeof x.description === 'string' && typeof x.instruction === 'string' &&
    typeof x.enabled === 'boolean' && typeof x.created_at === 'string' && Number.isFinite(Date.parse(x.created_at))
}

export function MusicStyles({ onUse, onDirtyChange, onChanged, idSuffix = '' }: {
  onUse?: (style: MusicStyle) => void
  onDirtyChange?: (dirty: boolean) => void
  onChanged?: () => void
  idSuffix?: string
}) {
  const [items, setItems] = useState<MusicStyle[]>([])
  const [selected, setSelected] = useState<MusicStyle | null>(null)
  const [detailOpen, setDetailOpen] = useState(false)
  const [draft, setDraft] = useState<Draft>(empty)
  const [busy, setBusy] = useState(false)
  const [uncertain, setUncertain] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [more, setMore] = useState(false)
  const [page, setPage] = useState(0)
  const [queryInput, setQueryInput] = useState('')
  const [query, setQuery] = useState('')
  const [enabled, setEnabled] = useState<'all'|'active'|'paused'>('all')
  const [loading, setLoading] = useState(false)
  const loadSerial = useRef(0)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyPage, setHistoryPage] = useState(0)
  const [history, setHistory] = useState<MusicStyle[] | null>(null)
  const [historyMore, setHistoryMore] = useState(false)
  const [historyError, setHistoryError] = useState('')
  const [historyAttempt, setHistoryAttempt] = useState(0)
  const historyToggle = useRef<HTMLButtonElement>(null)
  const nameInput = useRef<HTMLInputElement>(null)
  const listHeading = useRef<HTMLHeadingElement>(null)
  const baseline = selected ? { name: selected.name, description: selected.description, instruction: selected.instruction, enabled: selected.enabled } : empty
  const dirty = Object.keys(empty).some(key => draft[key as keyof Draft] !== baseline[key as keyof Draft])
  useEffect(() => { onDirtyChange?.(dirty || busy || uncertain) }, [dirty, busy, uncertain, onDirtyChange])
  useEffect(() => () => onDirtyChange?.(false), [onDirtyChange])
  useEffect(() => {
    if (!(dirty || busy || uncertain)) return
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [dirty, busy, uncertain])
  const load = useCallback(async () => {
    const serial = ++loadSerial.current; setLoading(true)
    try {
      const params = new URLSearchParams({limit:'51',offset:String(page*50),q:query})
      if (enabled !== 'all') params.set('enabled',String(enabled === 'active'))
      const data: unknown = await (await apiRequest(`/api/v1/music/styles?${params}`, { cache: 'no-store', signal: AbortSignal.timeout(10000) })).json()
      if (!Array.isArray(data) || data.length > 51 || !data.every(valid)) throw new Error('Seznam stylů nelze ověřit.')
      if (serial !== loadSerial.current) return
      setItems(data.slice(0,50)); setMore(data.length > 50); setUncertain(false); setError('')
    } catch { if (serial === loadSerial.current) { setError('Knihovnu stylů se nepodařilo načíst. Zkuste ji obnovit.'); setUncertain(true) } }
    finally { if (serial === loadSerial.current) setLoading(false) }
  }, [page,query,enabled])
  useEffect(() => { void load(); return () => { loadSerial.current++ } }, [load])
  useEffect(() => {
    if (!historyOpen || !selected) return
    const controller = new AbortController(); setHistory(null); setHistoryError('')
    void apiRequest(`/api/v1/music/styles/${selected.style_id}/revisions?limit=21&offset=${historyPage * 20}`, {cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(10000)])}).then(response => response.json()).then((data:unknown) => {
      if (!Array.isArray(data) || data.length > 21 || !data.every(item => valid(item) && item.style_id === selected.style_id)) throw new Error()
      if (!controller.signal.aborted) { setHistory(data.slice(0,20)); setHistoryMore(data.length > 20) }
    }).catch(() => { if (!controller.signal.aborted) setHistoryError('Historii stylu se nepodařilo načíst.') })
    return () => controller.abort()
  }, [historyOpen, historyPage, selected?.style_id, historyAttempt])
  function choose(item: MusicStyle | null) {
    setSelected(item); setDraft(item ? { name: item.name, description: item.description, instruction: item.instruction, enabled: item.enabled } : empty)
    setNotice(''); setError(''); setHistoryOpen(false); setHistoryPage(0); setHistory(null)
  }
  function openDetail(item: MusicStyle | null) {
    choose(item)
    setDetailOpen(true)
    requestAnimationFrame(() => nameInput.current?.focus())
  }
  function backToList() {
    setDetailOpen(false)
    requestAnimationFrame(() => listHeading.current?.focus())
  }
  async function save(event: FormEvent) {
    event.preventDefault()
    if (busy || uncertain) return
    if (!selected && !globalThis.crypto?.randomUUID) { setError('Prohlížeč nedokáže vytvořit identifikátor stylu.'); return }
    const identifier = selected?.style_id ?? crypto.randomUUID()
    const expected = { ...draft, name:draft.name.trim(), description:draft.description.trim(), instruction:draft.instruction.trim() }
    const changed = selected !== null && (expected.name !== selected.name || expected.description !== selected.description || expected.instruction !== selected.instruction || expected.enabled !== selected.enabled)
    setBusy(true); setError(''); setNotice('')
    try {
      const payload = selected ? { ...draft, expected_revision_id: selected.id } : { ...draft, id: identifier }
      const data: unknown = await (await apiRequest(selected ? `/api/v1/music/styles/${identifier}` : '/api/v1/music/styles', {
        method: selected ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload), signal: AbortSignal.timeout(10000),
      })).json()
      if (!valid(data) || data.style_id !== identifier || data.name !== expected.name ||
          data.description !== expected.description || data.instruction !== expected.instruction || data.enabled !== expected.enabled ||
          (selected ? (changed ? data.sequence !== selected.sequence + 1 || data.id === selected.id : data.sequence !== selected.sequence || data.id !== selected.id || data.created_at !== selected.created_at) : data.sequence !== 1))
        throw new Error('Výsledek nelze ověřit.')
      choose(data); setNotice('Styl byl uložen.'); onChanged?.(); await load()
    } catch {
      setUncertain(true); setError(`Výsledek změny nelze ověřit. Obnovte knihovnu a zkontrolujte styl ${identifier} před dalším pokusem.`)
    } finally { setBusy(false) }
  }
  async function duplicate() {
    if (!selected || busy || uncertain || !globalThis.crypto?.randomUUID) return
    const identifier = crypto.randomUUID(), name = duplicateName(selected.name); setBusy(true); setError(''); setNotice('')
    try {
      const data: unknown = await (await apiRequest(`/api/v1/music/styles/${selected.style_id}/duplicate`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify({ id: identifier, name, expected_revision_id: selected.id }),
      })).json()
      if (!valid(data) || data.style_id !== identifier || data.sequence !== 1 || data.name !== name ||
          data.description !== selected.description || data.instruction !== selected.instruction || !data.enabled) throw new Error('Výsledek nelze ověřit.')
      choose(data); setNotice('Kopie stylu byla vytvořena.'); onChanged?.(); await load()
    } catch { setUncertain(true); setError(`Výsledek kopírování není známý. Obnovte knihovnu a zkontrolujte identifikátor ${identifier}.`) }
    finally { setBusy(false) }
  }
  async function remove() {
    if (!selected || busy || dirty || uncertain || loading) return
    setBusy(true); setError(''); setNotice('')
    try {
      const response = await apiRequest(`/api/v1/music/styles/${encodeURIComponent(selected.style_id)}`, {
        method: 'DELETE', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify({ expected_revision_id: selected.id }),
      })
      if (response.status !== 204) throw new Error('Smazání se nepodařilo ověřit.')
      choose(null); backToList(); setNotice('Styl byl smazán.')
      setItems(previous => previous.filter(item => item.style_id !== selected.style_id))
      onChanged?.()
      if (page > 0 && items.length === 1) setPage(value => value - 1)
      else await load()
    } catch (reason) {
      setError(reason instanceof TypeError || reason instanceof DOMException
        ? 'Výsledek smazání není známý. Obnovte seznam stylů.'
        : reason instanceof Error ? reason.message : 'Styl se nepodařilo smazat.')
    } finally { setBusy(false) }
  }
  return <section className="panel catalog-editor" aria-labelledby={`music-styles-title${idSuffix}`}>
    <div className="panel-heading catalog-heading">
      <h2 id={`music-styles-title${idSuffix}`} ref={listHeading} tabIndex={-1}>{detailOpen ? selected?.name ?? 'Nový styl' : 'Hudební styly'}</h2>
      <button className="song-link" type="button" disabled={busy || loading} onClick={() => void load()}>Obnovit</button>
    </div>
    <div className="article-content">
    {error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}
    {!detailOpen && <>
      <div className="catalog-toolbar">
        <button className="song-primary" type="button" disabled={busy || uncertain || loading} onClick={() => openDetail(null)}><Plus size={18} aria-hidden /> Nový styl</button>
      </div>
    <form className="catalog-search" onSubmit={event => { event.preventDefault(); if (busy || dirty || loading) return; setPage(0); const next=queryInput.trim(); if (next===query && page===0) void load(); else setQuery(next) }}>
      <label htmlFor={`music-style-search${idSuffix}`}>Hledat styl podle názvu</label><input id={`music-style-search${idSuffix}`} maxLength={160} value={queryInput} disabled={busy || dirty || loading} onChange={event => setQueryInput(event.target.value)} />
      <label htmlFor={`music-style-enabled${idSuffix}`}>Stav stylu</label><select id={`music-style-enabled${idSuffix}`} value={enabled} disabled={busy || dirty || loading} onChange={event => { setPage(0); setEnabled(event.target.value as typeof enabled) }}><option value="all">Všechny styly</option><option value="active">Aktivní</option><option value="paused">Pozastavené</option></select>
      <button type="submit" disabled={busy || dirty || loading}>Hledat styly</button>
    </form>
      {loading && <p role="status">Načítám styly…</p>}
      {!loading && !uncertain && !items.length && <p role="status">Žádný styl neodpovídá filtru.</p>}
      <ul className="catalog-list">
        {items.map(item => <li key={item.style_id}>
          <button type="button" className="catalog-entry" disabled={busy || uncertain || loading} onClick={() => openDetail(item)}>
            <span><strong>{item.name}</strong><small>{item.description || item.instruction}{!item.enabled ? ' · Pozastaveno' : ''}</small></span>
            <ChevronRight size={19} aria-hidden />
          </button>
        </li>)}
      </ul>
      {(page > 0 || more) && <div className="feed-actions"><button type="button" disabled={busy || dirty || loading || page === 0} onClick={() => setPage(value => value-1)}>Předchozí styly</button><span>Strana {page+1}</span><button type="button" disabled={busy || dirty || loading || uncertain || !more || page >= 2000} onClick={() => setPage(value => value+1)}>Další styly</button></div>}
    </>}
    {detailOpen && <>
      <button className="song-link" type="button" disabled={dirty || busy} onClick={backToList}>← Zpět na styly</button>
    {selected && items.some(item => item.style_id === selected.style_id && item.id !== selected.id) && <p role="status">Tento styl má novější uloženou verzi. Zobrazený formulář zachovává původní výběr. <button type="button" disabled={busy || dirty || loading} onClick={() => choose(items.find(item => item.style_id === selected.style_id) ?? selected)}>Načíst aktuální verzi stylu</button></p>}
    {dirty && <p>Pro výběr jiného stylu nejprve uložte změny nebo je zahoďte. <button type="button" disabled={busy} onClick={() => { choose(selected); nameInput.current?.focus() }}>Zahodit rozepsané změny</button></p>}
    <form className="feed-form catalog-form" onSubmit={event => void save(event)}><fieldset className="editor-fields" disabled={busy}><label htmlFor={`style-name${idSuffix}`}>Název</label><input ref={nameInput} id={`style-name${idSuffix}`} value={draft.name} required maxLength={160} onChange={event => setDraft({ ...draft, name: event.target.value })} />
      <label htmlFor={`style-description${idSuffix}`}>Popis</label><textarea id={`style-description${idSuffix}`} value={draft.description} maxLength={1000} onChange={event => setDraft({ ...draft, description: event.target.value })} />
      <label htmlFor={`style-instruction${idSuffix}`}>Zadání pro engine</label><textarea id={`style-instruction${idSuffix}`} value={draft.instruction} required maxLength={500} onChange={event => setDraft({ ...draft, instruction: event.target.value })} />
      <label><input type="checkbox" checked={draft.enabled} onChange={event => setDraft({ ...draft, enabled: event.target.checked })} /> Styl je aktivní</label>
      <div className="catalog-editor-actions">
        <button type="submit" className="song-primary catalog-save" disabled={busy || uncertain}>Uložit styl</button>
        {selected && <CatalogDeleteButton label="Smazat styl" name={selected.name} disabled={busy || dirty || uncertain || loading} onConfirm={() => void remove()} />}
      </div>
      {selected && <details className="song-details" open={historyOpen ? true : undefined}>
        <summary>Další akce</summary>
      <div className="feed-actions"><button type="button" disabled={busy || uncertain || !selected || dirty} onClick={() => void duplicate()}>Duplikovat uloženou verzi</button>{onUse && <button type="button" disabled={busy || uncertain || !selected?.enabled} onClick={() => selected && onUse(selected)}>Použít uloženou verzi v úloze</button>}<button ref={historyToggle} type="button" aria-expanded={historyOpen} disabled={!selected || busy} onClick={() => { setHistoryOpen(value => !value); setHistoryPage(0) }}>{historyOpen ? 'Skrýt historii' : 'Historie stylu'}</button></div>
      </details>}

      {onUse && <p>Použití a duplikace vycházejí z uložené verze, nikoli z rozepsaného formuláře. Zadání úlohy lze následně upravit.</p>}</fieldset>
    </form>
    {historyOpen && <div className="article-history"><h3>Historie stylu</h3>{historyError ? <p role="alert" className="error-message">{historyError} <button type="button" onClick={() => {historyToggle.current?.focus(); setHistoryAttempt(value => value + 1)}}>Zkusit historii stylu znovu</button></p> : !history ? <p role="status">Načítání historie…</p> : <ol>{history.map(item => <li key={item.id}><strong>Verze {item.sequence} · {item.name}</strong> · {new Date(item.created_at).toLocaleString('cs-CZ')} · {item.enabled ? 'aktivní' : 'pozastavený'}<p>{item.description}</p><p>{item.instruction}</p></li>)}</ol>}
      <HistoryPager page={historyPage} more={historyMore} ready={history !== null && !historyError} label={`Stránky historie stylu ${selected?.name ?? ''}`} newer="Novější verze" older="Starší verze" onPage={setHistoryPage} /><p>Pořadí stránek se při souběžné změně může posunout.</p></div>}
    </>}
  </div></section>
}
