import { SectionJump } from './SectionJump'
import { compatibleMusicDuration, FULL_TEXT_DURATION, MusicDurationField, musicDurationLabel } from './MusicDurationField'
import { MusicFormatField, type MusicFormat } from './MusicFormatField'
import { TrackDetails } from './TrackDetails'
import { CatalogDeleteButton } from './CatalogDeleteButton'
import { MusicStyles, type MusicStyle } from './MusicStyles'
import type { PreparedSet } from './CreationSets'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { AudioLines, FileText, ListMusic, Music2, Play, MoreHorizontal, Pause, Search } from 'lucide-react'
import { apiRequest } from './api'
import { OrphanResults } from './OrphanResults'
import { Vst3Scan } from './Vst3Scan'
import { Vst3Recovery } from './Vst3Recovery'
import { Vst3Snapshots } from './Vst3Snapshots'
import { AgentVst3SnapshotDeletePanel } from './AgentVst3SnapshotDeletePanel'
import { AgentVst3LiveCheckPanel } from './AgentVst3LiveCheckPanel'
import type { MusicHandoff } from './musicHandoff'
import { musicProgressLabel, type MusicProgressStage } from './musicProgress'
import { musicModelLabel } from './musicModels'
import { musicSubmissionUncertain, submitMusicJob } from './musicJobSubmission'
import { SetImportOrigin } from './SetImportOrigin'
import { matchesTrackDecision, type PendingTrackDecision } from './trackDecisionReceipt'
import { isPlaylist } from './playlistValidation'
import { PlaylistMutationError, isPlaylistWriteInProgress, readPlaylistReview, writePlaylistChange } from './playlistMutation'
import { LoadingPlaceholder } from './LoadingPlaceholder'

type LyricSource = { title: string; feed_title: string }
type Lyric = { id: string; current: { id: string; title: string; status: 'draft' | 'approved'; body?: string; sequence?: number }; source?: LyricSource; sources?: LyricSource[]; sources_current: boolean }
type WorkerStatus = { state: 'recent' | 'stale' | 'offline' | 'unknown'; phase: 'waiting' | 'working' | 'error' | null; age_seconds: number | null }
type Runtime = { flac_available?: boolean; detected: boolean; generation_available?: boolean; running_in_flatpak?: boolean; variants: { model: string; variant: string; detected: boolean }[]; engine_location: 'newsrs' | 'local_studio' | null; model: string; message: string; source: 'local_studio' | 'managed' | null; license_acknowledged: boolean; worker_mode: 'local' | 'external'; external_worker: WorkerStatus | null; acestep?: { model: string; detected: boolean; license_acknowledged: boolean; model_url: string; license_url: string } }
type Job = { audio_format?: MusicFormat; id: string; lyric_revision_id: string; title: string; engine: string; status: 'queued' | 'running' | 'cancel_requested' | 'interrupted' | 'failed' | 'cancelled' | 'succeeded'; model: string; duration_seconds: number; actual_duration_seconds?: number | null; steps: number; prevent_early_end?: boolean; progress: number | null; progress_stage?: MusicProgressStage | null; failure_code: string | null; result_id: string | null; retry_of_job_id: string | null; retry_job_id: string | null; queue_origin?: 'agent' | 'unknown' }
type TrackLinks = { onOpenLyric: (id: string) => void; onOpenModels: (model: string) => void; onOpenStyles: () => void }
type TrackFilter = '' | 'draft' | 'approved' | 'rejected' | 'deleted'
type Vst3Step = { artifact_id: string; source_artifact_id: string; source_decision_sequence: number; class_id: string; snapshot_signature: string; parameters: { id: number; value: number }[]; tail_seconds: number; latency_samples: number; clipped_samples: number }
type Track = { audio_format?: MusicFormat; id: string; title: string; model: string; status: 'draft' | 'approved' | 'rejected'; decision_sequence: number; decision_origin?: 'agent' | 'unknown'; duration_seconds: number; requested_duration_seconds?: number | null; source_title: string; article_title: string; file_present: boolean; purge_pending?: boolean; source_current: boolean; lyric_current: boolean; vst3_chain?: Vst3Step[] | null; vst3_derivation?: { source_artifact_id: string; source_decision_sequence: number; class_id: string; latency_samples: number; clipped_samples: number; tail_seconds: number; snapshot_signature: string; parameters: { id: number; value: number }[]; recovered: boolean } | null }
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

function JobPhaseAnnouncements({ jobs }: { jobs: Job[] }) {
  const target = useRef<HTMLDivElement>(null)
  const previous = useRef(new Map<string, { status: Job['status']; stage: MusicProgressStage | null | undefined }>())
  // Numerical progress updates must not re-trigger or cancel a phase announcement.
  const phaseKey = JSON.stringify(jobs.map(job => [job.id, job.title, job.status, job.progress_stage]))
  useEffect(() => {
    const before = previous.current
    const next = new Map(jobs.map(job => [job.id, { status: job.status, stage: job.progress_stage }]))
    previous.current = next
    const region = target.current
    if (!region) return
    region.textContent = ''
    if (document.hidden) return
    const messages = jobs.flatMap(job => {
      const old = before.get(job.id)
      if (!old || (old.status === job.status && old.stage === job.progress_stage)) return []
      const phase = job.status === 'running' && job.progress_stage === 'nar_steps'
        ? 'Výpočet zvuku'
        : job.status === 'running' && job.progress_stage
          ? musicProgressLabel(job.progress_stage, null)
          : jobLabels[job.status]
      return [`${job.title}: ${phase}`]
    })
    if (!messages.length) return
    const announce = window.setTimeout(() => { region.textContent = messages.join('. ') }, 100)
    const clear = window.setTimeout(() => { region.textContent = '' }, 2000)
    return () => { window.clearTimeout(announce); window.clearTimeout(clear) }
  }, [phaseKey])
  return <div ref={target} className="sr-only" role="log" aria-live="polite" aria-atomic="true" />
}

function JobInput({ job, position }: { job: Job; position: number }) {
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
  return <div className="article-history"><button className="subtle-button enabled-button" type="button" aria-expanded={open} aria-label={`${open ? 'Skrýt' : 'Zobrazit'} zadání ${position}. úlohy ${job.title}`} onClick={() => setOpen(!open)}><FileText size={17} aria-hidden /><span className="job-input-label">{open ? 'Skrýt zadání úlohy' : 'Zobrazit zadání úlohy'}</span></button>
    {open && (error ? <p role="alert" className="error-message">{error}</p> : !input ? <p role="status">Načítání zadání…</p> : <div>
      <p>Uložené zadání · model {input.model} · délka {musicDurationLabel(input.duration_seconds)} · {input.steps} kroků · seed {input.seed}{input.prevent_early_end && ' · potlačení předčasného ukončení'}.</p>
      <p>Styl: {input.style || 'nezadán'}</p>
      {input.style_revision_id && <p>Původní verze knihovního stylu: {input.style_revision_id}. Zadání pro úlohu mohlo být upraveno.</p>}
      {input.creation_set_revision_id && <p>Výchozí verze sady: {input.creation_set_revision_id}. Parametry mohly být pro úlohu upraveny.</p>}
      {input.creation_set_revision_id && <SetImportOrigin key={input.creation_set_revision_id} revisionId={input.creation_set_revision_id} />}
      <p>Text při zařazení: <strong>{input.lyric_title}</strong></p><p className="prompt-instruction">{input.lyric_body}</p>
      {(!input.lyric_current || !input.sources_current) && <p className="revision-warning">Při poslední kontrole původní text nebo některý zdroj nebyl aktuálně schválený. Opakování vyžaduje platný původní text a zdroje.</p>}
      <p>Aktuálnost platí k okamžiku načtení; před zařazením opakování se znovu ověřuje.</p>
    </div>)}
    {open && <button className="subtle-button enabled-button" type="button" aria-label={`Znovu ověřit zadání ${position}. úlohy ${job.title}`} onClick={() => setRevision(value => value + 1)}>Znovu ověřit zadání</button>}
  </div>
}

function JobResult({ job, position, busy, decisionVersion, decide, addToPlaylist }: { job: Job; position: number; busy: boolean; decisionVersion: number; decide: (track: Track, decision: Track['status']) => Promise<void>; addToPlaylist: (track: Track) => Promise<void> }) {
  const [track, setTrack] = useState<Track | null>(null)
  const [error, setError] = useState('')
  const [audioError, setAudioError] = useState(false)
  const [version, setVersion] = useState(0)
  useEffect(() => {
    if (!job.result_id) return
    const controller = new AbortController()
    setTrack(null); setError('')
    apiRequest(`/api/v1/tracks?artifact_id=${encodeURIComponent(job.result_id)}&limit=1`, { cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]) })
      .then(response => response.json()).then((value: unknown) => {
        if (!Array.isArray(value) || value.length !== 1 || value[0]?.id !== job.result_id || !['draft', 'approved', 'rejected'].includes(value[0]?.status) || !Number.isSafeInteger(value[0]?.decision_sequence) || !['file_present', 'source_current', 'lyric_current'].every(key => typeof value[0]?.[key] === 'boolean')) throw new Error('Stav výsledné skladby nelze ověřit.')
        if (!controller.signal.aborted) setTrack(value[0] as Track)
      }).catch(() => { if (!controller.signal.aborted) setError('Výslednou skladbu nelze načíst. Zkuste obnovit její stav.') })
    return () => controller.abort()
  }, [job.result_id, version, decisionVersion])
  const ready = track && track.file_present && track.source_current && track.lyric_current
  return <div className="job-result" aria-label={`Výsledek ${position}. úlohy ${job.title}`}>
    {error && <p role="alert" className="error-message">{error} <button type="button" onClick={() => setVersion(v => v + 1)}>Obnovit stav skladby</button></p>}
    {!track && !error && <p role="status">Načítám výslednou skladbu…</p>}
    {track && <>
      {track.file_present ? <audio controls preload="none" aria-label={`Přehrát výsledek ${position}. úlohy ${job.title}`} src={`/api/v1/tracks/${encodeURIComponent(track.id)}/audio${track.audio_format === 'flac' ? '?native=true' : ''}`} onError={() => setAudioError(true)} onCanPlay={() => setAudioError(false)} /> : <p className="error-message">Zvukový soubor není dostupný.</p>}
      {audioError && <p role="alert" className="error-message">Zvuk nelze přehrát nebo ověřit.</p>}
      {!track.source_current || !track.lyric_current ? <p className="error-message">Zdroj nebo schválený text se od vytvoření skladby změnil.</p> : null}
      <div className="article-actions">{track.status === 'approved' ? <button type="button" className="subtle-button enabled-button" disabled={busy || !ready} onClick={() => void addToPlaylist(track)}>Přidat do playlistu</button> : <><span>Pro přidání do playlistu nejprve skladbu schvalte.</span><button type="button" className="subtle-button enabled-button" disabled={busy || !ready} onClick={() => void decide(track, 'approved')}>Schválit skladbu</button></>}</div>
    </>}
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

