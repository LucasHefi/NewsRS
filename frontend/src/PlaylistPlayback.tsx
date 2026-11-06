import { useEffect, useRef, useState, type RefObject } from 'react'
import { Headphones, Pause, Play, SkipBack, SkipForward, Square } from 'lucide-react'
import { apiRequest } from './api'
import { chooseEntry, Unplayable } from './playlistRules'
import { PlaybackLease } from './playbackLease'
import { PlaybackWatchdog } from './playbackWatchdog'
import { isPlaylist, type Entry } from './playlistValidation'

type Phase = 'idle' | 'starting' | 'playing' | 'paused'
type SavedRules = { repeat: boolean; skip_invalid: boolean; auto_add_approved: boolean; revision: number }
export type PlaylistPlayer = {
  audioRef: RefObject<HTMLAudioElement | null>; phase: Phase; current: Entry | null; time: number; duration: number | null
  volume: number; setVolume: (value: number) => void
  repeat: boolean; setRepeat: (value: boolean) => void; skipInvalid: boolean; setSkipInvalid: (value: boolean) => void
  autoAddApproved: boolean; setAutoAddApproved: (value: boolean) => void
  rulesBusy: boolean; rulesError: string; reloadRules: () => void
  message: string; error: string; start: () => void; startFrom: (id: string) => void; seek: (seconds: number) => void; toggle: () => void; stop: () => void; next: () => void; previous: () => void
  ended: () => void; updated: () => void; paused: () => void; failed: () => void
}
const LOCK_NAME = 'newsrs-playlist-playback-v1'

function rulesProblem(reason: unknown, fallback: string, saving = false) {
  if (reason instanceof DOMException && reason.name === 'TimeoutError') return saving
    ? 'Uložení pravidel trvá příliš dlouho a jeho výsledek není znám. Načtěte pravidla znovu.'
    : 'Načítání pravidel trvá příliš dlouho. Načtěte je znovu.'
  if (reason instanceof TypeError) return 'Spojení s aplikací selhalo; načtěte pravidla znovu.'
  return reason instanceof Error ? reason.message : fallback
}

/** Aborting must also release callers waiting on a browser play promise. */
function playUntilAborted(audio: HTMLAudioElement, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const abort = () => { cleanup(); reject(new DOMException('Přehrávání bylo ukončeno.', 'AbortError')) }
    const cleanup = () => signal.removeEventListener('abort', abort)
    signal.addEventListener('abort', abort, { once: true })
    if (signal.aborted) { abort(); return }
    try { void audio.play().then(() => { cleanup(); resolve() }, error => { cleanup(); reject(error) }) }
    catch (error) { cleanup(); reject(error) }
  })
}

