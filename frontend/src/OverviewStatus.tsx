import { useEffect, useState } from 'react'
import { ChevronRight, CircleAlert, FileText, ListMusic, Music2, Radio, Rss, Sparkles } from 'lucide-react'
import { apiRequest } from './api'

import { musicProgressLabel, type MusicProgressStage } from './musicProgress'

type ActiveJob = { id: string; title: string; status: 'running' | 'cancel_requested'; engine: string; model: string; progress: number | null; progress_stage?: MusicProgressStage | null; steps?: number; duration_seconds: number }
type MusicStatus = { active: ActiveJob[]; waiting: number }
type PlaylistEntry = { id: string; title: string; duration_seconds: number; approved: boolean; file_present: boolean; source_current: boolean; lyric_current: boolean }
type PlaylistPreview = { total: number; current_found: boolean; entries: PlaylistEntry[] }
type WorkflowStatus = { selected_articles: number; approved_lyrics: number; lyric_documents: number; track_records: number; playlist_entries: number }

function useStatus<T>(url: string, valid: (value: unknown) => value is T): { value: T | null; loading: boolean; error: boolean } {
  const [value, setValue] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  useEffect(() => {
    setValue(null); setLoading(true); setError(false)
    let controller: AbortController | null = null
    let serial = 0
    let ended = false
    async function poll() {
      if (document.hidden) return
      const request = ++serial
      controller?.abort(); controller = new AbortController()
      const current = controller
      const timeout = window.setTimeout(() => current.abort(), 4500)
      try {
        const response = await apiRequest(url, { signal: controller.signal, cache: 'no-store' })
        const data: unknown = await response.json()
        if (!valid(data)) throw new Error('Invalid response')
        if (!ended && request === serial) { setValue(data); setError(false) }
      } catch {
        if (!ended && request === serial) { setValue(null); setError(true) }
      } finally { window.clearTimeout(timeout); if (!ended && request === serial) setLoading(false) }
    }
    const onVisibility = () => {
      serial++
      controller?.abort()
      setValue(null); setLoading(true); setError(false)
      if (!document.hidden) void poll()
    }
    document.addEventListener('visibilitychange', onVisibility)
    void poll()
    const timer = window.setInterval(() => void poll(), 5000)
    return () => { ended = true; controller?.abort(); window.clearInterval(timer); document.removeEventListener('visibilitychange', onVisibility) }
  }, [url, valid])
  return { value, loading, error }
}

function isWorkflowStatus(value: unknown): value is WorkflowStatus {
  if (!value || typeof value !== 'object') return false
  const candidate = value as WorkflowStatus
  return [candidate.selected_articles, candidate.approved_lyrics, candidate.lyric_documents, candidate.track_records, candidate.playlist_entries]
    .every(count => Number.isSafeInteger(count) && count >= 0)
}

export function OverviewWorkflow({ open, obsActive }: { open: (index: number) => void; obsActive: boolean | null }) {
  const { value, loading, error } = useStatus<WorkflowStatus>('/api/v1/workflow/status', isWorkflowStatus)
  const status = (count: number | undefined, label: string) =>
    loading ? 'Načítání stavu…' : error || count === undefined ? 'Stav není dostupný' : `${label}: ${count}`
  // Counts describe independent collections, not a single article's path.
  // Existing drafts also prevent suggesting that the user start over.
  const recommendation = !loading && !error && value ? (() => {
    if (value.playlist_entries > 0) return { index: 3, text: 'Zkontrolujte položky playlistu a jejich zdroje před dalším použitím.' }
    if (value.track_records > 0) return { index: 2, text: 'Zkontrolujte uložené skladby a případně je schvalte před přidáním do playlistu.' }
    if (value.approved_lyrics > 0) return { index: 2, text: 'U schválených textů zkontrolujte zdroje a dostupnost hudebního modelu.' }
    if (value.lyric_documents > 0) return { index: 1, text: 'Zkontrolujte uložené texty a jejich zdroje.' }
    if (value.selected_articles > 0) return { index: 1, text: 'Máte vybrané zprávy a zatím žádné uložené texty.' }
    return { index: 0, text: 'Začněte výběrem zprávy.' }
  })() : null
  const stages = [
    { label: 'Zpráva', icon: Rss, description: status(value?.selected_articles, 'Vybraných zpráv'), action: 'Vybrat zprávy' },
    { label: 'Text', icon: FileText, description: status(value?.approved_lyrics, 'Schválených textů'), action: 'Spravovat texty' },
    { label: 'Píseň', icon: Music2, description: status(value?.track_records, 'Záznamů skladeb'), action: 'Spravovat hudbu' },
    { label: 'Playlist', icon: ListMusic, description: status(value?.playlist_entries, 'Položek playlistu'), action: 'Spravovat playlist' },
    { label: 'Stream', icon: Radio, description: obsActive === null ? 'Stav OBS není známý' : obsActive ? 'Při kontrole vysílalo' : 'Při kontrole nevysílalo', action: 'Navrhnout kvalitu' },
  ]
  return <section aria-labelledby="workflow-title">
    <div className="section-heading"><div><h2 id="workflow-title">Průběh tvorby</h2><p id="workflow-suggestion">{recommendation && <>Možný další krok: {recommendation.text} </>}Souhrnné počty nemusí patřit k jedné zprávě; platnost zdrojů a souborů se ověřuje zvlášť.</p></div></div>
    <div className="workflow">{stages.map(({ label, icon: StageIcon, description, action }, index) => <div className="stage-wrap" key={label}>
      <div className={`stage ${index === recommendation?.index ? 'stage-first' : ''}`}><div className="stage-title"><StageIcon size={21} aria-hidden /><h3>{label}</h3></div><p><span className="mini-dot" />{description}</p><button type="button" className="stage-action" aria-describedby={index === recommendation?.index ? 'workflow-suggestion' : undefined} onClick={() => open(index)}>{action}</button></div>
      {index < stages.length - 1 && <ChevronRight className="stage-arrow" size={18} aria-hidden />}
    </div>)}</div>
  </section>
}

