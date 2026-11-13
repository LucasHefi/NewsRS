import { SectionJump } from './SectionJump'
import { MusicStyles, type MusicStyle } from './MusicStyles'
import type { PreparedSet } from './CreationSets'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { AudioLines, ListMusic, Music2 } from 'lucide-react'
import { apiRequest } from './api'
import { OrphanResults } from './OrphanResults'
import { Vst3Scan } from './Vst3Scan'
import { Vst3Recovery } from './Vst3Recovery'
import { Vst3Snapshots } from './Vst3Snapshots'
import { AgentVst3SnapshotDeletePanel } from './AgentVst3SnapshotDeletePanel'
import { AgentVst3LiveCheckPanel } from './AgentVst3LiveCheckPanel'
import type { MusicHandoff } from './musicHandoff'
import { musicProgressLabel, type MusicProgressStage } from './musicProgress'
import { musicSubmissionUncertain, submitMusicJob } from './musicJobSubmission'
import { SetImportOrigin } from './SetImportOrigin'

type Lyric = { id: string; current: { id: string; title: string; status: 'draft' | 'approved' }; sources_current: boolean }
type WorkerStatus = { state: 'recent' | 'stale' | 'offline' | 'unknown'; phase: 'waiting' | 'working' | 'error' | null; age_seconds: number | null }
type Runtime = { detected: boolean; generation_available?: boolean; running_in_flatpak?: boolean; variants: { model: string; variant: string; detected: boolean }[]; engine_location: 'newsrs' | 'local_studio' | null; model: string; message: string; source: 'local_studio' | 'managed' | null; license_acknowledged: boolean; worker_mode: 'local' | 'external'; external_worker: WorkerStatus | null; acestep?: { model: string; detected: boolean; license_acknowledged: boolean; model_url: string; license_url: string } }
type Job = { id: string; lyric_revision_id: string; title: string; engine: string; status: 'queued' | 'running' | 'cancel_requested' | 'interrupted' | 'failed' | 'cancelled' | 'succeeded'; model: string; duration_seconds: number; actual_duration_seconds?: number | null; steps: number; prevent_early_end?: boolean; progress: number | null; progress_stage?: MusicProgressStage | null; failure_code: string | null; result_id: string | null; retry_of_job_id: string | null; retry_job_id: string | null; queue_origin?: 'agent' | 'unknown' }
type TrackFilter = '' | 'draft' | 'approved' | 'rejected'
type Vst3Step = { artifact_id: string; source_artifact_id: string; source_decision_sequence: number; class_id: string; snapshot_signature: string; parameters: { id: number; value: number }[]; tail_seconds: number; latency_samples: number; clipped_samples: number }
type Track = { id: string; title: string; model: string; status: 'draft' | 'approved' | 'rejected'; decision_sequence: number; decision_origin?: 'agent' | 'unknown'; duration_seconds: number; requested_duration_seconds?: number | null; source_title: string; article_title: string; file_present: boolean; source_current: boolean; lyric_current: boolean; vst3_chain?: Vst3Step[] | null; vst3_derivation?: { source_artifact_id: string; source_decision_sequence: number; class_id: string; latency_samples: number; clipped_samples: number; tail_seconds: number; snapshot_signature: string; parameters: { id: number; value: number }[]; recovered: boolean } | null }
type Playlist = { revision: number; entries: { artifact_id: string }[] }
type AceSettings = { source: 'none' | 'saved' | 'environment'; root: string | null; token: string | null }
type TrackDecision = { sequence: number; decision: Track['status']; created_at: string; origin?: 'agent' | 'unknown' }
const trackLabels: Record<Track['status'], string> = { draft: 'Návrh', approved: 'Schváleno', rejected: 'Zamítnuto' }
const keyName = 'newsrs-last-music-request'
const pendingKeyName = 'newsrs-unresolved-music-request'
const requestIdPattern=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/
const jobLabels: Record<Job['status'], string> = { queued: 'Čeká ve frontě', running: 'Rozpracováno', cancel_requested: 'Čeká na zastavení', interrupted: 'Přerušeno', failed: 'Chyba', cancelled: 'Zrušeno', succeeded: 'Dokončeno' }
const failures: Record<string, string> = { low_memory: 'Není dost volné paměti GPU.', worker_error: 'Hudební proces se nepodařilo dokončit.', invalid_output: 'Výstupní zvuk není platný.', source_changed: 'Text nebo zdroj se mezitím změnil.', cancel_unconfirmed: 'Zastavení nebylo potvrzeno.', restore_interrupted: 'Úloha byla při obnově bezpečně přerušena.' }
function durationLabel(seconds: number): string { return seconds > 0 && seconds < 0.01 ? '<0,01' : seconds.toLocaleString('cs-CZ', { maximumFractionDigits: 2 }) }
function durationDifference(actual: number, requested: number | null | undefined): string | null {
  if (typeof requested !== 'number' || !Number.isFinite(requested) || !Number.isFinite(actual) || Math.abs(actual - requested) < 1) return null
  return `Oproti zadání je skladba o ${durationLabel(Math.abs(actual - requested))} s ${actual < requested ? 'kratší' : 'delší'}.`
}
function isJobPage(value: unknown): value is Job[] {
  if (!Array.isArray(value) || value.length > 21) return false
  const ids = new Set<string>()
  const id = (v: unknown) => typeof v === 'string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(v)
  const nullableId = (v: unknown) => v === null || id(v)
  return value.every((entry: unknown) => {
    if (!entry || typeof entry !== 'object') return false
    const job = entry as Job
    if (!id(job.id) || ids.has(job.id) || !id(job.lyric_revision_id) || !nullableId(job.retry_of_job_id) ||
        !nullableId(job.retry_job_id) || !nullableId(job.result_id) || typeof job.title !== 'string' ||
        typeof job.engine !== 'string' || typeof job.model !== 'string' || !Object.hasOwn(jobLabels, job.status) ||
        !Number.isInteger(job.duration_seconds) || job.duration_seconds < 0 || !Number.isInteger(job.steps) || job.steps < 0 ||
        !(job.progress === null || (typeof job.progress === 'number' && Number.isFinite(job.progress))) ||
        !(job.failure_code === null || typeof job.failure_code === 'string') ||
        !(job.actual_duration_seconds == null || (typeof job.actual_duration_seconds === 'number' && Number.isFinite(job.actual_duration_seconds) && job.actual_duration_seconds >= 0))) return false
    ids.add(job.id)
    return true
  })
}
function lastRequest(): string { try { return sessionStorage.getItem(keyName) || '' } catch { return '' } }
function unresolvedRequest():{id:string;invalid:boolean} { try { const value=sessionStorage.getItem(pendingKeyName);if(value===null)return {id:'',invalid:false};return requestIdPattern.test(value)?{id:value,invalid:false}:{id:'',invalid:true} } catch { return {id:'',invalid:true} } }
function saveUnresolved(value:string):boolean { try { if(value)sessionStorage.setItem(pendingKeyName,value);else sessionStorage.removeItem(pendingKeyName);return true } catch { return false } }