export function usePlaylistPlayback(): PlaylistPlayer {
  const audioRef = useRef<HTMLAudioElement>(null)
  const generation = useRef(0)
  const release = useRef<(() => void) | null>(null)
  const serverLease = useRef<PlaybackLease | null>(null)
  const controller = useRef<AbortController | null>(null)
  const requesting = useRef(false)
  const active = useRef<Entry | null>(null)
  const advancing = useRef(false)
  const resuming = useRef(false)
  const rule = useRef({ repeat: false, skipInvalid: false, autoAddApproved: false })
  const rulesRevision = useRef<number | null>(null)
  const rulesRequest = useRef<AbortController | null>(null)
  const rulesBusyRef = useRef(false)
  const [phase, setPhase] = useState<Phase>('idle')
  const phaseRef = useRef<Phase>('idle')
  const [current, setCurrent] = useState<Entry | null>(null)
  const [time, setTime] = useState(0)
  const [duration, setDuration] = useState<number | null>(null)
  const [volume, setVolumeState] = useState(100)
  const [repeat, setRepeatState] = useState(false)
  const [skipInvalid, setSkipInvalidState] = useState(false)
  const [autoAddApproved, setAutoAddApprovedState] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [rulesBusy, setRulesBusy] = useState(true)
  const [rulesError, setRulesError] = useState('')

  function transition(next: Phase) {
    phaseRef.current = next
    setPhase(next)
  }

  function checkedRules(value: unknown): SavedRules {
    if (!value || typeof value !== 'object') throw new Error('Pravidla nelze ověřit.')
    const data = value as Partial<SavedRules>
    if (typeof data.repeat !== 'boolean' || typeof data.skip_invalid !== 'boolean' || typeof data.auto_add_approved !== 'boolean' ||
        !Number.isSafeInteger(data.revision) || (data.revision as number) < 0 || (data.revision as number) > 2_147_483_647)
      throw new Error('Pravidla nelze ověřit.')
    return data as SavedRules
  }
  function applyRules(data: SavedRules) {
    rule.current = { repeat: data.repeat, skipInvalid: data.skip_invalid, autoAddApproved: data.auto_add_approved }
    rulesRevision.current = data.revision
    setRepeatState(data.repeat); setSkipInvalidState(data.skip_invalid); setAutoAddApprovedState(data.auto_add_approved)
  }
  async function loadRules() {
    if (rulesBusyRef.current) return
    const request = new AbortController()
    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(10000)])
    rulesBusyRef.current = true; rulesRequest.current = request; setRulesBusy(true); setRulesError('')
    try {
      const response = await apiRequest('/api/v1/playlist/rules', { cache: 'no-store', signal })
      const data = checkedRules(await response.json())
      signal.throwIfAborted()
      if (!request.signal.aborted) applyRules(data)
    } catch (reason) {
      if (!request.signal.aborted) setRulesError(rulesProblem(reason, 'Pravidla nelze načíst.'))
    } finally {
      if (rulesRequest.current === request) {
        rulesRequest.current = null; rulesBusyRef.current = false
        if (!request.signal.aborted) setRulesBusy(false)
      }
    }
  }
  async function saveRules(next: { repeat: boolean; skipInvalid: boolean; autoAddApproved: boolean }) {
    if (rulesBusyRef.current || rulesRevision.current === null || rulesError) return
    const request = new AbortController()
    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(10000)])
    const previousRevision = rulesRevision.current
    rulesBusyRef.current = true; rulesRequest.current = request; setRulesBusy(true); setRulesError('')
    try {
      const response = await apiRequest('/api/v1/playlist/rules', {
        method: 'PUT', signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ repeat: next.repeat, skip_invalid: next.skipInvalid, auto_add_approved: next.autoAddApproved, expected_revision: previousRevision }),
      })
      const data = checkedRules(await response.json())
      signal.throwIfAborted()
      if (data.revision !== previousRevision + 1 || data.repeat !== next.repeat || data.skip_invalid !== next.skipInvalid || data.auto_add_approved !== next.autoAddApproved)
        throw new Error('Uložení pravidel nelze ověřit; načtěte je znovu.')
      if (!request.signal.aborted) applyRules(data)
    } catch (reason) {
      if (!request.signal.aborted) setRulesError(rulesProblem(reason, 'Pravidla nelze uložit; načtěte je znovu.', true))
    } finally {
      if (rulesRequest.current === request) {
        rulesRequest.current = null; rulesBusyRef.current = false
        if (!request.signal.aborted) setRulesBusy(false)
      }
    }
  }
  useEffect(() => {
    void loadRules()
    return () => { rulesRequest.current?.abort(); rulesRequest.current = null; rulesBusyRef.current = false }
  }, [])

  function finish(text = '', failure = false) {
    generation.current++
    active.current = null; advancing.current = false; resuming.current = false; requesting.current = false
    controller.current?.abort(); controller.current = null
    serverLease.current?.close(); serverLease.current = null
    const audio = audioRef.current
    if (audio) { audio.pause(); audio.removeAttribute('src'); audio.load() }
    release.current?.(); release.current = null
    setCurrent(null); setTime(0); setDuration(null); transition('idle')
    setMessage(failure ? '' : text); setError(failure ? text : '')
  }
  useEffect(() => () => {
    generation.current++; active.current = null
    controller.current?.abort(); controller.current = null
    serverLease.current?.close(); serverLease.current = null
    const audio = audioRef.current
    if (audio) { audio.pause(); audio.removeAttribute('src'); audio.load() }
    release.current?.(); release.current = null
  }, [])

  useEffect(() => {
    const revalidate = () => { if (document.visibilityState === 'visible') serverLease.current?.checkNow() }
    document.addEventListener('visibilitychange', revalidate)
    return () => document.removeEventListener('visibilitychange', revalidate)
  }, [])

  useEffect(() => {
    if (phase !== 'playing' || !current) return
    const watchdog = new PlaybackWatchdog()
    const token = generation.current
    const timer = window.setInterval(() => {
      const audio = audioRef.current
      if (generation.current !== token || active.current?.id !== current.id || !audio) return
      if (watchdog.sample(performance.now(), audio.currentTime, document.visibilityState === 'visible', !audio.paused && !audio.ended))
        finish('Čas přehrávání se delší dobu neposouval. Přehrávání se zastavilo; zkontrolujte skladbu a spojení.', true)
    }, 5000)
    return () => window.clearInterval(timer)
  }, [phase, current?.id])

  useEffect(() => {
    if (phase !== 'starting') return
    const token = generation.current
    const timer = window.setTimeout(() => {
      if (generation.current === token && phaseRef.current === 'starting')
        finish('Příprava přehrávání trvá příliš dlouho. Přehrávání se zastavilo; zkontrolujte skladbu a spojení.', true)
    }, 20000)
    return () => window.clearTimeout(timer)
  }, [phase])

  async function playlist(): Promise<Entry[]> {
    const response = await apiRequest('/api/v1/playlist', { cache: 'no-store', signal: controller.current?.signal })
    const result: unknown = await response.json()
    if (!isPlaylist(result)) throw new Error('Odpověď playlistu není platná. Přehrávání se zastavilo.')
    return result.entries
  }
  function playable(entry: Entry) { return entry.approved && entry.file_present && entry.source_current && entry.lyric_current }
  async function playEntry(entry: Entry, token: number) {
    if (!playable(entry)) throw new Unplayable()
    const path = `/api/v1/playlist/entries/${encodeURIComponent(entry.id)}/audio`
    const verified = await fetch(path, { method: 'HEAD', cache: 'no-store', signal: controller.current?.signal })
    if (verified.status === 404 || verified.status === 409) throw new Unplayable()
    if (!verified.ok) throw new Error('Skladbu nelze ověřit; přehrávání se zastavilo.')
    if (generation.current !== token) return 'cancelled' as const
    const audio = audioRef.current
    if (!audio) throw new Error('Přehrávač není dostupný.')
    active.current = entry; setCurrent(entry); setTime(0); setDuration(null); setError(''); setMessage('')
    audio.src = path
    try {
      const signal = controller.current?.signal
      if (!signal) throw new Error('Přehrávání bylo ukončeno.')
      await playUntilAborted(audio, signal)
      if (generation.current !== token) return 'cancelled' as const
      if (audio.paused) { transition('paused'); setMessage('Přehrávání je pozastavené.'); return 'paused' as const }
      transition('playing'); serverLease.current?.reportPlaying(entry.id)
      return 'playing' as const
    } catch (err) {
      if (generation.current !== token) return 'cancelled' as const
      if (err instanceof DOMException && err.name === 'NotAllowedError') {
        transition('paused'); setMessage('Pro spuštění použijte tlačítko Přehrát.')
        return 'paused' as const
      } else {
        throw new Error('Zvukový soubor se nepodařilo přehrát.')
      }
    }
  }
  async function choose(entries: Entry[], currentIndex: number | null, token: number, startAt: number | null = null,
                        direction: 'forward' | 'backward' = 'forward') {
    const options = { ...rule.current }
    const result = await chooseEntry(entries, currentIndex, options.repeat, options.skipInvalid,
                                     entry => playEntry(entry, token), () => generation.current !== token, startAt, direction)
    if (result.played && result.skipped) setMessage(`Přeskočeno skladeb vyžadujících kontrolu: ${result.skipped}.${result.phase === 'paused' ? ' Pro spuštění použijte tlačítko Přehrát.' : ''}`)
    return result.played
  }
  function launch(entryId: string | null = null) {
    if (release.current || requesting.current || phase !== 'idle') return
    if (rulesBusyRef.current && rulesRevision.current === null) { setError('Počkejte na načtení pravidel přehrávání.'); return }
    if (!navigator.locks) { setError('Tento prohlížeč nepodporuje bezpečné řízení přehrávání mezi kartami.'); return }
    const token = ++generation.current
    requesting.current = true
    controller.current = new AbortController()
    setError(''); setMessage(''); transition('starting')
    void navigator.locks.request(LOCK_NAME, { ifAvailable: true }, async lock => {
      if (generation.current !== token) return
      if (!lock) { requesting.current = false; controller.current = null; transition('idle'); setError('Playlist se již přehrává v jiné kartě tohoto prohlížeče.'); return }
      let unlock!: () => void
      const held = new Promise<void>(resolve => { unlock = resolve })
      release.current = unlock
      requesting.current = false
      try {
        const lease = new PlaybackLease(reason => {
          if (generation.current === token) finish(reason === 'not_playable' ? 'Skladba, její text nebo zdroj již nejsou schválené či dostupné, případně byla odebrána z playlistu. Přehrávání se zastavilo.' : 'Spojení pro řízení přehrávání selhalo; přehrávání se zastavilo.', true)
        })
        serverLease.current = lease
        if (!await lease.acquire() || generation.current !== token) { lease.close(); return }
        const entries = await playlist()
        if (generation.current !== token) return
        if (!entries.length) { finish('Playlist je prázdný.'); return }
        const startAt = entryId === null ? null : entries.findIndex(entry => entry.id === entryId)
        if (startAt === -1) { finish('Vybraná skladba už není v playlistu. Obnovte seznam.'); return }
        await choose(entries, null, token, startAt)
        if (generation.current === token) await held
      } catch (err) {
        if (generation.current === token) finish(err instanceof TypeError ? 'Spojení s aplikací selhalo; přehrávání se zastavilo.' : err instanceof Error ? err.message : 'Přehrávání nelze spustit.', true)
      } finally {
        if (generation.current === token) { release.current = null; transition('idle') }
      }
    }).catch(() => { if (generation.current === token) finish('Přehrávač nelze bezpečně spustit.', true) })
  }
  function toggle() {
    const audio = audioRef.current
    if (!audio || !active.current || resuming.current) return
    if (!audio.paused) { serverLease.current?.reportPlaying(null); audio.pause(); transition('paused') }
    else {
      const token = generation.current
      const entryId = active.current.id
      resuming.current = true; transition('starting'); setError(''); setMessage('Ověřuji skladbu před pokračováním…')
      void (async () => {
        try {
          const response = await fetch(`/api/v1/playlist/entries/${encodeURIComponent(entryId)}/audio`, { method: 'HEAD', cache: 'no-store', signal: controller.current?.signal })
          if (generation.current !== token || active.current?.id !== entryId) return
          if (response.status === 404 || response.status === 409) { finish('Skladba, její text nebo zdroj již nejsou schválené či dostupné, případně byla odebrána z playlistu. Přehrávání se zastavilo.', true); return }
          if (!response.ok) throw new Error('Skladbu nelze ověřit; přehrávání se zastavilo.')
          const signal = controller.current?.signal
          if (!signal) throw new Error('Přehrávání bylo ukončeno.')
          await playUntilAborted(audio, signal)
          if (generation.current === token && active.current?.id === entryId) {
            if (audio.paused) { transition('paused'); setMessage('Přehrávání je pozastavené.') }
            else { transition('playing'); setMessage(''); serverLease.current?.reportPlaying(entryId) }
          }
        } catch (error) {
          if (generation.current !== token || active.current?.id !== entryId) return
          if (error instanceof DOMException && error.name === 'NotAllowedError') { transition('paused'); setMessage('Pro spuštění použijte tlačítko Přehrát.') }
          else finish(error instanceof Error && error.message.startsWith('Skladbu nelze ověřit') ? error.message : 'Skladbu se nepodařilo ověřit nebo přehrát; přehrávání se zastavilo.', true)
        } finally {
          if (generation.current === token) resuming.current = false
        }
      })()
    }
  }
  async function move(direction: 'forward' | 'backward') {
    if (!active.current || advancing.current || resuming.current || !release.current) return
    advancing.current = true
    const token = generation.current
    const previous = active.current.id
    serverLease.current?.reportPlaying(null)
    audioRef.current?.pause(); transition('starting'); setError(''); setMessage('')
    try {
      const entries = await playlist()
      if (generation.current !== token) return
      const index = entries.findIndex(entry => entry.id === previous)
      if (index < 0) { finish('Aktuální skladba byla z playlistu odebrána.'); return }
      if (!await choose(entries, index, token, null, direction) && generation.current === token) finish('Playlist dohrál.')
    } catch (err) {
      if (generation.current === token) finish(err instanceof TypeError ? 'Spojení s aplikací selhalo; přehrávání se zastavilo.' : err instanceof Error ? err.message : 'Skladbu nelze přehrát.', true)
    } finally { if (generation.current === token) advancing.current = false }
  }
  function updated() {
    const audio = audioRef.current
    if (audio && active.current) { setTime(audio.currentTime); setDuration(Number.isFinite(audio.duration) ? audio.duration : null) }
  }
  function seek(seconds: number) {
    const audio = audioRef.current
    if (!audio || !active.current || !Number.isFinite(seconds) || !Number.isFinite(audio.duration) || audio.duration <= 0) return
    try { audio.currentTime = Math.min(audio.duration, Math.max(0, seconds)); updated() }
    catch { setError('V této skladbě se nepodařilo změnit pozici.') }
  }
  function paused() {
    const audio = audioRef.current
    if (audio?.paused && active.current && !advancing.current && !resuming.current) {
      serverLease.current?.reportPlaying(null); transition('paused')
    }
  }
  function failed() { if (active.current) finish('Zvukový soubor se nepodařilo načíst. Zkontrolujte skladbu a její zdroj.', true) }
  function setVolume(value: number) {
    const bounded = Math.max(0, Math.min(100, value))
    setVolumeState(bounded)
    if (audioRef.current) audioRef.current.volume = bounded / 100
  }
  function setRepeat(value: boolean) { void saveRules({ ...rule.current, repeat: value }) }
  function setSkipInvalid(value: boolean) { void saveRules({ ...rule.current, skipInvalid: value }) }
  function setAutoAddApproved(value: boolean) { void saveRules({ ...rule.current, autoAddApproved: value }) }
  return { audioRef, phase, current, time, duration, volume, setVolume, repeat, setRepeat, skipInvalid, setSkipInvalid, autoAddApproved, setAutoAddApproved,
    rulesBusy, rulesError, reloadRules: () => void loadRules(), message, error, start: () => launch(), startFrom: id => launch(id), seek, toggle, stop: () => finish('Přehrávání zastaveno.'), next: () => void move('forward'), previous: () => void move('backward'), ended: () => void move('forward'), updated, paused, failed }
}

