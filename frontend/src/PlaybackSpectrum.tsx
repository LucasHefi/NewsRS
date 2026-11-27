import { useEffect, useRef, useState } from 'react'
import type { PlaylistPlayer } from './PlaylistPlayback'

type CapturableAudio = HTMLAudioElement & { captureStream?: () => MediaStream }

export function PlaybackSpectrum({ player }: { player: PlaylistPlayer }) {
  const [enabled, setEnabled] = useState(false)
  const [visible, setVisible] = useState(!document.hidden)
  const [reducedMotion, setReducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  const [error, setError] = useState('')
  const [panelOpen, setPanelOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const bars = useRef<HTMLSpanElement>(null)

  useEffect(() => {
    const details = root.current?.closest('details')
    const update = () => setPanelOpen(Boolean(details?.open))
    update()
    details?.addEventListener('toggle', update)
    return () => details?.removeEventListener('toggle', update)
  }, [])

  useEffect(() => {
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
    const visibility = () => setVisible(!document.hidden)
    const changeMotion = () => setReducedMotion(motion.matches)
    document.addEventListener('visibilitychange', visibility)
    motion.addEventListener('change', changeMotion)
    return () => { document.removeEventListener('visibilitychange', visibility); motion.removeEventListener('change', changeMotion) }
  }, [])

  useEffect(() => {
    if (!enabled || !panelOpen || !visible || reducedMotion || player.nativeOutput || player.phase !== 'playing' || player.buffering) return
    const audio = player.audioRef.current as CapturableAudio | null
    if (!audio?.captureStream || !window.AudioContext) { setError('Živé spektrum není v tomto prohlížeči dostupné.'); return }
    let cancelled = false
    let frame = 0
    let stream: MediaStream | null = null
    let context: AudioContext | null = null
    setError('')
    try {
      stream = audio.captureStream()
      if (!stream.getAudioTracks().length) throw new Error('Zvukový signál není dostupný.')
      context = new AudioContext()
      const source = context.createMediaStreamSource(stream)
      const analyser = context.createAnalyser()
      const silence = context.createGain()
      analyser.fftSize = 2048
      silence.gain.value = 0
      source.connect(analyser); analyser.connect(silence); silence.connect(context.destination)
      const values = new Uint8Array(analyser.frequencyBinCount)
      const sampleRate = context.sampleRate
      let lastDraw = 0
      const draw = (now: number) => {
        if (cancelled) return
        if (now - lastDraw >= 50) {
          analyser.getByteFrequencyData(values)
          const elements = bars.current?.children
          if (elements) for (let index = 0; index < elements.length; index++) {
            const low = 60 * (12000 / 60) ** (index / elements.length)
            const high = 60 * (12000 / 60) ** ((index + 1) / elements.length)
            const start = Math.max(1, Math.floor(low * analyser.fftSize / sampleRate))
            const end = Math.min(values.length, Math.max(start + 1, Math.ceil(high * analyser.fftSize / sampleRate)))
            let peak = 0
            for (let bin = start; bin < end; bin++) peak = Math.max(peak, values[bin])
            const bar = elements[index] as HTMLElement
            bar.style.transform = `scaleY(${Math.max(.05, peak / 255)})`
          }
          lastDraw = now
        }
        frame = requestAnimationFrame(draw)
      }
      void context.resume().then(() => { if (!cancelled) frame = requestAnimationFrame(draw) }).catch(() => { if (!cancelled) setError('Živé spektrum se nepodařilo spustit.') })
    } catch {
      setError('Živé spektrum se nepodařilo spustit.')
    }
    return () => {
      cancelled = true
      cancelAnimationFrame(frame)
      stream?.getTracks().forEach(track => track.stop())
      if (context && context.state !== 'closed') void context.close()
    }
  }, [enabled, panelOpen, visible, reducedMotion, player.nativeOutput, player.phase, player.buffering, player.current?.id, player.audioRef])

  const paused = reducedMotion ? 'Vypnuto systémovým omezením pohybu.' : player.nativeOutput ? 'Pro vybrané zvukové zařízení není spektrum dostupné.' : player.phase !== 'playing' || player.buffering ? 'Spektrum se zobrazí při přehrávání.' : ''
  return <div className="playback-spectrum" ref={root}>
    <button type="button" className="subtle-button enabled-button" aria-pressed={enabled} onClick={() => { setError(''); setEnabled(value => !value) }}>Živé spektrum {enabled ? 'zapnuto' : 'vypnuto'}</button>
    {enabled && !paused && !error && <span ref={bars} className="spectrum-bars" aria-hidden="true">{Array.from({ length: 12 }, (_, index) => <span key={index} />)}</span>}
    {enabled && (paused || error) && <span role="status">{paused || error}</span>}
  </div>
}
