import { useEffect, useRef, useState, type RefObject } from 'react'
import { Headphones, Pause, Play, SkipBack, SkipForward, Square } from 'lucide-react'
import { apiRequest } from './api'
import { chooseEntry, Unplayable } from './playlistRules'
import { PlaybackLease, type LocalCommand } from './playbackLease'
import { PlaybackWatchdog } from './playbackWatchdog'
import { isPlaylist, type Entry } from './playlistValidation'

type Phase = 'idle' | 'starting' | 'playing' | 'paused'
type StartCommand = { request_id:string; claim:string; player_id:string; entry_id:string; transition:number; playlist_revision:number; rules_revision:number; lease_epoch:number }
type SavedRules = { repeat: boolean; skip_invalid: boolean; auto_add_approved: boolean; revision: number }
export type PlaylistPlayer = {
  audioRef: RefObject<HTMLAudioElement | null>; phase: Phase; buffering: boolean; bufferNotice: string; current: Entry | null; time: number; duration: number | null
  volume: number; setVolume: (value: number) => void
  repeat: boolean; setRepeat: (value: boolean) => void; skipInvalid: boolean; setSkipInvalid: (value: boolean) => void
  autoAddApproved: boolean; setAutoAddApproved: (value: boolean) => void
  rulesBusy: boolean; rulesError: string; rulesCheckedAt:number|null; reloadRules: () => void
  message: string; error: string; start: () => void; startFrom: (id: string) => void; seek: (seconds: number) => void; toggle: () => void; stop: () => void; next: () => void; previous: () => void
  ended: () => void; updated: () => void; paused: () => void; failed: () => void; waiting: () => void; playing: () => void
}
const LOCK_NAME = 'newsrs-playlist-playback-v1'
const observationStillCurrent=(started:number)=>{const age=Date.now()-started;return age>=-2000&&age<=30000}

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
  async function loadRules() {
    if (rulesBusyRef.current) { await rulesSettled.current; return }
    const started=Date.now()
    const epoch=rulesEpoch.current
    const request = new AbortController()
    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(10000)])
    beginRules(); rulesRequest.current = request; setRulesBusy(true); rulesFailure('')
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
        if (!request.signal.aborted) setRulesBusy(false)
      }
    }
  }
  async function saveRules(next: { repeat: boolean; skipInvalid: boolean; autoAddApproved: boolean }) {
    if (rulesBusyRef.current || rulesRevision.current === null || rulesError) return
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
    const timer = window.setInterval(() => { if (!document.hidden) void loadRules() }, 10000)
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

  async function playlist(expectedRevision?: number): Promise<Entry[]> {
    const response = await apiRequest('/api/v1/playlist', { cache: 'no-store', signal: controller.current?.signal })
    const result: unknown = await response.json()
    if (!isPlaylist(result)) throw new Error('Odpověď playlistu není platná. Přehrávání se zastavilo.')
    if (expectedRevision !== undefined && result.revision !== expectedRevision) throw new Error('Playlist se mezitím změnil.')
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
          if (!audio || !entry || !playerId || (phase !== 'playing' && phase !== 'paused') || audio.paused !== (phase === 'paused')) return null
          const position = Number.isFinite(audio.currentTime) && audio.currentTime >= 0 && audio.currentTime <= 604800 ? audio.currentTime : null
          const duration = Number.isFinite(audio.duration) && audio.duration > 0 && audio.duration <= 604800 ? audio.duration : null
          return { player_id: playerId, phase, entry_id: entry.id, transition: localTransition.current, position_seconds: position !== null && duration !== null && position > duration + 1 ? null : position, duration_seconds: duration, buffering:phase==='playing' ? bufferingRef.current : false }
        }, command => { void runAgentCommand(command) })
        serverLease.current = lease
        if (!await lease.acquire() || generation.current !== token) { lease.close(); return }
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
  async function move(direction: 'forward' | 'backward', expected?: { playlist: number; rules: number; transition: number; phase: 'playing'|'paused' }): Promise<'applied'|'changed'|'unavailable'> {
    if (!active.current || advancing.current || resuming.current || !release.current) return 'changed'
    advancing.current = true
    const token = generation.current
    const previous = active.current.id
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
      const entries = await playlist(expected?.playlist)
      if (generation.current !== token) return 'changed'
      const index = entries.findIndex(entry => entry.id === previous)
      if (index < 0) { finish('Aktuální skladba byla z playlistu odebrána.'); return 'changed' }
      if (!await choose(entries, index, token, null, direction, expected?.rules) && generation.current === token) finish('Playlist dohrál.')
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
          result = phaseRef.current === 'playing' && active.current?.id === command.entry_id && audioRef.current?.paused === false ? 'applied' : 'unavailable'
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
          if (!audio || command.seek_seconds === null || !Number.isFinite(audio.duration) || command.seek_seconds > audio.duration) result = 'changed'
          else { seek(command.seek_seconds); result = Math.abs(audio.currentTime - command.seek_seconds) <= 1 ? 'applied' : 'unavailable' }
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
    const audio = audioRef.current
    if (audio && active.current) { setTime(audio.currentTime); setDuration(Number.isFinite(audio.duration) ? audio.duration : null) }
  }
  function seek(seconds: number) {
    const audio = audioRef.current
    if (!audio || !active.current || !Number.isFinite(seconds) || !Number.isFinite(audio.duration) || audio.duration <= 0) return
    try { audio.currentTime = Math.min(audio.duration, Math.max(0, seconds)); localTransition.current++; serverLease.current?.checkNow(); updated() }
    catch { setError('V této skladbě se nepodařilo změnit pozici.') }
  }
  function paused() {
    const audio = audioRef.current
    if (audio?.paused && active.current && !advancing.current && !resuming.current) {
      transition('paused'); serverLease.current?.reportPlaying(null)
    }
  }
  function failed() { if (active.current) finish('Zvukový soubor se nepodařilo načíst. Zkontrolujte skladbu a její zdroj.', true) }
  function waiting() {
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
    setVolumeState(bounded)
    if (audioRef.current) audioRef.current.volume = bounded / 100
  }
  function setRepeat(value: boolean) { void saveRules({ ...rule.current, repeat: value }) }
  function setSkipInvalid(value: boolean) { void saveRules({ ...rule.current, skipInvalid: value }) }
  function setAutoAddApproved(value: boolean) { void saveRules({ ...rule.current, autoAddApproved: value }) }
  return { audioRef, phase, buffering, bufferNotice, current, time, duration, volume, setVolume, repeat, setRepeat, skipInvalid, setSkipInvalid, autoAddApproved, setAutoAddApproved,
    rulesBusy, rulesError, rulesCheckedAt, reloadRules: () => void loadRules(), message, error, start: () => launch(), startFrom: id => launch(id), seek, toggle, stop: () => finish('Přehrávání zastaveno.'), next: () => void move('forward'), previous: () => void move('backward'), ended: () => void move('forward'), updated, paused, failed, waiting, playing }
}

