import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ListMusic } from 'lucide-react'
import { apiRequest } from './api'
import { PlaybackControls, type PlaylistPlayer } from './PlaylistPlayback'

type Track = { id: string; title: string; source_title: string; duration_seconds: number; created_at: string; status: 'draft' | 'approved' | 'rejected'; file_present: boolean; source_current: boolean; lyric_current: boolean }
type Entry = { id: string; artifact_id: string; title: string; source_title: string; article_title: string; duration_seconds: number; approved: boolean; file_present: boolean; source_current: boolean; lyric_current: boolean }
type Playlist = { revision: number; entries: Entry[] }

const canonicalId = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(value)
const tracksCount = (count: number) => `${count} ${count === 1 ? 'skladba' : count >= 2 && count <= 4 ? 'skladby' : 'skladeb'}`
const tracksCountObject = (count: number) => count === 1 ? '1 skladbu' : tracksCount(count)
function durationLabel(seconds: number): string {
  const rounded = Math.round(seconds)
  if (!Number.isSafeInteger(rounded)) return 'nelze určit'
  const hours = Math.floor(rounded / 3600), minutes = Math.floor(rounded % 3600 / 60), rest = rounded % 60
  return hours ? `${hours} h ${minutes} min ${rest} s` : `${minutes} min ${rest} s`
}
function isPlaylist(value: unknown): value is Playlist {
  if (!value || typeof value !== 'object') return false
  const row = value as Playlist
  if (!Number.isSafeInteger(row.revision) || row.revision < 0 || !Array.isArray(row.entries) || row.entries.length > 1000) return false
  const ids = new Set<string>(), artifacts = new Set<string>()
  for (const entry of row.entries) {
    if (!entry || !canonicalId(entry.id) || !canonicalId(entry.artifact_id) || ids.has(entry.id) || artifacts.has(entry.artifact_id) ||
        typeof entry.title !== 'string' || typeof entry.source_title !== 'string' || typeof entry.article_title !== 'string' ||
        typeof entry.duration_seconds !== 'number' || !Number.isFinite(entry.duration_seconds) || entry.duration_seconds < 0 ||
        ![entry.approved, entry.file_present, entry.source_current, entry.lyric_current].every(value => typeof value === 'boolean')) return false
    ids.add(entry.id); artifacts.add(entry.artifact_id)
  }
  return true
}
function isTrackPage(value: unknown): value is Track[] {
  if (!Array.isArray(value) || value.length > 101) return false
  const ids = new Set<string>()
  return value.every((item: unknown) => {
    if (!item || typeof item !== 'object') return false
    const track = item as Track
    if (!canonicalId(track.id) || ids.has(track.id) || typeof track.title !== 'string' || typeof track.source_title !== 'string' ||
        typeof track.duration_seconds !== 'number' || !Number.isFinite(track.duration_seconds) || track.duration_seconds < 0 ||
        typeof track.created_at !== 'string' || !Number.isFinite(Date.parse(track.created_at)) ||
        !['draft', 'approved', 'rejected'].includes(track.status) ||
        ![track.file_present, track.source_current, track.lyric_current].every(value => typeof value === 'boolean')) return false
    ids.add(track.id)
    return true
  })
}
function matchesChange(previous: Playlist, updated: Playlist, path: string, payload: object): boolean {
  if (updated.revision !== previous.revision + 1) return false
  const oldIds = previous.entries.map(entry => entry.id), newIds = updated.entries.map(entry => entry.id)
  const data = payload as Record<string, unknown>
  const oldArtifacts = new Map(previous.entries.map(entry => [entry.id, entry.artifact_id]))
  if (updated.entries.some(entry => oldArtifacts.has(entry.id) && oldArtifacts.get(entry.id) !== entry.artifact_id)) return false
  if (path === '/api/v1/playlist/entries') return canonicalId(data.artifact_id) && updated.entries.length === previous.entries.length + 1 &&
    oldIds.every((id, index) => newIds[index] === id) && updated.entries.at(-1)?.artifact_id === data.artifact_id
  const match = /^\/api\/v1\/playlist\/entries\/([^/]+)\/remove$/.exec(path)
  if (match) return canonicalId(match[1]) && oldIds.includes(match[1]) && JSON.stringify(newIds) === JSON.stringify(oldIds.filter(id => id !== match[1]))
  if (path === '/api/v1/playlist/order') return Array.isArray(data.entry_ids) && JSON.stringify(newIds) === JSON.stringify(data.entry_ids)
  return false
}

