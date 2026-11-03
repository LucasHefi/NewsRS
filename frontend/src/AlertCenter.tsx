import { useEffect, useRef, useState } from 'react'
import { Bell } from 'lucide-react'
import { apiRequest } from './api'
import { obsAlert } from './obsAlert'
import type { ObsState } from './obsMonitor'
import { compareAlertLevels, notificationText, type AlertLevels } from './localNotifications'

type Issue = { key: 'disk' | 'feeds' | 'jobs' | 'gpu_temperature'; severity: 'critical' | 'warning'; count: number; available_bytes?: number; highest_celsius?: number }
type Snapshot = { observed_at: string; gpu_observed_at: string | null; issues: Issue[]; checks: { disk: 'available' | 'unknown'; obs: 'not_monitored'; gpu: 'available' | 'partial' | 'unknown' } }

function parseSnapshot(value: unknown): Snapshot {
  if (!value || typeof value !== 'object' || !('issues' in value) || !Array.isArray(value.issues) || !('checks' in value) || !value.checks || typeof value.checks !== 'object' || !('observed_at' in value) || typeof value.observed_at !== 'string' || !Number.isFinite(Date.parse(value.observed_at))) throw new Error('Neplatná odpověď.')
  const checks = value.checks as Record<string, unknown>
  if (!['available', 'unknown'].includes(String(checks.disk)) || checks.obs !== 'not_monitored' || !['available', 'partial', 'unknown'].includes(String(checks.gpu)) || checks.feeds !== 'available' || checks.jobs !== 'available' || !('gpu_observed_at' in value) || (value.gpu_observed_at !== null && (typeof value.gpu_observed_at !== 'string' || !Number.isFinite(Date.parse(value.gpu_observed_at)))) || (checks.gpu !== 'unknown' && value.gpu_observed_at === null)) throw new Error('Neplatná odpověď.')
  const seen = new Set<string>()
  for (const item of value.issues) {
    if (!item || typeof item !== 'object' || !['disk', 'feeds', 'jobs', 'gpu_temperature'].includes(item.key) || seen.has(item.key) || !['critical', 'warning'].includes(item.severity) || !Number.isSafeInteger(item.count) || item.count < 1 || (item.key === 'disk' && (!Number.isSafeInteger(item.available_bytes) || item.available_bytes < 0)) || (item.key === 'gpu_temperature' && (checks.gpu === 'unknown' || item.count > 32 || typeof item.highest_celsius !== 'number' || !Number.isFinite(item.highest_celsius) || item.highest_celsius < 85 || item.highest_celsius > 150))) throw new Error('Neplatná odpověď.')
    seen.add(item.key)
  }
  return value as Snapshot
}