function formatTime(value: number) {
  const seconds = Math.max(0, Math.floor(value))
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

export function PlaybackControls({ player }: { player: PlaylistPlayer }) {
  return <div className="player-empty"><div className="album-placeholder" aria-hidden="true"><Headphones size={36} /></div><div className="player-content">
    <p className="eyebrow">PŘEHRÁVAČ</p><h2 id="player-title">{player.current?.title || 'Přehrávání playlistu'}</h2>
    <p>{player.phase === 'starting' ? 'Připravuji skladbu…' : player.current ? `${player.phase === 'playing' ? player.buffering ? 'Přehrávač čeká na data' : 'Přehrává se' : 'Pozastaveno'} · ${formatTime(player.time)} / ${player.duration === null ? '—' : formatTime(player.duration)}` : 'Playlist spustíte od první skladby.'}</p>
    <span className="sr-only" role="alert">{player.bufferNotice}</span>
    <div className="player-actions">{player.phase === 'idle' ? <button type="button" className="player-primary" onClick={player.start}><Play size={16} aria-hidden /> Přehrát playlist</button> : <><button type="button" className="player-icon" aria-label="Předchozí skladba" title="Předchozí skladba" disabled={player.phase === 'starting'} onClick={player.previous}><SkipBack size={18} aria-hidden /></button><button type="button" className="player-primary" disabled={player.phase === 'starting'} onClick={player.toggle}>{player.phase === 'playing' ? <><Pause size={16} aria-hidden /> Pozastavit</> : <><Play size={16} aria-hidden /> Přehrát</>}</button><button type="button" className="player-icon" aria-label="Další skladba" title="Další skladba" disabled={player.phase === 'starting'} onClick={player.next}><SkipForward size={18} aria-hidden /></button><button type="button" className="player-icon" aria-label="Zastavit" title="Zastavit" onClick={player.stop}><Square size={16} aria-hidden /></button></>}</div>
    <div className="player-sliders"><label className="player-seek"><span>Pozice ve skladbě</span><input type="range" min="0" max={player.duration ?? 0} step="0.1" value={Math.min(player.time, player.duration ?? 0)} disabled={!player.current || player.duration === null || player.duration <= 0 || player.phase === 'starting'} onChange={event => player.seek(Number(event.target.value))} aria-valuetext={`${formatTime(player.time)} z ${player.duration === null ? 'neznámé délky' : formatTime(player.duration)}`} /></label>
    <label className="player-volume"><span>Hlasitost · {player.volume} %</span><input type="range" min="0" max="100" value={player.volume} onChange={event => player.setVolume(Number(event.target.value))} /></label></div>
    {player.rulesBusy && <p role="status">Načítám nebo ukládám pravidla…</p>}{player.rulesError && <p role="alert" className="error-message">{player.rulesError} Před výběrem další skladby se pravidla znovu ověří; pokud se je nepodaří načíst, přehrávání se zastaví. Pravidla lze znovu načíst níže.</p>}
    <details className="playback-settings"><summary>Pravidla přehrávání{player.rulesError ? ' · stav nelze ověřit' : player.repeat || player.skipInvalid ? ` · ${[player.repeat && 'opakování', player.skipInvalid && 'přeskakování'].filter(Boolean).join(', ')}` : ''}</summary><div className="playback-rules"><label><input type="checkbox" checked={player.repeat} aria-disabled={player.rulesBusy || !!player.rulesError} onChange={event => { if (!player.rulesBusy && !player.rulesError) player.setRepeat(event.target.checked) }} /> Opakovat playlist</label><label><input type="checkbox" checked={player.skipInvalid} aria-disabled={player.rulesBusy || !!player.rulesError} onChange={event => { if (!player.rulesBusy && !player.rulesError) player.setSkipInvalid(event.target.checked) }} /> Při kontrole přeskočit neaktuální nebo chybějící skladby</label><button type="button" className="subtle-button enabled-button" aria-disabled={player.rulesBusy} onClick={() => { if (!player.rulesBusy) player.reloadRules() }}>Načíst pravidla znovu</button><p>Předchozí skladba se vybírá podle aktuálního pořadí. Na první skladbě se bez opakování přehraje znovu, s opakováním se přejde na poslední. Předchozí i další skladba se spustí také z pozastaveného stavu. Pravidla se automaticky ukládají pro tuto knihovnu a platí při dalším výběru v tomto přehrávači. Změny z jiného okna nebo agenta se načítají průběžně a před výběrem další skladby; načtení můžete vyvolat i tlačítkem výše. Po restartu se přehrávání samo nespustí. Při hraní se schválení průběžně kontroluje; po pauze se skladba ověří znovu. Zjištěná změna nebo chyba přehrávání ho zastaví. Kontrola nemusí být okamžitá. Externí přehrávání je nezávislé.</p></div></details>
    {player.message && <p role="status">{player.message}</p>}{player.error && <p role="alert" className="error-message">{player.error}</p>}
  </div></div>
}
