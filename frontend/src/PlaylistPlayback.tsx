import { useEffect, useRef, useState, type RefObject } from 'react'
import { Headphones } from 'lucide-react'
import { apiRequest } from './api'

type Entry = { id: string; title: string; approved: boolean; file_present: boolean; source_current: boolean; lyric_current: boolean }
type Playlist = { entries: Entry[] }
type Phase = 'idle' | 'starting' | 'playing' | 'paused'
export type PlaylistPlayer = {
  audioRef: RefObject<HTMLAudioElement | null>; phase: Phase; current: Entry | null; time: number; duration: number | null
  volume: number; setVolume: (value: number) => void
  message: string; error: string; start: () => void; toggle: () => void; stop: () => void; next: () => void
  ended: () => void; updated: () => void; failed: () => void
}
const LOCK_NAME = 'newsrs-playlist-playback-v1'

export function usePlaylistPlayback(): PlaylistPlayer {
  const audioRef = useRef<HTMLAudioElement>(null)
  const generation = useRef(0)
  const release = useRef<(() => void) | null>(null)
  const controller = useRef<AbortController | null>(null)
  const requesting = useRef(false)
  const active = useRef<Entry | null>(null)
  const advancing = useRef(false)
  const [phase, setPhase] = useState<Phase>('idle')
  const [current, setCurrent] = useState<Entry | null>(null)
  const [time, setTime] = useState(0)
  const [duration, setDuration] = useState<number | null>(null)
  const [volume, setVolumeState] = useState(100)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  function finish(text = '', failure = false) {
    generation.current++
    active.current = null; advancing.current = false; requesting.current = false
    controller.current?.abort(); controller.current = null
    const audio = audioRef.current
    if (audio) { audio.pause(); audio.removeAttribute('src'); audio.load() }
    release.current?.(); release.current = null
    setCurrent(null); setTime(0); setDuration(null); setPhase('idle')
    setMessage(failure ? '' : text); setError(failure ? text : '')
  }
  useEffect(() => () => {
    generation.current++; active.current = null
    controller.current?.abort(); controller.current = null
    const audio = audioRef.current
    if (audio) { audio.pause(); audio.removeAttribute('src'); audio.load() }
    release.current?.(); release.current = null
  }, [])

  async function playlist(): Promise<Entry[]> {
    const response = await apiRequest('/api/v1/playlist', { cache: 'no-store', signal: controller.current?.signal })
    const result: unknown = await response.json()
    if (!result || typeof result !== 'object' || !('entries' in result) || !Array.isArray(result.entries)) throw new Error('Playlist nelze načíst.')
    return result.entries as Entry[]
  }
  function playable(entry: Entry) { return entry.approved && entry.file_present && entry.source_current && entry.lyric_current }
  async function playEntry(entry: Entry, token: number) {
    if (!playable(entry)) throw new Error('Skladba nebo její zdroj vyžaduje kontrolu. Přehrávání se zastavilo.')
    const path = `/api/v1/playlist/entries/${encodeURIComponent(entry.id)}/audio`
    await apiRequest(path, { method: 'HEAD', cache: 'no-store', signal: controller.current?.signal })
    if (generation.current !== token) return
    const audio = audioRef.current
    if (!audio) throw new Error('Přehrávač není dostupný.')
    active.current = entry; setCurrent(entry); setTime(0); setDuration(null); setError(''); setMessage('')
    audio.src = path
    try {
      await audio.play()
      if (generation.current === token) setPhase('playing')
    } catch (err) {
      if (generation.current !== token) return
      if (err instanceof DOMException && err.name === 'NotAllowedError') {
        setPhase('paused'); setMessage('Pro spuštění použijte tlačítko Přehrát.')
      } else {
        throw new Error('Zvukový soubor se nepodařilo přehrát.')
      }
    }
  }
  function start() {
    if (release.current || requesting.current || phase !== 'idle') return
    if (!navigator.locks) { setError('Tento prohlížeč nepodporuje bezpečné řízení přehrávání mezi kartami.'); return }
    const token = ++generation.current
    requesting.current = true
    controller.current = new AbortController()
    setError(''); setMessage(''); setPhase('starting')
    void navigator.locks.request(LOCK_NAME, { ifAvailable: true }, async lock => {
      if (generation.current !== token) return
      if (!lock) { requesting.current = false; controller.current = null; setPhase('idle'); setError('Playlist se již přehrává v jiné kartě tohoto prohlížeče.'); return }
      let unlock!: () => void
      const held = new Promise<void>(resolve => { unlock = resolve })
      release.current = unlock
      requesting.current = false
      try {
        const entries = await playlist()
        if (generation.current !== token) return
        if (!entries.length) { finish('Playlist je prázdný.'); return }
        await playEntry(entries[0], token)
        if (generation.current === token) await held
      } catch (err) {
        if (generation.current === token) finish(err instanceof Error ? err.message : 'Přehrávání nelze spustit.', true)
      } finally {
        if (generation.current === token) { release.current = null; setPhase('idle') }
      }
    }).catch(() => { if (generation.current === token) finish('Přehrávač nelze bezpečně spustit.', true) })
  }
  function toggle() {
    const audio = audioRef.current
    if (!audio || !active.current) return
    if (!audio.paused) { audio.pause(); setPhase('paused') }
    else {
      const token = generation.current
      void audio.play().then(() => { if (generation.current === token) setPhase('playing') })
        .catch(() => { if (generation.current === token) setError('Přehrávání se nepodařilo spustit.') })
    }
  }
  async function advance() {
    if (!active.current || advancing.current || !release.current) return
    advancing.current = true
    const token = generation.current
    const previous = active.current.id
    audioRef.current?.pause(); setPhase('starting'); setError(''); setMessage('')
    try {
      const entries = await playlist()
      if (generation.current !== token) return
      const index = entries.findIndex(entry => entry.id === previous)
      if (index < 0) { finish('Aktuální skladba byla z playlistu odebrána.'); return }
      if (index + 1 >= entries.length) { finish('Playlist dohrál.'); return }
      await playEntry(entries[index + 1], token)
    } catch (err) {
      if (generation.current === token) finish(err instanceof Error ? err.message : 'Další skladbu nelze přehrát.', true)
    } finally { if (generation.current === token) advancing.current = false }
  }
  function updated() {
    const audio = audioRef.current
    if (audio && active.current) { setTime(audio.currentTime); setDuration(Number.isFinite(audio.duration) ? audio.duration : null) }
  }
  function failed() { if (active.current) finish('Zvukový soubor se nepodařilo načíst. Zkontrolujte skladbu a její zdroj.', true) }
  function setVolume(value: number) {
    const bounded = Math.max(0, Math.min(100, value))
    setVolumeState(bounded)
    if (audioRef.current) audioRef.current.volume = bounded / 100
  }
  return { audioRef, phase, current, time, duration, volume, setVolume, message, error, start, toggle, stop: () => finish('Přehrávání zastaveno.'), next: () => void advance(), ended: () => void advance(), updated, failed }
}

