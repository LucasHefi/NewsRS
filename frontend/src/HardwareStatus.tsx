import { useEffect, useState } from 'react'
import { Activity } from 'lucide-react'
import { apiRequest } from './api'
import { historySegments, isHistorySampleSeries, type HistorySample } from './historySegments'

type Device = { index: number; name: string; utilization_percent: number | null; memory_used_bytes: number | null; memory_total_bytes: number | null; temperature_celsius: number | null }
type Interface = { interface: string; receive_bytes_per_second: number | null; send_bytes_per_second: number | null }
type Metrics = { observed_at: string; sample_seconds: number; cpu: { utilization_percent: number | null; source: string }; memory: { values: null | { total_bytes: number; available_bytes: number; used_estimate_bytes: number }; source: string }; gpu: { devices: Device[] | null; source: string; observed_at?: string }; network: { interfaces: Interface[] | null; truncated: boolean; source: string }; thermal: { sensors: { sensor: string; temperature_celsius: number }[] | null; truncated: boolean; source: string } }

function isRecord(value: unknown): value is Record<string, unknown> { return typeof value === 'object' && value !== null && !Array.isArray(value) }
function numberOrNull(value: unknown) { return value === null || (typeof value === 'number' && Number.isFinite(value)) }
function isMetrics(value: unknown): value is Metrics {
  if (!isRecord(value) || typeof value.observed_at !== 'string' || Number.isNaN(Date.parse(value.observed_at)) || typeof value.sample_seconds !== 'number' || !Number.isFinite(value.sample_seconds) ||
      !isRecord(value.cpu) || typeof value.cpu.source !== 'string' || !numberOrNull(value.cpu.utilization_percent) ||
      !isRecord(value.memory) || typeof value.memory.source !== 'string' ||
      !isRecord(value.gpu) || typeof value.gpu.source !== 'string' || ('observed_at' in value.gpu && (typeof value.gpu.observed_at !== 'string' || Number.isNaN(Date.parse(value.gpu.observed_at)))) ||
      !isRecord(value.network) || typeof value.network.source !== 'string' || typeof value.network.truncated !== 'boolean' ||
      !isRecord(value.thermal) || typeof value.thermal.source !== 'string' || typeof value.thermal.truncated !== 'boolean') return false
  const memoryValues = value.memory.values
  if (memoryValues !== null && (!isRecord(memoryValues) || !['total_bytes', 'available_bytes', 'used_estimate_bytes'].every(key => typeof memoryValues[key] === 'number'))) return false
  if (value.gpu.devices !== null && (!Array.isArray(value.gpu.devices) || !value.gpu.devices.every(device => isRecord(device) && typeof device.index === 'number' && typeof device.name === 'string' && ['utilization_percent', 'memory_used_bytes', 'memory_total_bytes', 'temperature_celsius'].every(key => numberOrNull(device[key]))))) return false
  if (value.network.interfaces !== null && (!Array.isArray(value.network.interfaces) || !value.network.interfaces.every(item => isRecord(item) && typeof item.interface === 'string' && numberOrNull(item.receive_bytes_per_second) && numberOrNull(item.send_bytes_per_second)))) return false
  if (value.thermal.sensors !== null && (!Array.isArray(value.thermal.sensors) || !value.thermal.sensors.every(item => isRecord(item) && typeof item.sensor === 'string' && typeof item.temperature_celsius === 'number' && Number.isFinite(item.temperature_celsius)))) return false
  return true
}

function percent(value: number | null) { return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100 ? `${value.toLocaleString('cs-CZ', { maximumFractionDigits: 1 })} %` : 'Nedostupné' }
function gib(value: number | null) { return value !== null && Number.isFinite(value) && value >= 0 ? `${(value / 1024 ** 3).toLocaleString('cs-CZ', { maximumFractionDigits: 1 })} GiB` : 'nedostupné' }
function speed(value: number | null) { return value !== null && Number.isFinite(value) && value >= 0 ? `${(value / 1000).toLocaleString('cs-CZ', { maximumFractionDigits: 1 })} kB/s` : 'nedostupné' }
function Progress({ label, value }: { label: string; value: number | null }) {
  const valid = typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100
  return <div className="hardware-resource"><div className="hardware-resource-heading"><span>{label}</span><strong>{percent(value)}</strong></div>{valid && <progress aria-label={label} max={100} value={value} />}</div>
}