function isMusicStatus(value: unknown): value is MusicStatus {
  if (!value || typeof value !== 'object') return false
  const candidate = value as MusicStatus
  return Array.isArray(candidate.active) && typeof candidate.waiting === 'number' && candidate.active.every(item =>
    item && typeof item.id === 'string' && typeof item.title === 'string' && typeof item.engine === 'string' &&
    typeof item.model === 'string' && (item.status === 'running' || item.status === 'cancel_requested') &&
    (item.progress === null || typeof item.progress === 'number'))
}

function isPlaylistPreview(value: unknown): value is PlaylistPreview {
  if (!value || typeof value !== 'object') return false
  const candidate = value as PlaylistPreview
  return typeof candidate.total === 'number' && typeof candidate.current_found === 'boolean' && Array.isArray(candidate.entries) && candidate.entries.every(item =>
    item && typeof item.id === 'string' && typeof item.title === 'string' && typeof item.duration_seconds === 'number' &&
    typeof item.approved === 'boolean' && typeof item.file_present === 'boolean' && typeof item.source_current === 'boolean' && typeof item.lyric_current === 'boolean')
}

export function OverviewGeneration({ open }: { open: () => void }) {
  const { value, loading, error } = useStatus<MusicStatus>('/api/v1/music/jobs/active', isMusicStatus)
  return <div className="empty-state"><div className="empty-icon purple"><Sparkles size={25} aria-hidden /></div>
    {loading ? <p role="status">Načítání stavu…</p> : error || !value ? <><h3>Stav není dostupný</h3><p>Stav generování se nepodařilo načíst.</p></> : value.active.length === 0 ? <><h3>Ve frontě není rozpracovaná úloha</h3><p>Čekající úlohy: {value.waiting}</p></> : <><h3>{value.active[0].status === 'cancel_requested' ? 'Čeká na zastavení' : 'Rozpracovaná úloha'}: {value.active[0].title}</h3><p>Engine: {value.active[0].engine} · Model: {value.active[0].model}</p><p>Zařízení není dostupné · Čekající úlohy: {value.waiting}</p><p>{musicProgressLabel(value.active[0].progress_stage, value.active[0].progress, value.active[0].steps)}</p><p>Stav podle fronty; běh procesu zde nelze potvrdit.</p>{value.active.length > 1 && <p>Rozpracovaných úloh: {value.active.length === 20 ? 'alespoň ' : ''}{value.active.length}.</p>}</>}
    <button className="subtle-button enabled-button" type="button" onClick={open}>Otevřít generování</button>
  </div>
}

export function OverviewPlaylist({ open, currentId, repeat }: { open: () => void; currentId: string | null; repeat: boolean }) {
  const url = `/api/v1/playlist/preview?limit=3${currentId ? `&after=${encodeURIComponent(currentId)}` : ''}`
  const { value, loading, error } = useStatus<PlaylistPreview>(url, isPlaylistPreview)
  return <>
    {loading ? <p role="status">Načítání playlistu…</p> : error || !value ? <p><CircleAlert size={15} aria-hidden /> Playlist nelze načíst.</p> : !value.current_found ? <p>Aktuální skladba byla z playlistu odebrána.</p> : value.entries.length === 0 ? <p>{currentId ? repeat ? 'Na konci se přehrávač pokusí začít znovu.' : 'Žádné další skladby.' : 'Playlist je prázdný.'}</p> : <><ol>{value.entries.map(item => <li key={item.id}>{item.title} · {Math.round(item.duration_seconds)} s{(!item.approved || !item.file_present || !item.source_current || !item.lyric_current) && ' · vyžaduje kontrolu'}</li>)}</ol>{value.total > value.entries.length && <p>Dalších skladeb: {value.total - value.entries.length}</p>}{currentId && repeat && <p>Na konci se přehrávač pokusí začít znovu.</p>}</>}
    <button className="subtle-button enabled-button" type="button" onClick={open}>Otevřít playlist</button>
  </>
}