export function AlertCenter({ obs }: { obs: ObsState }) {
  const [open, setOpen] = useState(false)
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null)
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading')
  const [notifications, setNotifications] = useState(false)
  const [notificationBusy, setNotificationBusy] = useState(false)
  const [notificationError, setNotificationError] = useState('')
  const previousLevels = useRef<AlertLevels | null>(null)
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    async function poll() {
      try {
        const response = await apiRequest('/api/v1/alerts', { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]), cache: 'no-store' })
        const data = parseSnapshot(await response.json())
        if (!controller.signal.aborted) { setSnapshot(data); setState('ready') }
      } catch {
        if (!controller.signal.aborted) { setSnapshot(null); setState('error') }
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(poll, 30000)
      }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [])
  const obsMessage = obsAlert(obs)
  useEffect(() => {
    if (!notifications) { previousLevels.current = null; return }
    if (typeof Notification === 'undefined' || Notification.permission !== 'granted') {
      setNotifications(false); setNotificationError('Oprávnění k systémovým upozorněním není dostupné.'); return
    }
    const issueLevel = (key: Issue['key']) => snapshot?.issues.find(issue => issue.key === key)?.severity ?? 'ok'
    const gpuLevel = issueLevel('gpu_temperature')
    const current: AlertLevels = {
      backend: state === 'loading' ? 'unknown' : state === 'error' ? 'warning' : 'ok',
      disk: state !== 'ready' || !snapshot || snapshot.checks.disk !== 'available' ? 'unknown' : issueLevel('disk'),
      feeds: state !== 'ready' || !snapshot ? 'unknown' : issueLevel('feeds'),
      jobs: state !== 'ready' || !snapshot ? 'unknown' : issueLevel('jobs'),
      gpu_temperature: state !== 'ready' || !snapshot ? 'unknown' : snapshot.issues.some(issue => issue.key === 'gpu_temperature') ? (snapshot.checks.gpu === 'partial' && gpuLevel === 'warning' && previousLevels.current?.gpu_temperature === 'critical' ? 'unknown' : gpuLevel) : snapshot.checks.gpu !== 'available' ? 'unknown' : 'ok',
      obs: obsMessage ? 'warning' : (obs.phase === 'watching' || obs.phase === 'snapshot') && obs.snapshot ? 'ok' : 'unknown',
    }
    if (previousLevels.current === null) { previousLevels.current = current; return }
    const { next, changes } = compareAlertLevels(previousLevels.current, current)
    previousLevels.current = next
    if (changes.length) {
      try { const notice = notificationText(changes); new Notification(notice.title, { body: notice.body, tag: 'newsrs-sledovane-stavy' }) }
      catch { setNotifications(false); setNotificationError('Systémové upozornění se nepodařilo zobrazit. Zkontrolujte nastavení prohlížeče.') }
    }
  }, [notifications, snapshot, state, obsMessage, obs.phase, obs.snapshot])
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
  const count = (snapshot?.issues.length ?? 0) + (obsMessage ? 1 : 0)
  const unknownDisk = state === 'ready' && snapshot?.checks.disk === 'unknown'
  const unknownGpu = state === 'ready' && snapshot?.checks.gpu !== 'available'
  const critical = snapshot?.issues.some(issue => issue.severity === 'critical') ?? false
  const categories: Record<Issue['key'], string> = { disk: 'úložiště', feeds: 'zdroje', jobs: 'hudební úlohy', gpu_temperature: 'teplota GPU' }
  const details = [...(snapshot?.issues.map(issue => `${issue.severity === 'critical' ? 'kritické' : 'upozornění'}: ${categories[issue.key]}`) ?? []), ...(obsMessage ? ['upozornění: sledování OBS'] : [])].join(', ')
  const label = `${state === 'loading' ? 'Upozornění: načítání' : state === 'error' ? 'Upozornění: stav aplikace nedostupný' : `Upozornění: počet druhů ${count}`}${details ? `, ${details}` : ''}${unknownDisk ? ', stav úložiště není známý' : ''}${unknownGpu ? ', teplota GPU není plně dostupná' : ''}`
  return <div className="alerts-wrap" onKeyDown={event => { if (event.key === 'Escape' && open) { setOpen(false); button.current?.focus() } }}>
    <span className="sr-only" role="status">{label}</span>
    <button ref={button} className="icon-button alerts-button" type="button" aria-label={label} aria-expanded={open} aria-controls={open ? 'alert-center' : undefined} onClick={() => setOpen(current => !current)}><Bell size={20} aria-hidden />{count > 0 && <span className={`alerts-count${critical ? ' critical' : ''}`} aria-hidden>{count}</span>}{(state === 'error' || unknownDisk || unknownGpu) && count === 0 && <span className="alerts-unknown" aria-hidden>?</span>}</button>
    {open && <section className="alerts-popover" id="alert-center" aria-label="Centrum upozornění">
      <div className="alerts-heading"><h2>Upozornění</h2><button type="button" className="subtle-button enabled-button" onClick={() => { setOpen(false); button.current?.focus() }}>Zavřít</button></div>
      {state === 'loading' ? <p role="status">Načítám sledované stavy…</p> : state === 'error' ? <p role="status">Stav aplikace není dostupný. Zkuste zkontrolovat připojení.</p> : snapshot && <p className="alerts-meta">Kontrola {new Date(snapshot.observed_at).toLocaleString('cs-CZ')} · obnova přibližně po 30 sekundách</p>}
      {state === 'ready' && !count && <p>Ve sledovaných oblastech nejsou aktuální upozornění.</p>}
      {count > 0 && <ul className="alerts-list">{snapshot?.issues.map(issue => <li key={issue.key}>
          <strong>{issue.severity === 'critical' ? 'Kritické' : 'Upozornění'}</strong>
          {issue.key === 'disk' ? <p>Na úložišti dat aplikace zbývá přibližně {((issue.available_bytes ?? 0) / 1024 ** 2).toLocaleString('cs-CZ', { maximumFractionDigits: 0 })} MiB. Uvolněte místo.</p> : issue.key === 'feeds' ? <p>Zapnuté zdroje s chybou obnovy nebo nerozhodnutými duplicitami: {issue.count}. Podrobnosti najdete ve Zprávách.</p> : issue.key === 'jobs' ? <p>Hudební úlohy se selháním nebo přerušením za posledních 24 hodin: {issue.count}. Podrobnosti najdete v Generování.</p> : <p>Teplota nejteplejší NVIDIA GPU: {issue.highest_celsius?.toLocaleString('cs-CZ')} °C. Počet karet nad prahem: {issue.count}. Zkontrolujte chlazení a zatížení.</p>}
        </li>)}{obsMessage && <li><strong>Upozornění</strong><p>{obsMessage}</p></li>}</ul>}
      {snapshot?.checks.disk === 'unknown' && <p>Volné místo se nepodařilo zjistit.</p>}
      {snapshot?.checks.gpu === 'unknown' && <p>Teplota NVIDIA GPU není dostupná; jiné typy GPU se zatím nesledují.</p>}
      {snapshot?.checks.gpu === 'partial' && <p>Některé teploty NVIDIA GPU nejsou dostupné.</p>}
      {snapshot?.gpu_observed_at && <p className="alerts-meta">Měření GPU: {new Date(snapshot.gpu_observed_at).toLocaleString('cs-CZ')}.</p>}
      <h3>Systémová upozornění</h3>
      <p>Volitelně zobrazovat změny v prohlížeči. Fungují pouze při otevřené této kartě a povolených oznámeních; počáteční stav se neoznamuje. Upozornění obsahují jen druh stavu, nikoli názvy zdrojů nebo údaje ze zpráv. Doručení řídí prohlížeč a operační systém.</p>
      {notifications ? <button type="button" className="subtle-button enabled-button" onClick={() => { setNotifications(false); setNotificationError('') }}>Vypnout systémová upozornění</button> : <button type="button" className="subtle-button enabled-button" disabled={notificationBusy} onClick={() => void enableNotifications()}>Zapnout systémová upozornění</button>}
      {notifications && <p role="status">Systémová upozornění jsou zapnutá pro tuto kartu.</p>}{notificationError && <p role="alert" className="error-message">{notificationError}</p>}
      <p className="alerts-meta">Teplota GPU: upozornění od 85 °C, kritické od 95 °C; jde o orientační pevné prahy, ne mez výrobce. OBS sledujeme jen po zapnutí kontroly ve Streamu. Upozornění jsou aktuální přehled, nikoli historie.</p>
    </section>}
  </div>
}