function HistoryChart({ samples, metric, label }: { samples: HistorySample[]; metric: 'cpu' | 'ram' | 'gpu'; label: string }) {
  if (!samples.length) return <p>Historie zatím neobsahuje žádné vzorky.</p>
  const first = Date.parse(samples[0].observed_at), last = Date.parse(samples[samples.length - 1].observed_at)
  const segments = historySegments(samples, metric)
  const known = samples.filter(sample => sample[metric] !== null)
  const values = known.map(sample => sample[metric] as number)
  const latest = known.at(-1)
  const format = (value: number) => value.toLocaleString('cs-CZ', { maximumFractionDigits: 1 })
  return <figure className="hardware-history-chart"><figcaption>{label} · %</figcaption><p>{latest ? <>Poslední známá hodnota {format(latest[metric] as number)} % v <time dateTime={latest.observed_at}>{new Date(latest.observed_at).toLocaleString('cs-CZ')}</time>; rozsah {format(Math.min(...values))}–{format(Math.max(...values))} % z {values.length.toLocaleString('cs-CZ')} dostupných vzorků.</> : 'Žádná hodnota v této historii není dostupná.'}</p><span className="sr-only">Svislá osa: 0 až 100 procent.</span><svg viewBox="0 0 300 100" preserveAspectRatio="none" role="img" aria-label={`${label}: historie od ${new Date(first).toLocaleString('cs-CZ')} do ${new Date(last).toLocaleString('cs-CZ')}. Mezery znamenají nedostupné vzorky.`}><path d="M0 0 H300 M0 50 H300 M0 100 H300" stroke="currentColor" opacity=".18" fill="none" vectorEffect="non-scaling-stroke" />{segments.map((points, index) => points.length === 1 ? <circle key={index} cx={points[0].split(',')[0]} cy={points[0].split(',')[1]} r="1.5" fill="currentColor"/> : <polyline key={index} points={points.join(' ')} fill="none" stroke="currentColor" vectorEffect="non-scaling-stroke" />)}</svg><div><span>0–100 %</span><time>{new Date(first).toLocaleString('cs-CZ')}</time><time>{new Date(last).toLocaleString('cs-CZ')}</time></div></figure>
}
function HardwareHistory() {
  const [samples, setSamples] = useState<HistorySample[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    let timer: number
    async function poll() {
      try {
        const response = await apiRequest('/api/v1/system/history', { cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]) })
        const data: unknown = await response.json()
        if (!isRecord(data) || !isHistorySampleSeries(data.samples)) throw new Error('Neplatná historie')
        if (!controller.signal.aborted) { setSamples(data.samples as HistorySample[]); setError('') }
      } catch { if (!controller.signal.aborted) setError('Historii nyní nelze načíst.') }
      finally { if (!controller.signal.aborted) timer = window.setTimeout(poll, 30000) }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [])
  return <><p>Vzorek přibližně každých 10 sekund, nejvýše 24 hodin. Historie je pouze v paměti běžícího backendu; po restartu začíná znovu a není součástí záloh. GPU představuje první dostupné zařízení.</p>{error && <p role="status">{error}{samples !== null && ' Zobrazeny jsou poslední načtené vzorky.'}</p>}{samples === null ? !error && <p role="status">Načítání historie počítače…</p> : (['cpu','ram','gpu'] as const).map(metric => <HistoryChart key={metric} metric={metric} label={metric.toUpperCase()} samples={samples} />)}</>
}

let lastKnownMetrics: Metrics | null = null