export type MusicDraft = {
  selection: MusicHandoff | null
  model: string
  style: string
  styleOrigin: MusicStyle | null
  usedSet: PreparedSet | null
  duration: string
  steps: string
  seed: string
  preventEarlyEnd: boolean
  formatChoice: MusicFormat | null
  baseline: string
  dirty: boolean
}

export function MusicPanel({ trackLinks, libraryOnly = false, handoff = null, initialModel, initialQueueFilter = '', initialDraft, onDraftChange, onDirtyChange,
  preparedSet, onClearSet, onOpenPlaylist, pendingTrackDecision, setPendingTrackDecision }: {
    trackLinks: TrackLinks
    libraryOnly?: boolean
    handoff?: MusicHandoff | null
    initialModel?: string
    initialQueueFilter?: 'attention' | 'queued' | 'running' | 'cancel_requested' | ''
    initialDraft: MusicDraft | null
    onDraftChange: (draft: MusicDraft) => void
    onDirtyChange: (dirty: boolean) => void
    preparedSet: PreparedSet | null
    onClearSet: () => void
    onOpenPlaylist: () => void
    pendingTrackDecision: PendingTrackDecision | 'legacy' | null
    setPendingTrackDecision: (value: PendingTrackDecision | null) => void
  }) {
  const [draftAtOpen] = useState(initialDraft)
  const selectedOnOpen = handoff && !handoff.intent ? handoff : draftAtOpen?.selection
  const startingModel = initialModel ?? draftAtOpen?.model ?? 'yue2-3b-q8_0'
  const [lyrics, setLyrics] = useState<Lyric[]>([])
  const [runtime, setRuntime] = useState<Runtime | null>(null)
  const [lastRuntime, setLastRuntime] = useState<Runtime | null>(null)
  const [jobs, setJobs] = useState<Job[]>([])
  const [tracks, setTracks] = useState<Track[]>([])
  const [selected, setSelected] = useState(
    draftAtOpen?.selection?.documentId === selectedOnOpen?.documentId ? selectedOnOpen?.documentId ?? '' : '')
  const [model, setModel] = useState(startingModel)
  const isAce = model === 'acestep-v15-turbo'
  const [aceSettings, setAceSettings] = useState<AceSettings | null>(null)
  const [aceSettingsVersion, setAceSettingsVersion] = useState(0)
  const [acePath, setAcePath] = useState('')
  const [aceSettingsError, setAceSettingsError] = useState('')
  const [style, setStyle] = useState(draftAtOpen?.style ?? 'Czech language, melodic pop, clear vocal')
  const [styleOrigin, setStyleOrigin] = useState<MusicStyle | null>(draftAtOpen?.styleOrigin ?? null)
  const [usedSet, setUsedSet] = useState<PreparedSet | null>(draftAtOpen?.usedSet ?? null)
  const [formatChoice, setFormatChoice] = useState<MusicFormat | null>(draftAtOpen?.formatChoice ?? null)
  const audioFormat = runtime?.flac_available ? formatChoice ?? 'flac' : 'wav'
  const [duration, setDuration] = useState(draftAtOpen?.duration ?? '45')
  const [preventEarlyEnd, setPreventEarlyEnd] = useState(startingModel !== 'acestep-v15-turbo' && (draftAtOpen?.preventEarlyEnd ?? false))
  const [aceConfirmed, setAceConfirmed] = useState(false)
  const [steps, setSteps] = useState(initialModel && initialModel !== draftAtOpen?.model ? (startingModel === 'acestep-v15-turbo' ? '8' : '32') : draftAtOpen?.steps ?? '32')
  const [seed, setSeed] = useState(draftAtOpen?.seed ?? '42')
  useEffect(() => {
    if (!preparedSet || preparedSet.set.id === draftAtOpen?.usedSet?.set.id) return
    const {set, style: base} = preparedSet
    setUsedSet(preparedSet); setStyle(base.instruction)
    setStyleOrigin({id:base.revision_id,style_id:base.id,name:base.name,sequence:base.sequence,instruction:base.instruction,description:base.description,created_at:base.created_at,enabled:base.enabled})
    setModel(set.model); setDuration(String(set.duration_seconds)); setSteps(String(set.steps)); setSeed(String(set.seed)); setPreventEarlyEnd(set.prevent_early_end)
  }, [preparedSet, draftAtOpen])
  const [busy, setBusy] = useState(false)
  const [styleDirty, setStyleDirty] = useState(false)
  const formSignature = JSON.stringify([selected, model, style, styleOrigin?.id ?? null, usedSet?.set.id ?? null, duration, steps, seed, preventEarlyEnd, formatChoice])
  const [formBaseline, setFormBaseline] = useState(draftAtOpen?.baseline ?? formSignature)
  const formDirty = formSignature !== formBaseline
  const selectedRevision = lyrics.find(lyric => lyric.id === selected)?.current.id ??
    (selectedOnOpen?.documentId === selected ? selectedOnOpen.revisionId : null)
  useEffect(() => {
    const selection = selected && selectedRevision ? { documentId: selected, revisionId: selectedRevision } : null
    onDraftChange({ selection, model, style, styleOrigin, usedSet, duration, steps, seed, preventEarlyEnd, formatChoice,
      baseline: formBaseline, dirty: formDirty })
  }, [selected, selectedRevision, model, style, styleOrigin, usedSet, duration, steps, seed, preventEarlyEnd, formatChoice, formBaseline, formDirty, onDraftChange])
  useEffect(() => { onDirtyChange(styleDirty || busy) }, [styleDirty, busy, onDirtyChange])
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
  const jobsCheckedAt = useRef<number | null>(null)
  const tracksCheckedAt = useRef<number | null>(null)
  const [submitting,setSubmitting]=useState(false)
  const submitController=useRef<AbortController|null>(null)
  const [retryNotice, setRetryNotice] = useState('')
  const [retryError, setRetryError] = useState('')
  const [initialPlaylistReview] = useState(readPlaylistReview)
  const [playlistFeedbackArea, setPlaylistFeedbackArea] = useState<'jobs' | 'library'>(
    initialPlaylistReview && initialPlaylistReview !== 'invalid' ? initialPlaylistReview.origin ?? 'library' : 'library')
  const [playlistNotice, setPlaylistNotice] = useState('')
  const [playlistError, setPlaylistError] = useState(initialPlaylistReview ? 'Výsledek předchozí změny vyžaduje kontrolu v Playlistu.' : '')
  const [playlistNeedsReview, setPlaylistNeedsReview] = useState(!!initialPlaylistReview)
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
  const [lastNextJob, setLastNextJob] = useState<Job | null>(null)
  const [lastNextKnown, setLastNextKnown] = useState(false)
  const [tracksPage, setTracksPage] = useState(0)
  const [onlyHandoff, setOnlyHandoff] = useState(Boolean(handoff))
  const [trackQueryInput, setTrackQueryInput] = useState('')
  const [trackStatusInput, setTrackStatusInput] = useState<TrackFilter>('')
  const [trackQuery, setTrackQuery] = useState('')
  const [trackStatus, setTrackStatus] = useState<TrackFilter>('')
  const [trackSearchVersion, setTrackSearchVersion] = useState(0)
  const [trackLoadError, setTrackLoadError] = useState('')
  const [trackDecisionError, setTrackDecisionError] = useState(pendingTrackDecision ? 'Výsledek předchozího rozhodnutí zatím není ověřený.' : '')
  const [trackDecisionNotice, setTrackDecisionNotice] = useState('')
  const [trackDecisionArea, setTrackDecisionArea] = useState(pendingTrackDecision && pendingTrackDecision !== 'legacy' ? pendingTrackDecision.area : 'library')
  const [missingTrackReceipt, setMissingTrackReceipt] = useState(false)
  const [trackDecisionVersion, setTrackDecisionVersion] = useState(0)
  const [lyricsPage, setLyricsPage] = useState(0)
  const [lyricsQueryInput, setLyricsQueryInput] = useState('')
  const [lyricsQuery, setLyricsQuery] = useState('')
  const [hasMoreLyrics, setHasMoreLyrics] = useState(false)
  const inFlight = useRef(false)
  const loadSequence = useRef(0)
  const handoffApplied = useRef(false)
  const handoffDismissed = useRef(false)
  const pinnedLyric = useRef<MusicHandoff | null>(null)
  const manualLyric = useRef<MusicHandoff | null>(null)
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
      const requestedHandoff = handoffDismissed.current ? manualLyric.current : selectedOnOpen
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
      if (trackStatus === 'deleted') libraryParams.set('deleted', 'true')
      else if (trackStatus) libraryParams.set('status', trackStatus)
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
        setTracks(library.value as Track[]); tracksCheckedAt.current = Date.now(); setTrackLoadError('')
      } else {
        setTrackLoadError(tracksCheckedAt.current === null
          ? 'Knihovnu nyní nelze ověřit.'
          : `Knihovnu nyní nelze ověřit. Zobrazeny jsou poslední načtené položky, které mohou odpovídat jinému výběru. Poslední úspěšná aktualizace ${new Date(tracksCheckedAt.current).toLocaleTimeString('cs-CZ')}.`)
      }
      if (queue.status === 'fulfilled' && isJobPage(queue.value) && queue.value.every(job =>
        !jobStatus || (jobStatus==='attention' ? job.status==='failed' || job.status==='interrupted' : job.status===jobStatus))) {
        const nextJobs = queue.value
        setJobs(current => JSON.stringify(current) === JSON.stringify(nextJobs) ? current : nextJobs)
        jobsCheckedAt.current = Date.now(); setJobsLoadError('')
      } else {
        const lastCheck = jobsCheckedAt.current === null ? '' : ` Poslední úspěšná aktualizace ${new Date(jobsCheckedAt.current).toLocaleTimeString('cs-CZ')}.`
        setJobsLoadError(jobsCheckedAt.current === null ? 'Frontu úloh nelze ověřit.' : `Frontu úloh nelze ověřit. Zobrazeny jsou poslední známé položky.${lastCheck}`)
      }
      if (core.status === 'rejected') throw core.reason
      const [texts, engine, preferred, next] = core.value
      if (!Array.isArray(texts) || !engine || typeof engine !== 'object') throw new Error('Odpověď serveru není platná.')
      if (engine.worker_mode === 'external' && performance.now() - requestedAt > 15000) engine.external_worker = { state: 'unknown', phase: null, age_seconds: null }
      const selectionUnchanged = requestedHandoff === (handoffDismissed.current ? manualLyric.current : selectedOnOpen)
      const checked = requestedHandoff && selectionUnchanged && preferred
        && preferred.id === requestedHandoff.documentId && preferred.current?.id === requestedHandoff.revisionId
        && preferred.current.status === 'approved' && preferred.sources_current === true ? preferred : null
      let preselect = false
      let invalidated = false
      if (requestedHandoff && selectionUnchanged) {
        if (!handoffApplied.current) {
          handoffApplied.current = true
          if (checked) { pinnedLyric.current = requestedHandoff; preselect = true; setHandoffStatus('ready') }
          else { invalidated = true; setHandoffStatus('changed') }
        } else if (pinnedLyric.current) {
          if (checked) {
            if (!handoffDismissed.current) setHandoffStatus('ready')
          } else {
            pinnedLyric.current = null
            if (handoffDismissed.current) manualLyric.current = null
            invalidated = true
            setHandoffStatus('changed')
          }
        }
      }
      const page = texts.slice(0, 100)
      const visible = checked && pinnedLyric.current ? [checked, ...page.filter(item => item.id !== checked.id)] : page
      const nextCurrent = next.ok && performance.now() - requestedAt <= 15000
      setNextJob(nextCurrent ? next.job : null); setNextUnknown(!nextCurrent)
      if (nextCurrent) { setLastNextJob(next.job); setLastNextKnown(true) }
      setLyrics(visible); setHasMoreLyrics(texts.length > 100); setRuntime(engine); setLastRuntime(engine); setMonitorError('')
      setSelected(value => preselect && requestedHandoff ? requestedHandoff.documentId
        : invalidated && value === requestedHandoff?.documentId ? ''
        : visible.some(item => item.id === value && item.current.status === 'approved' && item.sources_current) ? value : '')
      if (!quiet) setError('')
    } catch { if (!signal?.aborted && sequence === loadSequence.current) { setRuntime(null); setNextJob(null); setNextUnknown(true); setMonitorError('Aktuální stav generování se nepodařilo načíst.'); if (selectedOnOpen && !handoffDismissed.current) setHandoffStatus('unavailable') } }
    finally { if (!signal?.aborted && sequence === loadSequence.current) setLoading(false) }
  }, [jobsPage, tracksPage, lyricsPage, lyricsQuery, handoff, selectedOnOpen, jobStatus, onlyHandoffJobs, trackQuery, trackStatus, trackSearchVersion, onlyHandoff])

  useEffect(() => {
    if (handoff?.intent === 'browse') document.getElementById('track-library')?.focus()
    if (handoff?.intent === 'jobs') document.getElementById('music-jobs')?.focus()
  }, [handoff?.documentId, handoff?.revisionId, handoff?.intent])
  useEffect(()=>{if(initialQueueFilter)document.getElementById('music-jobs')?.focus()},[initialQueueFilter])

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    let running = false
    let recheck = false
    const poll = async (quiet = false) => {
      if (document.hidden) { window.clearTimeout(timer); timer = window.setTimeout(() => void poll(true), 5000); return }
      if (running) { recheck = true; return }
      running = true
      await load(controller.signal, quiet)
      running = false
      if (!controller.signal.aborted) {
        window.clearTimeout(timer)
        if (recheck && document.visibilityState === 'visible') { recheck = false; void poll(true) }
        else timer = window.setTimeout(() => void poll(true), 5000)
      }
    }
    void poll()
    const visible = () => {
      if (document.visibilityState === 'visible') { setRuntime(null); window.clearTimeout(timer); void poll(true) }
    }
    document.addEventListener('visibilitychange', visible)
    return () => { controller.abort(); window.clearTimeout(timer); document.removeEventListener('visibilitychange', visible) }
  }, [load])

  function chooseLyric(value: string) {
    handoffDismissed.current = true
    const lyric = lyrics.find(item => item.id === value)
    manualLyric.current = lyric ? { documentId: lyric.id, revisionId: lyric.current.id } : null
    pinnedLyric.current = manualLyric.current
    handoffApplied.current = true
    setHandoffStatus('none')
    setSelected(value)
  }

  function searchLyrics(value: string) {
    if (busy || loading) return
    chooseLyric(''); setLyricsPage(0); setLyricsQueryInput(value); setLyricsQuery(value.trim())
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (inFlight.current || pendingRequest || invalidPending || !runtime || runtime.generation_available === false) return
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
        duration_seconds: Number(duration), steps: Number(steps), seed: Number(seed), model, prevent_early_end: preventEarlyEnd, audio_format: audioFormat,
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

  async function action(jobId?: string) {
    if (inFlight.current) return
    inFlight.current = true; setBusy(true); setQueueError(''); setQueueNotice('')
    const path = jobId === undefined ? '/api/v1/music/worker/start' : `/api/v1/music/jobs/${encodeURIComponent(jobId)}/cancel`
    try {
      const signal = AbortSignal.timeout(10000)
      const response = await apiRequest(path, { method: 'POST', signal })
      const result: unknown = await response.json().catch(() => { throw new TypeError('Neznámý výsledek.') })
      signal.throwIfAborted()
      if (jobId === undefined) {
        if (!result || typeof result !== 'object' || !('started' in result) || typeof result.started !== 'boolean') throw new TypeError('Neznámý výsledek.')
        setQueueNotice(result.started ? 'Požádali jste o spuštění pracovního procesu. Stav úlohy ověřte ve frontě.' : 'Při kontrole už nebyla nalezena žádná čekající úloha.')
      } else {
        const jobs: unknown = [result]
        if (!isJobPage(jobs) || jobs[0].id !== jobId) throw new TypeError('Neznámý výsledek.')
        const status = jobs[0].status
        setQueueNotice(status === 'cancel_requested' ? 'Požadavek na zastavení byl přijat. Čekejte na potvrzení ukončení.' : status === 'cancelled' ? 'Úloha je zrušena.' : 'Stav úlohy se změnil. Ověřte jej ve frontě.')
      }
      await load(undefined, true)
    } catch (err) {
      setQueueError(err instanceof TypeError || (err instanceof DOMException && err.name === 'TimeoutError') ? 'Spojení nebo odpověď selhala. Požadavek mohl proběhnout; ověřte stav ve frontě.' : err instanceof Error ? `${err.message} Zkontrolujte stav ve frontě.` : 'Akci nelze dokončit; zkontrolujte stav ve frontě.')
      await load(undefined, true)
    } finally { inFlight.current = false; setBusy(false) }
  }

  async function cancelJobWithFocus(job: Job, button: HTMLButtonElement) {
    if (busy || loading || jobsLoadError) return
    const wasFocused = document.activeElement === button
    const row = button.closest('li')
    await action(job.id)
    requestAnimationFrame(() => {
      if (wasFocused && !button.isConnected && document.activeElement === document.body) {
        const target = (row?.isConnected ? row.querySelector<HTMLButtonElement>('button') : null) ?? document.getElementById('music-jobs')
        if (target?.getClientRects().length) target.focus()
      }
    })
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

  async function addToPlaylist(track: Track, area: 'jobs' | 'library') {
    if (inFlight.current || track.status !== 'approved' || !track.file_present || !track.source_current || !track.lyric_current) return
    setPlaylistFeedbackArea(area)
    inFlight.current = true; setBusy(true); setPlaylistError(''); setPlaylistNotice('')
    setPlaylistNeedsReview(false)
    try {
      if (isPlaylistWriteInProgress() || readPlaylistReview() !== null) {
        throw new PlaylistMutationError('Výsledek předchozí změny vyžaduje kontrolu v Playlistu.', true)
      }
      const response = await apiRequest('/api/v1/playlist', { cache: 'no-store', signal: AbortSignal.timeout(10000) })
      const playlist: unknown = await response.json()
      if (!isPlaylist(playlist)) throw new Error('Playlist nelze ověřit.')
      if (playlist.entries.some(entry => entry.artifact_id === track.id)) {
        setPlaylistNotice('Skladba „' + track.title + '“ už v playlistu je.')
        return
      }
      await writePlaylistChange(playlist, '/api/v1/playlist/entries', 'POST', { artifact_id: track.id }, area)
      setPlaylistNotice('Skladba „' + track.title + '“ byla přidána do playlistu.')
    } catch (err) {
      setPlaylistNeedsReview(err instanceof PlaylistMutationError && err.needsReview)
      setPlaylistError(err instanceof Error && err.name === 'Error' ? err.message : 'Playlist se nepodařilo načíst.')
    } finally { inFlight.current = false; setBusy(false) }
  }

  function playlistFeedback(area: 'jobs' | 'library') {
    if (playlistFeedbackArea !== area || !(playlistNotice || playlistError || playlistNeedsReview)) return null
    return <div className={area === 'jobs' ? 'article-content' : undefined}>
      {playlistNotice && <p role="status">{playlistNotice}</p>}
      {playlistError && <p role="alert" className="error-message">{playlistError}</p>}
      {playlistNeedsReview && <button className="subtle-button enabled-button" type="button" onClick={onOpenPlaylist}>Ověřit v Playlistu</button>}
    </div>
  }

  async function removeTrack(track: Track, permanent = false) {
    if (inFlight.current || pendingTrackDecision || isPlaylistWriteInProgress()) return
    setPlaylistFeedbackArea('library')
    inFlight.current = true; setBusy(true); setPlaylistError(''); setPlaylistNotice(''); setPlaylistNeedsReview(false)
    try {
      if (readPlaylistReview() !== null) {
        setPlaylistNeedsReview(true)
        throw new Error('Výsledek předchozí změny vyžaduje kontrolu v Playlistu.')
      }
      const response = await apiRequest(`/api/v1/tracks/${encodeURIComponent(track.id)}`, {
        method: 'DELETE', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify({ expected_sequence: track.decision_sequence, permanent }),
      })
      if (response.status !== 204) throw new Error('Smazání se nepodařilo ověřit.')
      setTracks(previous => previous.filter(item => item.id !== track.id))
      setPlaylistNotice(permanent ? `Skladba „${track.title}“ byla trvale smazána včetně zvukového souboru.`
        : `Skladba „${track.title}“ byla smazána z knihovny.`)
      if (tracksPage > 0 && tracks.length === 1) setTracksPage(value => value - 1)
      else await load(undefined, true)
      requestAnimationFrame(() => document.getElementById('track-library')?.focus({ preventScroll: true }))
    } catch (reason) {
      setPlaylistError(reason instanceof TypeError || reason instanceof DOMException ? 'Výsledek smazání není známý. Obnovte knihovnu.'
        : reason instanceof Error ? reason.message : 'Skladbu se nepodařilo smazat.')
      if (permanent) await load(undefined, true)
    } finally { inFlight.current = false; setBusy(false) }
  }

  async function decide(track: Track, decision: Track['status'], area: PendingTrackDecision['area']) {
    if (inFlight.current || pendingTrackDecision) return
    inFlight.current = true; setBusy(true); setTrackDecisionError(''); setTrackDecisionNotice('')
    setTrackDecisionArea(area); setMissingTrackReceipt(false)
    let submitted = false
    try {
      const pending = { requestId: crypto.randomUUID(), artifactId: track.id, title: track.title,
        sequence: track.decision_sequence, decision, area }
      setPendingTrackDecision(pending)
      submitted = true
      const response = await apiRequest(`/api/v1/tracks/${encodeURIComponent(track.id)}/decisions`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-NewsRS-Request-ID': pending.requestId },
        body: JSON.stringify({ decision, expected_sequence: track.decision_sequence }),
        signal: AbortSignal.timeout(15000),
      })
      const result: unknown = await response.json()
      if (!matchesTrackDecision(result, pending)) throw new Error('Server nevrátil potvrzení tohoto rozhodnutí.')
      const playlistResult = (result as { playlist_result?: unknown }).playlist_result
      const extra = playlistResult === 'added' ? ' Skladba byla automaticky přidána do playlistu.'
        : playlistResult === 'full' ? ' Playlist je plný. Skladbu přidejte po uvolnění místa.'
        : playlistResult === 'already_present' ? ' Skladba už v playlistu je.'
        : playlistResult === 'already_approved' ? ' Skladba již byla schválena. Automatické přidání se neopakovalo.'
        : playlistResult === 'disabled' || playlistResult === 'not_applicable' ? ''
        : ' Aktuální obsah ověřte v Playlistu.'
      setPendingTrackDecision(null)
      setTrackDecisionNotice(`Skladba „${track.title}“ je v historii označena jako ${trackLabels[decision].toLowerCase()}.` + extra)
      setTrackDecisionVersion(value => value + 1)
      await load(undefined, true)
    } catch (err) {
      setTrackDecisionError(submitted
        ? `${err instanceof Error && err.name === 'Error' ? err.message + ' ' : ''}Ověřte rozhodnutí v historii skladby.`
        : 'Pro ověření po obnovení stránky je potřeba úložiště relace. Rozhodnutí nebylo odesláno.')
    } finally { inFlight.current = false; setBusy(false) }
  }

  async function recoverTrackDecision(button: HTMLButtonElement, reviewCurrent = false) {
    if (inFlight.current || !pendingTrackDecision) return
    const pending = pendingTrackDecision
    const hadFocus = document.activeElement === button
    inFlight.current = true; setBusy(true); setTrackDecisionError('')
    try {
      const options = { cache: 'no-store' as const, signal: AbortSignal.timeout(10000) }
      if (pending === 'legacy') {
        await apiRequest('/api/v1/tracks?limit=1', options)
        setTrackDecisionNotice('Knihovna je dostupná. Historii skladby a playlist ověřte ručně.')
      } else {
        const response = await fetch(`/api/v1/tracks/${encodeURIComponent(pending.artifactId)}/decision-receipts/${encodeURIComponent(pending.requestId)}`, options)
        if (response.ok) {
          if (!matchesTrackDecision(await response.json(), pending)) throw new Error('Potvrzení neodpovídá odeslanému rozhodnutí.')
          setTrackDecisionNotice(`Historie potvrdila rozhodnutí o skladbě „${pending.title}“ jako ${trackLabels[pending.decision].toLowerCase()}. Aktuální obsah ověřte v Playlistu.`)
        } else if (response.status === 404) {
          if (!reviewCurrent) {
            setMissingTrackReceipt(true)
            setTrackDecisionError('Historie zatím potvrzení neobsahuje. Vyhledání zopakujte nebo načtěte aktuální stav pro ruční kontrolu.')
            return
          }
          const current = await apiRequest(`/api/v1/tracks?artifact_id=${encodeURIComponent(pending.artifactId)}&limit=1`, options)
          const tracks: unknown = await current.json()
          if (!Array.isArray(tracks) || tracks.length !== 1 || tracks[0]?.id !== pending.artifactId ||
            !Number.isSafeInteger(tracks[0]?.decision_sequence)) throw new Error('Aktuální stav skladby nelze ověřit.')
          setTrackDecisionNotice('Aktuální stav skladby byl načten. Výsledek předchozího požadavku zůstává neověřený. Zkontrolujte historii a playlist.')
        } else {
          throw new Error('Historii rozhodnutí teď nelze načíst.')
        }
      }
      setPendingTrackDecision(null)
      setMissingTrackReceipt(false)
      setTrackDecisionVersion(value => value + 1)
      if (hadFocus && document.activeElement === button) button.closest('section')?.focus()
      await load()
    } catch (error) {
      setTrackDecisionError(error instanceof Error ? error.message : 'Rozhodnutí teď nelze ověřit.')
    } finally { inFlight.current = false; setBusy(false) }
  }

  function trackDecisionFeedback(area: PendingTrackDecision['area']) {
    if (trackDecisionArea !== area || !(trackDecisionNotice || trackDecisionError || pendingTrackDecision)) return null
    return <div className={area === 'jobs' ? 'article-content' : undefined}>
      {trackDecisionNotice && <p role="status">{trackDecisionNotice}</p>}
      {trackDecisionError && <p role="alert" className="error-message">{trackDecisionError}</p>}
      {pendingTrackDecision && <button type="button" className="subtle-button enabled-button" aria-disabled={busy || loading}
        onClick={event => { if (!busy && !loading) void recoverTrackDecision(event.currentTarget) }}>
        {pendingTrackDecision === 'legacy' ? 'Obnovit stav skladeb' : 'Ověřit rozhodnutí'}
      </button>}
      {missingTrackReceipt && <button type="button" className="subtle-button enabled-button" aria-disabled={busy || loading}
        onClick={event => { if (!busy && !loading) void recoverTrackDecision(event.currentTarget, true) }}>
        Načíst stav pro ruční kontrolu
      </button>}
    </div>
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
    jobsCheckedAt.current = null
    setJobs([]); setJobsLoadError(''); setLoading(true); setJobsPage(0)
  }

  const approved = lyrics.filter(item => item.current.status === 'approved' && item.sources_current)
  const selectedModel = isAce ? runtime?.acestep : runtime?.variants?.find(item => item.model === model)
  const lastSelectedModel = isAce ? lastRuntime?.acestep : lastRuntime?.variants?.find(item => item.model === model)
  const modelAcknowledged = isAce ? runtime?.acestep?.license_acknowledged : runtime?.license_acknowledged
  return <>
    {!libraryOnly && <div className="text-page-heading"><div className="page-heading"><h1>Generování</h1><p>Hudební návrhy ze schválených textů.</p></div><SectionJump /></div>}
    <div className="music-workspace">
      {!libraryOnly && <div className="music-configuration">
    <section className="panel"><div className="panel-heading"><div className="heading-icon"><Music2 size={20} aria-hidden /><h2>Studio generování hudby</h2></div><button className="subtle-button enabled-button" type="button" disabled={busy || loading} onClick={() => void load()}>Obnovit</button></div>
      <form className="feed-form" onSubmit={event => void create(event)}>
        {formDirty && <p role="status">Rozepsané zadání zůstane při přechodu mezi stránkami, dokud je toto okno otevřené.</p>}
        {handoffStatus === 'loading' && <p role="status">Ověřuji vybraný text…</p>}
        {handoffStatus === 'ready' && <p role="status">{handoff && !handoff.intent ? 'Schválený text byl předvyplněn.' : 'Původní schválený text rozepsaného zadání je stále aktuální.'} Před zařazením úlohy zkontrolujte nastavení a podmínky modelu. <a className="source-text-link" href="#track-library">Zobrazit související skladby</a></p>}
        {handoffStatus === 'changed' && <p role="alert" className="error-message">Text nebo jeho zdroj se změnil či není schválený. Zkontrolujte text a vyberte aktuální verzi znovu.</p>}
        {handoffStatus === 'unavailable' && <p role="alert" className="error-message">Vybraný text se nepodařilo ověřit. Zkuste znovu načíst stav.</p>}
        <div className="music-lyric-picker"><label htmlFor="music-lyric">Schválený text</label>
        <details className="music-lyric-search"><summary>Hledat a procházet texty{lyricsPage > 0 && ` · strana ${lyricsPage + 1}`}{lyricsQuery && ` · ${lyricsQuery}`}</summary>
        <label htmlFor="music-lyric-search">Hledat schválené texty podle názvu</label><input id="music-lyric-search" maxLength={200} value={lyricsQueryInput} onChange={event => setLyricsQueryInput(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); searchLyrics(lyricsQueryInput) } }} /><div className="article-pagination"><button type="button" disabled={busy || loading} onClick={() => searchLyrics(lyricsQueryInput)}>Hledat texty</button><button type="button" disabled={busy || loading || (!lyricsQuery && !lyricsQueryInput)} onClick={() => searchLyrics('')}>Zrušit hledání textů</button></div><p>{lyricsQuery ? <>Aktivní hledání: <strong>{lyricsQuery}</strong>. </> : null}Hledání rozlišuje diakritiku. Změna hledání zruší dosavadní výběr textu.</p>
        <div className="article-pagination"><button type="button" className="subtle-button enabled-button" disabled={busy || loading || lyricsPage === 0} onClick={() => { chooseLyric(''); setLyricsPage(value => value - 1) }}>Novější texty</button><span>Strana {lyricsPage + 1}</span><button type="button" className="subtle-button enabled-button" disabled={busy || loading || !hasMoreLyrics} onClick={() => { chooseLyric(''); setLyricsPage(value => value + 1) }}>Starší texty</button></div>
        </details><select id="music-lyric" required value={selected} onChange={event => chooseLyric(event.target.value)}><option value="">Vyberte text</option>{approved.map((item, index) => <option key={item.id} value={item.id}>{item.current.title} · {item.source?.feed_title || 'Zdroj není uveden'}: {item.source?.title || 'zpráva není uvedena'} · text {index + 1} na stránce</option>)}</select></div>
        {approved.filter(item => item.id === selected).map(item => <details key={item.current.id} className="music-lyric-preview"><summary>Zobrazit vybraný text</summary><p>{item.source ? <>Hlavní zdroj: {item.source.feed_title} · {item.source.title}. </> : 'Hlavní zdroj není k dispozici. '}{typeof item.current.sequence === 'number' && <>Znění textu: {item.current.sequence}. </>}Údaje odpovídají poslední kontrole; při zařazení se aktuálnost ověří znovu.</p>{item.sources && item.sources.length > 1 && <><p>Další zdroje:</p><ul>{item.sources.slice(1).map((source, index) => <li key={index}>{source.feed_title} · {source.title}</li>)}</ul></>}{typeof item.current.body === 'string' ? <p className="prompt-instruction">{item.current.body}</p> : <p>Znění textu není dostupné.</p>}</details>)}

        {!approved.length && <p>Na této stránce není schválený text s aktuálním zdrojem. Vyberte jinou stránku nebo schvalte návrh v části Texty.</p>}
        <label htmlFor="music-style">Hudební styl</label><input id="music-style" maxLength={500} value={style} onChange={event => setStyle(event.target.value)} />
        {styleOrigin && <p>Výchozí styl: {styleOrigin.name} · verze {styleOrigin.sequence}. Text výše lze pro tuto úlohu změnit. <button type="button" onClick={() => setStyleOrigin(null)}>Odpojit původ stylu</button></p>}
        {usedSet && <p>Výchozí sada: {usedSet.set.name} · verze {usedSet.set.sequence}. Parametry lze pro tuto úlohu změnit. Při zařazení se ověří aktuálnost sady, jejího původního promptu a hudebního stylu i případného vybraného stylu. <button type="button" onClick={() => { setUsedSet(null); onClearSet() }}>Odpojit původ sady</button></p>}
        <div className="music-basic-parameters"><div>
        <MusicDurationField value={Number(duration)} model={model} onChange={value => {
          setDuration(String(value))
          if (value === FULL_TEXT_DURATION) setPreventEarlyEnd(false)
        }} />
        <p>Skutečná délka se může lišit.</p>
        </div><div>
        <label htmlFor="music-model">Varianta modelu</label><select id="music-model" value={model} onChange={event => { setModel(event.target.value); setAceConfirmed(false); if (event.target.value === 'acestep-v15-turbo') { setPreventEarlyEnd(false); setSteps('8') } }}>{runtime?.variants?.map(item => <option key={item.model} value={item.model}>{item.variant}{!item.detected ? ' · soubory nenalezeny' : ''}{item.model !== 'yue2-3b-q8_0' ? ' · experimentální' : ''}</option>)}{runtime?.acestep && <option value="acestep-v15-turbo">ACE-Step 1.5 Turbo · experimentální{!runtime.acestep.detected ? ' · prostředí nenalezeno' : ''}</option>}</select>
        {isAce ? <p>ACE-Step je experimentální místní cesta pro Linux a NVIDIA. Ověřena byla krátká úloha na RTX 3070; kvalita a funkčnost na jiném zařízení nejsou zaručeny.</p> : model !== 'yue2-3b-q8_0' ? <p>Q5_K_M a Q6_K prošly jednou krátkou zkouškou na Linuxu s RTX 3070; kvalita zpěvu a delší běh zatím ověřené nejsou. Varianta se uloží k úloze a při opakování se zachová.</p> : null}
        </div></div>
        <MusicFormatField value={audioFormat} flacAvailable={runtime?.flac_available === true} onChange={setFormatChoice} />
        <div className="music-model-status">
        {loading ? <p>Ověřuji dostupnost místní instalace…</p> : !runtime ? <p>Stav enginu není dostupný.</p> : selectedModel?.detected ? <p>Engine a model nalezeny{isAce ? ' v prostředí ACE-Step' : `; váhy ${runtime.source === 'managed' ? 'v NewsRS' : 'v Local Recording Studio'}`}. Při spuštění se soubory ověří. Prověřte původ a podmínky použití.</p> : <p>Engine nebo soubory vybrané varianty zatím nebyly nalezeny. {isAce ? 'Vyberte předem připravené místní prostředí ACE-Step.' : 'Zkontrolujte obrazovku Modely.'}</p>}
        {!runtime && lastRuntime && <p role="status">Poslední známý stav vybraného modelu: {lastSelectedModel ? (lastSelectedModel.detected ? 'soubory nalezeny' : 'soubory nenalezeny') : 'není známý'}. Aktuálnost nelze ověřit.</p>}
        {isAce && <div className="ace-settings"><p>Prostředí je nutné předem samostatně připravit; aplikace je zatím nestahuje. Při změně se ověří vyzkoušená revize a vybrané soubory modelu. Změna se uplatní na další čekající úlohy. Cesta se ukládá pouze v tomto počítači a není součástí zálohy.</p>
        {runtime?.worker_mode === 'external' && <p>Externí hudební dohled musí běžet v aktuální verzi a mít k tomuto prostředí přístup. Při ověření se mu neposílá text písně.</p>}
          {aceSettings?.source === 'environment' ? <p>Prostředí určuje nastavení při spuštění: {aceSettings.root}. Chcete-li jej změnit zde, nejprve odeberte proměnnou a aplikaci restartujte.</p> : <><label htmlFor="ace-path">Složka připraveného ACE-Step</label><input id="ace-path" value={acePath} disabled={busy || !aceSettings} onChange={event => setAcePath(event.target.value)} placeholder="Absolutní cesta ke složce" /><button type="button" className="subtle-button enabled-button" disabled={busy || !aceSettings || !acePath.trim()} onClick={() => void saveAceSettings(acePath.trim())}>Ověřit a použít prostředí ACE-Step</button>{aceSettings?.source === 'saved' && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void saveAceSettings(null)}>Odebrat nastavení ACE-Step</button>}</>}
          {aceSettingsError && <><p className="error-message" role="alert">{aceSettingsError}</p><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => setAceSettingsVersion(value => value + 1)}>Znovu načíst nastavení ACE-Step</button></>}</div>}
        {runtime && !modelAcknowledged && !isAce && <p>Před generováním potvrďte seznámení s podmínkami modelu v části Modely.</p>}
        {isAce && runtime?.acestep && !runtime.acestep.license_acknowledged && <div className="ace-ack"><p>Před použitím prostudujte <a className="model-terms-link" href={runtime.acestep.license_url} target="_blank" rel="noopener noreferrer">modelovou kartu ACE-Step</a>. Karta uvádí MIT; jednotlivé součásti, vstupy a zamýšlené použití je nutné posoudit samostatně.</p><label className="form-checkbox"><input type="checkbox" checked={aceConfirmed} onChange={event => setAceConfirmed(event.target.checked)} /> Seznámil(a) jsem se s uvedenou modelovou kartou.</label><button type="button" className="subtle-button enabled-button" disabled={busy || !aceConfirmed} onClick={() => void acknowledgeAce()}>Potvrdit modelovou kartu ACE-Step</button></div>}
        {runtime?.worker_mode === 'external' && <><p role="status">{workerStatus(runtime.external_worker)}</p>{runtime.running_in_flatpak === true && runtime.external_worker?.state !== 'recent' && <p>Pro Flatpak je potřeba samostatný hudební proces na tomto počítači. Pokud máte nainstalovaný doprovodný balíček NewsRS, otevřete v nabídce aplikací položku „NewsRS – hudební proces pro Flatpak“. Musí používat stejnou datovou složku jako běžící aplikace; najdete ji v Nastavení u zálohy a obnovy. Pokud stav procesu není známý, nejprve ověřte, zda už neběží.</p>}{runtime.external_worker?.state === 'recent' && typeof runtime.external_worker.age_seconds === 'number' && Number.isFinite(runtime.external_worker.age_seconds) && runtime.external_worker.age_seconds >= 0 && runtime.external_worker.age_seconds <= 15 && <p>Při poslední kontrole byla zpráva stará {runtime.external_worker.age_seconds} s.</p>}</>}
        {monitorError && <p role="alert" className="error-message">{monitorError}</p>}
        </div>
        <details className="music-advanced"><summary>Pokročilé nastavení</summary><p>Vybraná varianta modelu se uloží k úloze a při opakování se zachová.</p>
        {!isAce && <><label><input type="checkbox" checked={preventEarlyEnd} disabled={Number(duration) === FULL_TEXT_DURATION} onChange={event => setPreventEarlyEnd(event.target.checked)} /> Experimentálně potlačit předčasné ukončení</label><p>Model se pokusí tvořit až do požadované délky. Závěr může být nepřirozený nebo useknutý; výsledek je potřeba poslechnout. Délka ani úspěšné dokončení nejsou zaručeny. Volba se uloží k úloze a zachová při opakování. U Flatpaku je nutný aktuální samostatný hudební dohled; starší tuto úlohu nespustí.</p></>}
        <label htmlFor="music-steps">Počet kroků</label><input id="music-steps" onInvalid={event => event.currentTarget.closest('details')?.setAttribute('open', '')} type="number" min={1} max={64} step={1} required value={steps} onChange={event => setSteps(event.target.value)} />
        <label htmlFor="music-seed">Seed</label><input id="music-seed" onInvalid={event => event.currentTarget.closest('details')?.setAttribute('open', '')} type="number" min={0} max={2147483647} step={1} required value={seed} onChange={event => setSeed(event.target.value)} />
        </details>
        <p>Ověření a generování mohou trvat a zatížit grafickou kartu. Pracovní proces může dokončit zahájenou úlohu i po zavření aplikace.</p>
        {runtime?.generation_available === false && <p role="status">Generování hudby zatím není na tomto systému dostupné. Uložené skladby lze přesto prohlížet a přehrávat.</p>}
        {invalidPending&&<div role="alert"><p>Uložené sledování hudebního požadavku nelze přečíst. Dřívější úloha mohla být zařazena; další zařazení a opakování jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější požadavek mohl být zařazen. Odstranit nečitelný záznam a umožnit další zařazení?')){if(saveUnresolved(''))setInvalidPending(false);else setError('Nečitelný záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
        <button className="primary-button" type="submit" disabled={busy || loading || !!pendingRequest || invalidPending || runtime?.generation_available === false || !selected || !selectedModel?.detected || !modelAcknowledged || !compatibleMusicDuration(Number(duration), model)}>Zařadit generování</button>
        {submitting ? <div><p role="status">Ověřují se modelové soubory a zařazuje úloha. U velkých modelů může kontrola trvat několik minut.</p><button type="button" onClick={()=>submitController.current?.abort()}>Přestat čekat na odpověď</button><p>Přerušení čekání nezastaví server. Výsledek pak ověřte podle identifikátoru pokusu.</p></div> : busy && <p role="status">Probíhá ověření nebo ukládání…</p>}{notice && <p role="status">{notice}</p>}{error && <p className="error-message" role="alert">{error}</p>}
        {(pendingRequest || lastKey) && <div><p>Identifikátor posledního pokusu: {pendingRequest || lastKey}</p>{pendingRequest && <p role="status">Výsledek tohoto pokusu není ověřený. Další zařazení i opakování je pozastavené, aby nevznikla nechtěná kopie. Nenalezený požadavek může být stále zpracováván. {!pendingSaved&&'Sledování je dostupné pouze v tomto okně; před jeho zavřením si uložte identifikátor.'}</p>}<button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void checkLast()}>Zjistit stav posledního pokusu</button>{pendingRequest && <button type="button" disabled={busy} onClick={()=>{if(window.confirm('Původní požadavek může být stále zpracováván nebo už mohl proběhnout. Další zařazení může vytvořit duplicitní úlohu. Přesto ukončit sledování?')){if(clearPending())setNotice('Sledování neověřeného pokusu bylo ukončeno. Ověřte původní UUID ve frontě.');else setError('Uložené sledování nelze odstranit.')}}}>Ukončit sledování neověřeného pokusu</button>}</div>}
      </form>
    </section>
      </div>}
      <div className="music-results">
    {!libraryOnly && <section id="music-jobs" tabIndex={-1} className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><AudioLines size={20} aria-hidden /><h2>Fronta generování</h2></div><div className="music-job-filter"><label htmlFor="music-job-status">Stav úlohy</label><select id="music-job-status" value={jobStatus} disabled={busy || loading} onChange={event => { resetJobsPage(); setJobStatus(event.target.value as Job['status'] | 'attention' | '') }}><option value="">Všechny stavy</option><option value="attention">Selhané nebo přerušené za 24 hodin</option>{Object.entries(jobLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></div>{runtime?.worker_mode === 'local' && nextJob !== null && <button type="button" className="subtle-button enabled-button" disabled={busy || runtime.generation_available === false} onClick={() => void action()}>Spustit čekající úlohu</button>}</div>
      {runtime?.worker_mode === 'external' && nextJob && runtime.external_worker?.state === 'offline' && <p role="status" className="article-content">Při poslední kontrole externí dohled neběžel. Aby mohl zpracovat čekající úlohu, spusťte jej pro tuto datovou složku.</p>}
      {runtime?.worker_mode === 'external' && nextJob && (!runtime.external_worker || ['stale', 'unknown'].includes(runtime.external_worker.state)) && <p role="status" className="article-content">Stav externího dohledu nelze potvrdit. Ověřte, že je pro tuto datovou složku spuštěný; čekající úloha se zatím nemusí zpracovat.</p>}
      {runtime?.worker_mode === 'external' && nextJob && runtime.external_worker?.state === 'recent' && runtime.external_worker.phase === 'error' && <p role="status" className="article-content">Externí dohled při poslední kontrole hlásil problém. Zkontrolujte jej před očekávaným zpracováním čekající úlohy.</p>}
      {runtime?.generation_available !== false && runtime?.variants && nextJob && !(nextJob.model === 'acestep-v15-turbo' ? runtime.acestep?.detected : runtime.variants.some(item => item.model === nextJob.model && item.detected)) && <p role="status" className="article-content">Další podporovaná čekající úloha nemá v aktuálně vybraném zdroji dostupnou svoji variantu modelu. Připravte příslušné soubory nebo změňte zdroj v části Modely; úloha se sama nezmění na jinou variantu.</p>}
      {runtime?.worker_mode === 'external' && runtime.external_worker?.state === 'offline' && jobs.slice(0, pageSize).some(job => job.status === 'running' || job.status === 'cancel_requested') && <p role="status" className="article-content">Externí dohled teď neběží. U rozpracovaných úloh může předchozí stav zůstat zobrazený, než aplikace jejich stav ověří. Přerušenou úlohu sama znovu nespustí.</p>}
      {queueNotice && <p role="status" className="article-content">{queueNotice}</p>}{queueError && <p role="alert" className="article-content error-message">{queueError}</p>}
      {retryNotice && <p role="status" className="article-content">{retryNotice}</p>}{retryError && <p role="alert" className="article-content error-message">{retryError}</p>}
      {playlistFeedback('jobs')}{trackDecisionFeedback('jobs')}
      <div className="article-content">{nextUnknown ? <p role="status">Nejbližší čekající hudební úlohu nelze ověřit.{lastNextKnown && (lastNextJob ? ` Poslední známá: ${lastNextJob.title} · ${lastNextJob.model}.` : " Při poslední kontrole žádná nečekala.")}</p> : nextJob && <p>Další podporovaná čekající úloha při poslední kontrole: {nextJob.title} · {nextJob.model}. Pořadí se může změnit.</p>}
      {(onlyHandoffJobs || jobStatus) && <p>Údaj o další úloze a spuštění pracovníka se vztahují k celé frontě.{onlyHandoffJobs && ' Seznam níže zahrnuje všechna znění předaného textu.'}</p>}
      {handoff && <label><input type="checkbox" checked={onlyHandoffJobs} disabled={busy || loading} onChange={event => { resetJobsPage(); setOnlyHandoffJobs(event.target.checked) }} /> Jen úlohy z předaného textu</label>}</div>
      <div className="article-content"><JobPhaseAnnouncements jobs={jobs.slice(0, pageSize)} />{jobsLoadError && <p role="alert" className="error-message">{jobsLoadError}</p>}{loading && jobs.length > 0 && <p role="status">Aktualizuji seznam úloh; zobrazené údaje mohou být zastaralé.</p>}{loading && !jobs.length ? <LoadingPlaceholder label="Načítám frontu úloh…" /> : !jobs.length && jobsLoadError ? null : !jobs.length ? <p>Na této stránce nejsou žádné úlohy.</p> : <ul className="article-list">{jobs.slice(0, pageSize).map((job, index) => <li key={job.id} data-job-status={job.status}>
        <div className="feed-row-title">
          <div>
            <strong>{index + 1}. {job.title}</strong>
            {job.engine !== 'vst3' && <small className="generation-models">Model: {musicModelLabel(job.model)}</small>}
          </div>
          <span className="tag">{jobLabels[job.status]}{job.queue_origin === 'agent' && ' · agentní API'}</span>
        </div>
        <p tabIndex={job.status === 'running' || job.status === 'cancel_requested' ? 0 : undefined}>{job.engine === 'vst3' ? <>Předem upravená kopie VST3{typeof job.actual_duration_seconds === 'number' && ` · ${durationLabel(job.actual_duration_seconds)} s`}</> : <>Požadováno {musicDurationLabel(job.duration_seconds)}{typeof job.actual_duration_seconds === 'number' && Number.isFinite(job.actual_duration_seconds) && ` · Výsledná délka ${durationLabel(job.actual_duration_seconds)} s`} · {job.steps} kroků · {(job.audio_format ?? 'wav').toUpperCase()}{job.prevent_early_end && ' · potlačení předčasného ukončení'}{(job.status === 'running' || job.status === 'cancel_requested') && ` · ${musicProgressLabel(job.progress_stage, job.progress, job.steps)}`}</>}</p>
        {(job.status === 'running' || job.status === 'cancel_requested') && job.progress_stage === 'nar_steps' && job.progress !== null && job.progress >= 0 && job.progress <= 1 && <progress className="music-job-progress" value={job.progress} max={1} aria-hidden="true" />}
        {job.status === 'cancel_requested' && <p>Žádost o zrušení byla odeslána. Čeká se na potvrzení zastavení.</p>}
        {job.engine !== 'vst3' && <JobInput job={job} position={index + 1} />}{job.status === 'succeeded' && job.result_id && <JobResult job={job} position={index + 1} busy={busy || !!jobsLoadError || !!pendingTrackDecision} decisionVersion={trackDecisionVersion} decide={(track, decision) => decide(track, decision, 'jobs')} addToPlaylist={track => addToPlaylist(track, 'jobs')} />}{job.failure_code && <p className="error-message">{failures[job.failure_code] || 'Podrobnosti nejsou dostupné.'}</p>}{job.status === 'interrupted' && <p>Úloha se sama znovu nespustí.</p>}{(job.retry_of_job_id || job.retry_job_id) && <details><summary>Vazba mezi úlohami</summary><p>Tato úloha: {job.id}</p>{job.retry_of_job_id && <p>Opakuje úlohu: {job.retry_of_job_id}</p>}{job.retry_job_id && <p>Její opakování: {job.retry_job_id}</p>}</details>}{(job.status === 'interrupted' || job.status === 'failed') && !job.retry_job_id && <button type="button" className="subtle-button enabled-button" disabled={busy || loading || !!jobsLoadError || !!pendingRequest || invalidPending || !runtime || runtime.generation_available === false} aria-label={`Opakovat ${index + 1}. úlohu ${job.title}`} onClick={() => void retry(job)}>Opakovat úlohu</button>}{(job.status === 'queued' || job.status === 'running') && <button type="button" className="subtle-button enabled-button" aria-disabled={busy || loading || !!jobsLoadError} aria-label={`Zrušit ${index + 1}. úlohu ${job.title}`} onClick={event => void cancelJobWithFocus(job, event.currentTarget)}>Zrušit úlohu</button>}</li>)}</ul>}<div className="article-pagination"><button className="subtle-button enabled-button" type="button" disabled={busy || loading || !!jobsLoadError || jobsPage === 0} onClick={() => setJobsPage(value => value - 1)}>Předchozí úlohy</button><span>Strana {jobsPage + 1}</span><button className="subtle-button enabled-button" type="button" disabled={busy || loading || !!jobsLoadError || jobs.length <= pageSize} onClick={() => setJobsPage(value => value + 1)}>Další úlohy</button></div></div>
    </section>}
    <section id="track-library" tabIndex={-1} className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><ListMusic size={20} aria-hidden /><h2>Knihovna skladeb</h2></div></div>
      <div className="article-content">
        {handoff && <><label><input type="checkbox" checked={onlyHandoff} disabled={busy} onChange={event => filterHandoff(event.target.checked)} /> Jen skladby z předaného textu</label>{onlyHandoff && <p>Včetně skladeb ze starších znění a jejich upravených kopií. Aktuálnost se ověřuje u každé položky.</p>}</>}
        {libraryOnly ? <form className="library-filter" onSubmit={event => { event.preventDefault(); if (!busy && !loading) applyTrackSearch(trackQueryInput,trackStatusInput) }}>
          <input aria-label="Hledat skladby" placeholder="Hledat skladby…" value={trackQueryInput} maxLength={200} onChange={event => setTrackQueryInput(event.target.value)}/><button type="submit" aria-label="Hledat skladby" disabled={busy || loading}><Search size={16}/></button>
          {([['','Všechny'],['draft','Ke schválení'],['approved','Schválené'],['rejected','Zamítnuté'],['deleted','Smazané']] as const).map(([value,label]) => <button type="button" key={value} disabled={busy || loading} aria-pressed={trackStatus === value} onClick={() => { setTrackStatusInput(value); applyTrackSearch(trackQueryInput,value) }}>{label}</button>)}
        </form> : <form className="track-search" onSubmit={event => { event.preventDefault(); if (!busy && !loading) applyTrackSearch(trackQueryInput, trackStatusInput) }}>
          <div><label htmlFor="track-search">Název skladby, zprávy, zdroje nebo modelu</label>
            <input id="track-search" value={trackQueryInput} maxLength={200} readOnly={busy || loading} aria-disabled={busy || loading} onChange={event => setTrackQueryInput(event.target.value)} /></div>
          <div><label htmlFor="track-status">Stav skladby</label>
            <select id="track-status" value={trackStatusInput} aria-disabled={busy || loading} onChange={event => { if (!busy && !loading) setTrackStatusInput(event.target.value as TrackFilter) }}>
              <option value="">Všechny stavy</option><option value="draft">Návrhy</option><option value="approved">Schválené</option><option value="rejected">Zamítnuté</option>
            </select></div>
          <button type="submit" className="subtle-button enabled-button" aria-disabled={busy || loading}>Hledat skladby</button>{' '}
          <button type="button" className="subtle-button enabled-button" aria-disabled={busy || loading} onClick={() => { if (!busy && !loading) { setTrackQueryInput(''); setTrackStatusInput(''); setOnlyHandoff(false); applyTrackSearch('', '') } }}>Zrušit filtr</button>
        </form>}
        {libraryOnly && <div className="library-track-heading" aria-hidden="true"><span/><span>Název</span><span>Stav</span><span>Délka</span><span/></div>}
        {(trackQuery || trackStatus) && <p>Aktivní filtr: {trackQuery || 'všechny názvy'} · {trackStatus === 'deleted' ? 'smazané skladby' : trackStatus ? trackLabels[trackStatus] : 'všechny stavy'}.</p>}
        {playlistFeedback('library')}
        {trackDecisionFeedback('library')}
        {trackLoadError && <p role="alert" className="error-message">{trackLoadError}</p>}{loading && tracks.length > 0 && <p role="status">Aktualizuji knihovnu; zobrazené údaje mohou být zastaralé.</p>}{loading && !tracks.length ? <p role="status">Načítání…</p> : !tracks.length && trackLoadError ? null : !tracks.length ? <p>{onlyHandoff && handoff && !trackQuery && !trackStatus && tracksPage === 0 ? 'K tomuto textu zatím nejsou uložené žádné skladby.' : 'Na této stránce nejsou žádné odpovídající skladby.'}</p> : <ul className="article-list">{tracks.slice(0, pageSize).map((track, index) => <TrackRow archived={trackStatus === 'deleted'} onPurge={() => void removeTrack(track, true)} onDelete={() => void removeTrack(track)} trackLinks={trackLinks} compact={libraryOnly} key={track.id} position={index + 1} track={track} busy={busy || !!trackLoadError || loading || !!pendingTrackDecision} decide={decision => decide(track, decision, 'library')} addToPlaylist={() => void addToPlaylist(track, 'library')} />)}</ul>}
        <div className="article-pagination"><button className="subtle-button enabled-button" type="button" disabled={busy || loading || tracksPage === 0} onClick={() => setTracksPage(value => value - 1)}>Předchozí skladby</button><span>Strana {tracksPage + 1}</span><button className="subtle-button enabled-button" type="button" disabled={busy || loading || tracks.length <= pageSize} onClick={() => setTracksPage(value => value + 1)}>Další skladby</button></div>
        <p>Hledá se v celé knihovně. Při souběžných změnách se skladby mezi stránkami mohou přesunout.</p>
      </div>
    </section>
      </div>
    </div>
    {!libraryOnly && <><MusicStyles onDirtyChange={setStyleDirty} onUse={item => { setStyle(item.instruction); setStyleOrigin(item) }} />
    <OrphanResults />
    <Vst3Recovery onChanged={() => { if (tracksPage === 0) void load(undefined, true); else setTracksPage(0) }} />
    <Vst3Snapshots />
    <AgentVst3SnapshotDeletePanel />
    <AgentVst3LiveCheckPanel />
    <Vst3Scan tracks={tracks.slice(0, pageSize)} onSaved={() => { if (tracksPage === 0) void load(undefined, true); else setTracksPage(0) }} />
    <p className="footer-note">Vysílání se připravuje. Schválení je redakční rozhodnutí, nikoli ověření práv.</p></>}
  </>
}

function TrackRow({ archived, onPurge, onDelete, trackLinks, compact, track, position, busy, decide, addToPlaylist }: { archived: boolean; onPurge: () => void; trackLinks: TrackLinks; compact: boolean; track: Track; position: number; busy: boolean; decide: (value: Track['status']) => Promise<void>; addToPlaylist: () => void; onDelete: () => void }) {
  const [history, setHistory] = useState<TrackDecision[] | null>(null)
  const [historyError, setHistoryError] = useState('')
  const [audioError, setAudioError] = useState(false)
  const [page, setPage] = useState(0)
  const [historyBusy, setHistoryBusy] = useState(false)
  const historyRequest = useRef(0)
  const historyInFlight = useRef(false)
  const historyButton = useRef<HTMLButtonElement>(null)
  async function decideWithFocus(value: Track['status'], button: HTMLButtonElement) {
    if (busy) return
    const wasFocused = document.activeElement === button
    await decide(value)
    requestAnimationFrame(() => {
      if (wasFocused && !button.isConnected && document.activeElement === document.body) {
        const target = historyButton.current ?? document.getElementById('track-library')
        if (target?.getClientRects().length) target.focus()
      }
    })
  }
  const pageSize = 20
  const audioFormat = track.audio_format ?? 'wav'
  const formatLabel = audioFormat.toUpperCase()
  const difference = durationDifference(track.duration_seconds, track.requested_duration_seconds)
  const clippedSteps = track.vst3_chain?.filter(step => step.clipped_samples > 0) ?? []
  const clippedLast = !track.vst3_chain && (track.vst3_derivation?.clipped_samples ?? 0) > 0
  async function readHistory(nextPage: number) {
    if (historyInFlight.current) return
    historyInFlight.current = true
    const request = ++historyRequest.current
    setHistoryBusy(true); setHistoryError('')
    try {
      const response = await apiRequest(`/api/v1/tracks/${encodeURIComponent(track.id)}/decisions?limit=${pageSize + 1}&offset=${nextPage * pageSize}`)
      const data = await response.json() as TrackDecision[]
      if (!Array.isArray(data)) throw new Error('Historii nelze načíst.')
      if (request === historyRequest.current) { setHistory(data); setPage(nextPage) }
    } catch (err) { if (request === historyRequest.current) setHistoryError(err instanceof Error ? err.message : 'Historii nelze načíst.') }
    finally { historyInFlight.current = false; setHistoryBusy(false) }
  }
  useEffect(() => { historyRequest.current++; setHistory(null) }, [track.decision_sequence])
  const [expanded, setExpanded] = useState(false)
  const [playing, setPlaying] = useState(false)
  const audioRef = useRef<HTMLAudioElement>(null)
  const permanentDelete = <CatalogDeleteButton label="Trvale smazat" name={track.title}
    description="se smaže včetně zvukového souboru z disku. Starší zálohy mohou obsahovat kopii."
    disabled={busy} onConfirm={() => { audioRef.current?.pause(); onPurge() }} />
  if (archived) return <li className="archived-track-row">
    <div><strong>{track.title}</strong><small>{track.purge_pending ? 'Trvalé smazání čeká na dokončení' : 'Odebráno z knihovny'}</small></div>
    {permanentDelete}
  </li>
  return <li>{compact ? <div className="library-track">
    <button type="button" disabled={!track.file_present} aria-label={`${playing ? 'Pozastavit' : 'Přehrát'} ${track.title}`} onClick={() => { const audio = audioRef.current; if (!audio) return; if (audio.paused) void audio.play().catch(() => setAudioError(true)); else audio.pause() }}>{playing ? <Pause size={15}/> : <Play size={15}/>}</button>
    <button className="track-title-button" type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{track.title}</button><span className="tag" data-status={track.status}>{track.status === 'draft' ? 'Ke schválení' : trackLabels[track.status]}</span>
    <span>{Math.floor(track.duration_seconds / 60)}:{String(Math.floor(track.duration_seconds % 60)).padStart(2,'0')}</span>
    <button type="button" aria-label={`Možnosti skladby ${track.title}`} aria-expanded={expanded} onClick={() => setExpanded(!expanded)}><MoreHorizontal size={17}/></button>
  </div> : <div className="feed-row-title"><strong>{position}. {track.title}</strong><span className="tag">{trackLabels[track.status]}</span></div>}
  {compact && !expanded && (!track.file_present || !track.source_current || !track.lyric_current || clippedSteps.length > 0 || clippedLast) && <p className="error-message">Skladba vyžaduje kontrolu. Otevřete její možnosti.</p>}
  {audioError && <p role="alert" className="error-message">Zvuk nelze přehrát nebo ověřit.</p>}
  <div className={compact ? "track-expanded" : undefined} hidden={compact && !expanded}>
    {track.decision_origin === 'agent' && <p>Rozhodnutí přes agentní API.</p>}
    {compact && expanded && <TrackDetails id={track.id} duration={track.duration_seconds} requested={track.requested_duration_seconds} model={track.model} {...trackLinks} />}
    {!compact && <p>Skutečná délka {durationLabel(track.duration_seconds)} s{typeof track.requested_duration_seconds === 'number' && Number.isFinite(track.requested_duration_seconds) && ` · požadováno ${durationLabel(track.requested_duration_seconds)} s`} · {track.vst3_derivation ? 'Upravená kopie VST3' : track.model} · {track.source_title}: {track.article_title}</p>}
    {!compact && difference && <p>{difference}</p>}
    {(clippedSteps.length > 0 || clippedLast) && <p className="error-message">Při úpravě VST3 došlo k omezení příliš silného signálu{clippedSteps.length > 0 ? ` v ${clippedSteps.length} ${clippedSteps.length === 1 ? 'kroku' : 'krocích'}` : ''}. Skladba může být zkreslená; před schválením ji poslechněte a případně upravte úroveň efektu.</p>}
    {track.vst3_derivation && <details><summary>Původ upravené kopie</summary>{track.vst3_chain ? <><p>Pořadí zpracování od původní skladby:</p><ol>{track.vst3_chain.map((step, index) => <li key={step.artifact_id}>Krok {index + 1} · třída {step.class_id} · výsledek {step.artifact_id.slice(0, 8)} · vstup {step.source_artifact_id.slice(0, 8)} · oříznutých vzorků: {step.clipped_samples.toLocaleString('cs-CZ')}</li>)}</ol></> : <p role="alert">Úplný původ řetězce nelze ověřit.</p>}<p>Dozvuk navíc: {track.vst3_derivation.tail_seconds} s</p><p>Původní skladba: {track.vst3_derivation.source_artifact_id} · schválení č. {track.vst3_derivation.source_decision_sequence}</p><p>Třída efektu: {track.vst3_derivation.class_id} · otisk hostitele a efektu: {track.vst3_derivation.snapshot_signature}</p><p>Změněné normalizované hodnoty parametrů: {track.vst3_derivation.parameters.length ? track.vst3_derivation.parameters.map(item => `${item.id}: ${item.value}`).join(', ') : 'žádné'}. Identifikátory i převod na jednotky určuje efekt.</p><p>Vyrovnané zpoždění: {track.vst3_derivation.latency_samples} vzorků · oříznutých vzorků: {track.vst3_derivation.clipped_samples}. Jde o předem zpracovanou kopii.</p>{track.vst3_derivation.recovered && <p>Kopie byla po přerušení obnovena z místního záznamu; před schválením ověřte její zvuk a původ.</p>}</details>}
    {(!track.source_current || !track.lyric_current) && <p className="error-message">Původní skladba, zdroj nebo schválený text se od vytvoření změnily.</p>}
    {track.file_present ? <audio ref={audioRef} controls preload="none" onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)} onError={() => setAudioError(true)} onCanPlay={() => setAudioError(false)} aria-label={`Přehrát ${position}. skladbu ${track.title}`} src={`/api/v1/tracks/${encodeURIComponent(track.id)}/audio${audioFormat === 'flac' ? '?native=true' : ''}`} /> : <p className="error-message">Zvukový soubor není dostupný.</p>}
    <div className="article-actions">
      {track.file_present && <a className="subtle-button enabled-button" href={`/api/v1/tracks/${encodeURIComponent(track.id)}/download`} download={`newsrs-${track.id}.${audioFormat}`} aria-label={`Stáhnout ${position}. skladbu ${track.title} jako ${formatLabel}`}>Stáhnout {formatLabel}</a>}
      {track.status === 'approved' && <button type="button" className="subtle-button enabled-button" aria-disabled={busy || !track.file_present || !track.source_current || !track.lyric_current} aria-label={`Přidat ${position}. skladbu ${track.title} do playlistu`} onClick={() => { if (!busy && track.file_present && track.source_current && track.lyric_current) addToPlaylist() }}>Přidat do playlistu</button>}
      {track.status !== 'approved' && <button type="button" className="subtle-button enabled-button" aria-disabled={busy || !track.file_present || !track.source_current || !track.lyric_current} aria-label={`Schválit ${position}. skladbu ${track.title}`} onClick={event => { if (!busy && track.file_present && track.source_current && track.lyric_current) void decideWithFocus('approved', event.currentTarget) }}>Schválit</button>}
      {track.status !== 'rejected' && <button type="button" className="subtle-button enabled-button" aria-disabled={busy} aria-label={`Zamítnout ${position}. skladbu ${track.title}`} onClick={event => void decideWithFocus('rejected', event.currentTarget)}>Zamítnout</button>}
      {track.status !== 'draft' && <button type="button" className="subtle-button enabled-button" aria-disabled={busy} aria-label={`Vrátit ${position}. skladbu ${track.title} mezi návrhy`} onClick={event => void decideWithFocus('draft', event.currentTarget)}>Vrátit mezi návrhy</button>}
      {compact && <><CatalogDeleteButton label="Smazat skladbu" name={track.title} description="zmizí z knihovny i z playlistu. Trvalé smazání souboru je dostupné pod filtrem Smazané." disabled={busy} onConfirm={onDelete} />{permanentDelete}</>}
      <button ref={historyButton} type="button" className="subtle-button enabled-button" aria-disabled={historyBusy} aria-expanded={history !== null} aria-label={`${history === null ? 'Historie rozhodnutí' : 'Skrýt historii rozhodnutí'} ${position}. skladby ${track.title}`} onClick={() => { if (!historyBusy) history === null ? void readHistory(0) : setHistory(null) }}>{history === null ? 'Historie rozhodnutí' : 'Skrýt historii'}</button>
    </div>
    {historyError && <p role="alert" className="error-message">{historyError}</p>}
    {history !== null && <div>{history.length === 0 ? <p>Zatím bez rozhodnutí.</p> : <ul>{history.slice(0, pageSize).map(item => <li key={item.sequence}>{trackLabels[item.decision]}{item.origin === 'agent' && ' · agentní API'} · {new Date(item.created_at).toLocaleString('cs-CZ')}</li>)}</ul>}
      <div className="article-pagination"><button type="button" className="subtle-button enabled-button" aria-label={`Novější rozhodnutí ${position}. skladby ${track.title}`} aria-disabled={historyBusy || page === 0} onClick={() => { if (!historyBusy && page > 0) void readHistory(page - 1) }}>Novější rozhodnutí</button><span>Strana {page + 1}</span><button type="button" className="subtle-button enabled-button" aria-label={`Starší rozhodnutí ${position}. skladby ${track.title}`} aria-disabled={historyBusy || history.length <= pageSize} onClick={() => { if (!historyBusy && history.length > pageSize) void readHistory(page + 1) }}>Starší rozhodnutí</button></div></div>}
  </div></li>
}
