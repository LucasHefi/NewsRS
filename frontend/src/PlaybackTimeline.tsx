import { useEffect, useId, useMemo, useRef, useState, type CSSProperties } from 'react'
import { apiRequest } from './api'
import type { PlaylistPlayer } from './PlaylistPlayback'

function formatTime(seconds: number) {
  const whole = Math.max(0, Math.floor(seconds))
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`
}

export function PlaybackTimeline({ player }: { player: PlaylistPlayer }) {
  const [envelope, setEnvelope] = useState<{ id: string; peaks: number[] } | null>(null)
  const [preview, setPreview] = useState<number | null>(null)
  const [focusedPosition, setFocusedPosition] = useState<number | null>(null)
  const [seeking, setSeeking] = useState(false)
  const [barCount, setBarCount] = useState(32)
  const dragging = useRef(false)
  const focused = useRef(false)
  const seekingRef = useRef(false)
  const latestTime = useRef(player.time)
  latestTime.current = player.time
  const seekGeneration = useRef(0)
  const previewRef = useRef<number | null>(null)
  const trackRef = useRef<HTMLSpanElement>(null)
  const trackWidth = useRef(0)
  const descriptionId = useId()
  const entryId = player.current?.id

  useEffect(() => {
    const track = trackRef.current
    if (!track) return
    const measure = () => {
      const width = track.getBoundingClientRect().width
      trackWidth.current = width
      if (width > 0) setBarCount(Math.max(8, Math.min(256, Math.floor(width / 6))))
    }
    measure()
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', measure)
      return () => window.removeEventListener('resize', measure)
    }
    const observer = new ResizeObserver(measure)
    observer.observe(track)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    seekGeneration.current++
    setEnvelope(null)
    setPreview(null)
    setFocusedPosition(focused.current ? 0 : null)
    setSeeking(false)
    seekingRef.current = false
    previewRef.current = null
    dragging.current = false
    if (!entryId) return
    const controller = new AbortController()
    void apiRequest(`/api/v1/playlist/entries/${encodeURIComponent(entryId)}/envelope`, { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json())
      .then((data: unknown) => {
        if (controller.signal.aborted || !data || typeof data !== 'object' || !('entry_id' in data) || data.entry_id !== entryId || !('peaks' in data) || !Array.isArray(data.peaks) || data.peaks.length !== 256 || !data.peaks.every((value: unknown) => typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 1)) return
        setEnvelope({ id: entryId, peaks: data.peaks })
      }).catch(() => { /* The standard seek control remains available. */ })
    return () => { seekGeneration.current++; controller.abort() }
  }, [entryId])

  const duration = player.duration && player.duration > 0 ? player.duration : 0
  const currentPosition = duration ? Math.min(preview ?? player.time, duration) : Math.max(0, player.time)
  const value = duration ? Math.min(preview ?? focusedPosition ?? player.time, duration) : Math.max(0, player.time)
  const fraction = duration ? Math.min(1, Math.max(0, currentPosition / duration)) : 0
  const rawPeaks = envelope && envelope.id === entryId ? envelope.peaks : null
  const peaks = useMemo(() => rawPeaks ? Array.from({ length: barCount }, (_, index) => {
    const start = Math.floor(index * rawPeaks.length / barCount)
    const end = Math.floor((index + 1) * rawPeaks.length / barCount)
    return Math.max(...rawPeaks.slice(start, end))
  }) : null, [rawPeaks, barCount])
  useEffect(() => {
    if (!rawPeaks || !duration || player.nativeOutput || player.phase !== 'playing' || player.buffering || seeking) return
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
    let frame = 0
    let timer = 0
    let lastPixel = Number.NEGATIVE_INFINITY
    const update = () => {
      frame = 0
      if (document.hidden || motion.matches) return
      const audio = player.audioRef.current
      if (!dragging.current && audio && !audio.paused && Number.isFinite(audio.currentTime)) {
        const fraction = Math.min(1, Math.max(0, audio.currentTime / duration))
        const pixel = fraction * trackWidth.current
        // Subpixel changes below a quarter pixel cannot be seen but trigger
        // style and paint work across both copies of the waveform.
        if (Math.abs(pixel - lastPixel) >= .25) {
          trackRef.current?.style.setProperty('--played', `${fraction * 100}%`)
          lastPixel = pixel
        }
      }
      // Wake when roughly a quarter pixel could have elapsed. Short tracks
      // still update at display rate; long tracks avoid unnecessary callbacks.
      const delay = Math.min(250, Math.max(16, duration / Math.max(1, trackWidth.current) * 250))
      timer = window.setTimeout(() => {
        timer = 0
        if (!document.hidden && !motion.matches) frame = requestAnimationFrame(update)
      }, delay)
    }
    const restart = () => { if (!frame && !timer && !document.hidden && !motion.matches) frame = requestAnimationFrame(update) }
    restart()
    document.addEventListener('visibilitychange', restart)
    motion.addEventListener('change', restart)
    return () => { cancelAnimationFrame(frame); window.clearTimeout(timer); document.removeEventListener('visibilitychange', restart); motion.removeEventListener('change', restart) }
  }, [duration, player.audioRef, player.nativeOutput, player.phase, player.buffering, rawPeaks, seeking])
  const updatePreview = (value: number) => { previewRef.current = value; setPreview(value) }
  const commitSeek = async (target: number) => {
    if (seekingRef.current) return
    seekingRef.current = true
    const generation = ++seekGeneration.current
    setPreview(target)
    setSeeking(true)
    try {
      const succeeded = await player.seek(target)
      if (generation === seekGeneration.current && focused.current) setFocusedPosition(succeeded ? target : latestTime.current)
    }
    finally {
      if (generation === seekGeneration.current) { seekingRef.current = false; setPreview(null); setSeeking(false) }
    }
  }
  const endDrag = () => {
    if (!dragging.current) return
    dragging.current = false
    const target = previewRef.current
    previewRef.current = null
    if (target === null) { setPreview(null); return }
    void commitSeek(target)
  }

  return <label className="player-seek playback-timeline">
    <span className="sr-only">Pozice ve skladbě</span>
    <span aria-hidden="true">{formatTime(currentPosition)}</span>
    <span ref={trackRef} className={`timeline-track${peaks ? ' has-envelope' : ''}`} style={{ '--played': `${fraction * 100}%` } as CSSProperties}>
      {peaks && <><span className="timeline-bars" aria-hidden="true">{peaks.map((peak, index) => <span key={index} style={{ height: `${Math.max(5, peak * 100)}%` }} />)}</span><span className="timeline-bars timeline-bars-played" aria-hidden="true">{peaks.map((peak, index) => <span key={index} style={{ height: `${Math.max(5, peak * 100)}%` }} />)}</span></>}
      <input type="range" min="0" max={duration} step="0.1" value={Math.min(value, duration)} aria-label="Pozice ve skladbě" aria-describedby={descriptionId}
        disabled={!player.current || !duration || (player.phase === 'starting' && !seeking)}
        aria-disabled={seeking || undefined}
        onFocus={() => { focused.current = true; setFocusedPosition(latestTime.current) }}
        onBlur={() => { focused.current = false; setFocusedPosition(null) }}
        onPointerDown={event => { if (seekingRef.current) event.preventDefault(); else dragging.current = true }}
        onPointerUp={endDrag}
        onLostPointerCapture={endDrag}
        onPointerCancel={() => { dragging.current = false; previewRef.current = null; setPreview(null) }}
        onKeyDown={event => {
          if (seekingRef.current) {
            if (['Home', 'End', 'ArrowLeft', 'ArrowDown', 'ArrowRight', 'ArrowUp', 'PageDown', 'PageUp'].includes(event.key)) event.preventDefault()
            return
          }
          const audioTime = player.audioRef.current?.currentTime
          const current = !player.nativeOutput && typeof audioTime === 'number' && Number.isFinite(audioTime) ? audioTime : latestTime.current
          const target = event.key === 'Home' ? 0 : event.key === 'End' ? duration
            : event.key === 'ArrowLeft' || event.key === 'ArrowDown' ? current - 5
            : event.key === 'ArrowRight' || event.key === 'ArrowUp' ? current + 5
            : event.key === 'PageDown' ? current - 10 : event.key === 'PageUp' ? current + 10 : null
          if (target === null) return
          event.preventDefault()
          void commitSeek(Math.min(duration, Math.max(0, target)))
        }}
        onChange={event => { if (seekingRef.current) return; const next = Number(event.target.value); if (dragging.current) updatePreview(next); else void commitSeek(next) }}
        aria-valuetext={`${formatTime(value)} z ${duration ? formatTime(duration) : 'neznámé délky'}`} />
    </span>
    <span aria-hidden="true">{duration ? formatTime(duration) : '—:—'}</span>
    <span id={descriptionId} className="sr-only">{formatTime(value)} z {duration ? formatTime(duration) : 'neznámé délky'}{focusedPosition !== null && player.phase === 'playing' ? '. Poslední vybraná poloha, přehrávání pokračuje.' : ''}</span>
    {seeking && <span className="sr-only" role="status">Přesouvám přehrávání na zvolené místo.</span>}
  </label>
}
