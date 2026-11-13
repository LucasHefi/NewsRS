import { SectionJump } from './SectionJump'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ListMusic } from 'lucide-react'
import { apiRequest } from './api'
import { PlaybackControls, type PlaylistPlayer } from './PlaylistPlayback'
import { canonicalId, entryNeedsReview, isPlaylist, type Playlist } from './playlistValidation'
import { playlistDuration, remainingPlaylist } from './playlistDuration'

type Track = { id: string; title: string; source_title: string; duration_seconds: number; created_at: string; status: 'draft' | 'approved' | 'rejected'; file_present: boolean; source_current: boolean; lyric_current: boolean }
const ORDER_PAGE_SIZE = 50
const observationStillCurrent=(started:number)=>{const age=Date.now()-started;return age>=-2000&&age<=30000}
const tracksCount = (count: number) => `${count} ${count === 1 ? 'skladba' : count >= 2 && count <= 4 ? 'skladby' : 'skladeb'}`
function durationLabel(seconds: number): string {
  if (seconds > 0 && seconds < 1) return 'méně než 1 s'
  const rounded = Math.round(seconds)
  if (!Number.isSafeInteger(rounded)) return 'nelze určit'
  const hours = Math.floor(rounded / 3600), minutes = Math.floor(rounded % 3600 / 60), rest = rounded % 60
  return hours ? `${hours} h ${minutes} min ${rest} s` : `${minutes} min ${rest} s`
}
function recordedDurationLabel(seconds: number): string {
  return seconds > 0 ? durationLabel(seconds) : 'Délku nelze určit'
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

export function PlaylistPanel({ player, reviewOnOpen = false }: { player: PlaylistPlayer; reviewOnOpen?:boolean }) {
  const [playlist, setPlaylist] = useState<Playlist | null>(null)
  const [tracks, setTracks] = useState<Track[]>([])
  const [selected, setSelected] = useState('')
  const [onlyNeedsReview, setOnlyNeedsReview] = useState(reviewOnOpen)
  const reviewFilterRef=useRef<HTMLInputElement>(null)
  useEffect(()=>{if(reviewOnOpen)reviewFilterRef.current?.focus()},[reviewOnOpen])
  const [orderPage, setOrderPage] = useState(0)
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
  const [refreshPending, setRefreshPending] = useState(false)
  const [playlistCheckedAt,setPlaylistCheckedAt]=useState<number|null>(null)
  const [clock,setClock]=useState(()=>Date.now())
  const sequence = useRef(0)
  const inFlight = useRef(false)
  const orderRef = useRef<HTMLElement>(null)
  const focusAfterChange = useRef<{ id: string | null; direction: "up" | "down" | null } | null>(null)
  const focusAfterAdd = useRef(false)
  const focusAfterTrackPage = useRef<'newer' | 'older' | null>(null)
  const trackSelectRef = useRef<HTMLSelectElement>(null)
  const trackSearchRef = useRef<HTMLInputElement>(null)
  const newerTracksRef = useRef<HTMLButtonElement>(null)
  const olderTracksRef = useRef<HTMLButtonElement>(null)
  const playlistRef = useRef(playlist)
  const loadingRef = useRef(loading)
  playlistRef.current = playlist
  loadingRef.current = loading
  const load = useCallback(async (signal?: AbortSignal) => {
    const request = ++sequence.current
    const started=Date.now()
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
      if(!observationStillCurrent(started))throw new Error('Odpověď playlistu přišla příliš pozdě. Zkuste jej obnovit.')
      const data: unknown = list.value
      if (!isPlaylist(data)) throw new Error('Odpověď playlistu není platná.')
      setPlaylist(data); setPlaylistCheckedAt(Date.now());setClock(Date.now());setError(''); setRefreshError(false)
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
    let visibilityEpoch = 0
    async function checkPlaylist() {
      if (checking || inFlight.current || loadingRef.current || !playlistRef.current || document.hidden) return
      checking = true
      setRefreshPending(true)
      const request = sequence.current
      const epoch = visibilityEpoch
      const started=Date.now()
      try {
        const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])
        const query = new URLSearchParams({ limit:'101', offset:String(tracksPage * 100), playlist_eligible:'true' })
        if (appliedQuery) query.set('q', appliedQuery)
        const [list, library] = await Promise.allSettled([
          apiRequest('/api/v1/playlist', { signal, cache:'no-store' }).then(response => response.json()),
          apiRequest(`/api/v1/tracks?${query}`, { signal, cache:'no-store' }).then(response => response.json()),
        ])
        if (list.status === 'rejected') throw list.reason
        if(!observationStillCurrent(started))throw new Error('Stale response')
        const data: unknown = list.value
        if (!isPlaylist(data)) throw new Error('Invalid playlist')
        if (controller.signal.aborted || request !== sequence.current || inFlight.current || !playlistRef.current) return
        if (document.hidden || epoch !== visibilityEpoch) { setRefreshError(true); return }
        if (data.revision < playlistRef.current.revision) { setRefreshError(true); return }
        setPlaylist(data);setPlaylistCheckedAt(Date.now());setClock(Date.now())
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
      } finally {
        checking = false
        if (!controller.signal.aborted) {
          setRefreshPending(false)
          if (epoch !== visibilityEpoch && !document.hidden) void checkPlaylist()
        }
      }
    }
    const timer = window.setInterval(() => void checkPlaylist(), 10000)
    const revalidate=()=>{if(loadingRef.current&&!inFlight.current)void load();else void checkPlaylist()}
    const onVisibility = () => { if (document.hidden) { visibilityEpoch++; setRefreshError(true) } else revalidate() }
    const onFocus=()=>{if(!document.hidden){visibilityEpoch++;setClock(Date.now());setRefreshError(true);revalidate()}}
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('focus',onFocus)
    const clockTimer=window.setInterval(()=>setClock(Date.now()),1000)
    return () => { controller.abort(); setRefreshPending(false); window.clearInterval(timer);window.clearInterval(clockTimer);window.removeEventListener('focus',onFocus); document.removeEventListener('visibilitychange', onVisibility) }
  }, [tracksPage, appliedQuery, load])

  useEffect(() => {
    if (busy || loading || !focusAfterChange.current) return
    const target = focusAfterChange.current
    const visible = playlist?.entries.filter(item => !onlyNeedsReview || entryNeedsReview(item)) ?? []
    const targetIndex = visible.findIndex(item => item.id === target.id)
    if (targetIndex >= 0 && orderPage !== Math.floor(targetIndex / ORDER_PAGE_SIZE)) {
      setOrderPage(Math.floor(targetIndex / ORDER_PAGE_SIZE)); return
    }
    focusAfterChange.current = null
    const rows = orderRef.current?.querySelectorAll<HTMLElement>('[data-playlist-entry]')
    const row = Array.from(rows ?? []).find(item => item.dataset.playlistEntry === target.id)
    const preferred = target.direction && row?.querySelector<HTMLButtonElement>(`button[data-move="${target.direction}"]:not(:disabled)`)
    ;(preferred || row?.querySelector<HTMLButtonElement>('button:not(:disabled)') || orderRef.current?.querySelector<HTMLButtonElement>('[data-playlist-refresh]'))?.focus()
  }, [busy, loading, playlist, onlyNeedsReview, orderPage])

  useEffect(() => {
    if (busy || loading || !focusAfterAdd.current) return
    focusAfterAdd.current = false
    if (!playlist) orderRef.current?.querySelector<HTMLButtonElement>('[data-playlist-refresh]')?.focus()
    else if (tracksError) trackSearchRef.current?.focus()
    else trackSelectRef.current?.focus()
  }, [busy, loading, playlist, tracksError])

  useEffect(() => {
    if (busy || loading || !focusAfterTrackPage.current) return
    const direction = focusAfterTrackPage.current
    focusAfterTrackPage.current = null
    if (!playlist) { orderRef.current?.querySelector<HTMLButtonElement>('[data-playlist-refresh]')?.focus(); return }
    if (tracksError) { trackSearchRef.current?.focus(); return }
    const preferred = direction === 'older' ? olderTracksRef.current : newerTracksRef.current
    const alternative = direction === 'older' ? newerTracksRef.current : olderTracksRef.current
    ;(preferred && !preferred.disabled ? preferred : alternative && !alternative.disabled ? alternative : trackSearchRef.current)?.focus()
  }, [busy, loading, playlist, tracksError])

  async function change(path: string, method: 'POST' | 'PUT', payload: object, message: string) {
    if (inFlight.current || !playlist) return
    inFlight.current = true; setBusy(true); setLoading(false); setError(''); setNotice(''); sequence.current++
    const started=Date.now()
    try {
      const signal = AbortSignal.timeout(10000)
      const response = await apiRequest(path, { method, signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...payload, expected_revision: playlist.revision }) })
      const updated: unknown = await response.json()
      signal.throwIfAborted()
      if(!observationStillCurrent(started))throw new SyntaxError('Výsledek změny přišel příliš pozdě.')
      if (!isPlaylist(updated) || !matchesChange(playlist, updated, path, payload)) throw new SyntaxError('Výsledek změny nelze ověřit.')
      setPlaylist(updated); setNotice(message); setSelected('')
      await load()
    } catch (err) {
      setPlaylist(null); setTracks([]); setSelected(''); setHasMoreTracks(false); setTracksError('')
      setError(err instanceof TypeError || err instanceof SyntaxError || (err instanceof DOMException && err.name === 'TimeoutError') ? 'Výsledek změny není známý. Obnovte playlist a ověřte stav před dalším pokusem.' : (err instanceof Error ? err.message : 'Změnu nelze uložit.') + ' Obnovte playlist a ověřte stav před dalším pokusem.')
    }
    finally { inFlight.current = false; setBusy(false) }
  }
  function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selected || !playlist || inFlight.current) return
    focusAfterAdd.current = true
    void change('/api/v1/playlist/entries', 'POST', { artifact_id: selected }, 'Skladba byla přidána.')
  }
  function search(next: string) {
    const query = next.trim()
    setSelected(''); setTrackQuery(next)
    if (query === appliedQuery && tracksPage === 0) void load()
    else { setTracksPage(0); setAppliedQuery(query) }
  }
  function move(index: number, by: number) {
    if (!playlist || inFlight.current) return
    const ids = playlist.entries.map(item => item.id); const other = index + by
    if (other < 0 || other >= ids.length) return
    focusAfterChange.current = { id: ids[index], direction: by < 0 ? "up" : "down" }
    ;[ids[index], ids[other]] = [ids[other], ids[index]]
    void change('/api/v1/playlist/order', 'PUT', { entry_ids: ids }, 'Pořadí bylo uloženo.')
  }
  function remove(index: number) {
    if (!playlist || inFlight.current) return
    const visible = playlist.entries.filter(item => !onlyNeedsReview || entryNeedsReview(item))
    const visibleIndex = visible.findIndex(item => item.id === playlist.entries[index].id)
    focusAfterChange.current = { id: visible[visibleIndex + 1]?.id ?? visible[visibleIndex - 1]?.id ?? null, direction: null }
    void change(`/api/v1/playlist/entries/${encodeURIComponent(playlist.entries[index].id)}/remove`, 'POST', {}, 'Skladba byla odebrána z playlistu.')
  }
  const included = new Set(playlist?.entries.map(item => item.artifact_id) || [])
  const choices = tracks.filter(item => item.status === 'approved' && item.file_present && item.source_current && item.lyric_current && !included.has(item.id))
  const readyEntries = playlist?.entries.filter(entry => !entryNeedsReview(entry)) ?? []
  const needsReview = (playlist?.entries.length ?? 0) - readyEntries.length
  const visibleEntries = (playlist?.entries ?? []).map((entry, index) => ({ entry, index })).filter(({ entry }) =>
    !onlyNeedsReview || entryNeedsReview(entry))
  const pageCount = Math.max(1, Math.ceil(visibleEntries.length / ORDER_PAGE_SIZE))
  const displayedPage = Math.min(orderPage, pageCount - 1)
  const displayedEntries = visibleEntries.slice(displayedPage * ORDER_PAGE_SIZE, (displayedPage + 1) * ORDER_PAGE_SIZE)
  const recent=(stamp:number|null)=>stamp!==null&&clock-stamp<=30000&&stamp-clock<=2000
  const playlistFresh=recent(playlistCheckedAt)
  const stale=!playlistFresh||!recent(player.rulesCheckedAt)
  const remaining = playlist && !loading && !busy && !refreshPending && !refreshError && !player.rulesBusy && !player.rulesError && !stale && (player.phase === 'playing' || player.phase === 'paused')
    ? remainingPlaylist(playlist.entries, player.current?.id ?? null, player.time, player.duration, player.skipInvalid) : null
  const totalDuration = playlist ? playlistDuration(playlist.entries) : null
  const readyDuration = playlist ? playlistDuration(readyEntries) : null
  const localAddress = window.location.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(window.location.hostname)
    ? `${window.location.origin}/api/v1/playlist/local.m3u` : null
  return <>
    <div className="page-heading"><p className="eyebrow">HUDEBNÍ VÝBĚR</p><h1>Playlist</h1><p>Sestavte a přehrajte pořadí schválených skladeb. Začátek lze vybrat přímo v seznamu, když je přehrávač zastavený.</p></div>
    <SectionJump />
    <section className="panel player-panel solo-player" aria-label="Přehrávač playlistu"><PlaybackControls player={player} /></section>
    <section className="panel articles-panel" aria-labelledby="playlist-summary"><div className="panel-heading"><h2 id="playlist-summary">Souhrn playlistu</h2></div><div className="article-content">
      {loading ? <p role="status">Načítání playlistu…</p> : !playlist ? <p>Souhrn není dostupný.</p> : <><dl className="studio-metrics">
        <div><dt>Celkem</dt><dd>{tracksCount(playlist.entries.length)}</dd></div>
        <div><dt>Délka jednoho průchodu</dt><dd>{totalDuration === null ? 'Nelze určit' : durationLabel(totalDuration)}</dd></div>
        <div><dt>Připravené položky</dt><dd>{tracksCount(readyEntries.length)} · {readyDuration === null ? 'délku nelze určit' : durationLabel(readyDuration)}</dd></div>
        <div><dt>Vyžaduje kontrolu</dt><dd>{tracksCount(needsReview)}</dd></div>
        <div><dt>Zbývá v tomto průchodu</dt><dd>{remaining ? durationLabel(remaining.seconds) : 'Nelze určit'}</dd></div>
      </dl><p>Součet zahrnuje evidované délky, bez přestávek a opakování. Připravenost vychází z poslední kontroly a nezaručuje souvislé přehrávání. {playlistCheckedAt !== null ? `Poslední kontrola playlistu: ${new Date(playlistCheckedAt).toLocaleString('cs-CZ')}.` : 'Čas poslední kontroly playlistu není známý.'} Neznámá evidovaná délka vyžaduje kontrolu, ale sama nemění pravidlo přeskakování přehrávače.{refreshPending ? ' Ověřuji aktuální stav playlistu.' : refreshError && ' Aktuální stav se nepodařilo ověřit.'}</p>
      <p role="alert">{!playlistFresh ? 'Souhrn vychází ze zastaralé nebo časově neověřitelné kontroly playlistu; aktuální připravenost není známá.' : ''}</p>
      <p>Zbývající čas je orientační pro místní přehrávač a aktuální pořadí; nezahrnuje čekání na data.{player.phase === 'paused' && ' Přehrávání je pozastaveno.'}{player.repeat && ' Opakování je zapnuto; údaj nezahrnuje další průchody.'}{remaining && remaining.skipped > 0 && ` Vynecháno položek podle poslední kontroly: ${remaining.skipped}.`} Nezahrnuje přehrávání v OBS ani jiném externím přehrávači.</p><p role="alert">{stale&&(player.phase==='playing'||player.phase==='paused')?'Poslední kontrola playlistu nebo pravidel je zastaralá; čekám na nové ověření.':''}</p></>}
    </div></section>
    <section className="panel articles-panel"><div className="panel-heading"><h2>Experimentální místní adresa playlistu</h2></div><div className="article-content">
      {localAddress && <><p>Adresu lze vyzkoušet v místním přehrávači podporujícím M3U. Přehrávač si při načtení vezme aktuální pořadí; pozdější změny je třeba načíst znovu. Před každým stažením skladby aplikace znovu kontroluje její schválení a soubor.</p>
      <p>Externí přehrávání je nezávislé na přehrávači NewsRS; nepouštějte je současně. NewsRS nezná jeho stav ani polohu. Adresa používá místní API bez přihlášení, proto ji používejte jen na tomto počítači. Funkce zatím nebyla ověřena ve Flatpaku ani při vysílání.</p></>}
      {localAddress ? <label htmlFor="local-playlist-url">Adresa M3U<input id="local-playlist-url" readOnly value={localAddress} onFocus={event => event.currentTarget.select()} /></label> : <p>{window.location.hostname === 'newsrs.localhost' ? 'V režimu s přihlášením není adresa M3U pro externí přehrávač dostupná.' : 'Místní adresu lze zobrazit pouze při přístupu přes místní HTTP rozhraní.'}</p>}
    </div></section>
    <section ref={orderRef} className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><ListMusic size={20} aria-hidden /><h2>Pořadí skladeb</h2></div><button data-playlist-refresh type="button" className="subtle-button enabled-button" disabled={loading || busy} onClick={() => void load()}>Obnovit</button></div>
      <div className="article-content">
        <label className="playlist-auto-add"><input type="checkbox" checked={player.autoAddApproved} aria-disabled={player.rulesBusy || !!player.rulesError} onChange={event => { if (!player.rulesBusy && !player.rulesError) player.setAutoAddApproved(event.target.checked) }} /> Po schválení přidat novou skladbu na konec playlistu</label>
        <p>Pravidlo platí pro další schválení. Existující skladby nepřidává zpětně, skladby neschvaluje ani nespouští přehrávání. Průběžný zvukový tok pro OBS může nově přidané skladby přehrát; u zdroje HLS a VLC je nutné seznam znovu načíst. Při plném playlistu zůstane schválení zachováno a skladbu bude třeba přidat po uvolnění místa.</p>
        {notice && <p role="status">{notice}</p>}{error && <p role="alert" className="error-message">{error}</p>}{refreshError && <p role="alert" className="error-message">Aktuální stav playlistu se nepodařilo ověřit. Zkuste jej obnovit.</p>}{tracksError && <p role="alert" className="error-message">{tracksError}</p>}
        <h3>Aktuální pořadí</h3>
        <label><input ref={reviewFilterRef} type="checkbox" checked={onlyNeedsReview} onChange={event => { setOrderPage(0); setOnlyNeedsReview(event.target.checked) }} /> Zobrazit jen položky vyžadující kontrolu</label>
        {onlyNeedsReview && playlist && !loading && <p role="status">Zobrazeno položek: {visibleEntries.length} z {playlist.entries.length}. Čísla a přesuny odpovídají celému playlistu.</p>}
        {loading ? <p role="status">Načítání playlistu…</p> : !playlist ? <p>Playlist není dostupný. Zkuste jej obnovit.</p> : !playlist.entries.length ? <p>Playlist je prázdný.</p> : !visibleEntries.length ? <p>Žádná položka nevyžaduje kontrolu.</p> : <><ol className="article-list">{displayedEntries.map(({entry, index}) => <li key={entry.id} value={index + 1} data-playlist-entry={entry.id}><div className="feed-row-title"><strong>{index + 1}. {entry.title}</strong></div><p>{recordedDurationLabel(entry.duration_seconds)} · {entry.source_title}: {entry.article_title}</p>{entryNeedsReview(entry) && <p id={`playlist-entry-warning-${entry.id}`} className="error-message">Vyžaduje kontrolu: {[entry.duration_seconds <= 0 && 'délka není známá', !entry.approved && 'skladba není schválená', !entry.file_present && 'soubor není dostupný', !entry.lyric_current && 'text není aktuální', !entry.source_current && 'zdroj není aktuální'].filter(Boolean).join('; ')}.</p>}<div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy || loading || player.phase !== 'idle' || !entry.approved || !entry.file_present || !entry.source_current || !entry.lyric_current} aria-label={`Přehrát playlist od ${index + 1}. skladby ${entry.title}`} onClick={() => player.startFrom(entry.id)}>Přehrát odtud</button><button type="button" className="subtle-button enabled-button" disabled={busy || loading || index === 0} data-move="up" aria-describedby={entryNeedsReview(entry) ? `playlist-entry-warning-${entry.id}` : undefined} aria-label={`Posunout skladbu ${entry.title} nahoru`} onClick={() => move(index, -1)}>Nahoru</button><button type="button" className="subtle-button enabled-button" disabled={busy || loading || index === playlist.entries.length - 1} data-move="down" aria-describedby={entryNeedsReview(entry) ? `playlist-entry-warning-${entry.id}` : undefined} aria-label={`Posunout skladbu ${entry.title} dolů`} onClick={() => move(index, 1)}>Dolů</button><button type="button" className="subtle-button enabled-button" disabled={busy || loading} aria-describedby={entryNeedsReview(entry) ? `playlist-entry-warning-${entry.id}` : undefined} aria-label={`Odebrat skladbu ${entry.title} z playlistu`} onClick={() => remove(index)}>Odebrat</button></div></li>)}</ol>{pageCount > 1 && <nav className="article-pagination" aria-label="Stránky pořadí playlistu"><button type="button" disabled={busy || loading || displayedPage === 0} onClick={() => setOrderPage(displayedPage - 1)}>Předchozí položky</button><span aria-live="polite">Strana {displayedPage + 1} z {pageCount}</span><button type="button" disabled={busy || loading || displayedPage >= pageCount - 1} onClick={() => setOrderPage(displayedPage + 1)}>Další položky</button></nav>}</>}
        <h3>Přidat skladbu</h3>
        <form className="feed-form" onSubmit={event => { event.preventDefault(); search(trackQuery) }}><label htmlFor="playlist-search">Hledat schválené skladby</label><input ref={trackSearchRef} id="playlist-search" maxLength={200} value={trackQuery} onChange={event => setTrackQuery(event.target.value)} placeholder="Název, zpráva, zdroj nebo model" /><p>{appliedQuery ? <>Aktivní hledání: <strong>{appliedQuery}</strong>.</> : 'Zobrazují se všechny schválené skladby.'} Hledání rozlišuje diakritiku. Změna hledání nebo stránky zruší dosavadní výběr.</p><div className="article-pagination"><button type="submit" disabled={busy || loading}>Hledat skladby</button><button type="button" disabled={busy || loading || (!trackQuery && !appliedQuery)} onClick={() => search('')}>Zrušit hledání</button></div></form>
        <form className="feed-form" onSubmit={add}><label htmlFor="playlist-track">Přidat schválenou skladbu</label><select ref={trackSelectRef} id="playlist-track" value={selected} disabled={busy || loading || !playlist || !!tracksError} onChange={event => setSelected(event.target.value)}><option value="">Vyberte skladbu</option>{choices.map(track => <option key={track.id} value={track.id}>{track.title} · {track.source_title} · {recordedDurationLabel(track.duration_seconds)} · {new Date(track.created_at).toLocaleString('cs-CZ')} · {track.id.slice(0, 8)}</option>)}</select>{!loading && playlist && !tracksError && !choices.length && <p>Na této stránce nejsou skladby dostupné pro přidání. Mohou již být v playlistu nebo vyžadovat kontrolu.</p>}<div className="article-pagination"><button ref={newerTracksRef} type="button" className="subtle-button enabled-button" disabled={busy || loading || tracksPage === 0 || !playlist} onClick={() => { focusAfterTrackPage.current = 'newer'; setSelected(''); setTracksPage(value => value - 1) }}>Novější skladby</button><span aria-live="polite">Strana {tracksPage + 1}</span><button ref={olderTracksRef} type="button" className="subtle-button enabled-button" disabled={busy || loading || !hasMoreTracks || !playlist} onClick={() => { focusAfterTrackPage.current = 'older'; setSelected(''); setTracksPage(value => value + 1) }}>Starší skladby</button></div><button type="submit" className="primary-button" disabled={busy || loading || !playlist || !selected || !choices.some(track => track.id === selected)}>Přidat do playlistu</button></form>

      </div></section>
  </>
}