export function PlaylistPanel({ player }: { player: PlaylistPlayer }) {
  const [playlist, setPlaylist] = useState<Playlist | null>(null)
  const [tracks, setTracks] = useState<Track[]>([])
  const [selected, setSelected] = useState('')
  const [tracksPage, setTracksPage] = useState(0)
  const [trackQuery, setTrackQuery] = useState('')
  const [appliedQuery, setAppliedQuery] = useState('')
  const [hasMoreTracks, setHasMoreTracks] = useState(false)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [tracksError, setTracksError] = useState('')
  const [notice, setNotice] = useState('')
  const [refreshError, setRefreshError] = useState(false)
  const sequence = useRef(0)
  const inFlight = useRef(false)
  const playlistRef = useRef(playlist)
  const loadingRef = useRef(loading)
  playlistRef.current = playlist
  loadingRef.current = loading
  const load = useCallback(async (signal?: AbortSignal) => {
    const request = ++sequence.current
    setLoading(true)
    try {
      const requestSignal = signal ? AbortSignal.any([signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000)
      const query = new URLSearchParams({ limit: '101', offset: String(tracksPage * 100), playlist_eligible: 'true' })
      if (appliedQuery) query.set('q', appliedQuery)
      const [list, library] = await Promise.allSettled([
        apiRequest('/api/v1/playlist', { signal: requestSignal, cache: 'no-store' }).then(response => response.json()),
        apiRequest(`/api/v1/tracks?${query}`, { signal: requestSignal, cache: 'no-store' }).then(response => response.json()),
      ])
      if (signal?.aborted || request !== sequence.current) return
      if (list.status === 'rejected') throw list.reason
      const data: unknown = list.value
      if (!isPlaylist(data)) throw new Error('Odpověď playlistu není platná.')
      setPlaylist(data); setError(''); setRefreshError(false)
      if (library.status === 'fulfilled' && isTrackPage(library.value)) {
        const page: Track[] = library.value.slice(0, 100)
        const included = new Set(data.entries.map(item => item.artifact_id))
        setSelected(previous => page.some(item => item.id === previous && item.status === 'approved' && item.file_present && item.source_current && item.lyric_current && !included.has(item.id)) ? previous : '')
        setTracks(page); setHasMoreTracks(library.value.length > 100); setTracksError('')
      } else {
        setTracks([]); setHasMoreTracks(false); setSelected('')
        setTracksError('Nabídku skladeb se nepodařilo načíst. Existující playlist můžete upravovat; nabídku zkuste obnovit.')
      }
    } catch (err) {
      if (!signal?.aborted && request === sequence.current) {
        setPlaylist(null); setTracks([]); setSelected(''); setHasMoreTracks(false); setTracksError('')
        setError(err instanceof DOMException && err.name === 'TimeoutError' ? 'Načítání trvalo příliš dlouho. Zkuste playlist obnovit.' : err instanceof TypeError ? 'Backend není dostupný.' : err instanceof SyntaxError ? 'Odpověď aplikace není platná. Zkuste playlist obnovit.' : err instanceof Error ? err.message : 'Playlist nelze načíst.')
      }
    }
    finally { if (!signal?.aborted && request === sequence.current) setLoading(false) }
  }, [tracksPage, appliedQuery])
  useEffect(() => { const controller = new AbortController(); void load(controller.signal); return () => controller.abort() }, [load])

  useEffect(() => {
    const controller = new AbortController()
    let checking = false
    async function checkPlaylist() {
      if (checking || inFlight.current || loadingRef.current || !playlistRef.current || document.hidden) return
      checking = true
      const request = sequence.current
      try {
        const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])
        const query = new URLSearchParams({ limit:'101', offset:String(tracksPage * 100), playlist_eligible:'true' })
        if (appliedQuery) query.set('q', appliedQuery)
        const [list, library] = await Promise.allSettled([
          apiRequest('/api/v1/playlist', { signal, cache:'no-store' }).then(response => response.json()),
          apiRequest(`/api/v1/tracks?${query}`, { signal, cache:'no-store' }).then(response => response.json()),
        ])
        if (list.status === 'rejected') throw list.reason
        const data: unknown = list.value
        if (!isPlaylist(data)) throw new Error('Invalid playlist')
        if (controller.signal.aborted || request !== sequence.current || inFlight.current || !playlistRef.current) return
        if (data.revision < playlistRef.current.revision) { setRefreshError(true); return }
        setPlaylist(data)
        if (library.status === 'fulfilled' && isTrackPage(library.value)) {
          const page: Track[] = library.value.slice(0, 100)
          const included = new Set(data.entries.map(item => item.artifact_id))
          setSelected(previous => page.some(item => item.id === previous && item.status === 'approved' && item.file_present && item.source_current && item.lyric_current && !included.has(item.id)) ? previous : '')
          setTracks(page); setHasMoreTracks(library.value.length > 100); setTracksError('')
        } else {
          setTracks([]); setHasMoreTracks(false); setSelected('')
          setTracksError('Nabídku skladeb se nepodařilo načíst. Existující playlist můžete upravovat; nabídku zkuste obnovit.')
        }
        setRefreshError(false)
      } catch {
        if (!controller.signal.aborted && request === sequence.current && !inFlight.current) setRefreshError(true)
      } finally { checking = false }
    }
    const timer = window.setInterval(() => void checkPlaylist(), 10000)
    const onVisibility = () => { if (!document.hidden) void checkPlaylist() }
    document.addEventListener('visibilitychange', onVisibility)
    return () => { controller.abort(); window.clearInterval(timer); document.removeEventListener('visibilitychange', onVisibility) }
  }, [tracksPage, appliedQuery])

  async function change(path: string, method: 'POST' | 'PUT', payload: object, message: string) {
    if (inFlight.current || !playlist) return
    inFlight.current = true; setBusy(true); setLoading(false); setError(''); setNotice(''); sequence.current++
    try {
      const signal = AbortSignal.timeout(10000)
      const response = await apiRequest(path, { method, signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...payload, expected_revision: playlist.revision }) })
      const updated: unknown = await response.json()
      signal.throwIfAborted()
      if (!isPlaylist(updated) || !matchesChange(playlist, updated, path, payload)) throw new SyntaxError('Výsledek změny nelze ověřit.')
      setPlaylist(updated); setNotice(message); setSelected('')
      await load()
    } catch (err) {
      setPlaylist(null); setTracks([]); setSelected(''); setHasMoreTracks(false); setTracksError('')
      setError(err instanceof TypeError || err instanceof SyntaxError || (err instanceof DOMException && err.name === 'TimeoutError') ? 'Výsledek změny není známý. Obnovte playlist a ověřte stav před dalším pokusem.' : (err instanceof Error ? err.message : 'Změnu nelze uložit.') + ' Obnovte playlist a ověřte stav před dalším pokusem.')
    }
    finally { inFlight.current = false; setBusy(false) }
  }
  function add(event: FormEvent<HTMLFormElement>) { event.preventDefault(); if (selected) void change('/api/v1/playlist/entries', 'POST', { artifact_id: selected }, 'Skladba byla přidána.') }
  function search(next: string) {
    const query = next.trim()
    setSelected(''); setTrackQuery(next)
    if (query === appliedQuery && tracksPage === 0) void load()
    else { setTracksPage(0); setAppliedQuery(query) }
  }
  function move(index: number, by: number) {
    if (!playlist) return
    const ids = playlist.entries.map(item => item.id); const other = index + by
    if (other < 0 || other >= ids.length) return
    ;[ids[index], ids[other]] = [ids[other], ids[index]]
    void change('/api/v1/playlist/order', 'PUT', { entry_ids: ids }, 'Pořadí bylo uloženo.')
  }
  const included = new Set(playlist?.entries.map(item => item.artifact_id) || [])
  const choices = tracks.filter(item => item.status === 'approved' && item.file_present && item.source_current && item.lyric_current && !included.has(item.id))
  const needsReview = playlist?.entries.filter(entry => !entry.approved || !entry.file_present || !entry.source_current || !entry.lyric_current).length ?? 0
  const localAddress = window.location.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(window.location.hostname)
    ? `${window.location.origin}/api/v1/playlist/local.m3u` : null
  return <>
    <div className="page-heading"><p className="eyebrow">HUDEBNÍ VÝBĚR</p><h1>Playlist</h1><p>Sestavte a přehrajte pořadí schválených skladeb. Začátek lze vybrat přímo v seznamu, když je přehrávač zastavený.</p></div>
    <section className="panel player-panel solo-player" aria-label="Přehrávač playlistu"><PlaybackControls player={player} /></section>
    <section className="panel articles-panel"><div className="panel-heading"><h2>Experimentální místní adresa playlistu</h2></div><div className="article-content">
      {localAddress && <><p>Adresu lze vyzkoušet v místním přehrávači podporujícím M3U. Přehrávač si při načtení vezme aktuální pořadí; pozdější změny je třeba načíst znovu. Před každým stažením skladby aplikace znovu kontroluje její schválení a soubor.</p>
      <p>Externí přehrávání je nezávislé na přehrávači NewsRS; nepouštějte je současně. Adresa používá místní API bez přihlášení, proto ji používejte jen na tomto počítači. Funkce zatím nebyla ověřena v OBS ani ve Flatpaku.</p></>}
      {localAddress ? <label htmlFor="local-playlist-url">Adresa M3U<input id="local-playlist-url" readOnly value={localAddress} onFocus={event => event.currentTarget.select()} /></label> : <p>{window.location.hostname === 'newsrs.localhost' ? 'V režimu s přihlášením není adresa M3U pro externí přehrávač dostupná.' : 'Místní adresu lze zobrazit pouze při přístupu přes místní HTTP rozhraní.'}</p>}
    </div></section>
    <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><ListMusic size={20} aria-hidden /><h2>Pořadí skladeb</h2></div><button type="button" className="subtle-button enabled-button" disabled={loading || busy} onClick={() => void load()}>Obnovit</button></div>
      <div className="article-content">
        <label><input type="checkbox" checked={player.autoAddApproved} disabled={player.rulesBusy || !!player.rulesError} onChange={event => player.setAutoAddApproved(event.target.checked)} /> Po schválení přidat novou skladbu na konec playlistu</label>
        <p>Pravidlo platí pro další schválení. Existující skladby nepřidává zpětně, skladby neschvaluje ani nespouští přehrávání. Průběžný zvukový tok pro OBS může nově přidané skladby přehrát; u zdroje HLS a VLC je nutné seznam znovu načíst. Při plném playlistu zůstane schválení zachováno a skladbu bude třeba přidat po uvolnění místa.</p>
        {notice && <p role="status">{notice}</p>}{error && <p role="alert" className="error-message">{error}</p>}{refreshError && <p role="alert" className="error-message">Aktuální stav playlistu se nepodařilo ověřit. Zkuste jej obnovit.</p>}{tracksError && <p role="alert" className="error-message">{tracksError}</p>}
        <form className="feed-form" onSubmit={event => { event.preventDefault(); search(trackQuery) }}><label htmlFor="playlist-search">Hledat schválené skladby</label><input id="playlist-search" maxLength={200} value={trackQuery} onChange={event => setTrackQuery(event.target.value)} placeholder="Název, zpráva, zdroj nebo model" /><p>{appliedQuery ? <>Aktivní hledání: <strong>{appliedQuery}</strong>.</> : 'Zobrazují se všechny schválené skladby.'} Hledání rozlišuje diakritiku. Změna hledání nebo stránky zruší dosavadní výběr.</p><div className="article-pagination"><button type="submit" disabled={busy || loading}>Hledat skladby</button><button type="button" disabled={busy || loading || (!trackQuery && !appliedQuery)} onClick={() => search('')}>Zrušit hledání</button></div></form>
        <form className="feed-form" onSubmit={add}><label htmlFor="playlist-track">Přidat schválenou skladbu</label><select id="playlist-track" value={selected} disabled={busy || loading || !playlist || !!tracksError} onChange={event => setSelected(event.target.value)}><option value="">Vyberte skladbu</option>{choices.map(track => <option key={track.id} value={track.id}>{track.title} · {track.source_title} · {Math.round(track.duration_seconds)} s · {new Date(track.created_at).toLocaleString('cs-CZ')} · {track.id.slice(0, 8)}</option>)}</select>{!loading && playlist && !tracksError && !choices.length && <p>Na této stránce nejsou skladby dostupné pro přidání. Mohou již být v playlistu nebo vyžadovat kontrolu.</p>}<div className="article-pagination"><button type="button" className="subtle-button enabled-button" disabled={busy || loading || tracksPage === 0 || !playlist} onClick={() => { setSelected(''); setTracksPage(value => value - 1) }}>Novější skladby</button><span>Strana {tracksPage + 1}</span><button type="button" className="subtle-button enabled-button" disabled={busy || loading || !hasMoreTracks || !playlist} onClick={() => { setSelected(''); setTracksPage(value => value + 1) }}>Starší skladby</button></div><button type="submit" className="primary-button" disabled={busy || loading || !playlist || !selected || !choices.some(track => track.id === selected)}>Přidat do playlistu</button></form>
        {!loading && playlist && <p>Playlist obsahuje {tracksCountObject(playlist.entries.length)} · délka jednoho průchodu {durationLabel(playlist.entries.reduce((sum, entry) => sum + entry.duration_seconds, 0))}. {tracksCount(needsReview)} {needsReview >= 2 && needsReview <= 4 ? 'vyžadují' : 'vyžaduje'} kontrolu. Údaj zahrnuje všechny položky a nepočítá opakování ani přestávky.{refreshError && ' Údaje jsou z poslední úspěšné kontroly.'}</p>}
        {loading ? <p role="status">Načítání playlistu…</p> : !playlist ? <p>Playlist není dostupný. Zkuste jej obnovit.</p> : !playlist.entries.length ? <p>Playlist je prázdný.</p> : <ol className="article-list">{playlist.entries.map((entry, index) => <li key={entry.id}><div className="feed-row-title"><strong>{index + 1}. {entry.title}</strong></div><p>{Math.round(entry.duration_seconds)} s · {entry.source_title}: {entry.article_title}</p>{(!entry.approved || !entry.file_present || !entry.source_current || !entry.lyric_current) && <p className="error-message">Skladba, její soubor, text nebo zdroj již nejsou dostupné či aktuálně schválené. Před použitím zkontrolujte knihovnu.</p>}<div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy || loading || player.phase !== 'idle' || !entry.approved || !entry.file_present || !entry.source_current || !entry.lyric_current} aria-label={`Přehrát playlist od ${index + 1}. skladby ${entry.title}`} onClick={() => player.startFrom(entry.id)}>Přehrát odtud</button><button type="button" className="subtle-button enabled-button" disabled={busy || loading || index === 0} aria-label={`Posunout skladbu ${entry.title} nahoru`} onClick={() => move(index, -1)}>Nahoru</button><button type="button" className="subtle-button enabled-button" disabled={busy || loading || index === playlist.entries.length - 1} aria-label={`Posunout skladbu ${entry.title} dolů`} onClick={() => move(index, 1)}>Dolů</button><button type="button" className="subtle-button enabled-button" disabled={busy || loading} aria-label={`Odebrat skladbu ${entry.title} z playlistu`} onClick={() => void change(`/api/v1/playlist/entries/${encodeURIComponent(entry.id)}/remove`, 'POST', {}, 'Skladba byla odebrána z playlistu.')}>Odebrat</button></div></li>)}</ol>}
      </div></section>
  </>
}
