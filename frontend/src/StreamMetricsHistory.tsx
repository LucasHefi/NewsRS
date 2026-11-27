import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'
import { ambiguousBucketStarts, bucketMarkerX, historyBucketsWithinWindow } from './streamChartData'

type CoverageKey = 'bitrate_kbps' | 'fps' | 'frame_deltas' | 'cpu_percent' | 'memory_percent' | 'gpu_percent' | 'gpu_memory_percent'
type Point = { start:string; segment:string; state:'active'|'inactive'|'reconnecting'|'unavailable'; samples:number;
  bitrate_kbps:number|null; fps:number|null; skipped_delta:number|null; frames_delta:number|null; cpu_percent:number|null; memory_percent:number|null; gpu_percent:number|null; gpu_memory_percent:number|null; coverage:Record<CoverageKey,number> }
type History = { retention_days:number; max_samples:number; bucket_seconds:number; observed_until:string; source:string; samples:Point[] }
type Metric = 'bitrate_kbps' | 'fps' | 'drop_percent' | 'cpu_percent' | 'memory_percent' | 'gpu_percent' | 'gpu_memory_percent'
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const ranges = [{ minutes:60, bucket:60, label:'1 hodina' }, { minutes:360, bucket:300, label:'6 hodin' },
  { minutes:1440, bucket:300, label:'24 hodin' }, { minutes:10080, bucket:3600, label:'7 dní' }]

