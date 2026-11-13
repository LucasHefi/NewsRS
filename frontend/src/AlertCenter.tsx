import { useEffect, useRef, useState } from 'react'
import { Bell } from 'lucide-react'
import { apiRequest } from './api'
import { obsAlert } from './obsAlert'
import type { ObsState } from './obsMonitor'
import { compareAlertLevels, notificationText, type AlertLevels } from './localNotifications'
import { AlertHistory } from './AlertHistory'
import { ObsAlertHistory, parseObsHistory, type ObsHistoryPage } from './ObsAlertHistory'
import { liveEffectMessage, parseLiveEffect, type LiveEffectObservation } from './liveEffectAlert'
import { liveAudioMessage, parseLiveAudio, type LiveAudioObservation } from './liveAudioAlert'
import { LiveAlertHistory } from './LiveAlertHistory'
import type { OperationalNotice } from './operationalNotice'

type Issue = { key: 'disk' | 'feeds' | 'jobs' | 'gpu_temperature'; severity: 'critical' | 'warning'; count: number; available_bytes?: number; highest_celsius?: number }
type Thresholds = { revision: number; disk_warning_mib: number; disk_critical_mib: number; gpu_warning_c: number; gpu_critical_c: number }
type Snapshot = { observed_at: string; gpu_observed_at: string | null; issues: Issue[]; thresholds: Thresholds; checks: { disk: 'available' | 'unknown'; obs: 'not_monitored'; gpu: 'available' | 'partial' | 'unknown' } }

function validThresholds(value: unknown): value is Thresholds {
  if (!value || typeof value !== 'object') return false
  const v = value as Thresholds
  return [v.revision, v.disk_warning_mib, v.disk_critical_mib, v.gpu_warning_c, v.gpu_critical_c].every(Number.isSafeInteger) &&
    v.revision >= 0 && v.revision <= 2147483647 && v.disk_critical_mib >= 1 && v.disk_critical_mib < v.disk_warning_mib && v.disk_warning_mib <= 1048576 && v.gpu_warning_c >= 30 && v.gpu_warning_c < v.gpu_critical_c && v.gpu_critical_c <= 120
}

function ThresholdForm({ initial, onSaved, onClose }: { initial: Thresholds; onSaved: () => void; onClose: () => void }) {
  const [values, setValues] = useState({ disk_warning_mib: String(initial.disk_warning_mib), disk_critical_mib: String(initial.disk_critical_mib), gpu_warning_c: String(initial.gpu_warning_c), gpu_critical_c: String(initial.gpu_critical_c) })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [needsReload, setNeedsReload] = useState(false)
  const fields = [
    ['disk_warning_mib', 'Varování při volném místě pod (MiB)', 2, 1048576],
    ['disk_critical_mib', 'Kritický stav při volném místě pod (MiB)', 1, 1048575],
    ['gpu_warning_c', 'Varování při teplotě GPU od (°C)', 30, 119],
    ['gpu_critical_c', 'Kritický stav při teplotě GPU od (°C)', 31, 120],
  ] as const
  async function save(event: React.FormEvent) {
    event.preventDefault()
    if (busy || needsReload) return
    const data = { revision: initial.revision, disk_warning_mib: Number(values.disk_warning_mib), disk_critical_mib: Number(values.disk_critical_mib), gpu_warning_c: Number(values.gpu_warning_c), gpu_critical_c: Number(values.gpu_critical_c) }
    if (Object.values(values).some(value => !/^\d+$/.test(value)) || !validThresholds(data)) { setError('Zkontrolujte hodnoty: kritická hranice místa musí být nižší a kritická teplota vyšší než varovná.'); return }
    setBusy(true); setError('')
    try {
      const response = await apiRequest('/api/v1/alert-thresholds', { method:'PUT', signal:AbortSignal.timeout(10000), headers:{'Content-Type':'application/json'}, body:JSON.stringify(data) })
      const saved: unknown = await response.json()
      if (!validThresholds(saved) || saved.revision !== initial.revision + 1 || saved.disk_warning_mib !== data.disk_warning_mib || saved.disk_critical_mib !== data.disk_critical_mib || saved.gpu_warning_c !== data.gpu_warning_c || saved.gpu_critical_c !== data.gpu_critical_c) throw new Error('Uložení se nepodařilo ověřit. Načtěte aktuální prahy znovu.')
      onSaved()
    } catch (err) {
      setNeedsReload(true)
      setError(err instanceof TypeError || err instanceof SyntaxError || (err instanceof DOMException && err.name === 'TimeoutError')
        ? 'Výsledek uložení není známý. Zavřete formulář a znovu načtěte aktuální prahy.'
        : (err instanceof Error ? err.message : 'Prahy se nepodařilo uložit.') + ' Uložení nelze potvrdit; před dalším pokusem zavřete formulář a načtěte aktuální prahy.')
    }
    finally { setBusy(false) }
  }
  return <form onSubmit={event => void save(event)}>
    <p>Limity jsou orientační, nikoli doporučení výrobce. Změna prahu může změnit stav a vyvolat oznámení, aniž by se změnila naměřená hodnota.</p>
    {fields.map(([key, label, min, max]) => <label key={key} style={{display:'block', margin:'8px 0'}}>{label}<input type="number" required min={min} max={max} step={1} value={values[key]} onChange={event => setValues(current => ({...current, [key]:event.target.value}))} /></label>)}
    {error && <p role="alert" className="error-message">{error}</p>}
    <button type="submit" disabled={busy || needsReload}>Uložit prahy</button>{' '}
    <button type="button" disabled={busy} onClick={onClose}>Zavřít a znovu načíst</button>
  </form>
}

