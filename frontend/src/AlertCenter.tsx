import { useEffect, useRef, useState } from 'react'
import { Bell } from 'lucide-react'
import { apiRequest } from './api'

type Issue = { key: 'disk' | 'feeds' | 'jobs'; severity: 'critical' | 'warning'; count: number; available_bytes?: number }
type Snapshot = { observed_at: string; issues: Issue[]; checks: { disk: 'available' | 'unknown'; obs: 'not_monitored'; gpu: 'not_monitored' } }

function parseSnapshot(value: unknown): Snapshot {
  if (!value || typeof value !== 'object' || !('issues' in value) || !Array.isArray(value.issues) || !('checks' in value) || !value.checks || typeof value.checks !== 'object' || !('observed_at' in value) || typeof value.observed_at !== 'string' || !Number.isFinite(Date.parse(value.observed_at))) throw new Error('Neplatná odpověď.')
  const checks = value.checks as Record<string, unknown>
  if (!['available', 'unknown'].includes(String(checks.disk)) || checks.obs !== 'not_monitored' || checks.gpu !== 'not_monitored' || checks.feeds !== 'available' || checks.jobs !== 'available') throw new Error('Neplatná odpověď.')
  const seen = new Set<string>()
  for (const item of value.issues) {
    if (!item || typeof item !== 'object' || !['disk', 'feeds', 'jobs'].includes(item.key) || seen.has(item.key) || !['critical', 'warning'].includes(item.severity) || !Number.isSafeInteger(item.count) || item.count < 1 || (item.key === 'disk' && (!Number.isSafeInteger(item.available_bytes) || item.available_bytes < 0))) throw new Error('Neplatná odpověď.')
    seen.add(item.key)
  }
  return value as Snapshot
}

export function AlertCenter() {
  const [open, setOpen] = useState(false)
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null)
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading')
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
  const count = snapshot?.issues.length ?? 0
  const unknownDisk = state === 'ready' && snapshot?.checks.disk === 'unknown'
  const critical = snapshot?.issues.some(issue => issue.severity === 'critical') ?? false
  const categories: Record<Issue['key'], string> = { disk: 'úložiště', feeds: 'zdroje', jobs: 'hudební úlohy' }
  const details = snapshot?.issues.map(issue => `${issue.severity === 'critical' ? 'kritické' : 'upozornění'}: ${categories[issue.key]}`).join(', ')
  const label = state === 'loading' ? 'Upozornění: načítání' : state === 'error' ? 'Upozornění: stav nedostupný' : `Upozornění: počet druhů ${count}${details ? `, ${details}` : ''}${unknownDisk ? ', stav úložiště není známý' : ''}`
  return <div className="alerts-wrap" onKeyDown={event => { if (event.key === 'Escape' && open) { setOpen(false); button.current?.focus() } }}>
    <span className="sr-only" role="status">{label}</span>
    <button ref={button} className="icon-button alerts-button" type="button" aria-label={label} aria-expanded={open} aria-controls={open ? 'alert-center' : undefined} onClick={() => setOpen(current => !current)}><Bell size={20} aria-hidden />{state === 'ready' && count > 0 && <span className={`alerts-count${critical ? ' critical' : ''}`} aria-hidden>{count}</span>}{(state === 'error' || (unknownDisk && count === 0)) && <span className="alerts-unknown" aria-hidden>?</span>}</button>
    {open && <section className="alerts-popover" id="alert-center" aria-label="Centrum upozornění">
      <div className="alerts-heading"><h2>Upozornění</h2><button type="button" className="subtle-button enabled-button" onClick={() => { setOpen(false); button.current?.focus() }}>Zavřít</button></div>
      {state === 'loading' ? <p role="status">Načítám sledované stavy…</p> : state === 'error' ? <p role="status">Stav upozornění není dostupný. Zkuste zkontrolovat připojení k aplikaci.</p> : snapshot && <>
        <p className="alerts-meta">Kontrola {new Date(snapshot.observed_at).toLocaleString('cs-CZ')} · obnova přibližně po 30 sekundách</p>
        {!count ? <p>Ve sledovaných oblastech nejsou aktuální upozornění.</p> : <ul className="alerts-list">{snapshot.issues.map(issue => <li key={issue.key}>
          <strong>{issue.severity === 'critical' ? 'Kritické' : 'Upozornění'}</strong>
          {issue.key === 'disk' ? <p>Na úložišti dat aplikace zbývá přibližně {((issue.available_bytes ?? 0) / 1024 ** 2).toLocaleString('cs-CZ', { maximumFractionDigits: 0 })} MiB. Uvolněte místo.</p> : issue.key === 'feeds' ? <p>Zapnuté zdroje, jejichž poslední automatická obnova selhala: {issue.count}. Podrobnosti najdete ve Zprávách.</p> : <p>Hudební úlohy se selháním nebo přerušením za posledních 24 hodin: {issue.count}. Podrobnosti najdete v Generování.</p>}
        </li>)}</ul>}
        {snapshot.checks.disk === 'unknown' && <p>Volné místo se nepodařilo zjistit.</p>}
        <p className="alerts-meta">Sledovány jsou chyby automatické obnovy zapnutých zdrojů, nedávné hudební úlohy a místo pro data aplikace. OBS a GPU se v tomto centru zatím nesledují. Upozornění jsou aktuální přehled, nikoli historie.</p>
      </>}
    </section>}
  </div>
}
