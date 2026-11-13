import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { apiRequest } from './api'
import { HistoryPager } from './HistoryPager'
import { duplicateName } from './duplicateName'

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

export function MusicStyles({ onUse, onDirtyChange }: { onUse: (style: MusicStyle) => void; onDirtyChange: (dirty: boolean) => void }) {
  const [items, setItems] = useState<MusicStyle[]>([])
  const [selected, setSelected] = useState<MusicStyle | null>(null)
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
  const baseline = selected ? { name: selected.name, description: selected.description, instruction: selected.instruction, enabled: selected.enabled } : empty
  const dirty = Object.keys(empty).some(key => draft[key as keyof Draft] !== baseline[key as keyof Draft])
  useEffect(() => { onDirtyChange(dirty || busy || uncertain) }, [dirty, busy, uncertain, onDirtyChange])
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])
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
      choose(data); setNotice('Styl byl uložen.'); await load()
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
      choose(data); setNotice('Kopie stylu byla vytvořena.'); await load()
    } catch { setUncertain(true); setError(`Výsledek kopírování není známý. Obnovte knihovnu a zkontrolujte identifikátor ${identifier}.`) }
    finally { setBusy(false) }
  }
  return <section className="panel articles-panel" aria-labelledby="music-styles-title"><div className="panel-heading"><h2 id="music-styles-title">Knihovna hudebních stylů</h2><button type="button" disabled={busy} onClick={() => void load()}>Obnovit knihovnu</button></div><div className="article-content">
    <p>Styl obsahuje zadání pro hudební engine. Každá uložená změna vytváří novou verzi; starší úlohy si uchovávají své zadání.</p>
    {error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}
    <form className="feed-form" onSubmit={event => { event.preventDefault(); if (busy || dirty || loading) return; setPage(0); const next=queryInput.trim(); if (next===query && page===0) void load(); else setQuery(next) }}>
      <label htmlFor="music-style-search">Hledat styl podle názvu</label><input id="music-style-search" maxLength={160} value={queryInput} disabled={busy || dirty || loading} onChange={event => setQueryInput(event.target.value)} />
      <label htmlFor="music-style-enabled">Stav stylu</label><select id="music-style-enabled" value={enabled} disabled={busy || dirty || loading} onChange={event => { setPage(0); setEnabled(event.target.value as typeof enabled) }}><option value="all">Všechny styly</option><option value="active">Aktivní</option><option value="paused">Pozastavené</option></select>
      <button type="submit" disabled={busy || dirty || loading}>Hledat styly</button><p>Hledání rozlišuje diakritiku. Vybraný styl zůstává zachován i mimo stránku nebo filtr; jeho aktuálnost se znovu ověří při zařazení generování.</p>
    </form>
    <label htmlFor="music-style-library">Vybrat styl k úpravě</label><select id="music-style-library" value={selected?.style_id ?? ''} disabled={busy || uncertain || dirty || loading} onChange={event => choose(items.find(item => item.style_id === event.target.value) ?? (selected?.style_id === event.target.value ? selected : null))}><option value="">Nový styl</option>{selected && !items.some(item => item.style_id === selected.style_id && item.id === selected.id) && <option value={selected.style_id}>{selected.name} · vybraná verze {selected.sequence} (mimo filtr nebo stránku, případně zastaralá)</option>}{items.filter(item => !selected || item.style_id !== selected.style_id || item.id === selected.id).map(item => <option key={item.style_id} value={item.style_id}>{item.name} · verze {item.sequence}{item.enabled ? '' : ' · pozastaven'}</option>)}</select>
    {!loading && !uncertain && !items.length && <p role="status">Na této stránce není žádný styl odpovídající filtru.</p>}
    <div className="feed-actions"><button type="button" disabled={busy || dirty || loading || page === 0} onClick={() => setPage(value => value-1)}>Předchozí styly</button><span>Strana {page+1}</span><button type="button" disabled={busy || dirty || loading || uncertain || !more || page >= 2000} onClick={() => setPage(value => value+1)}>Další styly</button></div><p>Pořadí stránek se při souběžné změně knihovny může změnit.</p>
    {selected && items.some(item => item.style_id === selected.style_id && item.id !== selected.id) && <p role="status">Tento styl má novější uloženou verzi. Zobrazený formulář zachovává původní výběr. <button type="button" disabled={busy || dirty || loading} onClick={() => choose(items.find(item => item.style_id === selected.style_id) ?? selected)}>Načíst aktuální verzi stylu</button></p>}
    {dirty && <p>Pro výběr jiného stylu nejprve uložte změny nebo je zahoďte. <button type="button" disabled={busy} onClick={() => choose(selected)}>Zahodit rozepsané změny</button></p>}
    <form className="feed-form" onSubmit={event => void save(event)}><fieldset className="editor-fields" disabled={busy}><label htmlFor="style-name">Název</label><input id="style-name" value={draft.name} required maxLength={160} onChange={event => setDraft({ ...draft, name: event.target.value })} />
      <label htmlFor="style-description">Popis</label><textarea id="style-description" value={draft.description} maxLength={1000} onChange={event => setDraft({ ...draft, description: event.target.value })} />
      <label htmlFor="style-instruction">Zadání pro engine</label><textarea id="style-instruction" value={draft.instruction} required maxLength={500} onChange={event => setDraft({ ...draft, instruction: event.target.value })} />
      <label><input type="checkbox" checked={draft.enabled} onChange={event => setDraft({ ...draft, enabled: event.target.checked })} /> Styl je aktivní</label>
      <div className="feed-actions"><button type="submit" disabled={busy || uncertain}>Uložit styl</button><button type="button" disabled={busy || uncertain || !selected || dirty} onClick={() => void duplicate()}>Duplikovat uloženou verzi</button><button type="button" disabled={busy || uncertain || !selected?.enabled} onClick={() => selected && onUse(selected)}>Použít uloženou verzi v úloze</button><button ref={historyToggle} type="button" aria-expanded={historyOpen} disabled={!selected || busy} onClick={() => { setHistoryOpen(value => !value); setHistoryPage(0) }}>{historyOpen ? 'Skrýt historii' : 'Historie stylu'}</button></div>
      <p>Použití a duplikace vycházejí z uložené verze, nikoli z rozepsaného formuláře. Zadání úlohy lze následně upravit.</p></fieldset>
    </form>
    {historyOpen && <div className="article-history"><h3>Historie stylu</h3>{historyError ? <p role="alert" className="error-message">{historyError} <button type="button" onClick={() => {historyToggle.current?.focus(); setHistoryAttempt(value => value + 1)}}>Zkusit historii stylu znovu</button></p> : !history ? <p role="status">Načítání historie…</p> : <ol>{history.map(item => <li key={item.id}><strong>Verze {item.sequence} · {item.name}</strong> · {new Date(item.created_at).toLocaleString('cs-CZ')} · {item.enabled ? 'aktivní' : 'pozastavený'}<p>{item.description}</p><p>{item.instruction}</p></li>)}</ol>}
      <HistoryPager page={historyPage} more={historyMore} ready={history !== null && !historyError} label={`Stránky historie stylu ${selected?.name ?? ''}`} newer="Novější verze" older="Starší verze" onPage={setHistoryPage} /><p>Pořadí stránek se při souběžné změně může posunout.</p></div>}
  </div></section>
}
