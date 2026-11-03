import { useEffect, useState } from 'react'
import { CircleAlert, Sparkles } from 'lucide-react'
import { apiRequest } from './api'

type ActiveJob = { id: string; title: string; status: 'running' | 'cancel_requested'; engine: string; model: string; progress: number | null; progress_stage?: 'nar_steps' | null; steps?: number; duration_seconds: number }
type MusicStatus = { active: ActiveJob[]; waiting: number }
type PlaylistEntry = { id: string; title: string; duration_seconds: number; approved: boolean; file_present: boolean; source_current: boolean; lyric_current: boolean }
type PlaylistPreview = { total: number; current_found: boolean; entries: PlaylistEntry[] }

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
      const request = ++serial
      controller?.abort(); controller = new AbortController()
      const current = controller
      const timeout = window.setTimeout(() => current.abort(), 4500)
      try {
        const response = await apiRequest(url, { signal: controller.signal })
        const data: unknown = await response.json()
        if (!valid(data)) throw new Error('Invalid response')
        if (!ended && request === serial) { setValue(data); setError(false) }
      } catch {
        if (!ended && request === serial) { setValue(null); setError(true) }
      } finally { window.clearTimeout(timeout); if (!ended && request === serial) setLoading(false) }
    }
    void poll()
    const timer = window.setInterval(() => void poll(), 5000)
    return () => { ended = true; controller?.abort(); window.clearInterval(timer) }
  }, [url, valid])
  return { value, loading, error }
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
    {loading ? <p role="status">Načítání stavu…</p> : error || !value ? <><h3>Stav není dostupný</h3><p>Stav generování se nepodařilo načíst.</p></> : value.active.length === 0 ? <><h3>Ve frontě není rozpracovaná úloha</h3><p>Čekající úlohy: {value.waiting}</p></> : <><h3>{value.active[0].status === 'cancel_requested' ? 'Čeká na zastavení' : 'Rozpracovaná úloha'}: {value.active[0].title}</h3><p>Engine: {value.active[0].engine} · Model: {value.active[0].model}</p><p>Zařízení není dostupné · Čekající úlohy: {value.waiting}</p>{value.active[0].progress === null ? <p>Průběh není k dispozici.</p> : value.active[0].progress_stage === 'nar_steps' && typeof value.active[0].steps === 'number' ? <p>Nejvyšší hlášený krok výpočtu zvuku: {Math.round(value.active[0].progress * value.active[0].steps)} z {value.active[0].steps}. Nejde o celkový průběh skladby.</p> : <p>Poslední hlášený průběh: {Math.round(value.active[0].progress * 100)} %</p>}<p>Stav podle fronty; běh procesu zde nelze potvrdit.</p>{value.active.length > 1 && <p>Rozpracovaných úloh: {value.active.length}.</p>}</>}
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