function JobInput({ job }: { job: Job }) {
  const [open, setOpen] = useState(false)
  const [revision, setRevision] = useState(0)
  const [input, setInput] = useState<{lyric_title:string; lyric_body:string; lyric_current:boolean; sources_current:boolean; style:string; style_revision_id:string | null; creation_set_revision_id:string|null; seed:number; duration_seconds:number; steps:number; model:string; prevent_early_end:boolean} | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    if (!open) return
    const controller = new AbortController(); setInput(null); setError('')
    apiRequest(`/api/v1/music/jobs/${encodeURIComponent(job.id)}/input`, { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((value: unknown) => {
        if (!value || typeof value !== 'object') throw new Error('Zadání úlohy nelze ověřit.')
        const item = value as Record<string, unknown>
        if (item.job_id !== job.id || item.lyric_revision_id !== job.lyric_revision_id || typeof item.lyric_title !== 'string' || typeof item.lyric_body !== 'string' || typeof item.style !== 'string' || (item.style_revision_id !== null && typeof item.style_revision_id !== 'string') || (item.creation_set_revision_id !== null && typeof item.creation_set_revision_id !== 'string') || typeof item.model !== 'string' || typeof item.lyric_current !== 'boolean' || typeof item.sources_current !== 'boolean' || typeof item.prevent_early_end !== 'boolean' || !['seed','duration_seconds','steps'].every(key => Number.isInteger(item[key]))) throw new Error('Zadání úlohy nelze ověřit.')
        if (!controller.signal.aborted) setInput(item as typeof input)
      }).catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Zadání úlohy nelze načíst.') })
    return () => controller.abort()
  }, [job.id, job.lyric_revision_id, open, revision])
  return <div className="article-history"><button className="subtle-button enabled-button" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Skrýt zadání úlohy' : 'Zobrazit zadání úlohy'}</button>
    {open && (error ? <p role="alert" className="error-message">{error}</p> : !input ? <p role="status">Načítání zadání…</p> : <div>
      <p>Uložené zadání · model {input.model} · délka {input.duration_seconds} s · {input.steps} kroků · seed {input.seed}{input.prevent_early_end && ' · potlačení předčasného ukončení'}.</p>
      <p>Styl: {input.style || 'nezadán'}</p>
      {input.style_revision_id && <p>Původní verze knihovního stylu: {input.style_revision_id}. Zadání pro úlohu mohlo být upraveno.</p>}
      {input.creation_set_revision_id && <p>Výchozí verze sady: {input.creation_set_revision_id}. Parametry mohly být pro úlohu upraveny.</p>}
      {input.creation_set_revision_id && <SetImportOrigin key={input.creation_set_revision_id} revisionId={input.creation_set_revision_id} />}
      <p>Text při zařazení: <strong>{input.lyric_title}</strong></p><p className="prompt-instruction">{input.lyric_body}</p>
      {(!input.lyric_current || !input.sources_current) && <p className="revision-warning">Při poslední kontrole původní text nebo některý zdroj nebyl aktuálně schválený. Opakování vyžaduje platný původní text a zdroje.</p>}
      <p>Aktuálnost platí k okamžiku načtení; před zařazením opakování se znovu ověřuje.</p>
    </div>)}
    {open && <button className="subtle-button enabled-button" type="button" onClick={() => setRevision(value => value + 1)}>Znovu ověřit zadání</button>}
  </div>
}
function workerStatus(status: WorkerStatus | null | undefined): string {
  if (status?.state === 'offline') return 'Externí dohled pro tuto datovou složku není spuštěný.'
  if (status?.state === 'stale') return 'Externí dohled se delší dobu neozval; jeho aktuální stav není známý.'
  if (status?.state === 'recent' && typeof status.age_seconds === 'number' && Number.isFinite(status.age_seconds) && status.age_seconds >= 0 && status.age_seconds <= 15) {
    const phase = status.phase === 'waiting' ? 'čekal na úlohu' : status.phase === 'working' ? 'sledoval pracovní proces' : status.phase === 'error' ? 'hlásil problém při zpracování' : null
    if (phase) return `Externí dohled ${phase}. Úspěch generování ověřte ve frontě.`
  }
  return 'Stav externího dohledu se nepodařilo zjistit.'
}