export function HardwareStatus() {
  const [data, setData] = useState<Metrics | null>(() => lastKnownMetrics)
  const [loading, setLoading] = useState(() => !lastKnownMetrics)
  const [clock, setClock] = useState(() => Date.now())
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    let waiting = false
    const schedule = () => { window.clearTimeout(timer); timer = window.setTimeout(poll, 10000) }
    async function poll() {
      if (controller.signal.aborted || waiting) return
      if (document.visibilityState === 'hidden') { schedule(); return }
      waiting = true
      try {
        const response = await apiRequest('/api/v1/system/metrics', { cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]) })
        const result: unknown = await response.json()
        if (!isMetrics(result)) throw new Error('Neplatná odpověď.')
        if (!controller.signal.aborted) { lastKnownMetrics = result; setData(result); setError('') }
      } catch { if (!controller.signal.aborted) { setError('Měření nyní není dostupné.') } }
      finally { waiting = false; if (!controller.signal.aborted) { setLoading(false); schedule() } }
    }
    const visibilityChanged = () => { if (document.visibilityState === 'visible' && !waiting) { window.clearTimeout(timer); void poll() } }
    document.addEventListener('visibilitychange', visibilityChanged)
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer); document.removeEventListener('visibilitychange', visibilityChanged) }
  }, [])
  useEffect(() => {
    const refresh = () => setClock(Date.now())
    const timer = window.setInterval(refresh, 5000)
    window.addEventListener('focus', refresh); document.addEventListener('visibilitychange', refresh)
    return () => { window.clearInterval(timer); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh) }
  }, [])
  const fresh = (timestamp: string, maximum: number) => {
    const observed = Date.parse(timestamp)
    return Number.isFinite(observed) && Number.isFinite(clock) && clock - observed <= maximum && observed - clock <= 2000
  }
  const stale = !!data && !fresh(data.observed_at, 15000)
  const staleGpu = !!data && !stale && !fresh(data.gpu.observed_at ?? data.observed_at, data.gpu.observed_at ? 12000 : 15000)
  const memory = data?.memory?.values
  const memoryPercent = memory && memory.total_bytes > 0 ? 100 * memory.used_estimate_bytes / memory.total_bytes : null
  return <div className="hardware"><div className="heading-icon"><Activity size={18} aria-hidden /><h2 id="hardware-status-heading">Stav počítače</h2></div>
    {loading && <p role="status">Načítám měření…</p>}{error && <p role="status">{error}{data && " Zobrazeny jsou poslední známé hodnoty."}</p>}
    {stale && <p role="status">Poslední měření počítače není aktuální; současné hodnoty nejsou známé.</p>}
    {data && <><p>Měření {new Date(data.observed_at).toLocaleTimeString('cs-CZ')} · při otevřené obrazovce se obnovuje přibližně po 10 s.</p>
      <div className="hardware-resources">
      <div className="hardware-resource-card"><Progress label="CPU" value={data.cpu.utilization_percent} /></div>
      <div className="hardware-resource-card"><Progress label="RAM · odhad využití" value={memoryPercent} />
      <p>{memory ? `${gib(memory.used_estimate_bytes)} z ${gib(memory.total_bytes)} · dostupné ${gib(memory.available_bytes)}` : 'Paměť RAM není dostupná.'}</p></div>
      <div className="hardware-resource-card">
      {staleGpu && <p role="status">Poslední měření GPU není aktuální; současné hodnoty nejsou známé.</p>}
      {data.gpu.devices === null || data.gpu.devices.length === 0 ? <Progress label="GPU" value={null} /> : data.gpu.devices.map(device => <div key={device.index}>
        <Progress label={`GPU ${device.index} · ${device.name}`} value={device.utilization_percent} />
        <p>VRAM {gib(device.memory_used_bytes)} z {gib(device.memory_total_bytes)} · teplota {device.temperature_celsius === null ? 'nedostupná' : `${device.temperature_celsius.toLocaleString('cs-CZ')} °C`}</p>
      </div>)}
      {data.gpu.observed_at && <p>GPU měření z hudebního dohledu: {new Date(data.gpu.observed_at).toLocaleTimeString('cs-CZ')}.</p>}
      </div></div>
      <details><summary>Historie počítače</summary><HardwareHistory /></details>
      <details><summary>Zdroj měření, síť a čidla</summary><p>CPU: {data.cpu.source} (vzorek {data.sample_seconds.toLocaleString('cs-CZ')} s); RAM: {data.memory.source}; GPU: {data.gpu.source}. Čísla popisují počítač nebo dostupné prostředí, nikoli jen NewsRS. Při omezeních prostředí mohou některé údaje chybět.</p>
        <p>Síť podle {data.network.source}: rychlosti jednotlivých rozhraní za měřené období, nikoli bitrate streamu. Virtuální a fyzická rozhraní se mohou překrývat.</p>
        {data.network.interfaces === null ? <p>Síťová rozhraní nejsou dostupná.</p> : !data.network.interfaces.length ? <p>Žádné ne-loopback rozhraní nebylo zjištěno.</p> : <><ul>{data.network.interfaces.slice(0, 8).map(item => <li key={item.interface}>{item.interface}: příjem {speed(item.receive_bytes_per_second)}, odesílání {speed(item.send_bytes_per_second)}</li>)}</ul>{data.network.interfaces.length > 8 && <details><summary>Další rozhraní ({data.network.interfaces.length - 8})</summary><ul>{data.network.interfaces.slice(8).map(item => <li key={item.interface}>{item.interface}: příjem {speed(item.receive_bytes_per_second)}, odesílání {speed(item.send_bytes_per_second)}</li>)}</ul></details>}</>}{data.network.truncated && <p>Zobrazuje se nejvýše 32 rozhraní s nejvyšším naměřeným provozem.</p>}
        <p>Čidla podle {data.thermal.source}:</p>{data.thermal.sensors === null ? <p>Čidla nejsou dostupná.</p> : !data.thermal.sensors.length ? <p>Žádné dostupné čidlo nebylo zjištěno.</p> : <ul>{data.thermal.sensors.map((item, index) => <li key={`${item.sensor}-${index}`}>{item.sensor}: {item.temperature_celsius.toLocaleString('cs-CZ')} °C</li>)}</ul>}{data.thermal.truncated && <p>Prověřeno bylo nejvýše 64 čidel.</p>}
      </details></>}
  </div>
}
