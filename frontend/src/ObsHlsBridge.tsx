import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'
import { LiveVst3Choice, type LiveVst3Choice as EffectChoice } from './LiveVst3Choice'

type Status = { status: 'running' | 'stopped'; port: number | null }
type PlaylistCheck = { state: 'ready'; revision: number; entries: number } |
  { state: 'stopped' | 'changed' | 'not_ready' | 'unavailable' }
type LivePhase = 'idle' | 'starting' | 'resetting' | 'sending' | 'waiting' | 'waiting_invalid' | 'busy' | 'failed'
type LiveCheck = { state: 'ready'; phase: LivePhase; entry_id: string | null; skipped: number; last_skipped_entry_id: string | null; title?: string; lastSkippedTitle?: string } |
  { state: 'stopped' | 'changed' | 'unavailable' }
type LiveControl = { entry_id: string; playback_id: string; skip_pending: boolean }
type EffectStatus = { state: 'disabled' | 'ready' | 'resetting' | 'active' | 'fallback' | 'failed'; latency_frames: number | null; clipped_samples: number } | { state: 'unavailable' | 'stopped' }
type EffectControl = { state: 'active'; session_id: string; bypassed: boolean; pending: boolean } | { state: 'inactive' | 'unavailable' | 'stopped' }

/** Explicitly start a local service; it is not started on page load. */
export function ObsHlsBridge({ onPort, live = false }: { onPort: (port: number | null) => void; live?: boolean }) {
  const [status, setStatus] = useState<Status | null>(null)
  const [available, setAvailable] = useState<boolean | null>(null)
  const [windows, setWindows] = useState(false)
  const [ffmpeg, setFfmpeg] = useState('')
  const [ffmpegSource, setFfmpegSource] = useState<'system' | 'flatpak_runtime'>('system')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [playlistCheck, setPlaylistCheck] = useState<PlaylistCheck | null>(null)
  const [liveCheck, setLiveCheck] = useState<LiveCheck | null>(null)
  const [liveControl, setLiveControl] = useState<LiveControl | null>(null)
  const [skipNotice, setSkipNotice] = useState('')
  const [effectChoice, setEffectChoice] = useState<EffectChoice>({ enabled: false, config: null })
  const [effectBusy, setEffectBusy] = useState(false)
  const [effectStatus, setEffectStatus] = useState<EffectStatus | null>(null)
  const [effectControl, setEffectControl] = useState<EffectControl | null>(null)
  const [effectNotice, setEffectNotice] = useState('')
  const active = useRef(false)
  const mounted = useRef(false)
  const sequence = useRef(0)
  const lastPort = useRef<number | null>(null)
  const onPortRef = useRef(onPort)
  onPortRef.current = onPort

  useEffect(() => {
    const lifecycle = new AbortController()
    let pending = false
    const refresh = async () => {
      if (pending) return
      pending = true
      const signal = AbortSignal.any([lifecycle.signal, AbortSignal.timeout(4000)])
      try {
        const value: unknown = await (await apiRequest('/api/v1/obs/hls-bridge/capabilities', { signal, cache: 'no-store' })).json()
        signal.throwIfAborted()
        if (!value || typeof value !== 'object' || !('available' in value) || typeof value.available !== 'boolean') throw new Error('invalid capability')
        setAvailable(value.available)
        setWindows('platform' in value && value.platform === 'windows')
      } catch { if (!lifecycle.signal.aborted) setAvailable(null) }
      finally { pending = false }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 30000)
    return () => { lifecycle.abort(); window.clearInterval(timer) }
  }, [])

  function invalidate() {
    setStatus(null)
    setPlaylistCheck(null)
    if (lastPort.current !== null) { lastPort.current = null; onPortRef.current(null) }
  }

  function accept(value: unknown) {
    if (!value || typeof value !== 'object' || !('status' in value) || !('port' in value) ||
      (value.status !== 'running' && value.status !== 'stopped') ||
      (value.status === 'running' && (!Number.isInteger(value.port) || Number(value.port) < 1 || Number(value.port) > 65535)) ||
      (value.status === 'stopped' && value.port !== null)) throw new Error('Stav mostu není platný.')
    const next = value as Status
    setStatus(next)
    if (next.port !== lastPort.current) { setPlaylistCheck(null); lastPort.current = next.port; onPortRef.current(next.port) }
  }

  useEffect(() => {
    mounted.current = true
    const lifecycle = new AbortController()
    let pending = false
    const refresh = async () => {
      if (active.current || pending) return
      pending = true
      const request = ++sequence.current
      const signal = AbortSignal.any([lifecycle.signal, AbortSignal.timeout(4000)])
      try {
        const response = await apiRequest('/api/v1/obs/hls-bridge', { signal, cache: 'no-store' })
        const value: unknown = await response.json()
        signal.throwIfAborted()
        if (mounted.current && request === sequence.current) { accept(value); setError('') }
      } catch {
        if (mounted.current && request === sequence.current) { invalidate(); setError('Stav místního mostu není dostupný.') }
      } finally { pending = false }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 5000)
    return () => { mounted.current = false; sequence.current++; lifecycle.abort(); window.clearInterval(timer) }
  }, [])

  useEffect(() => {
    if (!live || status?.status !== 'running') { setLiveCheck(null); setLiveControl(null); return }
    let cancelled = false
    let pending = false
    let activeRequest: AbortController | null = null
    const refresh = async () => {
      if (pending) return
      pending = true
      const controller = new AbortController()
      activeRequest = controller
      const timeout = window.setTimeout(() => controller.abort(), 6000)
      try {
        const response = await apiRequest('/api/v1/obs/hls-bridge/live-status', { cache: 'no-store', signal: controller.signal })
        const value: unknown = await response.json()
        if (!value || typeof value !== 'object' || !('state' in value)) throw new Error('invalid status')
        const result = value as Record<string, unknown>
        if (result.state === 'ready') {
          if (!['idle','starting','resetting','sending','waiting','waiting_invalid','busy','failed'].includes(String(result.phase)) ||
              !Number.isInteger(result.skipped) || Number(result.skipped) < 0 || Number(result.skipped) > 1000 ||
              (result.phase === 'sending' ? typeof result.entry_id !== 'string' || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(result.entry_id) : result.entry_id !== null) ||
              (Number(result.skipped) ? typeof result.last_skipped_entry_id !== 'string' || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(result.last_skipped_entry_id) : result.last_skipped_entry_id !== null)) throw new Error('invalid status')
          let title: string | undefined
          let lastSkippedTitle: string | undefined
          if (result.phase === 'sending' || Number(result.skipped) > 0) {
            try {
              const playlist = await apiRequest('/api/v1/playlist', { cache: 'no-store', signal: controller.signal })
              const data: unknown = await playlist.json()
              if (data && typeof data === 'object' && 'entries' in data && Array.isArray(data.entries)) {
                const entry: unknown = data.entries.find((item: unknown) => !!item && typeof item === 'object' && 'id' in item && item.id === result.entry_id)
                if (entry && typeof entry === 'object' && 'title' in entry && typeof entry.title === 'string') title = entry.title
                const skippedEntry: unknown = data.entries.find((item: unknown) => !!item && typeof item === 'object' && 'id' in item && item.id === result.last_skipped_entry_id)
                if (skippedEntry && typeof skippedEntry === 'object' && 'title' in skippedEntry && typeof skippedEntry.title === 'string') lastSkippedTitle = skippedEntry.title
              }
            } catch { /* Status remains useful even if the title cannot be loaded. */ }
          }
          let control: LiveControl | null = null
          if (result.phase === 'sending') {
            try {
              const response = await apiRequest('/api/v1/obs/hls-bridge/live-control', { cache: 'no-store', signal: controller.signal })
              const data: unknown = await response.json()
              if (data && typeof data === 'object' && 'state' in data && data.state === 'playing' &&
                  'entry_id' in data && data.entry_id === result.entry_id &&
                  'playback_id' in data && typeof data.playback_id === 'string' && /^[0-9a-f]{32}$/.test(data.playback_id) &&
                  'skip_pending' in data && typeof data.skip_pending === 'boolean') {
                control = { entry_id: data.entry_id as string, playback_id: data.playback_id, skip_pending: data.skip_pending }
              }
            } catch { /* Playback status remains useful without control. */ }
          }
          if (!cancelled) {
            setLiveCheck({ state:'ready', phase:result.phase as LivePhase, entry_id:result.entry_id as string | null, skipped:Number(result.skipped), last_skipped_entry_id:result.last_skipped_entry_id as string | null, title, lastSkippedTitle })
            setLiveControl(control)
          }
        } else if (['stopped','changed','unavailable'].includes(String(result.state))) {
          if (!cancelled) { setLiveCheck({ state:result.state as 'stopped' | 'changed' | 'unavailable' }); setLiveControl(null) }
        } else throw new Error('invalid status')
      } catch {
        if (!cancelled) { setLiveCheck({ state:'unavailable' }); setLiveControl(null) }
      } finally {
        window.clearTimeout(timeout)
        if (activeRequest === controller) activeRequest = null
        pending = false
      }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 5000)
    return () => { cancelled = true; activeRequest?.abort(); window.clearInterval(timer) }
  }, [live, status?.status, status?.port])

  useEffect(() => {
    if (!live || status?.status !== 'running') { setEffectStatus(null); setEffectControl(null); setEffectNotice(''); return }
    let cancelled = false; let pending = false
    const refresh = async () => {
      if (pending) return
      pending = true
      try {
        const response = await apiRequest('/api/v1/obs/hls-bridge/live-effect-status', { cache: 'no-store', signal: AbortSignal.timeout(6000) })
        const value: unknown = await response.json()
        if (!value || typeof value !== 'object' || !('state' in value)) throw new Error('invalid effect status')
        if (value.state === 'stopped' || value.state === 'unavailable') {
          if (!cancelled) setEffectStatus({ state: value.state })
        } else if (['disabled', 'ready', 'resetting', 'active', 'fallback', 'failed'].includes(String(value.state)) && 'latency_frames' in value && 'clipped_samples' in value &&
            (value.latency_frames === null || Number.isInteger(value.latency_frames) && Number(value.latency_frames) >= 0 && Number(value.latency_frames) <= 480000) &&
            Number.isSafeInteger(value.clipped_samples) && Number(value.clipped_samples) >= 0) {
          if (!cancelled) setEffectStatus(value as EffectStatus)
        } else throw new Error('invalid effect status')
      } catch { if (!cancelled) setEffectStatus({ state: 'unavailable' }) }
      try {
        const response = await apiRequest('/api/v1/obs/hls-bridge/live-effect-control', { cache: 'no-store', signal: AbortSignal.timeout(6000) })
        const value: unknown = await response.json()
        if (!value || typeof value !== 'object' || !('state' in value)) throw new Error('invalid effect control')
        if (value.state === 'inactive' || value.state === 'stopped' || value.state === 'unavailable') {
          if (!cancelled) setEffectControl({ state: value.state })
        } else if (value.state === 'active' && 'session_id' in value && typeof value.session_id === 'string' && /^[0-9a-f]{32}$/.test(value.session_id) &&
            'bypassed' in value && typeof value.bypassed === 'boolean' && 'pending' in value && typeof value.pending === 'boolean') {
          if (!cancelled) setEffectControl(value as EffectControl)
        } else throw new Error('invalid effect control')
      } catch { if (!cancelled) setEffectControl({ state: 'unavailable' }) }
      finally { pending = false }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 5000)
    return () => { cancelled = true; window.clearInterval(timer) }
  }, [live, status?.status, status?.port])

  async function change(action: 'start' | 'stop') {
    if (active.current) return
    active.current = true; sequence.current++; setBusy(true); setError(''); setPlaylistCheck(null)
    const signal = AbortSignal.timeout(45000)
    try {
      const response = await apiRequest(`/api/v1/obs/hls-bridge/${action}`, action === 'start'
        ? { method: 'POST', signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ allow_local_clients: true, ffmpeg_source: ffmpegSource, ffmpeg_path: ffmpegSource === 'system' ? ffmpeg.trim() || null : null, live_vst3: live && effectChoice.enabled ? effectChoice.config : null }) }
        : { method: 'POST', signal })
      const value: unknown = await response.json()
      signal.throwIfAborted()
      if (mounted.current) accept(value)
    } catch (err) {
      if (mounted.current) {
        invalidate()
        setError(err instanceof DOMException && err.name === 'TimeoutError' ? 'Výsledek příkazu není známý. Stav mostu se znovu ověří.' : err instanceof Error ? `${err.message} Stav mostu se znovu ověří.` : 'Most se nepodařilo ovládat. Stav mostu se znovu ověří.')
      }
    } finally { active.current = false; if (mounted.current) setBusy(false) }
  }

  async function checkPlaylist() {
    if (active.current || status?.status !== 'running') return
    active.current = true; const request = ++sequence.current
    setBusy(true); setError(''); setPlaylistCheck(null)
    try {
      const response = await apiRequest('/api/v1/obs/hls-bridge/check-playlist', { cache: 'no-store', signal: AbortSignal.timeout(10000) })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('state' in value) ||
          !['ready', 'stopped', 'changed', 'not_ready', 'unavailable'].includes(String(value.state)))
        throw new Error('Odpověď kontroly není platná.')
      if (value.state === 'ready' && (!('revision' in value) || !Number.isSafeInteger(value.revision) ||
          Number(value.revision) < 0 || !('entries' in value) || !Number.isInteger(value.entries) ||
          Number(value.entries) < 1 || Number(value.entries) > 1000))
        throw new Error('Odpověď kontroly není platná.')
      if (mounted.current && request === sequence.current) setPlaylistCheck(value as PlaylistCheck)
    } catch {
      if (mounted.current && request === sequence.current) setError('Playlist přes most nelze ověřit.')
    } finally { active.current = false; if (mounted.current) setBusy(false) }
  }

  async function skipCurrent() {
    if (active.current || !liveControl || liveControl.skip_pending || status?.status !== 'running') return
    const playbackId = liveControl.playback_id
    active.current = true; setBusy(true); setSkipNotice(''); setError('')
    try {
      const response = await apiRequest('/api/v1/obs/hls-bridge/live-skip', {
        method: 'POST', signal: AbortSignal.timeout(8000), headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ playback_id: playbackId }),
      })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('state' in value)) throw new Error('invalid response')
      if (!mounted.current) return
      setLiveControl(null)
      setSkipNotice(value.state === 'accepted' ? 'Požadavek na přeskočení byl přijat. Zvuk načtený do OBS může ještě chvíli dohrávat.' :
        value.state === 'changed' ? 'Skladba se mezitím změnila nebo již byla požádána o přeskočení. Další skladba tímto požadavkem přeskočena nebyla.' :
        'Výsledek požadavku nelze potvrdit. Před dalším pokusem ověřte aktuální stav.')
    } catch {
      if (mounted.current) { setLiveControl(null); setSkipNotice('Výsledek požadavku nelze potvrdit. Před dalším pokusem ověřte aktuální stav.') }
    } finally { active.current = false; if (mounted.current) setBusy(false) }
  }

  async function setBypassed(bypassed: boolean) {
    if (active.current || effectStatus?.state !== 'active' || effectControl?.state !== 'active' || effectControl.pending || status?.status !== 'running') return
    const sessionId = effectControl.session_id
    active.current = true; setBusy(true); setEffectNotice('')
    try {
      const response = await apiRequest('/api/v1/obs/hls-bridge/live-effect-bypass', { method:'POST', signal: AbortSignal.timeout(8000), headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ session_id:sessionId, bypassed }) })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('state' in value)) throw new Error('invalid response')
      if (!mounted.current) return
      if (value.state === 'accepted') {
        setEffectControl(current => current?.state === 'active' && current.session_id === sessionId ? { ...current, pending:true } : current)
        setEffectNotice('Požadavek byl přijat. Změna se projeví po zpracování zvuku a případné zásobě v OBS.')
      } else {
        setEffectControl(null)
        setEffectNotice(value.state === 'unchanged' ? 'Toto nastavení už platí; znovu ověřte stav.' : 'Relace nebo stav efektu se mezitím změnily. Znovu ověřte stav.')
      }
    } catch {
      if (mounted.current) { setEffectControl(null); setEffectNotice('Výsledek nelze potvrdit. Před dalším pokusem ověřte aktuální stav.') }
    } finally { active.current = false; if (mounted.current) setBusy(false) }
  }

  return <div>
    <p>Místní most zpřístupní schválené skladby procesům na tomto počítači. Po zavření backendu se ukončí. Jeho síťový prostor musí být dostupný z OBS.</p>
    {available === false && <p role="status">Místní zvukový most zatím na tomto systému není dostupný. Průběžné přehrávání playlistu přes OBS se připravuje.</p>}
    {windows && <p>Windows propojení s OBS je experimentální. V některých testech byl záznam tichý i po spuštění přehrávání. Před vysíláním i během něj ověřujte zvuk v OBS.</p>}
    {available === null && <p role="status">Dostupnost místního zvukového mostu se nepodařilo ověřit.</p>}
    {live && <p>V průběžném toku se po změně pořadí další neodehrané skladby vybírají podle aktuálního playlistu. Po odpojení a opětovném připojení most zkusí přerušenou skladbu od začátku a pokračuje dosud neodehranými; po restartu mostu začíná od první. Kvůli vyrovnávací paměti nemusí navázání odpovídat poslednímu slyšenému zvuku; přehrávání jinými přehrávači se do postupu mostu nezapočítává. Odebrání právě zpracovávané skladby se projeví při další kontrole; zvuk načtený do OBS už nelze odvolat.</p>}
    <p role="status">{status?.status === 'running' ? `Most běží na portu ${status.port}.` : status?.status === 'stopped' ? 'Most není spuštěný.' : 'Stav mostu není známý.'}</p>
    {live && status?.status === 'running' && <div><p role="status">{!liveCheck ? 'Načítám stav průběžného toku…' : liveCheck.state !== 'ready' ? 'Stav průběžného toku není dostupný.' :
      liveCheck.phase === 'idle' ? 'K průběžnému toku není připojen žádný posluchač.' :
      liveCheck.phase === 'starting' ? 'Most připravuje průběžný tok.' :
      liveCheck.phase === 'resetting' ? 'Most obnovuje VST3 efekt a dočasně posílá ticho.' :
      liveCheck.phase === 'waiting' ? 'Posluchač je připojen; most čeká na další skladbu a připravuje ticho.' :
      liveCheck.phase === 'waiting_invalid' ? 'Posluchač je připojen; žádnou dostupnou skladbu nelze přehrát, most připravuje ticho. Zkontrolujte playlist.' :
      liveCheck.phase === 'sending' ? `Posluchač je připojen; most zpracovává ${liveCheck.title ? `skladbu „${liveCheck.title}“` : 'skladbu z playlistu'}.` :
      liveCheck.phase === 'busy' ? 'Playlist už používá jiný přehrávač NewsRS. Nejprve ho zastavte a pak zdroj v OBS znovu zapněte.' :
      'Průběžný tok skončil chybou. Zkontrolujte playlist, most a OBS před dalším spuštěním.'}</p>
      <p role={effectStatus?.state === 'fallback' || effectStatus?.state === 'failed' ? 'alert' : 'status'}>{!effectStatus ? 'Načítám stav VST3 efektu…' : effectStatus.state === 'disabled' ? 'Průběžný tok nemá zapnutý VST3 efekt.' :
        effectStatus.state === 'ready' ? 'VST3 efekt je vybrán; při připojení posluchače se znovu připraví.' :
        effectStatus.state === 'resetting' ? 'VST3 efekt se znovu připravuje; jeho předchozí zvuková paměť se zahazuje.' :
        effectStatus.state === 'active' ? `VST3 efekt zpracovává zvuk. Nahlášené zpoždění: ${effectStatus.latency_frames} vzorků; omezené přebuzené vzorky: ${effectStatus.clipped_samples}.` :
        effectStatus.state === 'fallback' ? 'VST3 efekt selhal. Připojený tok přešel na přímý zvuk podle zvolené záložní volby. Před dalším připojením ukončete most a zkontrolujte efekt.' :
        effectStatus.state === 'failed' ? 'VST3 efekt selhal. Tok byl zastaven; před dalším použitím ukončete most a zkontrolujte efekt.' : 'Stav VST3 efektu není dostupný.'}</p>
      {effectStatus?.state === 'active' && effectStatus.clipped_samples > 0 && <p role="alert" className="error-message">Výstup VST3 efektu obsahuje omezené přebuzené vzorky a může být zkreslený. Zkontrolujte zvuk a upravte úroveň nebo nastavení efektu. Počet platí od poslední přípravy efektu a může zahrnovat i dobu přehrávání bez jeho účinku.</p>}
      {effectStatus?.state === 'active' && effectControl?.state === 'active' && <div><p role="status">{effectControl.pending ? 'Přepnutí účinku se zpracovává.' : effectControl.bypassed ? 'Účinek VST3 je v průběžném toku vyřazený.' : 'Účinek VST3 je v průběžném toku zapnutý.'}</p>
        <button type="button" className="subtle-button enabled-button" disabled={busy || effectControl.pending} onClick={() => void setBypassed(!effectControl.bypassed)}>{effectControl.bypassed ? 'Znovu zapnout účinek VST3' : 'Přehrát bez účinku VST3'}</button>
        <p>Efekt zůstává spuštěný i při poslechu bez jeho účinku; při chybě se použije zvolený postup. Přechod se krátce prolíná a přímý zvuk se zpožďuje podle údaje efektu. Po ručním přeskočení nebo při pokračování po odebrání či zneplatnění již zpracované skladby se efekt i přímá větev znovu připraví a most zatím posílá ticho. Do kontroly a ze zásobníků kodéru či OBS může již připravený zvuk ještě doznít. Úrovně se mohou lišit; přepnutí zkontrolujte poslechem.</p></div>}
      {effectNotice && <p role="status">{effectNotice}</p>}
      {liveCheck?.state === 'ready' && liveCheck.skipped > 0 && <p role="status">Počet různých automaticky přeskočených skladeb během tohoto připojení: {liveCheck.skipped >= 1000 ? 'alespoň ' : ''}{liveCheck.skipped}.{liveCheck.lastSkippedTitle && ` Naposledy přeskočena: „${liveCheck.lastSkippedTitle}“. `} {liveCheck.phase === 'sending' && liveCheck.entry_id === liveCheck.last_skipped_entry_id ? 'Most nyní tuto naposledy přeskočenou skladbu znovu zpracovává.' : 'Některé již mohou být znovu dostupné nebo přehrané.'} Aktuální stav najdete v playlistu.</p>}
      {windows && <p>Živé VST3 efekty v tomto mostu zatím nejsou na Windows dostupné.</p>}
      <button type="button" className="subtle-button enabled-button" disabled={busy || !liveControl || liveControl.skip_pending} onClick={() => void skipCurrent()}>Přeskočit aktuální skladbu v průběžném toku</button>
      {skipNotice && <p role="status">{skipNotice}</p>}
      <p>Přeskočení skladbu neodebere z playlistu. Při opakování playlistu se může přehrát znovu. Kvůli zásobě zvuku v mostu a OBS se změna může projevit se zpožděním.</p>
      <p>Stav pochází z mostu a může mít zpoždění. Nepotvrzuje, že posluchačem je OBS ani že je zvuk slyšet nebo vysílán.</p></div>}
    {status?.status !== 'running' && <><label htmlFor="hls-ffmpeg-source">Zdroj FFmpegu</label><select id="hls-ffmpeg-source" value={ffmpegSource} disabled={busy} onChange={event => setFfmpegSource(event.target.value as 'system' | 'flatpak_runtime')}><option value="system">FFmpeg dostupný aplikaci</option>{!windows && <option value="flatpak_runtime">Flatpak runtime 26.08 (Linux x86_64)</option>}</select>
      {ffmpegSource === 'system' ? <><label htmlFor="hls-ffmpeg-path">Úplná cesta k FFmpegu (volitelná)</label><input id="hls-ffmpeg-path" value={ffmpeg} maxLength={4096} disabled={busy} onChange={event => setFfmpeg(event.target.value)} /><p>Pole ponechte prázdné, pokud je FFmpeg dostupný aplikaci. Ve Flatpaku se hledá uvnitř jeho prostředí.</p></> : <p>Na hostiteli použije nainstalovaný freedesktop runtime 26.08. V NewsRS Flatpaku použije FFmpeg z jeho ověřeného runtime 26.08. Tento způsob je experimentální.</p>}
      <p>Před spuštěním se ověří převod krátkého umělého stereo zvuku.</p></>}
    {live && status?.status !== 'running' && (windows ? <p>Živé VST3 efekty v tomto mostu zatím nejsou na Windows dostupné.</p> : <LiveVst3Choice disabled={busy} onChange={setEffectChoice} onBusyChange={setEffectBusy} />)}
    <button type="button" className="subtle-button enabled-button" disabled={busy || !status || (status.status !== 'running' && (available !== true || live && (effectBusy || effectChoice.enabled && !effectChoice.config)))} onClick={() => void change(status?.status === 'running' ? 'stop' : 'start')}>{status?.status === 'running' ? 'Ukončit místní most' : 'Spustit místní most'}</button>
    {status?.status === 'running' && <div><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void checkPlaylist()}>Zkontrolovat playlist v mostu</button>
      {playlistCheck && <p role="status">{playlistCheck.state === 'ready'
        ? 'Při poslední kontrole most nabídl playlist verze ' + playlistCheck.revision + '; skladeb: ' + playlistCheck.entries + '.'
        : playlistCheck.state === 'not_ready' ? 'Most playlist odmítl. Zkontrolujte, zda není prázdný a zda jsou všechny skladby a zdroje platné a odpovídají limitům.'
        : playlistCheck.state === 'changed' ? 'Most se během kontroly změnil. Zkuste kontrolu znovu.'
        : playlistCheck.state === 'stopped' ? 'Most už není spuštěný.'
        : 'Playlist přes most není dostupný.'}</p>}
      <p>Kontrola ověřuje konečný seznam HLS v okamžiku načtení, nikoli převod zvuku ani přehrávání v OBS. Průběžný tok může při prázdném playlistu čekat tichem. Po změně playlistu je nutné stav znovu ověřit.</p></div>}
    {busy && <p role="status">Zpracovávám požadavek…</p>}{error && <p role="alert" className="error-message">{error}</p>}
  </div>
}