function isHistory(value: unknown): value is History {
  if (!value || typeof value !== 'object') return false
  const h = value as History
  if (!Array.isArray(h.samples) || h.samples.length > 2000 || h.retention_days !== 7 || !Number.isSafeInteger(h.max_samples) || h.max_samples < 1 || h.max_samples > 65000 || !Number.isInteger(h.bucket_seconds) || h.bucket_seconds<10 || h.bucket_seconds>3600 || h.source!=='OBS broker a místní systém' ||
      typeof h.observed_until !== 'string' || !Number.isFinite(Date.parse(h.observed_until))) return false
  return h.samples.every(p => p && typeof p.start === 'string' && Number.isFinite(Date.parse(p.start)) && Date.parse(p.start)%(h.bucket_seconds*1000)===0 &&
    typeof p.segment === 'string' && uuid.test(p.segment) && ['active','inactive','reconnecting','unavailable'].includes(p.state) && Number.isSafeInteger(p.samples) && p.samples > 0 && p.samples<=h.max_samples &&
    ['bitrate_kbps','fps','cpu_percent','memory_percent','gpu_percent','gpu_memory_percent','skipped_delta','frames_delta'].every(key => {
      const x = p[key as keyof Point]; return x === null || (typeof x === 'number' && Number.isFinite(x) && x >= 0)
    }) && (p.bitrate_kbps===null||p.bitrate_kbps<=1e9) && (p.fps===null||p.fps<=1000) &&
    (p.state==='active'||(p.bitrate_kbps===null&&p.skipped_delta===null)) && (p.state!=='unavailable'||p.fps===null) &&
    [p.cpu_percent,p.memory_percent,p.gpu_percent,p.gpu_memory_percent].every(value=>value===null||value<=100) && (p.skipped_delta === null) === (p.frames_delta === null) &&
    (p.skipped_delta === null || (p.frames_delta !== null && Number.isSafeInteger(p.skipped_delta) && Number.isSafeInteger(p.frames_delta) && p.skipped_delta <= p.frames_delta)) && !!p.coverage &&
    (['bitrate_kbps','fps','cpu_percent','memory_percent','gpu_percent','gpu_memory_percent','frame_deltas'] as CoverageKey[]).every(key=>{
      const count=p.coverage[key], value=key==='frame_deltas'?p.skipped_delta:p[key]
      return Number.isSafeInteger(count)&&count>=0&&count<=p.samples&&((count===0)===(value===null))
    }) && (p.frames_delta===null||p.frames_delta<=p.coverage.frame_deltas*30000)) &&
    h.samples.reduce((total,point)=>total+point.samples,0)<=h.max_samples
}
function metric(point:Point, key:Metric):number|null {
  return key === 'drop_percent' ? point.frames_delta!==null&&point.frames_delta>0&&point.skipped_delta!==null ? 100 * point.skipped_delta / point.frames_delta : null : point[key]
}
function label(value:number|null, unit:string):string { return value === null ? 'nedostupné' : `${value.toLocaleString('cs-CZ', {maximumFractionDigits:2})} ${unit}` }
function coverage(point:Point,key:Metric):number {return point.coverage[key==='drop_percent'?'frame_deltas':key]}
function cell(point:Point,key:CoverageKey,value:number|string|null):string {return value===null?'—':`${value} (${point.coverage[key]}/${point.samples})`}
function Chart({ title, unit, metricKey, data, minutes }: { title:string; unit:string; metricKey:Metric; data:History; minutes:number }) {
  const end = Date.parse(data.observed_until), start = end - minutes * 60000
  const samples = data.samples.map(point => ({ point, value:metric(point, metricKey), time:Date.parse(point.start) }))
    .filter(item => item.time >= start - data.bucket_seconds * 1000 && item.time <= end && item.value !== null)
  const ambiguous=new Set([...ambiguousBucketStarts(data.samples)].filter(key => Number(key) >= start - data.bucket_seconds * 1000 && Number(key) <= end))
  const max = Math.max(0, ...samples.map(item => item.value ?? 0)), scale = Math.max(1, max)
  const last = samples.at(-1)
  return <section className="metric-history-chart"><h3>{title}</h3>
    {samples.length ? <><svg viewBox="0 0 600 100" preserveAspectRatio="none" role="img" aria-label={`${title}: poslední dostupná hodnota ${label(last?.value ?? null, unit)}, ${last ? coverage(last.point,metricKey) : 0} z ${last?.point.samples ?? 0} vzorků, maximum ${label(max, unit)}. Přesné hodnoty jsou v tabulce níže.`}>
      {samples.filter(item=>!ambiguous.has(String(item.time))).map((item, index) => { const x=bucketMarkerX(item.time,data.bucket_seconds*1000,start,end); const y=Math.max(3,Math.min(97,100-(item.value ?? 0)/scale*95))
        return <circle key={`${item.point.segment}-${item.time}-${index}`} cx={x} cy={y} r={3} className={coverage(item.point,metricKey)<item.point.samples?'metric-history-partial':undefined} /> })}
      {[...ambiguous].map(key => {const time=Number(key);const x=Math.max(0,Math.min(599,(time-start)/(end-start)*600));return <line key={key} x1={x} x2={x} y1={0} y2={100} className="metric-history-ambiguous" />})}
    </svg>{ambiguous.size>0&&<p>Čárkovaná značka: v jednom intervalu se vystřídaly různé stavy nebo úseky; přesnější průběh není známý. Hodnoty jsou v tabulce.</p>}<p>Poslední dostupná: {label(last?.value ?? null, unit)} (interval od {last && new Date(last.time).toLocaleString('cs-CZ')}, {last && coverage(last.point,metricKey)}/{last?.point.samples} vzorků) · maximum: {label(max, unit)}</p></> : <p>V tomto období nejsou dostupná měření.</p>}
  </section>
}
export function StreamMetricsHistory() {
  const [range, setRange] = useState(0)
  const [data, setData] = useState<History | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [reload, setReload] = useState(0)
  const [tableOpen, setTableOpen] = useState(false)
  const [clock,setClock]=useState(()=>Date.now())
  const detailsRef = useRef<HTMLDetailsElement>(null)
  const retryRef = useRef<HTMLButtonElement>(null)
  const focusRetry = useRef(false)
  const verified = useRef<History | null>(null)
  const checkedAt = useRef<number | null>(null)
  const loadedRange = useRef<number | null>(null)
  const chosen = ranges[range]
  useEffect(() => {
    if (error && focusRetry.current) { focusRetry.current = false; retryRef.current?.focus() }
  }, [error])
  useEffect(() => {
    const controller = new AbortController()
    let inFlight = false
    let refreshAgain = false
    if (loadedRange.current !== range) {
      loadedRange.current = range; verified.current = null; checkedAt.current = null
      setData(null); setError('')
    }
    async function refresh() {
      if (inFlight) { refreshAgain=true; return }
      refreshAgain=false
      inFlight = true; setLoading(true)
      let invalid = false
      try {
        const response = await apiRequest(`/api/v1/obs-metrics?minutes=${chosen.minutes}&bucket_seconds=${chosen.bucket}`,
          { cache:'no-store', signal:AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]) })
        let value:unknown
        try { value = await response.json() } catch { invalid = true; throw new Error('invalid') }
        if (!isHistory(value)||value.bucket_seconds!==chosen.bucket || !historyBucketsWithinWindow(value.samples,value.observed_until,chosen.minutes,chosen.bucket)) { invalid = true; throw new Error('invalid') }
        if (!controller.signal.aborted) {
          verified.current = value; checkedAt.current = Date.now()
          setData(current => JSON.stringify(current) === JSON.stringify(value) ? current : value);setClock(Date.now()); setError('')
        }
      } catch { if (!controller.signal.aborted) {
        if (invalid) {
          verified.current = null; checkedAt.current = null
          focusRetry.current = !!detailsRef.current?.contains(document.activeElement)
          setData(null)
        }
        setError(verified.current && checkedAt.current !== null
          ? `Historii se nepodařilo načíst. Zobrazeny jsou poslední ověřené údaje z ${new Date(checkedAt.current).toLocaleString('cs-CZ')}; současný stav není ověřen.`
          : 'Historii se nepodařilo načíst nebo ověřit. Při mnoha změnách stavu zkuste kratší období.')
      } }
      finally { inFlight = false;if(!controller.signal.aborted)setLoading(false);if(refreshAgain&&!controller.signal.aborted&&!document.hidden){refreshAgain=false;void refresh()} }
    }
    const revalidate=()=>{setClock(Date.now());if(!document.hidden)void refresh()}
    if (!document.hidden) void refresh()
    const timer = window.setInterval(() => { if (!document.hidden) void refresh() }, 30000)
    const clockTimer=window.setInterval(()=>{if(!document.hidden)setClock(Date.now())},5000)
    window.addEventListener('focus',revalidate);document.addEventListener('visibilitychange',revalidate)
    return () => { controller.abort(); window.clearInterval(timer);window.clearInterval(clockTimer);window.removeEventListener('focus',revalidate);document.removeEventListener('visibilitychange',revalidate) }
  }, [chosen, reload])
  const observedAt=data?Date.parse(data.observed_until):null
  const stale=observedAt!==null&&(clock-observedAt>60000||observedAt-clock>2000)
  return <section className="panel articles-panel" aria-labelledby="metrics-history"><div className="panel-heading"><h2 id="metrics-history">Historie provozu</h2></div><div className="article-content">
    <p>Vzorky vznikají pouze při zapnutém sledování OBS na pozadí přes čtecí broker. Uchovávají se nejvýše 7 dní a do dosažení limitu počtu vzorků; výpadky, zastavení sledování a restarty vytvářejí mezery. Údaje popisují OBS a místní počítač, nikoli doručení platformou či publikum. GPU je zařízení s indexem 0 podle ovladače; po změně konfigurace může index označovat jinou kartu.</p>
    <label htmlFor="metrics-range">Období</label><select id="metrics-range" value={range} onChange={event => setRange(Number(event.target.value))}>{ranges.map((item, index) => <option key={item.minutes} value={index}>{item.label}</option>)}</select>{' '}
    <button ref={retryRef} className="metric-history-retry subtle-button enabled-button" type="button" aria-disabled={loading} aria-describedby={error ? 'metrics-history-error' : loading ? 'metrics-history-loading' : undefined} onClick={() => { if (!loading) setReload(value => value + 1) }}>Načíst historii znovu</button>
    {error && <p id="metrics-history-error" role="alert" className="error-message">{error}</p>}<p id="metrics-history-loading" role="status">{!data && !error ? 'Načítání historie…' : ''}</p>
    {data && <><p role="alert">{stale?'Zobrazený časový rozsah historie je zastaralý nebo neodpovídá hodinám. Ověřte jej obnovením; nepopisuje současný stav.':''}</p><p>Limit historie je {data.max_samples.toLocaleString('cs-CZ')} vzorků; po jeho dosažení se nejstarší mažou i před uplynutím 7 dní. Agregace po {data.bucket_seconds} s · stav načten {new Date(data.observed_until).toLocaleString('cs-CZ')}. Průměry obsahují pouze dostupné hodnoty; poměr vynechaných snímků se počítá ze součtů v intervalu. Počet v závorce udává dostupné vzorky z celkového počtu. Prázdný kroužek označuje částečně dostupný interval.</p>
      <p>Časová osa všech grafů: {new Date(Date.parse(data.observed_until) - chosen.minutes * 60000).toLocaleString('cs-CZ')} až {new Date(data.observed_until).toLocaleString('cs-CZ')}. Bod představuje dostupný agregát intervalu, nikoli souvislé měření v celém intervalu. Přesný čas a případné mezery uvnitř intervalu nejsou z agregátu známé.</p>
      <div className="metric-history-grid"><Chart title="Datový tok OBS · odhad" unit="kb/s" metricKey="bitrate_kbps" data={data} minutes={chosen.minutes} /><Chart title="Vykreslování OBS" unit="fps" metricKey="fps" data={data} minutes={chosen.minutes} /><Chart title="Vynechané snímky výstupu" unit="%" metricKey="drop_percent" data={data} minutes={chosen.minutes} /><Chart title="Vytížení CPU" unit="%" metricKey="cpu_percent" data={data} minutes={chosen.minutes} /><Chart title="Využitá paměť · odhad" unit="%" metricKey="memory_percent" data={data} minutes={chosen.minutes} /><Chart title="Vytížení GPU 0" unit="%" metricKey="gpu_percent" data={data} minutes={chosen.minutes} /><Chart title="Využitá paměť GPU 0" unit="%" metricKey="gpu_memory_percent" data={data} minutes={chosen.minutes} /></div>
      <details ref={detailsRef} open={tableOpen} onToggle={event => setTableOpen(event.currentTarget.open)}><summary>Tabulka naměřených intervalů ({data.samples.length})</summary><p>Pro další sloupce posuňte tabulku vodorovně; po zaměření oblasti lze použít šipky.</p><div className="metric-history-table" role="region" aria-label="Vodorovně posouvatelná tabulka historie provozu" tabIndex={0}><table><caption>Hodnoty intervalů; nedostupné údaje jsou označeny pomlčkou.</caption><thead><tr><th scope="col">Čas</th><th scope="col">Stav OBS</th><th scope="col">Tok kb/s</th><th scope="col">FPS</th><th scope="col">Vynecháno / snímků</th><th scope="col">CPU %</th><th scope="col">Paměť %</th><th scope="col">GPU 0 %</th><th scope="col">Paměť GPU 0 %</th></tr></thead><tbody>{data.samples.map((p, i) => <tr key={`${p.segment}-${p.start}-${i}`}><td>{new Date(p.start).toLocaleString('cs-CZ')}</td><td>{({active:'aktivní',inactive:'neaktivní',reconnecting:'připojování',unavailable:'nedostupné'})[p.state]}</td><td>{cell(p,'bitrate_kbps',p.bitrate_kbps)}</td><td>{cell(p,'fps',p.fps)}</td><td>{cell(p,'frame_deltas',p.skipped_delta === null ? null : `${p.skipped_delta} / ${p.frames_delta}`)}</td><td>{cell(p,'cpu_percent',p.cpu_percent)}</td><td>{cell(p,'memory_percent',p.memory_percent)}</td><td>{cell(p,'gpu_percent',p.gpu_percent)}</td><td>{cell(p,'gpu_memory_percent',p.gpu_memory_percent)}</td></tr>)}</tbody></table></div></details>
    </>}
  </div></section>
}
