import { Cover } from './Cover'
import { useEffect, useRef, useState, type RefObject } from 'react'
import { Pause, Play, Repeat, SkipBack, SkipForward, Square, Volume2 } from 'lucide-react'
import { apiRequest } from './api'
import { chooseEntry, Unplayable } from './playlistRules'
import { PlaybackLease, type LocalCommand } from './playbackLease'
import { PlaybackWatchdog } from './playbackWatchdog'
import { DevicePlaylistTransport, playlistDevice, type DeviceTrackState } from './devicePlaylistTransport'
import { isPlaylist, type Entry } from './playlistValidation'
import { PlaybackTimeline } from './PlaybackTimeline'
import { PlaybackSpectrum } from './PlaybackSpectrum'

type Phase = 'idle' | 'starting' | 'playing' | 'paused'
type TransitionMode = 'off' | 'short' | 'medium' | 'long' | 'random'
type StartCommand = { request_id:string; claim:string; player_id:string; entry_id:string; transition:number; playlist_revision:number; rules_revision:number; lease_epoch:number }
type SavedRules = { repeat: boolean; skip_invalid: boolean; auto_add_approved: boolean; revision: number }
export type PlaylistPlayer = {
  audioRef: RefObject<HTMLAudioElement | null>; phase: Phase; buffering: boolean; bufferNotice: string; current: Entry | null; time: number; duration: number | null
  nativeOutput: boolean; volume: number; setVolume: (value: number) => void
  transitionMode: TransitionMode; setTransitionMode: (value: TransitionMode) => void
  repeat: boolean; setRepeat: (value: boolean) => void; skipInvalid: boolean; setSkipInvalid: (value: boolean) => void
  autoAddApproved: boolean; setAutoAddApproved: (value: boolean) => void
  rulesBusy: boolean; rulesError: string; rulesCheckedAt:number|null; reloadRules: () => void
  message: string; error: string; start: () => void; startFrom: (id: string) => void; seek: (seconds: number) => Promise<boolean>; toggle: () => void; stop: () => void; next: () => void; previous: () => void
  ended: () => void; updated: () => void; paused: () => void; failed: () => void; waiting: () => void; playing: () => void
}
const LOCK_NAME = 'newsrs-playlist-playback-v1'
const TRANSITION_KEY = 'newsrs-playlist-transition-v1'
const observationStillCurrent=(started:number)=>{const age=Date.now()-started;return age>=-2000&&age<=30000}
const transitionSeconds: Record<Exclude<TransitionMode, 'off'|'random'>, number> = { short: 2, medium: 4, long: 8 }
function storedTransitionMode(): TransitionMode {
  try {
    const value = localStorage.getItem(TRANSITION_KEY)
    return value === 'short' || value === 'medium' || value === 'long' || value === 'random' ? value : 'off'
  } catch { return 'off' }
}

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
  const device = useRef<DevicePlaylistTransport | null>(null)
  const deviceProgress = useRef<DeviceTrackState | null>(null)
  const [nativeOutput, setNativeOutput] = useState(false)
  const localPlayerId = useRef<string | null>(null)
  const localTransition = useRef(0)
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
  const rulesEpoch = useRef(0)
  const rulesBusyRef = useRef(false)
  const rulesSettled = useRef<Promise<void> | null>(null)
  const finishRules = useRef<(() => void) | null>(null)
  const rulesErrorRef = useRef('')
  const [phase, setPhase] = useState<Phase>('idle')
  const [buffering, setBuffering] = useState(false)
  const bufferingRef = useRef(false)
  const [bufferNotice, setBufferNotice] = useState('')
  const phaseRef = useRef<Phase>('idle')
  const [current, setCurrent] = useState<Entry | null>(null)
  const [time, setTime] = useState(0)
  const [duration, setDuration] = useState<number | null>(null)
  const [volume, setVolumeState] = useState(100)
  const volumeRef = useRef(100)
  const [transitionMode, setTransitionModeState] = useState<TransitionMode>(storedTransitionMode)
  const transitionModeRef = useRef<TransitionMode>(storedTransitionMode())
  const fadeTimer = useRef<number | null>(null)
  const fadeStartedFor = useRef<string | null>(null)
  const fadeSecondsForEntry = useRef(0)
  const fadeProgress = useRef(1)
  const [repeat, setRepeatState] = useState(false)
  const [skipInvalid, setSkipInvalidState] = useState(false)
  const [autoAddApproved, setAutoAddApprovedState] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [rulesBusy, setRulesBusy] = useState(true)
  const [rulesError, setRulesError] = useState('')
  const [rulesCheckedAt,setRulesCheckedAt]=useState<number|null>(null)

  function transition(next: Phase) {
    if (next !== 'playing') { bufferingRef.current=false; setBuffering(false); setBufferNotice('') }
    if (phaseRef.current !== next) localTransition.current++
    phaseRef.current = next
    setPhase(next)
    serverLease.current?.checkNow()
  }
  function clearFade(restoreVolume = false) {
    if (fadeTimer.current !== null) window.clearInterval(fadeTimer.current)
    fadeTimer.current = null
    if (restoreVolume && audioRef.current) audioRef.current.volume = volumeRef.current / 100
    fadeProgress.current = 1
  }
  function beginFade(direction: 'in'|'out', seconds: number) {
    const audio = audioRef.current
    if (!audio || device.current || seconds <= 0) return
    clearFade()
    const started = performance.now()
    const duration = Math.max(250, seconds * 1000)
    const update = () => {
      const progress = Math.min(1, (performance.now() - started) / duration)
      fadeProgress.current = direction === 'in' ? progress : 1 - progress
      audio.volume = volumeRef.current / 100 * fadeProgress.current
      if (progress >= 1) {
        clearFade()
        if (direction === 'out') audio.volume = 0
      }
    }
    update()
    fadeTimer.current = window.setInterval(update, 40)
  }
  function selectedTransitionSeconds(): number {
    const mode = transitionModeRef.current
    if (mode === 'off') return 0
    if (mode === 'random') return [2, 4, 8][Math.floor(Math.random() * 3)]
    return transitionSeconds[mode]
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
    setRulesCheckedAt(Date.now())
    setRepeatState(data.repeat); setSkipInvalidState(data.skip_invalid); setAutoAddApprovedState(data.auto_add_approved)
  }
  function beginRules() {
    rulesBusyRef.current = true
    rulesSettled.current = new Promise<void>(resolve => { finishRules.current = resolve })
  }
  function endRules() {
    rulesBusyRef.current = false
    finishRules.current?.(); finishRules.current = null; rulesSettled.current = null
  }
  function rulesFailure(value: string) { rulesErrorRef.current = value; setRulesError(value) }
  async function loadRules(background = false) {
    if (rulesBusyRef.current) { await rulesSettled.current; return }
    const started=Date.now()
    const epoch=rulesEpoch.current
    const request = new AbortController()
    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(10000)])
    const showBusy = !background || rulesRevision.current === null || !!rulesErrorRef.current
    beginRules(); rulesRequest.current = request; if (showBusy) setRulesBusy(true); rulesFailure('')
    try {
      const response = await apiRequest('/api/v1/playlist/rules', { cache: 'no-store', signal })
      const data = checkedRules(await response.json())
      signal.throwIfAborted()
      if(!observationStillCurrent(started))throw new Error('Odpověď pravidel přišla příliš pozdě; načtěte je znovu.')
      if(epoch!==rulesEpoch.current)throw new Error('Podmínky načtení pravidel se změnily; načtěte je znovu.')
      if (rulesRevision.current !== null && data.revision < rulesRevision.current) throw new Error('Načtená verze pravidel je starší; stav nelze ověřit.')
      if (!request.signal.aborted) applyRules(data)
    } catch (reason) {
      if (!request.signal.aborted) rulesFailure(rulesProblem(reason, 'Pravidla nelze načíst.'))
    } finally {
      if (rulesRequest.current === request) {
        rulesRequest.current = null; endRules()
        if (showBusy && !request.signal.aborted) setRulesBusy(false)
      }
    }
  }
  async function saveRules(next: { repeat: boolean; skipInvalid: boolean; autoAddApproved: boolean }) {
    if (rulesBusyRef.current || rulesRevision.current === null || rulesErrorRef.current) return
    const started=Date.now()
    const epoch=rulesEpoch.current
    const request = new AbortController()
    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(10000)])
    const previousRevision = rulesRevision.current
    beginRules(); rulesRequest.current = request; setRulesBusy(true); rulesFailure('')
    try {
      const response = await apiRequest('/api/v1/playlist/rules', {
        method: 'PUT', signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ repeat: next.repeat, skip_invalid: next.skipInvalid, auto_add_approved: next.autoAddApproved, expected_revision: previousRevision }),
      })
      const data = checkedRules(await response.json())
      signal.throwIfAborted()
      if(!observationStillCurrent(started))throw new Error('Výsledek uložení přišel příliš pozdě; načtěte pravidla znovu.')
      if(epoch!==rulesEpoch.current)throw new Error('Výsledek uložení nelze po změně viditelnosti ověřit; načtěte pravidla znovu.')
      if (data.revision !== previousRevision + 1 || data.repeat !== next.repeat || data.skip_invalid !== next.skipInvalid || data.auto_add_approved !== next.autoAddApproved)
        throw new Error('Uložení pravidel nelze ověřit; načtěte je znovu.')
      if (!request.signal.aborted) applyRules(data)
    } catch (reason) {
      if (!request.signal.aborted) rulesFailure(rulesProblem(reason, 'Pravidla nelze uložit; načtěte je znovu.', true))
    } finally {
      if (rulesRequest.current === request) {
        rulesRequest.current = null; endRules()
        if (!request.signal.aborted) setRulesBusy(false)
      }
    }
  }
  useEffect(() => {
    let disposed=false
    void loadRules()
    const timer = window.setInterval(() => { if (!document.hidden) void loadRules(true) }, 10000)
    const revalidate=()=>{const epoch=++rulesEpoch.current;rulesFailure('Pravidla po změně viditelnosti nebo zaměření znovu ověřuji.')
      void (async()=>{if(rulesBusyRef.current)await rulesSettled.current;if(!disposed&&!document.hidden&&epoch===rulesEpoch.current)await loadRules()})()}
    const onVisibility=()=>{if(document.hidden){rulesEpoch.current++;rulesFailure('Pravidla po skrytí stránky nejsou ověřena.')}else revalidate()}
    const onFocus=()=>{if(!document.hidden)revalidate()}
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('focus',onFocus)
    return () => { disposed=true;window.clearInterval(timer); window.removeEventListener('focus',onFocus); document.removeEventListener('visibilitychange', onVisibility); rulesRequest.current?.abort(); rulesRequest.current = null; endRules() }
  }, [])

  function finish(text = '', failure = false) {
    generation.current++
    active.current = null; advancing.current = false; resuming.current = false; requesting.current = false
    controller.current?.abort(); controller.current = null
    device.current?.close(); device.current = null; deviceProgress.current = null
    serverLease.current?.close(); serverLease.current = null
    const audio = audioRef.current
    clearFade()
    fadeStartedFor.current = null
    if (audio) { audio.volume = volumeRef.current / 100; audio.pause(); audio.removeAttribute('src'); audio.load() }
    release.current?.(); release.current = null
    setCurrent(null); setTime(0); setDuration(null); setNativeOutput(false); transition('idle')
    setMessage(failure ? '' : text); setError(failure ? text : '')
  }
  useEffect(() => () => {
    generation.current++; active.current = null
    controller.current?.abort(); controller.current = null
    device.current?.close(); device.current = null; deviceProgress.current = null
    serverLease.current?.close(); serverLease.current = null
    const audio = audioRef.current
    clearFade()
    if (audio) { audio.volume = volumeRef.current / 100; audio.pause(); audio.removeAttribute('src'); audio.load() }
    release.current?.(); release.current = null
  }, [])

  useEffect(() => {
    const revalidate = () => { if (document.visibilityState === 'visible') serverLease.current?.checkNow() }
    document.addEventListener('visibilitychange', revalidate)
    return () => document.removeEventListener('visibilitychange', revalidate)
  }, [])

  useEffect(() => {
    if (phase !== 'playing' || !current || nativeOutput) return
    const watchdog = new PlaybackWatchdog()
    const token = generation.current
    const timer = window.setInterval(() => {
      const audio = audioRef.current
      if (generation.current !== token || active.current?.id !== current.id || !audio) return
      if (watchdog.sample(performance.now(), audio.currentTime, document.visibilityState === 'visible', !audio.paused && !audio.ended))
        finish('Čas přehrávání se delší dobu neposouval. Přehrávání se zastavilo; zkontrolujte skladbu a spojení.', true)
    }, 5000)
    return () => window.clearInterval(timer)
  }, [phase, current?.id, nativeOutput])

  useEffect(() => {
    if (phase !== 'starting') return
    const token = generation.current
    const timer = window.setTimeout(() => {
      if (generation.current === token && phaseRef.current === 'starting')
        finish('Příprava přehrávání trvá příliš dlouho. Přehrávání se zastavilo; zkontrolujte skladbu a spojení.', true)
    }, 20000)
    return () => window.clearTimeout(timer)
  }, [phase])

  async function playlist(expectedRevision?: number): Promise<Entry[]> {
    const response = await apiRequest('/api/v1/playlist', { cache: 'no-store', signal: controller.current?.signal })
    const result: unknown = await response.json()
    if (!isPlaylist(result)) throw new Error('Odpověď playlistu není platná. Přehrávání se zastavilo.')
    if (expectedRevision !== undefined && result.revision !== expectedRevision) throw new Error('Playlist se mezitím změnil.')
    return result.entries
  }
  function playable(entry: Entry) { return entry.approved && entry.file_present && entry.source_current && entry.lyric_current }
  function syncDevice(state: DeviceTrackState) {
    deviceProgress.current = state
    setTime(state.position); setDuration(state.duration)
  }
  function holdDevice(state: DeviceTrackState) {
    syncDevice(state)
    transition('paused'); serverLease.current?.reportPlaying(null)
    setMessage(''); setError(`${state.message} Připojte výstup a potvrďte pokračování tlačítkem Přehrát.`)
  }
  async function playDevice(entry: Entry, position: number, token: number) {
    const transport = device.current, signal = controller.current?.signal
    if (!transport || !signal) throw new Error('Zvukový výstup není dostupný.')
    const state = await transport.play(entry.id, position, signal)
    if (generation.current !== token) return 'cancelled' as const
    syncDevice(state)
    if (state.phase === 'invalid') throw new Unplayable()
    if (state.phase === 'device_lost') { holdDevice(state); return 'paused' as const }
    if (state.phase !== 'playing' && state.phase !== 'ended') throw new Error(state.message || 'Zvukový výstup nelze spustit.')

    transition('playing'); serverLease.current?.reportPlaying(entry.id)
    const observe = (sample: DeviceTrackState) => {
      if (generation.current !== token || active.current?.id !== entry.id) return
      syncDevice(sample)
      if (sample.phase === 'ended') void move('forward')
      else if (sample.phase === 'device_lost') holdDevice(sample)
      else if (sample.phase !== 'playing') finish(sample.message || 'Zvukový výstup se zastavil.', true)
    }
    if (state.phase === 'ended') setTimeout(() => observe(state), 0)
    else transport.watch(observe, error => {
      if (generation.current === token) finish(outputProblem(error), true)
    })
    return 'playing' as const
  }

  function outputProblem(error: unknown) {
    return error instanceof Error && !(error instanceof TypeError)
      ? error.message : 'Spojení se zvukovým výstupem selhalo.'
  }

  async function playEntry(entry: Entry, token: number) {
    if (!playable(entry)) throw new Unplayable()
    const path = `/api/v1/playlist/entries/${encodeURIComponent(entry.id)}/audio`
    const verified = await fetch(path, { method: 'HEAD', cache: 'no-store', signal: controller.current?.signal })
    if (verified.status === 404 || verified.status === 409) throw new Unplayable()
    if (!verified.ok) throw new Error('Skladbu nelze ověřit; přehrávání se zastavilo.')
    if (generation.current !== token) return 'cancelled' as const
    active.current = entry; setCurrent(entry); setTime(0); setDuration(null); setError(''); setMessage('')
    if (device.current) return playDevice(entry, 0, token)
    const audio = audioRef.current
    if (!audio) throw new Error('Přehrávač není dostupný.')
    const fadeSeconds = selectedTransitionSeconds()
    fadeSecondsForEntry.current = fadeSeconds
    fadeStartedFor.current = null
    audio.volume = volume / 100 * (fadeSeconds > 0 ? 0 : 1)
    audio.src = path
    try {
      const signal = controller.current?.signal
      if (!signal) throw new Error('Přehrávání bylo ukončeno.')
      await playUntilAborted(audio, signal)
      if (generation.current !== token) return 'cancelled' as const
      if (audio.paused) { transition('paused'); setMessage('Přehrávání je pozastavené.'); return 'paused' as const }
      if (fadeSeconds > 0) beginFade('in', fadeSeconds)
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
                        direction: 'forward' | 'backward' = 'forward', expectedRules?: number) {
    await loadRules()
    if (generation.current !== token) return false
    if (rulesErrorRef.current) throw new Error('Aktuální pravidla přehrávání nelze ověřit; přehrávání se zastavilo.')
    if (expectedRules !== undefined && rulesRevision.current !== expectedRules) throw new Error('Pravidla přehrávání se mezitím změnila.')
    const options = { ...rule.current }
    const result = await chooseEntry(entries, currentIndex, options.repeat, options.skipInvalid,
                                     entry => playEntry(entry, token), () => generation.current !== token, startAt, direction)
    if (result.played && result.skipped) setMessage(`Přeskočeno skladeb vyžadujících kontrolu: ${result.skipped}.${result.phase === 'paused' ? ' Pro spuštění použijte tlačítko Přehrát.' : ''}`)
    return result.played
  }
  function launch(entryId: string | null = null, expected?: {playlist:number;rules:number}) {
    if (release.current || requesting.current || phaseRef.current !== 'idle') return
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
        localPlayerId.current ??= crypto.randomUUID()
        const lease = new PlaybackLease(reason => {
          if (generation.current === token) finish(reason === 'not_playable' ? 'Skladba, její text nebo zdroj již nejsou schválené či dostupné, případně byla odebrána z playlistu. Přehrávání se zastavilo.' : 'Spojení pro řízení přehrávání selhalo; přehrávání se zastavilo.', true)
        }, undefined, () => {
          const audio = audioRef.current, entry = active.current, phase = phaseRef.current, playerId = localPlayerId.current
          if (!entry || !playerId || (phase !== 'playing' && phase !== 'paused')) return null
          if (!device.current && (!audio || audio.paused !== (phase === 'paused'))) return null
          const seconds = device.current ? deviceProgress.current?.position : audio?.currentTime
          const length = device.current ? deviceProgress.current?.duration : audio?.duration
          const position = typeof seconds === 'number' && Number.isFinite(seconds) && seconds >= 0 && seconds <= 604800 ? seconds : null
          const duration = typeof length === 'number' && Number.isFinite(length) && length > 0 && length <= 604800 ? length : null
          return { player_id: playerId, phase, entry_id: entry.id, transition: localTransition.current, position_seconds: position !== null && duration !== null && position > duration + 1 ? null : position, duration_seconds: duration, buffering:phase==='playing' ? bufferingRef.current : false }
        }, command => { void runAgentCommand(command) })
        serverLease.current = lease
        if (!await lease.acquire() || generation.current !== token) { lease.close(); return }
        const signal = controller.current?.signal
        if (!signal || !lease.credential) throw new Error('Oprávnění k přehrávání nelze ověřit.')
        const selectedDevice = await playlistDevice(signal)
        if (generation.current !== token) return
        if (selectedDevice !== null) {
          device.current = new DevicePlaylistTransport(lease.credential, selectedDevice)
          setNativeOutput(true)
        }
        const entries = await playlist(expected?.playlist)
        if (generation.current !== token) return
        if (expected) { await loadRules(); if (generation.current !== token) return; if (rulesErrorRef.current || rulesRevision.current !== expected.rules) throw new Error('Pravidla přehrávání se mezitím změnila.') }
        if (!entries.length) { finish('Playlist je prázdný.'); return }
        const startAt = entryId === null ? null : entries.findIndex(entry => entry.id === entryId)
        if (startAt === -1) { finish('Vybraná skladba už není v playlistu. Obnovte seznam.'); return }
        if (expected && startAt !== null) { await playEntry(entries[startAt], token) }
        else await choose(entries, null, token, startAt)
        if (generation.current === token) await held
      } catch (err) {
        if (generation.current === token) finish(err instanceof TypeError ? 'Spojení s aplikací selhalo; přehrávání se zastavilo.' : err instanceof Error ? err.message : 'Přehrávání nelze spustit.', true)
      } finally {
        if (generation.current === token) { release.current = null; transition('idle') }
      }
    }).catch(() => { if (generation.current === token) finish('Přehrávač nelze bezpečně spustit.', true) })
  }
  async function toggle() {
    if (device.current) {
      const transport = device.current, entry = active.current, token = generation.current
      if (!entry || resuming.current || advancing.current) return
      resuming.current = true
      try {
        if (phaseRef.current === 'playing') {
          const snapshot = await transport.pause()
          if (generation.current !== token) return
          if (snapshot?.phase === 'device_lost') holdDevice(snapshot)
          else {
            if (snapshot) syncDevice(snapshot)
            transition('paused'); serverLease.current?.reportPlaying(null)
          }
        } else {
          transition('starting'); setError(''); setMessage('')
          await playDevice(entry, deviceProgress.current?.position ?? 0, token)
        }
      } catch (error) {
        if (generation.current === token) finish(error instanceof Unplayable ? 'Skladba už není dostupná.' : outputProblem(error), true)
      } finally {
        if (generation.current === token) resuming.current = false
      }
      return
    }
    const audio = audioRef.current
    if (!audio || !active.current || resuming.current) return
    if (!audio.paused) { audio.pause(); transition('paused'); serverLease.current?.reportPlaying(null) }
    else {
      const token = generation.current
      const entryId = active.current.id
      resuming.current = true; transition('starting'); setError(''); setMessage('Ověřuji skladbu před pokračováním…')
      await (async () => {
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
  async function move(direction: 'forward' | 'backward', expected?: { playlist: number; rules: number; transition: number; phase: 'playing'|'paused' }, entryId?: string): Promise<'applied'|'changed'|'unavailable'> {
    if (!active.current || advancing.current || resuming.current || !release.current) return 'changed'
    advancing.current = true
    const token = generation.current
    const previous = active.current.id
    const outgoingAudio = audioRef.current
    const outgoingFade = direction === 'forward' && phaseRef.current === 'playing' && outgoingAudio && !outgoingAudio.ended ? selectedTransitionSeconds() : 0
    if (outgoingFade > 0 && outgoingAudio) {
      beginFade('out', outgoingFade)
      await new Promise(resolve => window.setTimeout(resolve, outgoingFade * 1000))
      if (generation.current !== token || active.current?.id !== previous) return 'changed'
    }
    if (expected) {
      try {
        await playlist(expected.playlist); await loadRules()
        if (rulesErrorRef.current || rulesRevision.current !== expected.rules || generation.current !== token || active.current?.id !== previous || localTransition.current !== expected.transition || phaseRef.current !== expected.phase) { advancing.current = false; return 'changed' }
      } catch { advancing.current = false; return 'unavailable' }
      if (generation.current !== token) { advancing.current = false; return 'changed' }
    }
    serverLease.current?.reportPlaying(null)
    audioRef.current?.pause(); transition('starting'); setError(''); setMessage('')
    try {
      await device.current?.pause()
      if (generation.current !== token) return 'changed'
      const entries = await playlist(expected?.playlist)
      if (generation.current !== token) return 'changed'
      const index = entries.findIndex(entry => entry.id === previous)
      if (index < 0) { finish('Aktuální skladba byla z playlistu odebrána.'); return 'changed' }
      const startAt = entryId ? entries.findIndex(entry => entry.id === entryId) : null
      if (startAt === -1) { finish('Vybraná skladba už není v playlistu.'); return 'changed' }
      if (!await choose(entries, startAt === null ? index : null, token, startAt, direction, expected?.rules) && generation.current === token) finish('Playlist dohrál.')
      return generation.current === token || phaseRef.current === 'idle' ? 'applied' : 'changed'
    } catch (err) {
      const changed = err instanceof Error && (err.message === 'Playlist se mezitím změnil.' || err.message === 'Pravidla přehrávání se mezitím změnila.')
      if (generation.current === token) finish(err instanceof TypeError ? 'Spojení s aplikací selhalo; přehrávání se zastavilo.' : err instanceof Error ? err.message : 'Skladbu nelze přehrát.', true)
      return changed ? 'changed' : 'unavailable'
    } finally { if (generation.current === token) advancing.current = false }
  }
  async function runAgentStart(command: StartCommand) {
    let result: 'applied' | 'changed' | 'unavailable' = 'unavailable'
    const same = () => localPlayerId.current === command.player_id && phaseRef.current === 'idle' && localTransition.current === command.transition && !release.current && !requesting.current
    try {
      if (!same()) result = 'changed'
      else {
        const [playlistResponse, rulesResponse] = await Promise.all([
          apiRequest('/api/v1/playlist', { cache: 'no-store', signal: AbortSignal.timeout(5000) }),
          apiRequest('/api/v1/playlist/rules', { cache: 'no-store', signal: AbortSignal.timeout(5000) }),
        ])
        const list: unknown = await playlistResponse.json(), rules: unknown = await rulesResponse.json()
        if (!isPlaylist(list) || !rules || typeof rules !== 'object' || !('revision' in rules) || !Number.isSafeInteger(rules.revision)) throw new Error('Stav nelze ověřit.')
        const selected = list.entries.find(e => e.id === command.entry_id)
        if (!same() || list.revision !== command.playlist_revision || rules.revision !== command.rules_revision || !selected || !playable(selected)) result = 'changed'
        else {
          launch(command.entry_id, { playlist: command.playlist_revision, rules: command.rules_revision })
          const deadline = performance.now() + 20000
          while (phaseRef.current === 'starting' && performance.now() < deadline) await new Promise(resolve => window.setTimeout(resolve, 100))
          result = phaseRef.current === 'playing' && active.current?.id === command.entry_id && (device.current || audioRef.current?.paused === false) ? 'applied' : 'unavailable'
        }
      }
    } catch { result = 'unavailable' }
    try {
      await apiRequest(`/api/v1/agent-local-start/requests/${encodeURIComponent(command.request_id)}/ack`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ claim: command.claim, result }), signal: AbortSignal.timeout(5000),
      })
    } catch { /* An unacknowledged start becomes uncertain and is not retried. */ }
  }
  useEffect(() => {
    if (!navigator.locks || !globalThis.crypto?.randomUUID || !globalThis.crypto?.getRandomValues) return
    localPlayerId.current ??= crypto.randomUUID()
    const playerId = localPlayerId.current, random = crypto.getRandomValues(new Uint8Array(32))
    const secret = btoa(String.fromCharCode(...random)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
    let stopped = false, pending = false
    const report = async () => {
      if (stopped || pending || phaseRef.current !== 'idle' || !audioRef.current || requesting.current || release.current) return
      pending = true
      try {
        const response = await apiRequest('/api/v1/agent-local-start/presence', { method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({player_id:playerId,secret,transition:localTransition.current}), signal:AbortSignal.timeout(4000) })
        const value: unknown = await response.json()
        if (!value || typeof value !== 'object' || !('command' in value) || !value.command || stopped) return
        const c = value.command as StartCommand
        if (typeof c.request_id === 'string' && /^[a-f0-9-]{36}$/.test(c.request_id) && typeof c.claim === 'string' && /^[A-Za-z0-9_-]{43}$/.test(c.claim) && c.player_id === playerId && typeof c.entry_id === 'string' && /^[a-f0-9-]{36}$/.test(c.entry_id) && Number.isSafeInteger(c.transition) && Number.isSafeInteger(c.playlist_revision) && Number.isSafeInteger(c.rules_revision) && Number.isSafeInteger(c.lease_epoch)) void runAgentStart(c)
      } catch { /* Other players, inactive tabs and network loss are not commands. */ }
      finally { pending = false }
    }
    void report(); const timer = window.setInterval(() => void report(), 3000)
    return () => {
      stopped = true; window.clearInterval(timer)
      void fetch('/api/v1/agent-local-start/presence/release', { method:'POST', keepalive:true, headers:{'Content-Type':'application/json'}, body:JSON.stringify({player_id:playerId,secret,transition:localTransition.current}) }).catch(() => {})
    }
  }, [])
  async function runAgentCommand(command: LocalCommand) {
    let result: 'applied' | 'changed' | 'unavailable' = 'unavailable'
    const same = () => localPlayerId.current === command.player_id && active.current?.id === command.entry_id && phaseRef.current === command.phase && localTransition.current === command.transition
    try {
      if (!same()) result = 'changed'
      else {
        const [playlistResponse, rulesResponse] = await Promise.all([
          apiRequest('/api/v1/playlist', { cache: 'no-store', signal: AbortSignal.timeout(5000) }),
          apiRequest('/api/v1/playlist/rules', { cache: 'no-store', signal: AbortSignal.timeout(5000) }),
        ])
        const list: unknown = await playlistResponse.json(), rules: unknown = await rulesResponse.json()
        if (!isPlaylist(list) || !rules || typeof rules !== 'object' || !('revision' in rules) || !Number.isSafeInteger(rules.revision)) throw new Error('Stav nelze ověřit.')
        if (!same() || list.revision !== command.playlist_revision || rules.revision !== command.rules_revision) result = 'changed'
        else if (command.action === 'pause' || command.action === 'resume') {
          await toggle()
          result = phaseRef.current === (command.action === 'pause' ? 'paused' : 'playing') ? 'applied' : 'unavailable'
        } else if (command.action === 'stop') {
          finish('Přehrávání zastaveno na schválenou žádost agenta.')
          result = phaseRef.current === 'idle' ? 'applied' : 'unavailable'
        } else if (command.action === 'seek') {
          const audio = audioRef.current
          const length = device.current ? deviceProgress.current?.duration : audio?.duration
          if (command.seek_seconds === null || typeof length !== 'number' || !Number.isFinite(length) || command.seek_seconds > length) result = 'changed'
          else result = await seek(command.seek_seconds) ? 'applied' : 'unavailable'
        } else {
          result = await move(command.action === 'next' ? 'forward' : 'backward', { playlist: command.playlist_revision, rules: command.rules_revision, transition: command.transition, phase: command.phase })
        }
      }
    } catch { result = 'unavailable' }
    try {
      await apiRequest(`/api/v1/agent-local-control/requests/${encodeURIComponent(command.request_id)}/ack`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ claim: command.claim, result }), signal: AbortSignal.timeout(5000),
      })
    } catch { /* The durable status becomes uncertain if acknowledgement was lost. */ }
  }
  function updated() {
    if (device.current) return
    const audio = audioRef.current
    if (audio && active.current) {
      setTime(audio.currentTime); setDuration(Number.isFinite(audio.duration) ? audio.duration : null)
      const seconds = fadeSecondsForEntry.current
      if (phaseRef.current === 'playing' && seconds > 0 && Number.isFinite(audio.duration) && audio.duration > 0 && fadeStartedFor.current !== active.current.id && audio.currentTime >= Math.max(0, audio.duration - seconds)) {
        fadeStartedFor.current = active.current.id
        // A seek into the ending leaves less time than the configured fade.
        beginFade('out', Math.min(seconds, Math.max(0, audio.duration - audio.currentTime)))
      }
    }
  }
  async function seek(seconds: number) {
    if (device.current) {
      const transport = device.current, progress = deviceProgress.current, entry = active.current
      if (!entry || !progress?.duration || !Number.isFinite(seconds) || resuming.current || advancing.current) return false
      const position = Math.min(progress.duration, Math.max(0, seconds)), token = generation.current
      localTransition.current++
      if (phaseRef.current === 'paused') {
        syncDevice({ ...progress, position }); serverLease.current?.checkNow(); return true
      }
      if (phaseRef.current !== 'playing') return false
      resuming.current = true; transition('starting')
      try {
        await transport.pause()
        if (generation.current !== token) return false
        const result = await playDevice(entry, position, token)
        return result === 'playing'
      } catch (error) {
        if (generation.current === token) finish(outputProblem(error), true)
        return false
      } finally {
        if (generation.current === token) resuming.current = false
      }
    }
    const audio = audioRef.current
    if (!audio || !active.current || !Number.isFinite(seconds) || !Number.isFinite(audio.duration) || audio.duration <= 0) return false
    try {
      audio.currentTime = Math.min(audio.duration, Math.max(0, seconds))
      // Recalculate an in-progress ending when the user moves elsewhere.
      if (fadeStartedFor.current === active.current.id) { clearFade(true); fadeStartedFor.current = null }
      localTransition.current++; serverLease.current?.checkNow(); updated(); return true
    }
    catch { setError('V této skladbě se nepodařilo změnit pozici.'); return false }
  }
  function paused() {
    if (device.current) return
    const audio = audioRef.current
    if (audio?.paused && active.current && !advancing.current && !resuming.current) {
      clearFade(true)
      fadeStartedFor.current = null
      transition('paused'); serverLease.current?.reportPlaying(null)
    }
  }
  function failed() { if (!device.current && active.current) finish('Zvukový soubor se nepodařilo načíst. Zkontrolujte skladbu a její zdroj.', true) }
  function waiting() {
    if (device.current) return
    if (phaseRef.current==='playing' && active.current && audioRef.current && !audioRef.current.paused && !bufferingRef.current) {
      bufferingRef.current=true; setBuffering(true); setBufferNotice('Přehrávač čeká na zvuková data.')
      serverLease.current?.checkNow()
    }
  }
  function playing() {
    if (bufferingRef.current && phaseRef.current==='playing') { setBufferNotice('Přehrávání pokračuje.'); bufferingRef.current=false; serverLease.current?.checkNow() }
    bufferingRef.current=false; setBuffering(false)
  }
  function setVolume(value: number) {
    const bounded = Math.max(0, Math.min(100, value))
    volumeRef.current = bounded
    setVolumeState(bounded)
    if (audioRef.current) audioRef.current.volume = bounded / 100 * fadeProgress.current
  }
  function setTransitionMode(value: TransitionMode) {
    transitionModeRef.current = value
    setTransitionModeState(value)
    try { localStorage.setItem(TRANSITION_KEY, value) } catch { /* Browser storage can be disabled. */ }
    if (value === 'off') { clearFade(true); fadeStartedFor.current = active.current?.id ?? null }
    else if (active.current && audioRef.current && Number.isFinite(audioRef.current.duration)) fadeStartedFor.current = null
  }
  async function changeRule(key: 'repeat' | 'skipInvalid' | 'autoAddApproved', value: boolean) {
    // A quiet poll holds the same lock as a write. Wait for its result so an
    // activation during that short interval is neither lost nor based on old rules.
    if (rulesBusyRef.current) await rulesSettled.current
    if (rulesBusyRef.current || rulesErrorRef.current) return
    await saveRules({ ...rule.current, [key]: value })
  }
  function setRepeat(value: boolean) { void changeRule('repeat', value) }
  function setSkipInvalid(value: boolean) { void changeRule('skipInvalid', value) }
  function setAutoAddApproved(value: boolean) { void changeRule('autoAddApproved', value) }
  return { audioRef, phase, buffering, bufferNotice, current, time, duration, nativeOutput, volume, setVolume, transitionMode, setTransitionMode, repeat, setRepeat, skipInvalid, setSkipInvalid, autoAddApproved, setAutoAddApproved,
    rulesBusy, rulesError, rulesCheckedAt, reloadRules: () => void loadRules(), message, error, start: () => launch(), startFrom: id => { if (phaseRef.current === 'idle') launch(id); else if (phaseRef.current !== 'starting') void move('forward', undefined, id) }, seek, toggle, stop: () => finish('Přehrávání zastaveno.'), next: () => void move('forward'), previous: () => void move('backward'), ended: () => { if (!device.current) void move('forward') }, updated, paused, failed, waiting, playing }
}