export function MusicPanel({ handoff = null, initialModel = 'yue2-3b-q8_0', initialQueueFilter = '', onDirtyChange, preparedSet, onClearSet }: { handoff?: MusicHandoff | null; initialModel?: string; initialQueueFilter?:'attention'|'queued'|'running'|'cancel_requested'|''; onDirtyChange: (dirty: boolean) => void; preparedSet:PreparedSet|null; onClearSet:()=>void }) {
  const [lyrics, setLyrics] = useState<Lyric[]>([])
  const [runtime, setRuntime] = useState<Runtime | null>(null)
  const [jobs, setJobs] = useState<Job[]>([])
  const [tracks, setTracks] = useState<Track[]>([])
  const [selected, setSelected] = useState('')
  const [model, setModel] = useState(initialModel)
  const isAce = model === 'acestep-v15-turbo'
  const [aceSettings, setAceSettings] = useState<AceSettings | null>(null)
  const [aceSettingsVersion, setAceSettingsVersion] = useState(0)
  const [acePath, setAcePath] = useState('')
  const [aceSettingsError, setAceSettingsError] = useState('')
  const [style, setStyle] = useState('Czech language, melodic pop, clear vocal')
  const [styleOrigin, setStyleOrigin] = useState<MusicStyle | null>(null)
  const [usedSet, setUsedSet] = useState<PreparedSet|null>(null)
  const [duration, setDuration] = useState('45')
  const [preventEarlyEnd, setPreventEarlyEnd] = useState(false)
  const [aceConfirmed, setAceConfirmed] = useState(false)
  const [steps, setSteps] = useState(initialModel === 'acestep-v15-turbo' ? '8' : '32')
  const [seed, setSeed] = useState('42')
  useEffect(() => {
    if (!preparedSet) return
    const {set, style: base} = preparedSet
    setUsedSet(preparedSet); setStyle(base.instruction)
    setStyleOrigin({id:base.revision_id,style_id:base.id,name:base.name,sequence:base.sequence,instruction:base.instruction,description:base.description,created_at:base.created_at,enabled:base.enabled})
    setModel(set.model); setDuration(String(set.duration_seconds)); setSteps(String(set.steps)); setSeed(String(set.seed)); setPreventEarlyEnd(set.prevent_early_end)
  }, [preparedSet])
  const [busy, setBusy] = useState(false)
  const [styleDirty, setStyleDirty] = useState(false)
  const formSignature = JSON.stringify([selected, model, style, styleOrigin?.id ?? null, usedSet?.set.id ?? null, duration, steps, seed, preventEarlyEnd])
  const [formBaseline, setFormBaseline] = useState(formSignature)
  const formDirty = formSignature !== formBaseline
  useEffect(() => { onDirtyChange(formDirty || styleDirty || busy) }, [formDirty, styleDirty, busy, onDirtyChange])
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])
  useEffect(() => {
    if (!formDirty && !busy) return
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [formDirty, busy])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [monitorError, setMonitorError] = useState('')
  const [queueNotice, setQueueNotice] = useState('')
  const [queueError, setQueueError] = useState('')
  const [jobsLoadError, setJobsLoadError] = useState('')
  const [submitting,setSubmitting]=useState(false)
  const submitController=useRef<AbortController|null>(null)
  const [retryNotice, setRetryNotice] = useState('')
  const [retryError, setRetryError] = useState('')
  const [playlistNotice, setPlaylistNotice] = useState('')
  const [playlistError, setPlaylistError] = useState('')
  const [lastKey, setLastKey] = useState(lastRequest)
  const [initialPending]=useState(unresolvedRequest)
  const [pendingRequest,setPendingRequest]=useState(initialPending.id),[invalidPending,setInvalidPending]=useState(initialPending.invalid),[pendingSaved,setPendingSaved]=useState(!!initialPending.id)
  const pendingStored=useRef(!!initialPending.id)
  function rememberPending(key:string){const saved=saveUnresolved(key);pendingStored.current=saved;setPendingSaved(saved);setPendingRequest(key)}
  function clearPending(){if(pendingStored.current&&!saveUnresolved(''))return false;pendingStored.current=false;setPendingSaved(false);setPendingRequest('');return true}
  const [jobsPage, setJobsPage] = useState(0)
  const [jobStatus, setJobStatus] = useState<Job['status'] | 'attention' | ''>(initialQueueFilter)
  const [onlyHandoffJobs, setOnlyHandoffJobs] = useState(Boolean(handoff))
  const [nextJob, setNextJob] = useState<Job | null>(null)
  const [nextUnknown, setNextUnknown] = useState(false)
  const [tracksPage, setTracksPage] = useState(0)
  const [onlyHandoff, setOnlyHandoff] = useState(Boolean(handoff))
  const [trackQueryInput, setTrackQueryInput] = useState('')
  const [trackStatusInput, setTrackStatusInput] = useState<TrackFilter>('')
  const [trackQuery, setTrackQuery] = useState('')
  const [trackStatus, setTrackStatus] = useState<TrackFilter>('')
  const [trackSearchVersion, setTrackSearchVersion] = useState(0)
  const [trackLoadError, setTrackLoadError] = useState('')
  const [lyricsPage, setLyricsPage] = useState(0)
  const [lyricsQueryInput, setLyricsQueryInput] = useState('')
  const [lyricsQuery, setLyricsQuery] = useState('')
  const [hasMoreLyrics, setHasMoreLyrics] = useState(false)
  const inFlight = useRef(false)
  const loadSequence = useRef(0)
  const handoffApplied = useRef(false)
  const handoffDismissed = useRef(false)
  const pinnedLyric = useRef<MusicHandoff | null>(null)
  const [handoffStatus, setHandoffStatus] = useState<'none' | 'loading' | 'ready' | 'changed' | 'unavailable'>(handoff && !handoff.intent ? 'loading' : 'none')
  const pageSize = 20

  useEffect(() => {
    if (!isAce) return
    const controller = new AbortController()
    setAceSettings(null); setAceSettingsError('')
    apiRequest('/api/v1/music/acestep/settings', { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((data: AceSettings) => {
        if (!controller.signal.aborted) { setAceSettings(data); setAcePath(data.root || '') }
      }).catch(() => { if (!controller.signal.aborted) setAceSettingsError('Nastavení ACE-Step nelze načíst.') })
    return () => controller.abort()
  }, [isAce, aceSettingsVersion])

  const load = useCallback(async (signal?: AbortSignal, quiet = false) => {
    const sequence = ++loadSequence.current
    const requestedAt = performance.now()
    if (!quiet) setLoading(true)
    try {
      const requestSignal = signal ? AbortSignal.any([signal, AbortSignal.timeout(8000)]) : AbortSignal.timeout(8000)
      const requestedHandoff = handoff && !handoff.intent && !handoffDismissed.current ? handoff : null
      const handoffRequest: Promise<Lyric | null> = requestedHandoff
        ? fetch('/api/v1/lyrics/' + encodeURIComponent(requestedHandoff.documentId), { signal: requestSignal, cache: 'no-store' }).then(async response => {
          if (response.status === 404) return null
          if (!response.ok) throw new Error('Vybraný text nelze ověřit.')
          return await response.json() as Lyric
        })
        : Promise.resolve(null)
      const nextSignal = AbortSignal.any([requestSignal, AbortSignal.timeout(4000)])
      const nextRequest = apiRequest('/api/v1/music/jobs/next', { signal: nextSignal, cache: 'no-store' })
        .then(response => response.json()).then((value: unknown) => {
          if (!value || typeof value !== 'object' || !('job' in value)) throw new Error('Neplatná odpověď.')
          const job = value.job
          if (job !== null && (!job || typeof job !== 'object' || !('id' in job) || typeof job.id !== 'string' || !('title' in job) || typeof job.title !== 'string' || !('model' in job) || typeof job.model !== 'string' || !('status' in job) || job.status !== 'queued' || !('engine' in job) || !['yue2', 'acestep'].includes(String(job.engine)))) throw new Error('Neplatná odpověď.')
          return { ok: true as const, job: job as Job | null }
        }).catch(() => ({ ok: false as const, job: null }))
      const libraryParams = new URLSearchParams({ limit: String(pageSize + 1), offset: String(tracksPage * pageSize) })
      if (trackQuery) libraryParams.set('q', trackQuery)
      if (trackStatus) libraryParams.set('status', trackStatus)
      if (onlyHandoff && handoff) libraryParams.set('lyric_document_id', handoff.documentId)
      const lyricParams = new URLSearchParams({ limit: '101', offset: String(lyricsPage * 100), status: 'approved', sources_current: 'true' })
      if (lyricsQuery) lyricParams.set('q', lyricsQuery)
      const jobParams = new URLSearchParams({ limit: String(pageSize + 1), offset: String(jobsPage * pageSize) })
      if (jobStatus==='attention') jobParams.set('attention_only','true')
      else if (jobStatus) jobParams.set('status', jobStatus)
      if (onlyHandoffJobs && handoff) jobParams.set('lyric_document_id', handoff.documentId)
      const [core, library, queue] = await Promise.allSettled([
        Promise.all([
          apiRequest(`/api/v1/lyrics?${lyricParams}`, { signal: requestSignal, cache: 'no-store' }).then(response => response.json() as Promise<Lyric[]>),
          apiRequest('/api/v1/music/runtime', { signal: requestSignal }).then(response => response.json() as Promise<Runtime>),
          handoffRequest, nextRequest,
        ]),
        apiRequest('/api/v1/tracks?' + libraryParams, { signal: requestSignal, cache: 'no-store' }).then(response => response.json()),
        apiRequest(`/api/v1/music/jobs?${jobParams}`, { signal: requestSignal, cache: 'no-store' }).then(response => response.json()),
      ])
      if (signal?.aborted || sequence !== loadSequence.current) return
      if (library.status === 'fulfilled' && Array.isArray(library.value)) {
        setTracks(library.value as Track[]); setTrackLoadError('')
      } else {
        setTracks([]); setTrackLoadError('Knihovnu nyní nelze načíst.')
      }
      if (queue.status === 'fulfilled' && isJobPage(queue.value) && queue.value.every(job =>
        !jobStatus || (jobStatus==='attention' ? job.status==='failed' || job.status==='interrupted' : job.status===jobStatus))) {
        setJobs(queue.value); setJobsLoadError('')
      } else {
        setJobs([]); setJobsLoadError('Frontu úloh se nepodařilo načíst. Zkuste ji obnovit.')
      }
      if (core.status === 'rejected') throw core.reason
      const [texts, engine, preferred, next] = core.value
      if (!Array.isArray(texts) || !engine || typeof engine !== 'object') throw new Error('Odpověď serveru není platná.')
      if (engine.worker_mode === 'external' && performance.now() - requestedAt > 15000) engine.external_worker = { state: 'unknown', phase: null, age_seconds: null }
      const checked = requestedHandoff && !handoffDismissed.current && preferred
        && preferred.id === requestedHandoff.documentId && preferred.current?.id === requestedHandoff.revisionId
        && preferred.current.status === 'approved' && preferred.sources_current === true ? preferred : null
      let preselect = false
      let invalidated = false
      if (requestedHandoff && !handoffDismissed.current) {
        if (!handoffApplied.current) {
          handoffApplied.current = true
          if (checked) { pinnedLyric.current = requestedHandoff; preselect = true; setHandoffStatus('ready') }
          else setHandoffStatus('changed')
        } else if (pinnedLyric.current) {
          if (checked) setHandoffStatus('ready')
          else { pinnedLyric.current = null; invalidated = true; setHandoffStatus('changed') }
        }
      }
      const page = texts.slice(0, 100)
      const visible = checked && pinnedLyric.current ? [checked, ...page.filter(item => item.id !== checked.id)] : page
      setNextJob(next.ok && performance.now() - requestedAt <= 15000 ? next.job : null); setNextUnknown(!next.ok || performance.now() - requestedAt > 15000)
      setLyrics(visible); setHasMoreLyrics(texts.length > 100); setRuntime(engine); setMonitorError('')
      setSelected(value => preselect && requestedHandoff ? requestedHandoff.documentId
        : invalidated && value === requestedHandoff?.documentId ? ''
        : visible.some(item => item.id === value && item.current.status === 'approved' && item.sources_current) ? value : '')
      if (!quiet) setError('')
    } catch { if (!signal?.aborted && sequence === loadSequence.current) { setRuntime(null); setNextJob(null); setNextUnknown(true); setMonitorError('Aktuální stav generování se nepodařilo načíst.'); if (handoff && !handoff.intent && !handoffDismissed.current) setHandoffStatus('unavailable') } }
    finally { if (!signal?.aborted && sequence === loadSequence.current) setLoading(false) }
  }, [jobsPage, tracksPage, lyricsPage, lyricsQuery, handoff, jobStatus, onlyHandoffJobs, trackQuery, trackStatus, trackSearchVersion, onlyHandoff])

  useEffect(() => {
    if (handoff?.intent === 'browse') document.getElementById('track-library')?.focus()
    if (handoff?.intent === 'jobs') document.getElementById('music-jobs')?.focus()
  }, [handoff?.documentId, handoff?.revisionId, handoff?.intent])
  useEffect(()=>{if(initialQueueFilter)document.getElementById('music-jobs')?.focus()},[initialQueueFilter])

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    const poll = async (quiet = false) => {
      await load(controller.signal, quiet)
      if (!controller.signal.aborted) timer = window.setTimeout(() => void poll(true), 5000)
    }
    void poll()
    const visible = () => {
      if (document.visibilityState === 'visible') { setRuntime(null); void load(controller.signal, true) }
    }
    document.addEventListener('visibilitychange', visible)
    return () => { controller.abort(); window.clearTimeout(timer); document.removeEventListener('visibilitychange', visible) }
  }, [load])

  function chooseLyric(value: string) {
    handoffDismissed.current = true
    pinnedLyric.current = null
    setHandoffStatus('none')
    setSelected(value)
  }

  function searchLyrics(value: string) {
    if (busy || loading) return
    chooseLyric(''); setLyricsPage(0); setLyricsQueryInput(value); setLyricsQuery(value.trim())
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (inFlight.current || pendingRequest || invalidPending || runtime?.generation_available === false) return
    const lyric = lyrics.find(item => item.id === selected && item.current.status === 'approved' && item.sources_current)
    if (!lyric) return
    if (pinnedLyric.current && (lyric.id !== pinnedLyric.current.documentId || lyric.current.id !== pinnedLyric.current.revisionId)) {
      setSelected(''); pinnedLyric.current = null; setHandoffStatus('changed'); return
    }
    if (!globalThis.crypto?.randomUUID) { setError('Prohlížeč nedokáže vytvořit identifikátor požadavku.'); return }
    const key = globalThis.crypto.randomUUID(); setLastKey(key)
    try { sessionStorage.setItem(keyName, key) } catch { /* Identifikátor zůstává v tomto okně. */ }
    rememberPending(key)
    const controller=new AbortController();submitController.current=controller;setSubmitting(true)
    inFlight.current = true; setBusy(true); setError(''); setNotice('')
    try {
      const data = await submitMusicJob('/api/v1/music/jobs', {
        request_key: key, lyric_document_id: lyric.id, lyric_revision_id: lyric.current.id, style, style_revision_id: styleOrigin?.id ?? null, creation_set_revision_id:usedSet?.set.id ?? null,
        duration_seconds: Number(duration), steps: Number(steps), seed: Number(seed), model, prevent_early_end: preventEarlyEnd,
      },controller.signal)
      submitController.current=null;setSubmitting(false)
      if(!clearPending())throw new Error('Výsledek byl přijat, ale uložené sledování nelze odstranit. Ověřte stav podle UUID.')
      setFormBaseline(formSignature)
      setNotice(!data.created ? `Požadavek už existuje: ${jobLabels[data.status]}.` : data.worker_started ? 'Úloha je ve frontě. Pracovní proces se spouští.' : data.worker_mode === 'external' ? 'Úloha je ve frontě; ověřte, že externí pracovní proces na hostiteli běží.' : 'Úloha je ve frontě; pracovní proces lze spustit níže.')
      setJobsPage(0); setTracksPage(0)
      await load(undefined, true)
    } catch (err) { if(!musicSubmissionUncertain(err)&&!clearPending()){setError('Uložené sledování nelze odstranit. Ověřte stav podle UUID.');return} setError(musicSubmissionUncertain(err) ? 'Výsledek zařazení není známý. Stav posledního pokusu lze ověřit níže; požadavek se automaticky neposílá znovu.' : err instanceof Error ? err.message : 'Úlohu nelze zařadit.') }
    finally { if(submitController.current===controller)submitController.current=null;setSubmitting(false);inFlight.current = false; setBusy(false) }
  }

  async function acknowledgeAce() {
    if (!aceConfirmed || inFlight.current) return
    inFlight.current = true; setBusy(true); setError(''); setNotice('')
    try {
      await apiRequest('/api/v1/music/acestep/acknowledgment', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ acknowledge: true }) })
      setAceConfirmed(false); setNotice('Potvrzení modelové karty ACE-Step bylo uloženo.'); await load(undefined, true)
    } catch (err) { setError(err instanceof Error ? err.message : 'Potvrzení nelze uložit.') }
    finally { inFlight.current = false; setBusy(false) }
  }

  async function saveAceSettings(root: string | null) {
    if (!aceSettings || aceSettings.source === 'environment' || inFlight.current) return
    inFlight.current = true; setBusy(true); setAceSettingsError(''); setNotice('')
    try {
      const response = await apiRequest('/api/v1/music/acestep/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root, expected_token: aceSettings.token, confirmed: true }) })
      const value = await response.json() as AceSettings
      setAceSettings(value); setAcePath(value.root || ''); setNotice(root ? 'Prostředí ACE-Step bylo ověřeno a nastaveno.' : 'Nastavení prostředí ACE-Step bylo odebráno.')
      await load(undefined, true)
    } catch (err) { setAceSettingsError(err instanceof Error ? err.message : 'Nastavení nelze uložit.') }
    finally { inFlight.current = false; setBusy(false) }
  }

  async function checkLast() {
    const key=pendingRequest || lastKey
    if (!key || inFlight.current) return
    inFlight.current = true; setBusy(true); setError(''); setNotice('')
    try {
      const response = await apiRequest(`/api/v1/music/jobs/request-receipts/${encodeURIComponent(key)}`,{signal:AbortSignal.timeout(10000),cache:'no-store'})
      const receipt:unknown=await response.json()
      if(!receipt || typeof receipt!=='object' || !('request_key' in receipt) || receipt.request_key!==key || !('job' in receipt))throw new Error('Odpověď neodpovídá pokusu.')
      const jobs:unknown = [receipt.job]
      if(!isJobPage(jobs))throw new Error('Odpověď o úloze není platná; výsledek zůstává neznámý.')
      if(pendingRequest===key&&!clearPending())throw new Error('Uložené sledování nelze odstranit.')
      setNotice(`Poslední pokus: ${jobLabels[jobs[0].status]}.`); await load(undefined, true)
    } catch (err) { setError(err instanceof Error&&err.message==='Uložené sledování nelze odstranit.'?'Výsledek byl načten, ale uložené sledování nelze odstranit; další zařazení zůstává pozastavené.':'Výsledek se nepodařilo ověřit. Ani nenalezený požadavek nedokazuje, že se právě nezpracovává; zkuste stav později.') }
    finally { inFlight.current = false; setBusy(false) }
  }

  async function action(path: string) {
    if (inFlight.current) return
    inFlight.current = true; setBusy(true); setQueueError(''); setQueueNotice('')
    try {
      const response = await apiRequest(path, { method: 'POST' })
      const result: unknown = await response.json().catch(() => { throw new TypeError('Neznámý výsledek.') })
      if (path === '/api/v1/music/worker/start') {
        if (!result || typeof result !== 'object' || !('started' in result) || typeof result.started !== 'boolean') throw new TypeError('Neznámý výsledek.')
        setQueueNotice(result.started ? 'Požádali jste o spuštění pracovního procesu. Stav úlohy ověřte ve frontě.' : 'Při kontrole už nebyla nalezena žádná čekající úloha.')
      } else {
        if (!result || typeof result !== 'object' || !('status' in result) || typeof result.status !== 'string') throw new TypeError('Neznámý výsledek.')
        setQueueNotice(result.status === 'cancel_requested' ? 'Požadavek na zastavení byl přijat. Čekejte na potvrzení ukončení.' : result.status === 'cancelled' ? 'Úloha je zrušena.' : 'Stav úlohy se změnil. Ověřte jej ve frontě.')
      }
      await load(undefined, true)
    } catch (err) {
      setQueueError(err instanceof TypeError ? 'Spojení nebo odpověď selhala. Požadavek mohl proběhnout; ověřte stav ve frontě.' : err instanceof Error ? `${err.message} Zkontrolujte stav ve frontě.` : 'Akci nelze dokončit; zkontrolujte stav ve frontě.')
      await load(undefined, true)
    } finally { inFlight.current = false; setBusy(false) }
  }

  async function retry(job: Job) {
    if (inFlight.current || pendingRequest || invalidPending) return
    if (!globalThis.crypto?.randomUUID) { setRetryError('Prohlížeč nedokáže vytvořit identifikátor požadavku.'); return }
    const key = globalThis.crypto.randomUUID()
    setLastKey(key)
    try { sessionStorage.setItem(keyName, key) } catch { /* Identifikátor zůstává v tomto okně. */ }
    rememberPending(key)
    inFlight.current = true; setBusy(true); setRetryError(''); setRetryNotice('')
    try {
      const result = await submitMusicJob('/api/v1/music/jobs/' + encodeURIComponent(job.id) + '/retry', { request_key: key })
      if(!clearPending())throw new Error('Výsledek byl přijat, ale uložené sledování nelze odstranit. Ověřte stav podle UUID.')
      setRetryNotice(!result.created ? 'Opakování už je ve frontě.' : result.worker_started ? 'Opakování je ve frontě a pracovní proces se spouští.' : result.worker_mode === 'external' ? 'Opakování je ve frontě; ověřte, že externí hudební proces běží.' : 'Opakování je ve frontě; pracovní proces lze spustit.')
      setJobsPage(0)
      await load(undefined, true)
    } catch (err) {
      if(!musicSubmissionUncertain(err)&&!clearPending()){setRetryError('Uložené sledování nelze odstranit. Ověřte stav podle UUID.');return}
      setRetryError(musicSubmissionUncertain(err) ? 'Výsledek opakování není známý; úloha mohla být zařazena. Obnovte seznam nebo ověřte stav posledního pokusu.' : err instanceof Error ? err.message : 'Opakování nelze zařadit.')
      await load(undefined, true)
    } finally { inFlight.current = false; setBusy(false) }
  }

  async function addToPlaylist(track: Track) {
    if (inFlight.current || track.status !== 'approved' || !track.file_present || !track.source_current || !track.lyric_current) return
    inFlight.current = true; setBusy(true); setPlaylistError(''); setPlaylistNotice('')
    let submitted = false
    try {
      const response = await apiRequest('/api/v1/playlist', { cache: 'no-store' })
      const playlist = await response.json() as Playlist
      if (!Number.isSafeInteger(playlist.revision) || playlist.revision < 0 || !Array.isArray(playlist.entries)) throw new Error('Playlist nelze ověřit.')
      if (playlist.entries.some(entry => entry.artifact_id === track.id)) {
        setPlaylistNotice('Skladba „' + track.title + '“ už v playlistu je.')
        return
      }
      submitted = true
      await apiRequest('/api/v1/playlist/entries', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ artifact_id: track.id, expected_revision: playlist.revision }),
      })
      setPlaylistNotice('Skladba „' + track.title + '“ byla přidána do playlistu.')
    } catch (err) {
      setPlaylistError(submitted
        ? (err instanceof Error && !(err instanceof TypeError) ? err.message + ' ' : 'Výsledek přidání se nepodařilo potvrdit. ') + 'Před dalším pokusem zkontrolujte playlist.'
        : err instanceof TypeError ? 'Playlist se nepodařilo načíst.' : err instanceof Error ? err.message : 'Skladbu nelze přidat.')
    } finally { inFlight.current = false; setBusy(false) }
  }

  async function decide(track: Track, decision: Track['status']) {
    if (inFlight.current) return
    inFlight.current = true; setBusy(true); setError(''); setNotice('')
    try {
      const response = await apiRequest(`/api/v1/tracks/${encodeURIComponent(track.id)}/decisions`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision, expected_sequence: track.decision_sequence }),
      })
      const result: unknown = await response.json()
      const playlistResult = result && typeof result === 'object' && 'playlist_result' in result ? result.playlist_result : null
      const extra = playlistResult === 'added' ? ' Skladba byla automaticky přidána do playlistu.'
        : playlistResult === 'full' ? ' Playlist je plný; skladbu přidejte po uvolnění místa.'
        : playlistResult === 'already_present' ? ' Skladba už v playlistu je.'
        : playlistResult === 'already_approved' ? ' Skladba již byla schválena; automatické přidání se neopakovalo.'
        : playlistResult === 'disabled' || playlistResult === 'not_applicable' ? ''
        : ' Stav playlistu se nepodařilo ověřit; zkontrolujte jej.'
      setNotice(`Skladba „${track.title}“: ${trackLabels[decision].toLowerCase()}.` + extra)
      await load(undefined, true)
    } catch (err) { setError(err instanceof TypeError ? 'Spojení selhalo; před dalším pokusem zkontrolujte stav skladby a playlistu.' : err instanceof Error ? err.message : 'Rozhodnutí nelze uložit.') }
    finally { inFlight.current = false; setBusy(false) }
  }

  function applyTrackSearch(query: string, status: TrackFilter) {
    // Fence an older response before React starts the request for these filters.
    loadSequence.current++
    setTracks([]); setTrackLoadError(''); setLoading(true); setTracksPage(0)
    setTrackQuery(query.trim()); setTrackStatus(status); setTrackSearchVersion(value => value + 1)
  }

  function filterHandoff(value: boolean) {
    loadSequence.current++
    setTracks([]); setTrackLoadError(''); setLoading(true); setTracksPage(0); setOnlyHandoff(value)
  }

  function resetJobsPage() {
    loadSequence.current++
    setJobs([]); setJobsLoadError(''); setLoading(true); setJobsPage(0)
  }

  const approved = lyrics.filter(item => item.current.status === 'approved' && item.sources_current)
  const selectedModel = isAce ? runtime?.acestep : runtime?.variants?.find(item => item.model === model)
  const modelAcknowledged = isAce ? runtime?.acestep?.license_acknowledged : runtime?.license_acknowledged
  return <>
    <div className="page-heading"><p className="eyebrow">TVORBA HUDBY</p><h1>Generování a skladby</h1><p>Vytvořte hudební návrh ze schváleného textu a poslechněte si výsledek.</p></div>
    <SectionJump />
    <MusicStyles onDirtyChange={setStyleDirty} onUse={item => { setStyle(item.instruction); setStyleOrigin(item) }} />
    <section className="panel"><div className="panel-heading"><div className="heading-icon"><Music2 size={20} aria-hidden /><h2>Nová hudební úloha</h2></div><button className="subtle-button enabled-button" type="button" disabled={busy || loading} onClick={() => void load()}>Obnovit</button></div>
      <form className="feed-form" onSubmit={event => void create(event)}>
        {formDirty && <p role="status">Rozepsané zadání hudební úlohy je pouze v tomto formuláři. Při odchodu bez zařazení se ztratí.</p>}
        {loading ? <p>Ověřuji dostupnost místní instalace…</p> : !runtime ? <p>Stav enginu není dostupný.</p> : selectedModel?.detected ? <p>Engine a vybrané modelové soubory byly nalezeny{isAce ? ' v připraveném prostředí ACE-Step' : `; váhy jsou ${runtime.source === 'managed' ? 'v úložišti NewsRS' : 'v Local Recording Studio'}`}. Přesné soubory se ověří při spuštění. Původ místní kopie a podmínky zamýšleného použití je nutné prověřit.</p> : <p>Engine nebo soubory vybrané varianty zatím nebyly nalezeny. {isAce ? 'Vyberte předem připravené místní prostředí ACE-Step.' : 'Zkontrolujte obrazovku Modely.'}</p>}
        {isAce && <div className="ace-settings"><p>Prostředí je nutné předem samostatně připravit; aplikace je zatím nestahuje. Při změně se ověří vyzkoušená revize a vybrané soubory modelu. Změna se uplatní na další čekající úlohy. Cesta se ukládá pouze v tomto počítači a není součástí zálohy.</p>
          {runtime?.worker_mode === 'external' && <p>Externí hudební dohled musí běžet v aktuální verzi a mít k tomuto prostředí přístup. Při ověření se mu neposílá text písně.</p>}
          {aceSettings?.source === 'environment' ? <p>Prostředí určuje nastavení při spuštění: {aceSettings.root}. Chcete-li jej změnit zde, nejprve odeberte proměnnou a aplikaci restartujte.</p> : <><label htmlFor="ace-path">Složka připraveného ACE-Step</label><input id="ace-path" value={acePath} disabled={busy || !aceSettings} onChange={event => setAcePath(event.target.value)} placeholder="Absolutní cesta ke složce" /><button type="button" className="subtle-button enabled-button" disabled={busy || !aceSettings || !acePath.trim()} onClick={() => void saveAceSettings(acePath.trim())}>Ověřit a použít prostředí ACE-Step</button>{aceSettings?.source === 'saved' && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void saveAceSettings(null)}>Odebrat nastavení ACE-Step</button>}</>}
          {aceSettingsError && <><p className="error-message" role="alert">{aceSettingsError}</p><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => setAceSettingsVersion(value => value + 1)}>Znovu načíst nastavení ACE-Step</button></>}</div>}
        {runtime && !modelAcknowledged && !isAce && <p>Před generováním potvrďte seznámení s podmínkami modelu v části Modely.</p>}
        {isAce && runtime?.acestep && !runtime.acestep.license_acknowledged && <div className="ace-ack"><p>Před použitím prostudujte <a className="model-terms-link" href={runtime.acestep.license_url} target="_blank" rel="noopener noreferrer">modelovou kartu ACE-Step</a>. Karta uvádí MIT; jednotlivé součásti, vstupy a zamýšlené použití je nutné posoudit samostatně.</p><label className="form-checkbox"><input type="checkbox" checked={aceConfirmed} onChange={event => setAceConfirmed(event.target.checked)} /> Seznámil(a) jsem se s uvedenou modelovou kartou.</label><button type="button" className="subtle-button enabled-button" disabled={busy || !aceConfirmed} onClick={() => void acknowledgeAce()}>Potvrdit modelovou kartu ACE-Step</button></div>}
        {runtime?.worker_mode === 'external' && <><p role="status">{workerStatus(runtime.external_worker)}</p>{runtime.running_in_flatpak === true && runtime.external_worker?.state !== 'recent' && <p>Pro Flatpak je potřeba samostatný hudební proces na tomto počítači. Pokud máte nainstalovaný doprovodný balíček NewsRS, otevřete v nabídce aplikací položku „NewsRS – hudební proces pro Flatpak“. Musí používat stejnou datovou složku jako běžící aplikace; najdete ji v Nastavení u zálohy a obnovy. Pokud stav procesu není známý, nejprve ověřte, zda už neběží.</p>}{runtime.external_worker?.state === 'recent' && typeof runtime.external_worker.age_seconds === 'number' && Number.isFinite(runtime.external_worker.age_seconds) && runtime.external_worker.age_seconds >= 0 && runtime.external_worker.age_seconds <= 15 && <p>Při poslední kontrole byla zpráva stará {runtime.external_worker.age_seconds} s.</p>}</>}
        {monitorError && <p role="alert" className="error-message">{monitorError}</p>}
        {handoffStatus === 'loading' && <p role="status">Ověřuji vybraný text…</p>}
        {handoffStatus === 'ready' && <p role="status">Schválený text byl předvyplněn. Před zařazením úlohy zkontrolujte nastavení a podmínky modelu. <a className="source-text-link" href="#track-library">Zobrazit související skladby</a></p>}
        {handoffStatus === 'changed' && <p role="alert" className="error-message">Text nebo jeho zdroj se změnil či není schválený. Zkontrolujte text a vyberte aktuální verzi znovu.</p>}
        {handoffStatus === 'unavailable' && <p role="alert" className="error-message">Vybraný text se nepodařilo ověřit. Zkuste znovu načíst stav.</p>}
        <label htmlFor="music-lyric-search">Hledat schválené texty podle názvu</label><input id="music-lyric-search" maxLength={200} value={lyricsQueryInput} onChange={event => setLyricsQueryInput(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); searchLyrics(lyricsQueryInput) } }} /><div className="article-pagination"><button type="button" disabled={busy || loading} onClick={() => searchLyrics(lyricsQueryInput)}>Hledat texty</button><button type="button" disabled={busy || loading || (!lyricsQuery && !lyricsQueryInput)} onClick={() => searchLyrics('')}>Zrušit hledání textů</button></div><p>{lyricsQuery ? <>Aktivní hledání: <strong>{lyricsQuery}</strong>. </> : null}Hledání rozlišuje diakritiku. Změna hledání zruší dosavadní výběr textu.</p>
        <label htmlFor="music-lyric">Schválený text</label><select id="music-lyric" required value={selected} onChange={event => chooseLyric(event.target.value)}><option value="">Vyberte text</option>{approved.map(item => <option key={item.id} value={item.id}>{item.current.title}</option>)}</select>
        <div className="article-pagination"><button type="button" className="subtle-button enabled-button" disabled={busy || loading || lyricsPage === 0} onClick={() => { chooseLyric(''); setLyricsPage(value => value - 1) }}>Novější texty</button><span>Strana {lyricsPage + 1}</span><button type="button" className="subtle-button enabled-button" disabled={busy || loading || !hasMoreLyrics} onClick={() => { chooseLyric(''); setLyricsPage(value => value + 1) }}>Starší texty</button></div>
        {!approved.length && <p>Na této stránce není schválený text s aktuálním zdrojem. Vyberte jinou stránku nebo schvalte návrh v části Texty.</p>}
        <label htmlFor="music-model">Varianta modelu</label><select id="music-model" value={model} onChange={event => { setModel(event.target.value); setAceConfirmed(false); if (event.target.value === 'acestep-v15-turbo') { setPreventEarlyEnd(false); setSteps('8') } }}>{runtime?.variants?.map(item => <option key={item.model} value={item.model}>{item.variant}{!item.detected ? ' · soubory nenalezeny' : ''}{item.model !== 'yue2-3b-q8_0' ? ' · experimentální' : ''}</option>)}{runtime?.acestep && <option value="acestep-v15-turbo">ACE-Step 1.5 Turbo · experimentální{!runtime.acestep.detected ? ' · prostředí nenalezeno' : ''}</option>}</select>
        {isAce ? <p>ACE-Step je experimentální místní cesta pro Linux a NVIDIA. Ověřena byla krátká úloha na RTX 3070; kvalita a funkčnost na jiném zařízení nejsou zaručeny.</p> : <p>Q5_K_M a Q6_K prošly jednou krátkou zkouškou na Linuxu s RTX 3070; kvalita zpěvu a delší běh zatím ověřené nejsou. Varianta se uloží k úloze a při opakování se zachová.</p>}
        <label htmlFor="music-style">Hudební styl</label><input id="music-style" maxLength={500} value={style} onChange={event => setStyle(event.target.value)} />
        {styleOrigin && <p>Výchozí styl: {styleOrigin.name} · verze {styleOrigin.sequence}. Text výše lze pro tuto úlohu změnit. <button type="button" onClick={() => setStyleOrigin(null)}>Odpojit původ stylu</button></p>}
        {usedSet && <p>Výchozí sada: {usedSet.set.name} · verze {usedSet.set.sequence}. Parametry lze pro tuto úlohu změnit. Při zařazení se ověří aktuálnost sady, jejího původního promptu a hudebního stylu i případného vybraného stylu. <button type="button" onClick={() => { setUsedSet(null); onClearSet() }}>Odpojit původ sady</button></p>}
        <label htmlFor="music-duration">Požadovaná délka v sekundách</label><input id="music-duration" type="number" min={5} max={120} step={1} required value={duration} onChange={event => setDuration(event.target.value)} /><p>Skutečná délka se může lišit; najdete ji u dokončené úlohy a v knihovně.</p>
        {!isAce && <><label><input type="checkbox" checked={preventEarlyEnd} onChange={event => setPreventEarlyEnd(event.target.checked)} /> Experimentálně potlačit předčasné ukončení</label><p>Model se pokusí tvořit až do požadované délky. Závěr může být nepřirozený nebo useknutý; výsledek je potřeba poslechnout. Délka ani úspěšné dokončení nejsou zaručeny. Volba se uloží k úloze a zachová při opakování. U Flatpaku je nutný aktuální samostatný hudební dohled; starší tuto úlohu nespustí.</p></>}
        <label htmlFor="music-steps">Počet kroků</label><input id="music-steps" type="number" min={1} max={64} step={1} required value={steps} onChange={event => setSteps(event.target.value)} />
        <label htmlFor="music-seed">Seed</label><input id="music-seed" type="number" min={0} max={2147483647} step={1} required value={seed} onChange={event => setSeed(event.target.value)} />
        <p>Proces běží odděleně a může zatížit grafickou kartu. Při ověřování souborů a generování může operace chvíli trvat. Po zavření aplikace může pracovní proces dokončit již zahájenou úlohu.</p>
        {runtime?.generation_available === false && <p role="status">Generování hudby zatím není na tomto systému dostupné. Uložené skladby lze přesto prohlížet a přehrávat.</p>}
        {invalidPending&&<div role="alert"><p>Uložené sledování hudebního požadavku nelze přečíst. Dřívější úloha mohla být zařazena; další zařazení a opakování jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější požadavek mohl být zařazen. Odstranit nečitelný záznam a umožnit další zařazení?')){if(saveUnresolved(''))setInvalidPending(false);else setError('Nečitelný záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
        <button className="primary-button" type="submit" disabled={busy || loading || !!pendingRequest || invalidPending || runtime?.generation_available === false || !selected || !selectedModel?.detected || !modelAcknowledged}>Zařadit generování</button>
        {submitting ? <div><p role="status">Ověřují se modelové soubory a zařazuje úloha. U velkých modelů může kontrola trvat několik minut.</p><button type="button" onClick={()=>submitController.current?.abort()}>Přestat čekat na odpověď</button><p>Přerušení čekání nezastaví server. Výsledek pak ověřte podle identifikátoru pokusu.</p></div> : busy && <p role="status">Probíhá ověření nebo ukládání…</p>}{notice && <p role="status">{notice}</p>}{error && <p className="error-message" role="alert">{error}</p>}
        {(pendingRequest || lastKey) && <div><p>Identifikátor posledního pokusu: {pendingRequest || lastKey}</p>{pendingRequest && <p role="status">Výsledek tohoto pokusu není ověřený. Další zařazení i opakování je pozastavené, aby nevznikla nechtěná kopie. Nenalezený požadavek může být stále zpracováván. {!pendingSaved&&'Sledování je dostupné pouze v tomto okně; před jeho zavřením si uložte identifikátor.'}</p>}<button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void checkLast()}>Zjistit stav posledního pokusu</button>{pendingRequest && <button type="button" disabled={busy} onClick={()=>{if(window.confirm('Původní požadavek může být stále zpracováván nebo už mohl proběhnout. Další zařazení může vytvořit duplicitní úlohu. Přesto ukončit sledování?')){if(clearPending())setNotice('Sledování neověřeného pokusu bylo ukončeno. Ověřte původní UUID ve frontě.');else setError('Uložené sledování nelze odstranit.')}}}>Ukončit sledování neověřeného pokusu</button>}</div>}
      </form>
    </section>
    <section id="music-jobs" tabIndex={-1} className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><AudioLines size={20} aria-hidden /><h2>Fronta generování</h2></div>{runtime?.worker_mode === 'local' && nextJob !== null && <button type="button" className="subtle-button enabled-button" disabled={busy || runtime.generation_available === false} onClick={() => void action('/api/v1/music/worker/start')}>Spustit čekající úlohu</button>}</div>
      {runtime?.worker_mode === 'external' && nextJob && runtime.external_worker?.state === 'offline' && <p role="status" className="article-content">Při poslední kontrole externí dohled neběžel. Aby mohl zpracovat čekající úlohu, spusťte jej pro tuto datovou složku.</p>}
      {runtime?.worker_mode === 'external' && nextJob && (!runtime.external_worker || ['stale', 'unknown'].includes(runtime.external_worker.state)) && <p role="status" className="article-content">Stav externího dohledu nelze potvrdit. Ověřte, že je pro tuto datovou složku spuštěný; čekající úloha se zatím nemusí zpracovat.</p>}
      {runtime?.worker_mode === 'external' && nextJob && runtime.external_worker?.state === 'recent' && runtime.external_worker.phase === 'error' && <p role="status" className="article-content">Externí dohled při poslední kontrole hlásil problém. Zkontrolujte jej před očekávaným zpracováním čekající úlohy.</p>}
      {runtime?.generation_available !== false && runtime?.variants && nextJob && !(nextJob.model === 'acestep-v15-turbo' ? runtime.acestep?.detected : runtime.variants.some(item => item.model === nextJob.model && item.detected)) && <p role="status" className="article-content">Další podporovaná čekající úloha nemá v aktuálně vybraném zdroji dostupnou svoji variantu modelu. Připravte příslušné soubory nebo změňte zdroj v části Modely; úloha se sama nezmění na jinou variantu.</p>}
      {runtime?.worker_mode === 'external' && runtime.external_worker?.state === 'offline' && jobs.slice(0, pageSize).some(job => job.status === 'running' || job.status === 'cancel_requested') && <p role="status" className="article-content">Externí dohled teď neběží. U rozpracovaných úloh může předchozí stav zůstat zobrazený, než aplikace jejich stav ověří. Přerušenou úlohu sama znovu nespustí.</p>}
      {queueNotice && <p role="status" className="article-content">{queueNotice}</p>}{queueError && <p role="alert" className="article-content error-message">{queueError}</p>}
      {retryNotice && <p role="status" className="article-content">{retryNotice}</p>}{retryError && <p role="alert" className="article-content error-message">{retryError}</p>}
      <div className="article-content">{nextUnknown ? <p role="status">Nejbližší čekající hudební úlohu nelze ověřit.</p> : nextJob && <p>Další podporovaná čekající úloha při poslední kontrole: {nextJob.title} · {nextJob.model}. Pořadí se může změnit.</p>}
      {(onlyHandoffJobs || jobStatus) && <p>Údaj o další úloze a spuštění pracovníka se vztahují k celé frontě.{onlyHandoffJobs && ' Seznam níže zahrnuje všechna znění předaného textu.'}</p>}
      <label htmlFor="music-job-status">Stav úlohy</label><select id="music-job-status" value={jobStatus} disabled={busy || loading} onChange={event => { resetJobsPage(); setJobStatus(event.target.value as Job['status'] | 'attention' | '') }}><option value="">Všechny stavy</option><option value="attention">Selhané nebo přerušené za 24 hodin</option>{Object.entries(jobLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>{handoff && <label><input type="checkbox" checked={onlyHandoffJobs} disabled={busy || loading} onChange={event => { resetJobsPage(); setOnlyHandoffJobs(event.target.checked) }} /> Jen úlohy z předaného textu</label>}</div>
      <div className="article-content">{loading ? <p role="status">Načítání…</p> : jobsLoadError ? <p role="alert" className="error-message">{jobsLoadError}</p> : !jobs.length ? <p>Na této stránce nejsou žádné úlohy.</p> : <ul className="article-list">{jobs.slice(0, pageSize).map(job => <li key={job.id}><div className="feed-row-title"><strong>{job.title}</strong><span className="tag">{jobLabels[job.status]}{job.queue_origin === 'agent' && ' · agentní API'}</span></div><p>{job.engine === 'vst3' ? <>Předem upravená kopie VST3{typeof job.actual_duration_seconds === 'number' && ` · ${durationLabel(job.actual_duration_seconds)} s`}</> : <>Požadováno {job.duration_seconds} s{typeof job.actual_duration_seconds === 'number' && Number.isFinite(job.actual_duration_seconds) && ` · Výsledná délka ${durationLabel(job.actual_duration_seconds)} s`} · {job.steps} kroků · {job.model}{job.prevent_early_end && ' · potlačení předčasného ukončení'}{(job.status === 'running' || job.status === 'cancel_requested') && ` · ${musicProgressLabel(job.progress_stage, job.progress, job.steps)}`}</>}</p>{job.engine !== 'vst3' && <JobInput job={job} />}{job.failure_code && <p className="error-message">{failures[job.failure_code] || 'Podrobnosti nejsou dostupné.'}</p>}{job.status === 'interrupted' && <p>Úloha se sama znovu nespustí.</p>}{(job.retry_of_job_id || job.retry_job_id) && <details><summary>Vazba mezi úlohami</summary><p>Tato úloha: {job.id}</p>{job.retry_of_job_id && <p>Opakuje úlohu: {job.retry_of_job_id}</p>}{job.retry_job_id && <p>Její opakování: {job.retry_job_id}</p>}</details>}{(job.status === 'interrupted' || job.status === 'failed') && !job.retry_job_id && <button type="button" className="subtle-button enabled-button" disabled={busy || !!pendingRequest || invalidPending || !runtime || runtime.generation_available === false} aria-label={'Opakovat úlohu '+job.title} onClick={() => void retry(job)}>Opakovat úlohu</button>}{(job.status === 'queued' || job.status === 'running') && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void action(`/api/v1/music/jobs/${encodeURIComponent(job.id)}/cancel`)}>Zrušit úlohu</button>}</li>)}</ul>}<div className="article-pagination"><button className="subtle-button enabled-button" type="button" disabled={busy || loading || !!jobsLoadError || jobsPage === 0} onClick={() => setJobsPage(value => value - 1)}>Předchozí úlohy</button><span>Strana {jobsPage + 1}</span><button className="subtle-button enabled-button" type="button" disabled={busy || loading || !!jobsLoadError || jobs.length <= pageSize} onClick={() => setJobsPage(value => value + 1)}>Další úlohy</button></div></div>
    </section>
    <OrphanResults />
    <Vst3Recovery onChanged={() => { if (tracksPage === 0) void load(undefined, true); else setTracksPage(0) }} />
    <Vst3Snapshots />
    <AgentVst3SnapshotDeletePanel />
    <AgentVst3LiveCheckPanel />
    <Vst3Scan tracks={tracks.slice(0, pageSize)} onSaved={() => { if (tracksPage === 0) void load(undefined, true); else setTracksPage(0) }} />
    <section id="track-library" tabIndex={-1} className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><ListMusic size={20} aria-hidden /><h2>Knihovna skladeb</h2></div></div>
      <div className="article-content">
        {handoff && <><label><input type="checkbox" checked={onlyHandoff} disabled={busy} onChange={event => filterHandoff(event.target.checked)} /> Jen skladby z předaného textu</label>{onlyHandoff && <p>Včetně skladeb ze starších znění a jejich upravených kopií. Aktuálnost se ověřuje u každé položky.</p>}</>}
        <form className="track-search" onSubmit={event => { event.preventDefault(); applyTrackSearch(trackQueryInput, trackStatusInput) }}>
          <div><label htmlFor="track-search">Název skladby, zprávy, zdroje nebo modelu</label>
            <input id="track-search" value={trackQueryInput} maxLength={200} disabled={busy || loading} onChange={event => setTrackQueryInput(event.target.value)} /></div>
          <div><label htmlFor="track-status">Stav skladby</label>
            <select id="track-status" value={trackStatusInput} disabled={busy || loading} onChange={event => setTrackStatusInput(event.target.value as TrackFilter)}>
              <option value="">Všechny stavy</option><option value="draft">Návrhy</option><option value="approved">Schválené</option><option value="rejected">Zamítnuté</option>
            </select></div>
          <button type="submit" className="subtle-button enabled-button" disabled={busy || loading}>Hledat skladby</button>{' '}
          <button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => { setTrackQueryInput(''); setTrackStatusInput(''); setOnlyHandoff(false); applyTrackSearch('', '') }}>Zrušit filtr</button>
        </form>
        {(trackQuery || trackStatus) && <p>Aktivní filtr: {trackQuery || 'všechny názvy'} · {trackStatus ? trackLabels[trackStatus] : 'všechny stavy'}.</p>}
        {playlistNotice && <p role="status">{playlistNotice}</p>}{playlistError && <p role="alert" className="error-message">{playlistError}</p>}
        {loading ? <p role="status">Načítání…</p> : trackLoadError ? <p role="alert" className="error-message">{trackLoadError}</p> : !tracks.length ? <p>{onlyHandoff && handoff && !trackQuery && !trackStatus && tracksPage === 0 ? 'K tomuto textu zatím nejsou uložené žádné skladby.' : 'Na této stránce nejsou žádné odpovídající skladby.'}</p> : <ul className="article-list">{tracks.slice(0, pageSize).map(track => <TrackRow key={track.id} track={track} busy={busy} decide={decision => void decide(track, decision)} addToPlaylist={() => void addToPlaylist(track)} />)}</ul>}
        <div className="article-pagination"><button className="subtle-button enabled-button" type="button" disabled={busy || loading || tracksPage === 0} onClick={() => setTracksPage(value => value - 1)}>Předchozí skladby</button><span>Strana {tracksPage + 1}</span><button className="subtle-button enabled-button" type="button" disabled={busy || loading || tracks.length <= pageSize} onClick={() => setTracksPage(value => value + 1)}>Další skladby</button></div>
        <p>Hledá se v celé knihovně. Při souběžných změnách se skladby mezi stránkami mohou přesunout.</p>
      </div>
    </section>
    <p className="footer-note">Vysílání se připravuje. Schválení je redakční rozhodnutí, nikoli ověření práv.</p>
  </>
}