function formatTime(value: number) {
  const seconds = Math.max(0, Math.floor(value))
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

export function PlaybackControls({ player }: { player: PlaylistPlayer }) {
  return <div className="player-empty"><div className="album-placeholder" aria-hidden="true"><Headphones size={36} /></div><div className="player-content">
    <p className="eyebrow">PŘEHRÁVAČ</p><h2 id="player-title">{player.current?.title || 'Přehrávání playlistu'}</h2>
    <p>{player.phase === 'starting' ? 'Připravuji skladbu…' : player.current ? `${player.phase === 'playing' ? 'Přehrává se' : 'Pozastaveno'} · ${formatTime(player.time)} / ${player.duration === null ? '—' : formatTime(player.duration)}` : 'Playlist spustíte od první skladby.'}</p>
    <div className="player-actions">{player.phase === 'idle' ? <button type="button" className="player-primary" onClick={player.start}><Play size={16} aria-hidden /> Přehrát playlist</button> : <><button type="button" className="player-icon" aria-label="Předchozí skladba" title="Předchozí skladba" disabled={player.phase === 'starting'} onClick={player.previous}><SkipBack size={18} aria-hidden /></button><button type="button" className="player-primary" disabled={player.phase === 'starting'} onClick={player.toggle}>{player.phase === 'playing' ? <><Pause size={16} aria-hidden /> Pozastavit</> : <><Play size={16} aria-hidden /> Přehrát</>}</button><button type="button" className="player-icon" aria-label="Další skladba" title="Další skladba" disabled={player.phase === 'starting'} onClick={player.next}><SkipForward size={18} aria-hidden /></button><button type="button" className="player-icon" aria-label="Zastavit" title="Zastavit" onClick={player.stop}><Square size={16} aria-hidden /></button></>}</div>
    <div className="player-sliders"><label className="player-seek"><span>Pozice ve skladbě</span><input type="range" min="0" max={player.duration ?? 0} step="0.1" value={Math.min(player.time, player.duration ?? 0)} disabled={!player.current || player.duration === null || player.duration <= 0 || player.phase === 'starting'} onChange={event => player.seek(Number(event.target.value))} aria-valuetext={`${formatTime(player.time)} z ${player.duration === null ? 'neznámé délky' : formatTime(player.duration)}`} /></label>
    <label className="player-volume"><span>Hlasitost · {player.volume} %</span><input type="range" min="0" max="100" value={player.volume} onChange={event => player.setVolume(Number(event.target.value))} /></label></div>
    {player.rulesBusy && <p role="status">Načítám nebo ukládám pravidla…</p>}{player.rulesError && <p role="alert" className="error-message">{player.rulesError} Přehrávač používá poslední načtená pravidla; pokud je dosud nenačetl, všechny volby jsou vypnuté. Pravidla lze znovu načíst níže.</p>}
    <details className="playback-settings"><summary>Pravidla přehrávání{player.rulesError ? ' · stav nelze ověřit' : player.repeat || player.skipInvalid ? ` · ${[player.repeat && 'opakování', player.skipInvalid && 'přeskakování'].filter(Boolean).join(', ')}` : ''}</summary><div className="playback-rules"><label><input type="checkbox" checked={player.repeat} disabled={player.rulesBusy || !!player.rulesError} onChange={event => player.setRepeat(event.target.checked)} /> Opakovat playlist</label><label><input type="checkbox" checked={player.skipInvalid} disabled={player.rulesBusy || !!player.rulesError} onChange={event => player.setSkipInvalid(event.target.checked)} /> Při kontrole přeskočit neaktuální nebo chybějící skladby</label><button type="button" className="subtle-button enabled-button" disabled={player.rulesBusy} onClick={player.reloadRules}>Načíst pravidla znovu</button><p>Předchozí skladba se vybírá podle aktuálního pořadí. Na první skladbě se bez opakování přehraje znovu, s opakováním se přejde na poslední. Předchozí i další skladba se spustí také z pozastaveného stavu. Pravidla se automaticky ukládají pro tuto knihovnu a platí při dalším výběru v tomto přehrávači. Změny z jiného okna načtete tlačítkem výše. Po restartu se přehrávání samo nespustí. Při hraní se schválení průběžně kontroluje; po pauze se skladba ověří znovu. Zjištěná změna nebo chyba přehrávání ho zastaví. Kontrola nemusí být okamžitá. Externí přehrávání je nezávislé.</p></div></details>
    {player.message && <p role="status">{player.message}</p>}{player.error && <p role="alert" className="error-message">{player.error}</p>}
  </div></div>
}