function formatTime(value: number) {
  const seconds = Math.max(0, Math.floor(value))
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

export function PlaybackControls({ player }: { player: PlaylistPlayer }) {
  return <div className="player-empty"><div className="album-placeholder"><Headphones size={36} aria-hidden /></div><div>
    <p className="eyebrow">PŘEHRÁVAČ</p><h2 id="player-title">{player.current?.title || 'Přehrávání playlistu'}</h2>
    <p>{player.phase === 'starting' ? 'Připravuji skladbu…' : player.current ? `${player.phase === 'playing' ? 'Přehrává se' : 'Pozastaveno'} · ${formatTime(player.time)} / ${player.duration === null ? '—' : formatTime(player.duration)}` : 'Playlist spustíte od první skladby.'}</p>
    <div className="feed-actions">{player.phase === 'idle' ? <button type="button" className="subtle-button enabled-button" onClick={player.start}>Přehrát playlist</button> : <><button type="button" className="subtle-button enabled-button" disabled={player.phase === 'starting'} onClick={player.toggle}>{player.phase === 'playing' ? 'Pozastavit' : 'Přehrát'}</button><button type="button" className="subtle-button enabled-button" disabled={player.phase === 'starting'} onClick={player.next}>Další skladba</button><button type="button" className="subtle-button enabled-button" onClick={player.stop}>Zastavit</button></>}</div>
    <label>Hlasitost <input type="range" min="0" max="100" value={player.volume} onChange={event => player.setVolume(Number(event.target.value))} /> {player.volume} %</label>
    {player.message && <p role="status">{player.message}</p>}{player.error && <p role="alert" className="error-message">{player.error}</p>}
  </div></div>
}