function parseSnapshot(value: unknown): Snapshot {
  if (!value || typeof value !== 'object' || !('issues' in value) || !Array.isArray(value.issues) || !('thresholds' in value) || !validThresholds(value.thresholds) || !('checks' in value) || !value.checks || typeof value.checks !== 'object' || !('observed_at' in value) || typeof value.observed_at !== 'string' || !Number.isFinite(Date.parse(value.observed_at))) throw new Error('Neplatná odpověď.')
  const checks = value.checks as Record<string, unknown>
  if (!['available', 'unknown'].includes(String(checks.disk)) || checks.obs !== 'not_monitored' || !['available', 'partial', 'unknown'].includes(String(checks.gpu)) || checks.feeds !== 'available' || checks.jobs !== 'available' || !('gpu_observed_at' in value) || (value.gpu_observed_at !== null && (typeof value.gpu_observed_at !== 'string' || !Number.isFinite(Date.parse(value.gpu_observed_at)))) || (checks.gpu !== 'unknown' && value.gpu_observed_at === null)) throw new Error('Neplatná odpověď.')
  const seen = new Set<string>()
  for (const item of value.issues) {
    if (!item || typeof item !== 'object' || !['disk', 'feeds', 'jobs', 'gpu_temperature'].includes(item.key) || seen.has(item.key) || !['critical', 'warning'].includes(item.severity) || !Number.isSafeInteger(item.count) || item.count < 1 || (item.key === 'disk' && (!Number.isSafeInteger(item.available_bytes) || item.available_bytes < 0)) || (item.key === 'gpu_temperature' && (checks.gpu === 'unknown' || item.count > 32 || typeof item.highest_celsius !== 'number' || !Number.isFinite(item.highest_celsius) || item.highest_celsius < value.thresholds.gpu_warning_c || item.highest_celsius > 150))) throw new Error('Neplatná odpověď.')
    seen.add(item.key)
  }
  return value as Snapshot
}

