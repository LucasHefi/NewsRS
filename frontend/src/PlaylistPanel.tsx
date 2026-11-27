import { SectionJump } from './SectionJump'
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent } from 'react'
import { Ellipsis, ListMusic } from 'lucide-react'
import { apiRequest } from './api'
import { storeReview } from './verifiedSessionTracking'
import { QueuePlaybackSettings, type PlaylistPlayer } from './PlaylistPlayback'
import { canonicalId, entryNeedsReview, isPlaylist, type Playlist } from './playlistValidation'
import { playlistDuration, remainingPlaylist } from './playlistDuration'
import { PlaylistMutationError, isPlaylistWriteInProgress, matchesPlaylistChange, observationStillCurrent, playlistReviewKey, readPlaylistReview, writePlaylistChange } from './playlistMutation'

type Track = { id: string; title: string; source_title: string; duration_seconds: number; created_at: string; status: 'draft' | 'approved' | 'rejected'; file_present: boolean; source_current: boolean; lyric_current: boolean }
const ORDER_PAGE_SIZE = 50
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
export function PlaylistPanel({ player, reviewOnOpen = false, compact = false }: { player: PlaylistPlayer; reviewOnOpen?:boolean; compact?: boolean }) {
  const [playlist, setPlaylist] = useState<Playlist | null>(null)
  const [expandedEntry, setExpandedEntry] = useState<string | null>(null)
  const [tracks, setTracks] = useState<Track[]>([])
  const [selected, setSelected] = useState('')
  const [onlyNeedsReview, setOnlyNeedsReview] = useState(reviewOnOpen)
  const reviewFilterRef=useRef<HTMLInputElement>(null)
  useEffect(()=>{if(reviewOnOpen)reviewFilterRef.current?.focus()},[reviewOnOpen])
  const [orderPage, setOrderPage] = useState(0)
  const [visibleLimit, setVisibleLimit] = useState(ORDER_PAGE_SIZE)
  const moreRef = useRef<HTMLButtonElement>(null)
  const [tracksPage, setTracksPage] = useState(0)
  const [trackQuery, setTrackQuery] = useState('')
  const [appliedQuery, setAppliedQuery] = useState('')
  const [hasMoreTracks, setHasMoreTracks] = useState(false)
  const drag = useRef<{id: string; revision: number; pointerId: number; x: number; y: number; scroller: HTMLElement | null} | null>(null)
  const dragFrame = useRef<number | null>(null)
  const [dragTarget, setDragTarget] = useState<string | null>(null)
  const dragHelpId = useId()
  const stopDragScroll = () => { if (dragFrame.current !== null) window.cancelAnimationFrame(dragFrame.current); dragFrame.current = null }
  useEffect(() => () => { if (dragFrame.current !== null) window.cancelAnimationFrame(dragFrame.current) }, [])
  const dragScroll = () => {
    dragFrame.current = null
    const active = drag.current, scroller = active?.scroller
    if (!active || !scroller) return
    const bounds = scroller.getBoundingClientRect()
    const delta = active.y < bounds.top + 50 ? -8 : active.y > bounds.bottom - 50 ? 8 : 0
    if (!delta) return
    const previous = scroller.scrollTop
    scroller.scrollTop += delta
    const row = document.elementFromPoint(active.x, active.y)?.closest<HTMLElement>('[data-playlist-entry]')
    setDragTarget(row?.dataset.playlistEntry ?? null)
    if (scroller.scrollTop !== previous) dragFrame.current = window.requestAnimationFrame(dragScroll)
    else if (delta > 0 && compact && moreRef.current && scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 1) {
      // Keep a held drag moving across the next batch even without IntersectionObserver.
      setVisibleLimit(value => Math.min(value + ORDER_PAGE_SIZE, visibleEntries.length))
    }
  }
  useEffect(() => { if (drag.current?.scroller && dragFrame.current === null) dragFrame.current = window.requestAnimationFrame(dragScroll) }, [visibleLimit])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [tracksError, setTracksError] = useState('')
  const [notice, setNotice] = useState('')
  const noticeRef = useRef<HTMLParagraphElement>(null)
  const focusReviewedNotice = useRef(false)
  const [reviewToDismiss, setReviewToDismiss] = useState<string | null>(null)
  const [refreshError, setRefreshError] = useState(false)
  const [refreshPending, setRefreshPending] = useState(false)
  const [playlistCheckedAt,setPlaylistCheckedAt]=useState<number|null>(null)
  const [clock,setClock]=useState(()=>Date.now())
  const sequence = useRef(0)
  const inFlight = useRef(false)
  const orderRef = useRef<HTMLElement>(null)
  const rowPositions = useRef<{ revision: number; positions: Map<string, { top: number; index: number }>; signatures: Map<string, string> } | null>(null)
  const focusAfterChange = useRef<{ id: string | null; direction: "up" | "down" | "grip" | null } | null>(null)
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
    const pending = isPlaylistWriteInProgress() ? null : readPlaylistReview()
    setReviewToDismiss(null)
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
      if (!isPlaylistWriteInProgress() && pending && JSON.stringify(readPlaylistReview()) === JSON.stringify(pending)) {
        if (pending === 'invalid' || !matchesPlaylistChange(pending.previous, data, pending.path, pending.payload)) {
          setReviewToDismiss(JSON.stringify(pending))
          setError(pending === 'invalid'
            ? 'Sledování změny playlistu nelze přečíst. Zkontrolujte načtené pořadí.'
            : 'Playlist byl načten, ale výsledek předchozí změny se nepodařilo potvrdit. Zkontrolujte aktuální pořadí.')
        } else if (storeReview(playlistReviewKey, null)) {
          const active = document.activeElement
          focusReviewedNotice.current = active === orderRef.current?.closest('main') ||
            !!active?.matches('[data-playlist-refresh]') && !!orderRef.current?.contains(active)
          setNotice('Aktuální playlist odpovídá požadované změně.')
        } else {
          setError('Sledování změny playlistu nelze odstranit. Zkuste obnovit playlist.')
        }
      }
      if (library.status === 'fulfilled' && isTrackPage(library.value)) {
        const page: Track[] = library.value.slice(0, 100)
        const included = new Set(data.entries.map(item => item.artifact_id))
        setSelected(previous => page.some(item => item.id === previous && item.status === 'approved' && item.file_present && item.source_current && item.lyric_current && !included.has(item.id)) ? previous : '')
        setTracks(page); setHasMoreTracks(library.value.length > 100); setTracksError('')
      } else {
        setTracksError('Nabídku skladeb se nepodařilo ověřit. Poslední známá nabídka může odpovídat předchozímu filtru; před přidáním ji obnovte.')
      }
    } catch (err) {
      if (!signal?.aborted && request === sequence.current) {
        setRefreshError(true)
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
        if (data.revision !== playlistRef.current.revision) setNotice('Pořadí playlistu se mezitím změnilo. Zobrazuje se aktuální pořadí.')
        setPlaylist(data);setPlaylistCheckedAt(Date.now());setClock(Date.now())
        if (library.status === 'fulfilled' && isTrackPage(library.value)) {
          const page: Track[] = library.value.slice(0, 100)
          const included = new Set(data.entries.map(item => item.artifact_id))
          setSelected(previous => page.some(item => item.id === previous && item.status === 'approved' && item.file_present && item.source_current && item.lyric_current && !included.has(item.id)) ? previous : '')
          setTracks(page); setHasMoreTracks(library.value.length > 100); setTracksError('')
        } else {
          setTracksError('Nabídku skladeb se nepodařilo ověřit. Poslední známá nabídka může odpovídat předchozímu filtru; před přidáním ji obnovte.')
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
    if (refreshError || error) {
      focusAfterChange.current = null
      orderRef.current?.querySelector<HTMLButtonElement>('[data-playlist-refresh]')?.focus()
      return
    }
    const target = focusAfterChange.current
    const visible = playlist?.entries.filter(item => !onlyNeedsReview || entryNeedsReview(item)) ?? []
    const targetIndex = visible.findIndex(item => item.id === target.id)
    if (compact && targetIndex >= visibleLimit) { setVisibleLimit(targetIndex + 1); return }
    if (!compact && targetIndex >= 0 && orderPage !== Math.floor(targetIndex / ORDER_PAGE_SIZE)) {
      setOrderPage(Math.floor(targetIndex / ORDER_PAGE_SIZE)); return
    }
    focusAfterChange.current = null
    const rows = orderRef.current?.querySelectorAll<HTMLElement>('[data-playlist-entry]')
    const row = Array.from(rows ?? []).find(item => item.dataset.playlistEntry === target.id)
    const preferred = target.direction === "grip" ? row?.querySelector<HTMLButtonElement>(".queue-grip:not(:disabled)") : target.direction && row?.querySelector<HTMLButtonElement>(`button[data-move="${target.direction}"]:not(:disabled)`)
    ;(preferred || row?.querySelector<HTMLButtonElement>('button:not(:disabled)') || orderRef.current?.querySelector<HTMLButtonElement>('[data-playlist-refresh]'))?.focus()
  }, [busy, loading, playlist, onlyNeedsReview, orderPage, compact, visibleLimit, refreshError, error])

  useEffect(() => {
    if (!notice || !focusReviewedNotice.current) return
    focusReviewedNotice.current = false
    noticeRef.current?.focus()
  }, [notice])

  useEffect(() => {
    if (busy || loading || !focusAfterAdd.current) return
    focusAfterAdd.current = false
    if (!playlist || refreshError || error) orderRef.current?.querySelector<HTMLButtonElement>('[data-playlist-refresh]')?.focus()
    else if (tracksError) trackSearchRef.current?.focus()
    else trackSelectRef.current?.focus()
  }, [busy, loading, playlist, refreshError, error, tracksError])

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
    if (inFlight.current || !playlist || refreshError || !!error || !playlistCheckedAt || Date.now() - playlistCheckedAt > 30000 || playlistCheckedAt - Date.now() > 2000) return
    inFlight.current = true; setBusy(true); setLoading(false); setError(''); setNotice(''); sequence.current++
    try {
      const updated = await writePlaylistChange(playlist, path, method, payload)
      setPlaylist(updated); setNotice(message); setSelected('')
      await load()
    } catch (err) {
      setRefreshError(true)
      setError(err instanceof PlaylistMutationError && err.needsReview ? err.message
        : (err instanceof Error ? err.message : 'Změnu nelze uložit.') + ' Obnovte playlist a ověřte stav před dalším pokusem.')
    } finally { inFlight.current = false; setBusy(false) }
  }
  function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selected || !playlist || inFlight.current || tracksError) return
    focusAfterAdd.current = true
    void change('/api/v1/playlist/entries', 'POST', { artifact_id: selected }, 'Skladba byla přidána.')
  }
  function search(next: string) {
    if (busy || loading) return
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
    ids.splice(other, 0, ids.splice(index, 1)[0])
    void change('/api/v1/playlist/order', 'PUT', { entry_ids: ids }, `Skladba ${playlist.entries[index].title} byla přesunuta na pozici ${other + 1} z ${ids.length}.`)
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
  const displayedEntries = compact ? visibleEntries.slice(0, visibleLimit) : visibleEntries.slice(displayedPage * ORDER_PAGE_SIZE, (displayedPage + 1) * ORDER_PAGE_SIZE)
  useLayoutEffect(() => {
    const root = orderRef.current
    if (!root || !playlist) { rowPositions.current = null; return }
    const scroller = root.closest<HTMLElement>('.queue-drawer, .app-shell > main')
    const offset = scroller ? scroller.scrollTop - scroller.getBoundingClientRect().top : 0
    const positions = new Map<string, { top: number; index: number }>()
    const signatures = new Map(playlist.entries.map(entry => [entry.id, JSON.stringify([
      entry.artifact_id, entry.title, entry.source_title, entry.article_title, entry.image_url, entry.style_name,
      entry.duration_seconds, entry.approved, entry.file_present, entry.source_current, entry.lyric_current,
    ])]))
    const previous = rowPositions.current
    const motion = !window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const animate = previous && previous.revision !== playlist.revision && motion
    root.querySelectorAll<HTMLElement>('[data-playlist-entry]').forEach(row => {
      const id = row.dataset.playlistEntry
      if (!id) return
      const index = playlist.entries.findIndex(entry => entry.id === id)
      const top = row.getBoundingClientRect().top + offset
      positions.set(id, { top, index })
      const old = previous?.positions.get(id)
      if (motion && previous && previous.signatures.get(id) !== signatures.get(id)) {
        row.animate([{ boxShadow: 'inset 0 0 0 2px var(--accent)' }, { boxShadow: 'inset 0 0 0 2px transparent' }], { duration: 500, easing: 'ease-out' })
      }
      if (animate && old && old.index !== index) {
        const distance = old.top - top
        if (Math.abs(distance) > 1 && Math.abs(distance) <= 400) row.animate([{ transform: `translateY(${distance}px)` }, { transform: 'translateY(0)' }], { duration: 170, easing: 'ease-out' })
      }
    })
    rowPositions.current = { revision: playlist.revision, positions, signatures }
  }, [playlist, compact, displayedPage, visibleLimit, onlyNeedsReview])
  useEffect(() => {
    if (!compact || !moreRef.current || typeof IntersectionObserver === 'undefined') return
    const node = moreRef.current
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) setVisibleLimit(value => Math.min(value + ORDER_PAGE_SIZE, visibleEntries.length))
    }, { root: node.closest('.queue-drawer'), rootMargin: '160px' })
    observer.observe(node)
    return () => observer.disconnect()
  }, [compact, visibleLimit, visibleEntries.length])
  const recent=(stamp:number|null)=>stamp!==null&&clock-stamp<=30000&&stamp-clock<=2000
  const playlistFresh=recent(playlistCheckedAt)
  const stale=!playlistFresh||!recent(player.rulesCheckedAt)
  const writeLocked = busy || loading || refreshError || !!error || !playlistFresh
  const remaining = playlist && !loading && !busy && !refreshPending && !refreshError && !player.rulesBusy && !player.rulesError && !stale && (player.phase === 'playing' || player.phase === 'paused')
    ? remainingPlaylist(playlist.entries, player.current?.id ?? null, player.time, player.duration, player.skipInvalid) : null
  const totalDuration = playlist ? playlistDuration(playlist.entries) : null
  const readyDuration = playlist ? playlistDuration(readyEntries) : null
  const localAddress = window.location.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(window.location.hostname)
    ? `${window.location.origin}/api/v1/playlist/local.m3u` : null
  return <>
    {!compact && <div className="text-page-heading"><div className="page-heading"><h1>Playlist</h1><p>Sestavte a přehrajte pořadí schválených skladeb. Začátek lze vybrat přímo v seznamu, když je přehrávač zastavený.</p></div><SectionJump /></div>}
    <div className={compact ? undefined : "playlist-workspace"}>
    <section data-queue-order ref={orderRef} className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><ListMusic size={20} aria-hidden /><h2>{compact ? 'Fronta přehrávání' : 'Pořadí skladeb'}</h2></div><button data-playlist-refresh type="button" className="subtle-button enabled-button" aria-disabled={loading || busy} onClick={() => { if (!loading && !busy) void load() }}>Obnovit</button></div>
      <div className="article-content">
        <p ref={noticeRef} role="status" tabIndex={-1} className={notice ? undefined : 'sr-only'}>{notice}</p>{error && <p role="alert" className="error-message">{error}</p>}{(refreshError || (!playlistFresh && playlist)) && <p role="alert" className="error-message">Zobrazené pořadí je poslední známé a nemusí být aktuální. Před změnou playlist obnovte.</p>}{tracksError && <p role="alert" className="error-message">{tracksError}</p>}
        {compact && player.current && playlist && <p>Aktuální: {player.current?.title ?? 'Žádná skladba'} · Následuje: {playlist.entries[playlist.entries.findIndex(item => item.id === player.current?.id) + 1]?.title ?? (player.repeat ? playlist.entries[0]?.title : null) ?? 'Konec fronty'}</p>}
        {reviewToDismiss !== null && !loading && !refreshError && playlistFresh &&
          <button type="button" onClick={() => {
            if (isPlaylistWriteInProgress() || JSON.stringify(readPlaylistReview()) !== reviewToDismiss) return
            if (storeReview(playlistReviewKey, null)) void load()
            else setError('Prohlížeč neumožňuje odstranit sledování změny playlistu.')
          }}>Zkontroloval(a) jsem pořadí a chci ukončit sledování</button>}
        <QueuePlaybackSettings player={player} />
        <p className="queue-drag-status" role="status">{dragTarget ? "Neuložený přesun. Uvolněním uložíte." : ""}</p>
        {!compact && <h3>Aktuální pořadí</h3>}<p id={dragHelpId} className="sr-only">Skladbu přesunete přetažením nebo pomocí šipek nahoru a dolů. K dispozici jsou také tlačítka Nahoru a Dolů.</p>
        {(!compact || needsReview > 0 || onlyNeedsReview) && <label><input ref={reviewFilterRef} type="checkbox" checked={onlyNeedsReview} onChange={event => { setOrderPage(0); setVisibleLimit(ORDER_PAGE_SIZE); setOnlyNeedsReview(event.target.checked) }} /> Zobrazit jen položky vyžadující kontrolu</label>}
        {onlyNeedsReview && playlist && !loading && <p role="status">Zobrazeno položek: {visibleEntries.length} z {playlist.entries.length}. Čísla a přesuny odpovídají celému playlistu.</p>}
        {loading && !playlist ? <p role="status">Načítání playlistu…</p> : !playlist ? <p>Playlist není dostupný. Zkuste jej obnovit.</p> : !playlist.entries.length ? <p>Playlist je prázdný.</p> : !visibleEntries.length ? <p>Žádná položka nevyžaduje kontrolu.</p> : <><ol className="article-list">{displayedEntries.map(({entry, index}) => <li key={entry.id} value={index + 1} data-playlist-entry={entry.id} data-drop={dragTarget === entry.id}>
          <button type="button" className="queue-grip" aria-label={`Přesunout ${index + 1}. skladbu ${entry.title}`} aria-describedby={dragHelpId} aria-disabled={writeLocked}
            onKeyDown={event => { const by = event.key === "ArrowUp" ? -1 : event.key === "ArrowDown" ? 1 : 0; if (!by || writeLocked || inFlight.current || index + by < 0 || index + by >= playlist.entries.length) return; event.preventDefault(); move(index, by); focusAfterChange.current = { id: entry.id, direction: "grip" } }}
            onPointerDown={event => { if (writeLocked || event.button !== 0 || !event.isPrimary || drag.current) return; event.currentTarget.setPointerCapture(event.pointerId); drag.current = { id: entry.id, revision: playlist.revision, pointerId: event.pointerId, x: event.clientX, y: event.clientY, scroller: event.currentTarget.closest<HTMLElement>('.queue-drawer, .app-shell > main') } }}
            onPointerMove={event => { if (drag.current?.pointerId !== event.pointerId) return; drag.current.x = event.clientX; drag.current.y = event.clientY; const row = document.elementFromPoint(event.clientX,event.clientY)?.closest<HTMLElement>('[data-playlist-entry]'); setDragTarget(row?.dataset.playlistEntry ?? null); if (dragFrame.current === null && drag.current.scroller) dragFrame.current = window.requestAnimationFrame(dragScroll) }}
            onPointerCancel={event => { if (drag.current?.pointerId === event.pointerId) { drag.current = null; stopDragScroll(); setDragTarget(null) } }}
            onLostPointerCapture={event => { if (drag.current?.pointerId === event.pointerId) { drag.current = null; stopDragScroll(); setDragTarget(null) } }}
            onPointerUp={event => {
              const origin = drag.current
              if (!origin || origin.pointerId !== event.pointerId) return
              drag.current = null; stopDragScroll(); setDragTarget(null)
              if (writeLocked || inFlight.current) return
              if (origin.revision !== playlist.revision) { setError('Během přesunu se pořadí změnilo. Zkontrolujte nové pořadí a opakujte přesun.'); return }
              const row = document.elementFromPoint(event.clientX,event.clientY)?.closest<HTMLElement>('[data-playlist-entry]')
              const from = playlist.entries.findIndex(item => item.id === origin.id)
              const to = playlist.entries.findIndex(item => item.id === row?.dataset.playlistEntry)
              if (from >= 0 && to >= 0 && from !== to) move(from,to-from)
            }}>⠿</button><div className="feed-row-title"><strong>{!compact && `${index + 1}. `}{entry.title}</strong></div>{compact && <><span className="queue-duration">{entry.duration_seconds > 0 ? `${Math.floor(Math.round(entry.duration_seconds) / 60)}:${String(Math.round(entry.duration_seconds) % 60).padStart(2, "0")}` : "—"}</span><button type="button" className="queue-entry-menu" aria-label={`Akce skladby ${entry.title}`} aria-expanded={expandedEntry === entry.id} onClick={() => setExpandedEntry(expandedEntry === entry.id ? null : entry.id)}><Ellipsis size={17}/></button></>}{(!compact || expandedEntry === entry.id) && <p className="queue-metadata">{recordedDurationLabel(entry.duration_seconds)} · {entry.source_title}: {entry.article_title}</p>}{entryNeedsReview(entry) && <p id={`playlist-entry-warning-${entry.id}`} className="error-message">Vyžaduje kontrolu: {[entry.duration_seconds <= 0 && 'délka není známá', !entry.approved && 'skladba není schválená', !entry.file_present && 'soubor není dostupný', !entry.lyric_current && 'text není aktuální', !entry.source_current && 'zdroj není aktuální'].filter(Boolean).join('; ')}.</p>}{(!compact || expandedEntry === entry.id) && <div className="feed-actions"><button type="button" className="subtle-button enabled-button" aria-disabled={busy || loading || player.phase !== 'idle' || !entry.approved || !entry.file_present || !entry.source_current || !entry.lyric_current} aria-label={`Přehrát playlist od ${index + 1}. skladby ${entry.title}`} onClick={() => { if (!busy && !loading && player.phase === 'idle' && entry.approved && entry.file_present && entry.source_current && entry.lyric_current) player.startFrom(entry.id) }}>Přehrát odtud</button><button type="button" className="subtle-button enabled-button" disabled={writeLocked || index === 0} data-move="up" aria-describedby={entryNeedsReview(entry) ? `playlist-entry-warning-${entry.id}` : undefined} aria-label={`Posunout ${index + 1}. skladbu ${entry.title} nahoru`} onClick={() => move(index, -1)}>Nahoru</button><button type="button" className="subtle-button enabled-button" disabled={writeLocked || index === playlist.entries.length - 1} data-move="down" aria-describedby={entryNeedsReview(entry) ? `playlist-entry-warning-${entry.id}` : undefined} aria-label={`Posunout ${index + 1}. skladbu ${entry.title} dolů`} onClick={() => move(index, 1)}>Dolů</button><button type="button" className="subtle-button enabled-button" disabled={writeLocked} aria-describedby={entryNeedsReview(entry) ? `playlist-entry-warning-${entry.id}` : undefined} aria-label={`Odebrat ${index + 1}. skladbu ${entry.title} z playlistu`} onClick={() => remove(index)}>Odebrat</button></div>}</li>)}</ol>{compact && visibleLimit < visibleEntries.length && <button ref={moreRef} type="button" onClick={() => setVisibleLimit(value => Math.min(value + ORDER_PAGE_SIZE, visibleEntries.length))}>Zobrazit další skladby</button>}{!compact && pageCount > 1 && <nav className="article-pagination" aria-label="Stránky pořadí playlistu"><button type="button" aria-disabled={busy || loading || displayedPage === 0} onClick={() => { if (!busy && !loading && displayedPage > 0) setOrderPage(displayedPage - 1) }}>Předchozí položky</button><span aria-live="polite">Strana {displayedPage + 1} z {pageCount}</span><button type="button" aria-disabled={busy || loading || displayedPage >= pageCount - 1} onClick={() => { if (!busy && !loading && displayedPage < pageCount - 1) setOrderPage(displayedPage + 1) }}>Další položky</button></nav>}</>}
        <details className="playlist-auto-add-block" open={!compact || undefined}><summary>Automatické přidávání do fronty</summary>
        <label className="playlist-auto-add"><input type="checkbox" checked={player.autoAddApproved} aria-disabled={player.rulesBusy || !!player.rulesError} onChange={event => { if (!player.rulesBusy && !player.rulesError) player.setAutoAddApproved(event.target.checked) }} /> Po schválení přidat novou skladbu na konec playlistu</label>
        <p>Průběžný zvukový tok pro OBS může nově přidané skladby přehrát.</p><details><summary>Jak pravidlo funguje</summary><p>Pravidlo platí pro další schválení. Existující skladby nepřidává zpětně, skladby neschvaluje ani nespouští přehrávání. U zdroje HLS a VLC je nutné seznam znovu načíst. Při plném playlistu zůstane schválení zachováno a skladbu bude třeba přidat po uvolnění místa.</p></details>
        </details>
        {!compact && <><h3>Přidat skladbu</h3>
        <form className="feed-form" onSubmit={event => { event.preventDefault(); search(trackQuery) }}><label htmlFor="playlist-search">Hledat schválené skladby</label><input ref={trackSearchRef} id="playlist-search" maxLength={200} value={trackQuery} onChange={event => setTrackQuery(event.target.value)} placeholder="Název, zpráva, zdroj nebo model" /><p>{appliedQuery ? <>Aktivní hledání: <strong>{appliedQuery}</strong>.</> : 'Zobrazují se všechny schválené skladby.'} Hledání rozlišuje diakritiku. Změna hledání nebo stránky zruší dosavadní výběr.</p><div className="article-pagination"><button type="submit" aria-disabled={busy || loading}>Hledat skladby</button><button type="button" aria-disabled={busy || loading || (!trackQuery && !appliedQuery)} onClick={() => { if (trackQuery || appliedQuery) search('') }}>Zrušit hledání</button></div></form>
        <form className="feed-form" onSubmit={add}><label htmlFor="playlist-track">Přidat schválenou skladbu</label><select ref={trackSelectRef} id="playlist-track" value={selected} disabled={busy || loading || !playlist || !!tracksError} onChange={event => setSelected(event.target.value)}><option value="">Vyberte skladbu</option>{choices.map(track => <option key={track.id} value={track.id}>{track.title} · {track.source_title} · {recordedDurationLabel(track.duration_seconds)} · {new Date(track.created_at).toLocaleString('cs-CZ')} · {track.id.slice(0, 8)}</option>)}</select>{!loading && playlist && !tracksError && !choices.length && <p>Na této stránce nejsou skladby dostupné pro přidání. {playlist.entries.length ? 'Mohou již být v playlistu nebo vyžadovat kontrolu.' : 'Schválené skladby mohou vyžadovat kontrolu.'}</p>}<div className="article-pagination"><button ref={newerTracksRef} type="button" className="subtle-button enabled-button" disabled={busy || loading || tracksPage === 0 || !playlist} onClick={() => { focusAfterTrackPage.current = 'newer'; setSelected(''); setTracksPage(value => value - 1) }}>Novější skladby</button><span aria-live="polite">Strana {tracksPage + 1}</span><button ref={olderTracksRef} type="button" className="subtle-button enabled-button" disabled={busy || loading || !hasMoreTracks || !playlist} onClick={() => { focusAfterTrackPage.current = 'older'; setSelected(''); setTracksPage(value => value + 1) }}>Starší skladby</button></div><button type="submit" className="primary-button" disabled={writeLocked || !!tracksError || !playlist || !selected || !choices.some(track => track.id === selected)}>Přidat do playlistu</button></form>
        </>}
      </div></section>
    {!compact && <aside className="playlist-sidebar" aria-label="Souhrn a místní adresa playlistu">
    <section className="panel articles-panel" aria-labelledby="playlist-summary"><div className="panel-heading"><h2 id="playlist-summary">Souhrn playlistu</h2></div><div className="article-content">
      {loading ? <p role="status">Načítání playlistu…</p> : !playlist ? <p>Souhrn není dostupný.</p> : <><button type="button" className="primary-button playlist-summary-play" aria-disabled={player.phase === 'starting'} onClick={() => { if (player.phase === 'idle') player.start(); else if (player.phase !== 'starting') player.toggle() }}>{player.phase === 'starting' ? 'Připravuji skladbu…' : player.phase === 'playing' ? 'Pozastavit přehrávání' : player.phase === 'paused' ? 'Pokračovat v přehrávání' : 'Přehrát playlist'}</button><dl className="studio-metrics">
        <div><dt>Celkem</dt><dd>{tracksCount(playlist.entries.length)}</dd></div>
        <div><dt>Délka jednoho průchodu</dt><dd>{totalDuration === null ? 'Nelze určit' : durationLabel(totalDuration)}</dd></div>
        <div><dt>Vyžaduje kontrolu</dt><dd>{tracksCount(needsReview)}</dd></div>
        {player.phase !== 'idle' && <div><dt>Zbývá v tomto průchodu</dt><dd>{remaining ? durationLabel(remaining.seconds) : 'Nelze určit'}</dd></div>}
      </dl><p>Údaje jsou orientační; nezaručují souvislé přehrávání ani stav externího přehrávače. {player.repeat && 'Zbývající čas nezahrnuje další průchody.'} {remaining && remaining.skipped > 0 && `Podle poslední kontroly vynecháno položek: ${remaining.skipped}.`} {playlistCheckedAt !== null ? `Poslední kontrola: ${new Date(playlistCheckedAt).toLocaleString('cs-CZ')}.` : 'Čas poslední kontroly není známý.'} {refreshPending && 'Ověřuji aktuální stav playlistu.'}</p><details><summary>Podrobnosti souhrnu</summary><dl className="studio-metrics"><div><dt>Připravené položky</dt><dd>{tracksCount(readyEntries.length)} · {readyDuration === null ? 'délku nelze určit' : durationLabel(readyDuration)}</dd></div>{player.phase === 'idle' && <div><dt>Zbývá v tomto průchodu</dt><dd>Nelze určit</dd></div>}</dl><p>Součet zahrnuje evidované délky, bez přestávek a opakování. Připravenost vychází z poslední kontroly a nezaručuje souvislé přehrávání. {playlistCheckedAt !== null ? `Poslední kontrola playlistu: ${new Date(playlistCheckedAt).toLocaleString('cs-CZ')}.` : 'Čas poslední kontroly playlistu není známý.'} Neznámá evidovaná délka vyžaduje kontrolu, ale sama nemění pravidlo přeskakování přehrávače.{refreshPending ? ' Ověřuji aktuální stav playlistu.' : refreshError && ' Aktuální stav se nepodařilo ověřit.'}</p><p>Zbývající čas je orientační pro místní přehrávač a aktuální pořadí; nezahrnuje čekání na data.{player.phase === 'paused' && ' Přehrávání je pozastaveno.'}{player.repeat && ' Opakování je zapnuto; údaj nezahrnuje další průchody.'}{remaining && remaining.skipped > 0 && ` Vynecháno položek podle poslední kontroly: ${remaining.skipped}.`} Nezahrnuje přehrávání v OBS ani jiném externím přehrávači.</p></details>
      <p role="alert">{!playlistFresh ? 'Souhrn vychází ze zastaralé nebo časově neověřitelné kontroly playlistu; aktuální připravenost není známá.' : ''}</p>
      <p role="alert">{stale&&(player.phase==='playing'||player.phase==='paused')?'Poslední kontrola playlistu nebo pravidel je zastaralá; čekám na nové ověření.':''}</p></>}
    </div></section>
    <section className="panel articles-panel playlist-rules-card"><div className="panel-heading"><h2 id="playlist-rules-title">Pravidla přehrávání</h2></div><div className="article-content">
      {(player.rulesBusy || player.rulesError) && <p role="status">{player.rulesError ? 'Pravidla nelze ověřit; pro změnu je znovu načtěte ve spodním přehrávači.' : 'Načítám nebo ukládám pravidla…'}</p>}
      <label><input type="checkbox" checked={player.repeat} aria-disabled={player.rulesBusy || !!player.rulesError} onChange={event => { if (!player.rulesBusy && !player.rulesError) player.setRepeat(event.target.checked) }} /> Opakovat playlist</label>
      <label><input type="checkbox" checked={player.skipInvalid} aria-disabled={player.rulesBusy || !!player.rulesError} onChange={event => { if (!player.rulesBusy && !player.rulesError) player.setSkipInvalid(event.target.checked) }} /> Při kontrole přeskočit neaktuální nebo chybějící skladby</label>
      <p>Schválení a dostupnost skladeb se při přehrávání kontrolují.</p>
    </div></section>
    <section className="panel articles-panel"><div className="panel-heading"><h2>Experimentální místní adresa playlistu</h2></div><div className="article-content">
      {localAddress && <><p>Adresu používejte jen na tomto počítači; místní API nevyžaduje přihlášení. Externí přehrávač běží nezávisle na NewsRS, proto je nepouštějte současně.</p><details><summary>Jak funguje místní playlist</summary><p>Přehrávač M3U načte aktuální pořadí; pozdější změny je třeba načíst znovu. Před každým stažením skladby se kontroluje schválení a soubor. NewsRS nezná stav ani polohu externího přehrávače. Funkce zatím nebyla ověřena ve Flatpaku ani při vysílání.</p></details></>}
      {localAddress ? <label htmlFor="local-playlist-url">Adresa M3U<input id="local-playlist-url" readOnly value={localAddress} onFocus={event => event.currentTarget.select()} /></label> : <p>{window.location.hostname === 'newsrs.localhost' ? 'V režimu s přihlášením není adresa M3U pro externí přehrávač dostupná.' : 'Místní adresu lze zobrazit pouze při přístupu přes místní HTTP rozhraní.'}</p>}
    </div></section>
    </aside>}
    </div>
  </>
}