export function formatTime(value: number) {
  const seconds = Math.max(0, Math.floor(value))
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

/** A second set of controls for the same player; it never creates an audio element. */
export function OverviewTransport({ player, listedDuration }: { player: PlaylistPlayer; listedDuration?: number }) {
  const duration = player.duration ?? (listedDuration && listedDuration > 0 ? listedDuration : null)
  return <div className="overview-transport" role="group" aria-label="Ovládání aktuální skladby">
    <label className="overview-seek"><span className="sr-only">Pozice aktuální skladby</span><span aria-hidden="true">{formatTime(player.time)}</span><input type="range" min="0" max={player.duration ?? 0} step="0.1" value={Math.min(player.time, player.duration ?? 0)} disabled={!player.current || player.duration === null || player.duration <= 0 || player.phase === 'starting'} onChange={event => player.seek(Number(event.target.value))} aria-valuetext={`${formatTime(player.time)} z ${duration === null ? 'neznámé délky' : formatTime(duration)}`} /><span aria-hidden>{duration === null ? '—:—' : formatTime(duration)}</span></label>
    <div className="overview-transport-actions">
      <button type="button" className="player-icon" aria-label="Předchozí skladba" title="Předchozí skladba" disabled={player.phase === 'idle' || player.phase === 'starting'} onClick={player.previous}><SkipBack size={20} aria-hidden /></button>
      <button type="button" className="player-primary" aria-disabled={player.phase === 'starting'} aria-label={player.phase === 'starting' ? 'Připravuji skladbu' : player.phase === 'playing' ? 'Pozastavit' : player.phase === 'idle' ? 'Přehrát playlist' : 'Přehrát'} title={player.phase === 'playing' ? 'Pozastavit' : 'Přehrát'} onClick={() => { if (player.phase === 'idle') player.start(); else if (player.phase !== 'starting') player.toggle() }}>{player.phase === 'playing' ? <Pause size={21} aria-hidden /> : <Play size={21} aria-hidden />}</button>
      <button type="button" className="player-icon" aria-label="Další skladba" title="Další skladba" disabled={player.phase === 'idle' || player.phase === 'starting'} onClick={player.next}><SkipForward size={20} aria-hidden /></button>
      <button type="button" className="player-icon" aria-label="Opakovat playlist" title="Opakovat playlist" aria-pressed={player.repeat} aria-disabled={player.rulesBusy || !!player.rulesError} onClick={() => { if (!player.rulesBusy && !player.rulesError) player.setRepeat(!player.repeat) }}><Repeat size={20} aria-hidden /></button>
      {!player.nativeOutput && <label className="deck-volume"><Volume2 size={18} aria-hidden/><input type="range" aria-label="Hlasitost hlavního výstupu" min="0" max="100" value={player.volume} onChange={event => player.setVolume(Number(event.target.value))}/></label>}
    </div>
    {player.error && <p role="alert" className="error-message">{player.error}</p>}
  </div>
}

export function PlaybackControls({ player }: { player: PlaylistPlayer }) {
  return <div className="player-empty"><Cover entry={player.current} small /><div className="player-content">
    <div className="player-track-info"><h2 id="player-title" key={player.current?.id ?? 'empty'}>{player.current?.title || 'Přehrávání playlistu'}</h2>
    <p className="player-source">{[player.current?.source_title, player.current?.style_name].filter(Boolean).join(' · ')}</p>
    <p className={player.phase === 'starting' || player.buffering ? undefined : 'sr-only'}>{player.phase === 'starting' ? 'Připravuji skladbu…' : player.current ? `${player.phase === 'playing' ? player.buffering ? 'Přehrávač čeká na data' : 'Přehrává se' : 'Pozastaveno'} · ${formatTime(player.time)} / ${player.duration === null ? '—' : formatTime(player.duration)}` : 'Playlist spustíte od první skladby.'}</p>
    <span className="sr-only" role="alert">{player.bufferNotice}</span></div>
    <div className="player-actions" role="group" aria-label="Ovládání přehrávání">
      <button type="button" className="player-icon" aria-label="Předchozí skladba" title="Předchozí skladba" disabled={player.phase === 'idle' || player.phase === 'starting'} onClick={player.previous}><SkipBack size={20} aria-hidden /></button>
      <button id="player-primary-control" type="button" className="player-primary" aria-disabled={player.phase === 'starting'} aria-label={player.phase === 'starting' ? 'Připravuji skladbu' : player.phase === 'playing' ? 'Pozastavit' : player.phase === 'idle' ? 'Přehrát playlist' : 'Přehrát'} title={player.phase === 'playing' ? 'Pozastavit' : 'Přehrát'} onClick={() => { if (player.phase === 'idle') player.start(); else if (player.phase !== 'starting') player.toggle() }}>{player.phase === 'playing' ? <Pause size={23} aria-hidden /> : <Play size={23} aria-hidden />}</button>
      <button type="button" className="player-icon" aria-label="Další skladba" title="Další skladba" disabled={player.phase === 'idle' || player.phase === 'starting'} onClick={player.next}><SkipForward size={20} aria-hidden /></button>
    </div>
    <div className="player-sliders"><PlaybackTimeline player={player} />
    {!player.nativeOutput && <label className="player-volume"><Volume2 size={20} aria-hidden /><span className="sr-only">Hlasitost · {player.volume} %</span><input type="range" min="0" max="100" value={player.volume} onChange={event => player.setVolume(Number(event.target.value))} /></label>}</div>
    {player.rulesBusy && <p role="status">Načítám nebo ukládám pravidla…</p>}{player.rulesError && <p role="alert" className="error-message">{player.rulesError} Před výběrem další skladby se pravidla znovu ověří; pokud se je nepodaří načíst, přehrávání se zastaví. Pravidla lze znovu načíst ve frontě.</p>}

    {player.message && <p role="status">{player.message}</p>}{player.error && <p role="alert" className="error-message">{player.error}</p>}
  </div></div>
}

export function QueuePlaybackSettings({ player }: { player: PlaylistPlayer }) {
  return <details className="playback-settings"><summary>Pravidla a přechody přehrávání{player.rulesError ? ' · pravidla nelze ověřit' : player.repeat || player.skipInvalid ? ` · ${[player.repeat && 'opakování', player.skipInvalid && 'přeskakování'].filter(Boolean).join(', ')}` : ''}</summary><div className="playback-rules"><PlaybackSpectrum player={player} />
      {player.phase !== 'idle' && <button type="button" className="subtle-button enabled-button" aria-label="Zastavit" title="Zastavit" onClick={() => { player.stop(); document.getElementById('player-primary-control')?.focus() }}><Square size={16} aria-hidden /> Zastavit</button>}
<label><input type="checkbox" checked={player.repeat} aria-disabled={player.rulesBusy || !!player.rulesError} onChange={event => { if (!player.rulesBusy && !player.rulesError) player.setRepeat(event.target.checked) }} /> Opakovat playlist</label><label><input type="checkbox" checked={player.skipInvalid} aria-disabled={player.rulesBusy || !!player.rulesError} onChange={event => { if (!player.rulesBusy && !player.rulesError) player.setSkipInvalid(event.target.checked) }} /> Při kontrole přeskočit neaktuální nebo chybějící skladby</label><label className="playback-transition">Přechod mezi skladbami<select value={player.transitionMode} disabled={player.nativeOutput} onChange={event => player.setTransitionMode(event.target.value as TransitionMode)}><option value="off">Vypnuto</option><option value="short">Krátký · 2 s</option><option value="medium">Střední · 4 s</option><option value="long">Dlouhý · 8 s</option><option value="random">Náhodně · 2–8 s</option></select></label>{player.nativeOutput && <small>Přechody jsou při přehrávání přes zvolené Linux zařízení nedostupné.</small>}<button type="button" className="subtle-button enabled-button" aria-disabled={player.rulesBusy} onClick={() => { if (!player.rulesBusy) player.reloadRules() }}>Načíst pravidla znovu</button><p>Přechod plynule ztiší konec skladby a zesílí začátek následující. Náhodný režim volí při každé skladbě délku 2, 4 nebo 8 sekund. Předchozí skladba se vybírá podle aktuálního pořadí. Na první skladbě se bez opakování přehraje znovu, s opakováním se přejde na poslední. Předchozí i další skladba se spustí také z pozastaveného stavu. Pravidla se automaticky ukládají pro tuto knihovnu a platí při dalším výběru v tomto přehrávači. Změny z jiného okna nebo agenta se načítají průběžně a před výběrem další skladby; načtení můžete vyvolat i tlačítkem výše. Po restartu se přehrávání samo nespustí. Při hraní se schválení průběžně kontroluje; po pauze se skladba ověří znovu. Zjištěná změna nebo chyba přehrávání ho zastaví. Kontrola nemusí být okamžitá. Externí přehrávání je nezávislé.</p></div></details>
}