export function AlertCenter({ obs, onNavigate, onOperationalChange }: { obs: ObsState; onNavigate: (page: 'sources' | 'music' | 'stream') => boolean; onOperationalChange: (notices: OperationalNotice[]) => void }) {
  const [open, setOpen] = useState(false)
  const [rawSnapshot, setSnapshot] = useState<Snapshot | null>(null)
  const [rawState, setState] = useState<'loading' | 'ready' | 'error'>('loading')
  const [notifications, setNotifications] = useState(false)
  const [notificationBusy, setNotificationBusy] = useState(false)
  const [notificationError, setNotificationError] = useState('')
  const [editingThresholds, setEditingThresholds] = useState<Thresholds | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [backgroundObs, setBackgroundObs] = useState<ObsHistoryPage | null>(null)
  const [backgroundUnavailable, setBackgroundUnavailable] = useState(false)
  const [obsClock, setObsClock] = useState(() => Date.now())
  const [liveEffect, setLiveEffect] = useState<LiveEffectObservation | null>(null)
  const [effectCheckedAt, setEffectCheckedAt] = useState<number | null>(null)
  const effectRelevant = useRef(false)
  const [liveAudio, setLiveAudio] = useState<LiveAudioObservation | null>(null)
  const [audioCheckedAt, setAudioCheckedAt] = useState<number | null>(null)
  const audioRelevant = useRef(false)
  const staleSnapshot = rawState === 'ready' && rawSnapshot !== null && (obsClock - Date.parse(rawSnapshot.observed_at) > 90000 || Date.parse(rawSnapshot.observed_at) - obsClock > 5000)
  const state = staleSnapshot ? 'stale' : rawState
  const snapshot = staleSnapshot ? null : rawSnapshot
  // GPU samples have their own shorter lifetime than the overall alert snapshot.
  const gpuStale = !!snapshot && snapshot.checks.gpu !== 'unknown' && (!snapshot.gpu_observed_at || obsClock - Date.parse(snapshot.gpu_observed_at) > 12000 || Date.parse(snapshot.gpu_observed_at) - obsClock > 2000)
  const currentIssues = snapshot?.issues.filter(issue => issue.key !== 'gpu_temperature' || !gpuStale) ?? []
  const previousLevels = useRef<AlertLevels | null>(null)
  const button = useRef<HTMLButtonElement>(null)
  const alertGeneration = useRef(0)
  function reloadThresholds() {
    alertGeneration.current++
    setEditingThresholds(null); setSnapshot(null); setState('loading'); setRefresh(value => value + 1)
  }
  useEffect(() => {
    const timer = window.setInterval(() => setObsClock(Date.now()), 5000)
    const resumed = () => { if (document.visibilityState === 'visible') { setObsClock(Date.now()); setRefresh(value => value + 1) } }
    document.addEventListener('visibilitychange', resumed)
    window.addEventListener('focus', resumed)
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', resumed); window.removeEventListener('focus', resumed) }
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    async function poll() {
      const generation = alertGeneration.current
      try {
        const response = await apiRequest('/api/v1/alerts', { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]), cache: 'no-store' })
        const data = parseSnapshot(await response.json())
        if (!controller.signal.aborted && generation === alertGeneration.current) { setSnapshot(data); setState('ready'); setObsClock(Date.now()) }
      } catch {
        if (!controller.signal.aborted && generation === alertGeneration.current) { setSnapshot(null); setState('error') }
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(poll, 8000)
      }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [refresh])
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    async function poll() {
      try {
        const response = await apiRequest('/api/v1/obs/hls-bridge/live-status', { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]), cache: 'no-store' })
        const data = parseLiveAudio(await response.json())
        if (!controller.signal.aborted) {
          if (data.state === 'stopped') audioRelevant.current = false
          else if (data.state === 'ready') audioRelevant.current = data.phase !== 'idle'
          setLiveAudio(data); setAudioCheckedAt(Date.now()); setObsClock(Date.now())
        }
      } catch {
        if (!controller.signal.aborted) { setLiveAudio(null); setAudioCheckedAt(null); setObsClock(Date.now()) }
      } finally { if (!controller.signal.aborted) timer = window.setTimeout(poll, 8000) }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [refresh])
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    async function poll() {
      try {
        const response = await apiRequest('/api/v1/obs/hls-bridge/live-effect-status', { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]), cache: 'no-store' })
        const data = parseLiveEffect(await response.json())
        if (!controller.signal.aborted) {
          if (data.state !== 'unavailable') effectRelevant.current = data.state !== 'stopped' && data.state !== 'disabled'
          setLiveEffect(data); setEffectCheckedAt(Date.now()); setObsClock(Date.now())
        }
      } catch {
        if (!controller.signal.aborted) { setLiveEffect(null); setEffectCheckedAt(null); setObsClock(Date.now()) }
      } finally { if (!controller.signal.aborted) timer = window.setTimeout(poll, 8000) }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [refresh])
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    async function poll() {
      try {
        const response = await apiRequest('/api/v1/obs-alert-history?limit=1', { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]), cache: 'no-store' })
        const data = parseObsHistory(await response.json())
        if (!controller.signal.aborted) { setBackgroundObs(data); setBackgroundUnavailable(false); setObsClock(Date.now()) }
      } catch {
        if (!controller.signal.aborted) { setBackgroundUnavailable(true); setObsClock(Date.now()) }
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(poll, 10000)
      }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [])
  const obsTimestamp = backgroundObs?.state === 'starting' ? backgroundObs.events[0]?.observed_at : backgroundObs?.last_attempt_at
  const staleObs = backgroundObs?.enabled && (!obsTimestamp || obsClock - Date.parse(obsTimestamp) > 35000 || Date.parse(obsTimestamp) - obsClock > 5000)
  const backgroundMessage = backgroundObs?.enabled ? backgroundUnavailable || staleObs ? 'Sledování OBS na pozadí nemá aktuální kontrolu; stav vysílání není známý.' : backgroundObs.state === 'unavailable' ? 'Sledování OBS na pozadí se přerušilo; stav vysílání není známý.' : backgroundObs.state === 'reconnecting' ? 'OBS při poslední kontrole na pozadí hlásilo opětovné připojování výstupu.' : backgroundObs.state === 'inactive_after_active' ? 'Výstup OBS je při poslední kontrole na pozadí neaktivní, ačkoli dříve aktivní byl; mohl být zastaven i úmyslně.' : null : null
  const directObsMessage = obsAlert(obs, obsClock)
  const obsMessage = [directObsMessage, backgroundMessage].filter(Boolean).join(' ') || null
  const effectStale = effectCheckedAt === null || obsClock - effectCheckedAt > 30000 || effectCheckedAt - obsClock > 5000
  const effectCurrent = effectStale ? null : liveEffect
  const effectMessage = liveEffectMessage(effectCurrent)
  const unknownEffect = effectRelevant.current && (!effectCurrent || effectCurrent.state === 'unavailable')
  const audioStale = audioCheckedAt === null || obsClock - audioCheckedAt > 30000 || audioCheckedAt - obsClock > 5000
  const audioCurrent = audioStale ? null : liveAudio
  const audioMessage = liveAudioMessage(audioCurrent)
  const unknownAudio = audioRelevant.current && (!audioCurrent || audioCurrent.state === 'unavailable' || audioCurrent.state === 'changed')
  const unknownObs = (backgroundUnavailable && !backgroundObs?.enabled) || (backgroundObs?.enabled && backgroundObs.state === 'starting' && !backgroundMessage)
  useEffect(() => {
    const notices: OperationalNotice[] = []
    const time = (value: string | null | undefined) => { const result = value ? Date.parse(value) : NaN; return Number.isFinite(result) ? result : null }
    if (directObsMessage) notices.push({id:'obs-direct',text:directObsMessage,source:'přímé sledování OBS',checkedAt:time(obs.snapshot?.checked_at)})
    if (backgroundMessage || unknownObs) notices.push({id:'obs-background',text:backgroundMessage ?? 'Stav sledování OBS na pozadí není známý. Zkontrolujte jeho nastavení.',source:'sledování OBS na pozadí',checkedAt:time(obsTimestamp)})
    if (effectMessage || unknownEffect) notices.push({id:'live-effect',text:effectMessage ?? 'Stav průběžného VST3 efektu není známý. Zkontrolujte průběžný zvuk a OBS.',source:'průběžný VST3 efekt',checkedAt:effectCheckedAt})
    if (audioMessage || unknownAudio) notices.push({id:'live-audio',text:audioMessage ?? 'Stav průběžného zvukového toku není známý. Zkontrolujte most a OBS.',source:'průběžný zvukový tok',checkedAt:audioCheckedAt})
    onOperationalChange(notices)
  }, [onOperationalChange,directObsMessage,backgroundMessage,unknownObs,effectMessage,unknownEffect,audioMessage,unknownAudio,obs.snapshot?.checked_at,obsTimestamp,effectCheckedAt,audioCheckedAt])
  useEffect(() => {
    if (!notifications) { previousLevels.current = null; return }
    if (typeof Notification === 'undefined' || Notification.permission !== 'granted') {
      setNotifications(false); setNotificationError('Oprávnění k systémovým upozorněním není dostupné.'); return
    }
    const issueLevel = (key: Issue['key']) => currentIssues.find(issue => issue.key === key)?.severity ?? 'ok'
    const gpuLevel = issueLevel('gpu_temperature')
    const current: AlertLevels = {
      backend: state === 'loading' || state === 'stale' ? 'unknown' : state === 'error' ? 'warning' : 'ok',
      disk: state !== 'ready' || !snapshot || snapshot.checks.disk !== 'available' ? 'unknown' : issueLevel('disk'),
      feeds: state !== 'ready' || !snapshot ? 'unknown' : issueLevel('feeds'),
      jobs: state !== 'ready' || !snapshot ? 'unknown' : issueLevel('jobs'),
      gpu_temperature: state !== 'ready' || !snapshot || gpuStale ? 'unknown' : currentIssues.some(issue => issue.key === 'gpu_temperature') ? (snapshot.checks.gpu === 'partial' && gpuLevel === 'warning' && previousLevels.current?.gpu_temperature === 'critical' ? 'unknown' : gpuLevel) : snapshot.checks.gpu !== 'available' ? 'unknown' : 'ok',
      obs_direct: directObsMessage ? 'warning' : (obs.phase === 'watching' || obs.phase === 'snapshot') && obs.snapshot ? 'ok' : 'unknown',
      obs_background: backgroundMessage ? 'warning' : backgroundObs?.enabled && !backgroundUnavailable && !staleObs && (backgroundObs.state === 'active' || backgroundObs.state === 'inactive') ? 'ok' : 'unknown',
      live_vst3: effectMessage ? 'warning' : effectCurrent && (effectCurrent.state === 'active' || effectCurrent.state === 'disabled' || effectCurrent.state === 'stopped') ? 'ok' : 'unknown',
      live_audio: audioMessage ? 'warning' : audioCurrent && (audioCurrent.state === 'stopped' || audioCurrent.state === 'ready' && audioCurrent.phase === 'sending') ? 'ok' : 'unknown',
    }
    if (previousLevels.current === null) { previousLevels.current = current; return }
    const { next, changes } = compareAlertLevels(previousLevels.current, current)
    previousLevels.current = next
    if (changes.length) {
      try { const notice = notificationText(changes); new Notification(notice.title, { body: notice.body, tag: 'newsrs-sledovane-stavy' }) }
      catch { setNotifications(false); setNotificationError('Systémové upozornění se nepodařilo zobrazit. Zkontrolujte nastavení prohlížeče.') }
    }
  }, [notifications, snapshot, state, gpuStale, directObsMessage, backgroundMessage, staleObs, obs.phase, obs.snapshot, backgroundObs, backgroundUnavailable, effectMessage, effectCurrent, audioMessage, audioCurrent])
  async function enableNotifications() {
    if (!window.isSecureContext || typeof Notification === 'undefined' || typeof Notification.requestPermission !== 'function') {
      setNotificationError('Systémová upozornění nejsou v tomto prohlížeči dostupná.'); return
    }
    setNotificationBusy(true); setNotificationError('')
    try {
      const permission = await Notification.requestPermission()
      if (permission === 'granted') { previousLevels.current = null; setNotifications(true) }
      else setNotificationError('Prohlížeč systémová upozornění nepovolil.')
    } catch { setNotificationError('Oprávnění se nepodařilo získat. Zkontrolujte nastavení prohlížeče.') }
    finally { setNotificationBusy(false) }
  }
  const count = currentIssues.length + (obsMessage ? 1 : 0) + (effectMessage ? 1 : 0) + (audioMessage ? 1 : 0)
  const unknownDisk = state === 'ready' && snapshot?.checks.disk === 'unknown'
  const unknownGpu = state === 'ready' && (gpuStale || snapshot?.checks.gpu !== 'available')
  const critical = currentIssues.some(issue => issue.severity === 'critical')
  const categories: Record<Issue['key'], string> = { disk: 'úložiště', feeds: 'zdroje', jobs: 'hudební úlohy', gpu_temperature: 'teplota GPU' }
  const details = [...currentIssues.map(issue => `${issue.severity === 'critical' ? 'kritické' : 'upozornění'}: ${categories[issue.key]}`), ...(obsMessage ? ['upozornění: sledování OBS'] : []), ...(effectMessage ? ['upozornění: průběžný VST3 efekt'] : []), ...(audioMessage ? ['upozornění: průběžný zvukový tok'] : [])].join(', ')
  const label = `${state === 'loading' ? 'Upozornění: načítání' : state === 'stale' ? 'Upozornění: kontrola zastarala' : state === 'error' ? 'Upozornění: stav aplikace nedostupný' : `Upozornění: počet druhů ${count}`}${details ? `, ${details}` : ''}${unknownDisk ? ', stav úložiště není známý' : ''}${unknownGpu ? ', teplota GPU není plně dostupná' : ''}${unknownObs ? ', stav sledování OBS na pozadí není známý' : ''}${unknownEffect ? ', stav VST3 efektu není známý' : ''}${unknownAudio ? ', stav průběžného zvuku není známý' : ''}`
  function openPage(page: 'sources' | 'music' | 'stream') {
    if (onNavigate(page)) setOpen(false)
  }
  return <div className="alerts-wrap" onKeyDown={event => { if (event.key === 'Escape' && open) { setOpen(false); button.current?.focus() } }}>
    <span className="sr-only" role="status">{label}</span>
    <button ref={button} className="icon-button alerts-button" type="button" aria-label={label} aria-expanded={open} aria-controls={open ? 'alert-center' : undefined} onClick={() => setOpen(current => !current)}><Bell size={20} aria-hidden />{count > 0 && <span className={`alerts-count${critical ? ' critical' : ''}`} aria-hidden>{count}</span>}{(state === 'error' || state === 'stale' || unknownDisk || unknownGpu || unknownObs || unknownEffect || unknownAudio) && count === 0 && <span className="alerts-unknown" aria-hidden>?</span>}</button>
    {(open || editingThresholds) && <section hidden={!open} className="alerts-popover" id="alert-center" aria-label="Centrum upozornění">
      <div className="alerts-heading"><h2>Upozornění</h2><button type="button" className="subtle-button enabled-button" onClick={() => { setOpen(false); button.current?.focus() }}>Zavřít</button></div>
      {state === 'loading' ? <p role="status">Načítám sledované stavy…</p> : state === 'stale' ? <p role="status">Poslední kontrola zastarala nebo má neplatný čas. Aktuální stav není známý.</p> : state === 'error' ? <p role="status">Stav aplikace není dostupný. Zkuste zkontrolovat připojení.</p> : snapshot && <p className="alerts-meta">Kontrola {new Date(snapshot.observed_at).toLocaleString('cs-CZ')} · obnova přibližně po 8 sekundách</p>}
      {state === 'ready' && !count && <p>Ve sledovaných oblastech nejsou aktuální upozornění.</p>}
      {count > 0 && <ul className="alerts-list">{currentIssues.map(issue => <li key={issue.key}>
          <strong>{issue.severity === 'critical' ? 'Kritické' : 'Upozornění'}</strong>
          {issue.key === 'disk' ? <p>Na úložišti dat aplikace zbývá přibližně {((issue.available_bytes ?? 0) / 1024 ** 2).toLocaleString('cs-CZ', { maximumFractionDigits: 0 })} MiB. Uvolněte místo.</p> : issue.key === 'feeds' ? <p>Zapnuté zdroje s chybou obnovy nebo nerozhodnutými duplicitami: {issue.count}. Podrobnosti najdete ve Zprávách.</p> : issue.key === 'jobs' ? <p>Hudební úlohy se selháním nebo přerušením za posledních 24 hodin: {issue.count}. Podrobnosti najdete v Generování.</p> : <p>Teplota nejteplejší NVIDIA GPU: {issue.highest_celsius?.toLocaleString('cs-CZ')} °C. Počet karet nad prahem: {issue.count}. Zkontrolujte chlazení a zatížení.</p>}
          {issue.key === 'feeds' && <button type="button" onClick={() => openPage('sources')}>Zobrazit zdroje</button>}
          {issue.key === 'jobs' && <button type="button" onClick={() => openPage('music')}>Zobrazit hudební úlohy</button>}
        </li>)}{obsMessage && <li><strong>Upozornění</strong><p>{obsMessage}</p><button type="button" onClick={() => openPage('stream')}>Zobrazit stav OBS</button></li>}{effectMessage && <li><strong>Upozornění</strong><p>{effectMessage}</p><button type="button" onClick={() => openPage('stream')}>Zkontrolovat průběžný zvuk</button></li>}{audioMessage && <li><strong>Upozornění</strong><p>{audioMessage}</p><button type="button" onClick={() => openPage('stream')}>Zkontrolovat zvukový tok</button></li>}</ul>}
      {snapshot?.checks.disk === 'unknown' && <p>Volné místo se nepodařilo zjistit.</p>}
      {unknownObs && <p>Stav sledování OBS na pozadí není známý.</p>}
      {unknownEffect && <p>Stav průběžného VST3 efektu není známý. Zkontrolujte průběžný zvuk a OBS.</p>}
      {unknownAudio && <p>Stav průběžného zvukového toku není známý. Zkontrolujte most a OBS.</p>}
      {gpuStale && <p>Poslední měření teploty NVIDIA GPU není aktuální; současná teplota není známá.</p>}
      {!gpuStale && snapshot?.checks.gpu === 'unknown' && <p>Teplota NVIDIA GPU není dostupná; jiné typy GPU se zatím nesledují.</p>}
      {!gpuStale && snapshot?.checks.gpu === 'partial' && <p>Některé teploty NVIDIA GPU nejsou dostupné.</p>}
      {snapshot?.gpu_observed_at && <p className="alerts-meta">Měření GPU: {new Date(snapshot.gpu_observed_at).toLocaleString('cs-CZ')}.</p>}
      <h3>Systémová upozornění</h3>
      <p>Volitelně zobrazovat změny v prohlížeči. Fungují pouze při otevřené této kartě a povolených oznámeních; počáteční stav se neoznamuje. Upozornění obsahují jen druh stavu, nikoli názvy zdrojů nebo údaje ze zpráv. Doručení řídí prohlížeč a operační systém.</p>
      {notifications ? <button type="button" className="subtle-button enabled-button" onClick={() => { setNotifications(false); setNotificationError('') }}>Vypnout systémová upozornění</button> : <button type="button" className="subtle-button enabled-button" disabled={notificationBusy} onClick={() => void enableNotifications()}>Zapnout systémová upozornění</button>}
      {notifications && <p role="status">Systémová upozornění jsou zapnutá pro tuto kartu.</p>}{notificationError && <p role="alert" className="error-message">{notificationError}</p>}
      {state === 'ready' && snapshot && <><h3>Prahy upozornění</h3><p className="alerts-meta">Volné místo pod {snapshot.thresholds.disk_warning_mib} MiB / kriticky pod {snapshot.thresholds.disk_critical_mib} MiB; teplota NVIDIA GPU od {snapshot.thresholds.gpu_warning_c} °C / kriticky od {snapshot.thresholds.gpu_critical_c} °C.</p>
        {!editingThresholds && <button type="button" onClick={() => setEditingThresholds(snapshot.thresholds)}>Upravit prahy</button>}</>}
      {editingThresholds && <ThresholdForm initial={editingThresholds} onSaved={reloadThresholds} onClose={reloadThresholds} />}
      <AlertHistory />
      <LiveAlertHistory />
      <ObsAlertHistory />
    </section>}
  </div>
}