function TrackRow({ track, busy, decide, addToPlaylist }: { track: Track; busy: boolean; decide: (value: Track['status']) => void; addToPlaylist: () => void }) {
  const [history, setHistory] = useState<TrackDecision[] | null>(null)
  const [historyError, setHistoryError] = useState('')
  const [audioError, setAudioError] = useState(false)
  const [page, setPage] = useState(0)
  const [historyBusy, setHistoryBusy] = useState(false)
  const historyRequest = useRef(0)
  const pageSize = 20
  const difference = durationDifference(track.duration_seconds, track.requested_duration_seconds)
  const clippedSteps = track.vst3_chain?.filter(step => step.clipped_samples > 0) ?? []
  const clippedLast = !track.vst3_chain && (track.vst3_derivation?.clipped_samples ?? 0) > 0
  async function readHistory(nextPage: number) {
    const request = ++historyRequest.current
    setHistoryBusy(true); setHistoryError('')
    try {
      const response = await apiRequest(`/api/v1/tracks/${encodeURIComponent(track.id)}/decisions?limit=${pageSize + 1}&offset=${nextPage * pageSize}`)
      const data = await response.json() as TrackDecision[]
      if (!Array.isArray(data)) throw new Error('Historii nelze načíst.')
      if (request === historyRequest.current) { setHistory(data); setPage(nextPage) }
    } catch (err) { if (request === historyRequest.current) setHistoryError(err instanceof Error ? err.message : 'Historii nelze načíst.') }
    finally { if (request === historyRequest.current) setHistoryBusy(false) }
  }
  useEffect(() => { historyRequest.current++; setHistory(null); setHistoryBusy(false) }, [track.decision_sequence])
  return <li><div className="feed-row-title"><strong>{track.title}</strong><span className="tag">{trackLabels[track.status]}</span></div>
    {track.decision_origin === 'agent' && <p>Rozhodnutí přes agentní API.</p>}
    <p>Skutečná délka {durationLabel(track.duration_seconds)} s{typeof track.requested_duration_seconds === 'number' && Number.isFinite(track.requested_duration_seconds) && ` · požadováno ${durationLabel(track.requested_duration_seconds)} s`} · {track.vst3_derivation ? 'Upravená kopie VST3' : track.model} · {track.source_title}: {track.article_title}</p>
    {difference && <p>{difference}</p>}
    {(clippedSteps.length > 0 || clippedLast) && <p className="error-message">Při úpravě VST3 došlo k omezení příliš silného signálu{clippedSteps.length > 0 ? ` v ${clippedSteps.length} ${clippedSteps.length === 1 ? 'kroku' : 'krocích'}` : ''}. Skladba může být zkreslená; před schválením ji poslechněte a případně upravte úroveň efektu.</p>}
    {track.vst3_derivation && <details><summary>Původ upravené kopie</summary>{track.vst3_chain ? <><p>Pořadí zpracování od původní skladby:</p><ol>{track.vst3_chain.map((step, index) => <li key={step.artifact_id}>Krok {index + 1} · třída {step.class_id} · výsledek {step.artifact_id.slice(0, 8)} · vstup {step.source_artifact_id.slice(0, 8)} · oříznutých vzorků: {step.clipped_samples.toLocaleString('cs-CZ')}</li>)}</ol></> : <p role="alert">Úplný původ řetězce nelze ověřit.</p>}<p>Dozvuk navíc: {track.vst3_derivation.tail_seconds} s</p><p>Původní skladba: {track.vst3_derivation.source_artifact_id} · schválení č. {track.vst3_derivation.source_decision_sequence}</p><p>Třída efektu: {track.vst3_derivation.class_id} · otisk hostitele a efektu: {track.vst3_derivation.snapshot_signature}</p><p>Změněné normalizované hodnoty parametrů: {track.vst3_derivation.parameters.length ? track.vst3_derivation.parameters.map(item => `${item.id}: ${item.value}`).join(', ') : 'žádné'}. Identifikátory i převod na jednotky určuje efekt.</p><p>Vyrovnané zpoždění: {track.vst3_derivation.latency_samples} vzorků · oříznutých vzorků: {track.vst3_derivation.clipped_samples}. Jde o předem zpracovanou kopii.</p>{track.vst3_derivation.recovered && <p>Kopie byla po přerušení obnovena z místního záznamu; před schválením ověřte její zvuk a původ.</p>}</details>}
    {(!track.source_current || !track.lyric_current) && <p className="error-message">Původní skladba, zdroj nebo schválený text se od vytvoření změnily.</p>}
    {track.file_present ? <audio controls preload="none" onError={() => setAudioError(true)} onCanPlay={() => setAudioError(false)} aria-label={`Přehrát skladbu ${track.title}`} src={`/api/v1/tracks/${encodeURIComponent(track.id)}/audio`} /> : <p className="error-message">Zvukový soubor není dostupný.</p>}
    {audioError && <p className="error-message">Zvuk nelze přehrát nebo ověřit.</p>}
    <div className="article-actions">
      {track.file_present && <a className="subtle-button enabled-button" href={`/api/v1/tracks/${encodeURIComponent(track.id)}/download`} download={`newsrs-${track.id}.wav`} aria-label={`Stáhnout skladbu ${track.title} jako WAV`}>Stáhnout WAV</a>}
      {track.status === 'approved' && <button type="button" className="subtle-button enabled-button" disabled={busy || !track.file_present || !track.source_current || !track.lyric_current} aria-label={'Přidat skladbu ' + track.title + ' do playlistu'} onClick={addToPlaylist}>Přidat do playlistu</button>}
      {track.status !== 'approved' && <button type="button" className="subtle-button enabled-button" disabled={busy || !track.file_present || !track.source_current || !track.lyric_current} aria-label={`Schválit skladbu ${track.title}`} onClick={() => decide('approved')}>Schválit</button>}
      {track.status !== 'rejected' && <button type="button" className="subtle-button enabled-button" disabled={busy} aria-label={`Zamítnout skladbu ${track.title}`} onClick={() => decide('rejected')}>Zamítnout</button>}
      {track.status !== 'draft' && <button type="button" className="subtle-button enabled-button" disabled={busy} aria-label={`Vrátit skladbu ${track.title} mezi návrhy`} onClick={() => decide('draft')}>Vrátit mezi návrhy</button>}
      <button type="button" className="subtle-button enabled-button" disabled={historyBusy} aria-expanded={history !== null} onClick={() => history === null ? void readHistory(0) : setHistory(null)}>{history === null ? 'Historie rozhodnutí' : 'Skrýt historii'}</button>
    </div>
    {historyError && <p role="alert" className="error-message">{historyError}</p>}
    {history !== null && <div>{history.length === 0 ? <p>Zatím bez rozhodnutí.</p> : <ul>{history.slice(0, pageSize).map(item => <li key={item.sequence}>{trackLabels[item.decision]}{item.origin === 'agent' && ' · agentní API'} · {new Date(item.created_at).toLocaleString('cs-CZ')}</li>)}</ul>}
      <div className="article-pagination"><button type="button" className="subtle-button enabled-button" disabled={historyBusy || page === 0} onClick={() => void readHistory(page - 1)}>Novější rozhodnutí</button><span>Strana {page + 1}</span><button type="button" className="subtle-button enabled-button" disabled={historyBusy || history.length <= pageSize} onClick={() => void readHistory(page + 1)}>Starší rozhodnutí</button></div></div>}
  </li>
}
