import { useEffect, useState } from 'react'
import { ChevronRight, CircleAlert, FileText, ListMusic, Music2, Radio, Rss, Sparkles } from 'lucide-react'
import { apiRequest } from './api'
import { entryNeedsReview, isPlaylist } from './playlistValidation'
import { isPlaylistPreview, isInitialPlaylistPreview, isWorkflowStatus, type PlaylistPreview, type WorkflowStatus } from './overviewPreview'
import { priorities, type AlertIssue, type Priority } from './overviewPriority'
import { isReviewSummary, isLocalReviewList, reviewTargets, type ReviewTarget } from './agentReviewTargets'
import type { OperationalNotice } from './operationalNotice'

import { musicProgressLabel } from './musicProgress'
import { isMusicStatus, type MusicStatus } from './overviewMusicStatus'

function useStatus<T>(url: string, valid: (value: unknown) => value is T, interval = 5000): { value: T | null; loading: boolean; error: boolean; checkedAt: number | null; clock: number; refresh: () => void } {
  const [value, setValue] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [checkedAt, setCheckedAt] = useState<number | null>(null)
  const [clock, setClock] = useState(() => Date.now())
  const [refreshVersion, setRefreshVersion] = useState(0)
  useEffect(() => {
    setValue(null); setLoading(true); setError(false); setCheckedAt(null)
    let controller: AbortController | null = null
    let serial = 0
    let ended = false
    async function poll() {
      if (document.hidden) return
      const request = ++serial
      controller?.abort(); controller = new AbortController()
      const current = controller
      const startedAt = Date.now()
      const timeout = window.setTimeout(() => current.abort(), 4500)
      try {
        const response = await apiRequest(url, { signal: controller.signal, cache: 'no-store' })
        const data: unknown = await response.json()
        if (!valid(data)) throw new Error('Invalid response')
        const elapsed = Date.now() - startedAt
        if (elapsed < -2000 || elapsed > Math.max(15000, interval * 3)) throw new Error('Stale response')
        if (!ended && request === serial) { const now = Date.now(); setValue(data); setError(false); setCheckedAt(now); setClock(now) }
      } catch {
        if (!ended && request === serial) { setValue(null); setError(true); setCheckedAt(null) }
      } finally { window.clearTimeout(timeout); if (!ended && request === serial) setLoading(false) }
    }
    const onVisibility = () => {
      serial++
      controller?.abort()
      setValue(null); setLoading(true); setError(false); setCheckedAt(null); setClock(Date.now())
      if (!document.hidden) void poll()
    }
    document.addEventListener('visibilitychange', onVisibility)
    void poll()
    const timer = window.setInterval(() => void poll(), interval)
    const clockTimer = window.setInterval(() => setClock(Date.now()), 5000)
    const onFocus = () => {
      if (document.hidden) return
      serial++
      controller?.abort()
      setValue(null); setLoading(true); setError(false); setCheckedAt(null); setClock(Date.now())
      void poll()
    }
    window.addEventListener('focus', onFocus)
    return () => { ended = true; controller?.abort(); window.clearInterval(timer); window.clearInterval(clockTimer); window.removeEventListener('focus', onFocus); document.removeEventListener('visibilitychange', onVisibility) }
  }, [url, valid, interval, refreshVersion])
  const stale = checkedAt !== null && (clock - checkedAt > Math.max(15000, interval * 3) || checkedAt - clock > 2000)
  return { value: stale ? null : value, loading, error: error || stale, checkedAt, clock, refresh: () => setRefreshVersion(version => version + 1) }
}

type AlertStatus = { observed_at: string; gpu_observed_at: string | null; issues: AlertIssue[]; checks: { disk: 'available' | 'unknown'; gpu: 'available' | 'partial' | 'unknown'; feeds: 'available'; jobs: 'available' } }
function isAlertStatus(value: unknown): value is AlertStatus {
  if (!value || typeof value !== 'object') return false
  const data = value as AlertStatus
  if (typeof data.observed_at !== 'string' || !Number.isFinite(Date.parse(data.observed_at)) ||
      !(data.gpu_observed_at === null || (typeof data.gpu_observed_at === 'string' && Number.isFinite(Date.parse(data.gpu_observed_at)))) ||
      !data.checks || !['available','unknown'].includes(data.checks.disk) || !['available','partial','unknown'].includes(data.checks.gpu) ||
      data.checks.feeds !== 'available' || data.checks.jobs !== 'available' || !Array.isArray(data.issues) || data.issues.length > 4) return false
  const seen = new Set<string>()
  return data.issues.every(item => item && ['disk','feeds','jobs','gpu_temperature'].includes(item.key) && !seen.has(item.key) &&
    (seen.add(item.key), true) && ['warning','critical'].includes(item.severity) && Number.isSafeInteger(item.count) && item.count > 0)
}

export function OverviewPriority({ open, operational }: { operational: OperationalNotice[]; open: (page: 'sources' | 'music' | 'playlist' | 'statistics' | 'stream' | 'settings' | 'models',queueFilter?:'attention'|'queued'|'running'|'cancel_requested',reviewTarget?:ReviewTarget) => void }) {
  const alerts = useStatus('/api/v1/alerts', isAlertStatus, 15000)
  const playlist = useStatus('/api/v1/playlist', isPlaylist, 15000)
  const jobs = useStatus('/api/v1/music/jobs/active', isMusicStatus, 15000)
  const reviews = useStatus('/api/v1/agent-review-summary', isReviewSummary, 15000)
  const aceReviews = useStatus('/api/v1/agent-acestep-settings/requests', isLocalReviewList, 15000)
  const datasetReviews = useStatus('/api/v1/agent-dataset-selection/requests', isLocalReviewList, 15000)
  const pluginReviews = useStatus('/api/v1/agent-plugin-registry/requests', isLocalReviewList, 15000)
  const [focusedReview, setFocusedReview] = useState<{kind:ReviewTarget;count:number|null} | null>(null)
  const [focusedPriority, setFocusedPriority] = useState<Priority | null>(null)
  const fresh = (stamp: string, clock: number, maximum: number) => {
    const time = Date.parse(stamp)
    return Number.isFinite(time) && clock - time <= maximum && time - clock <= 2000
  }
  const currentAlerts = alerts.value && fresh(alerts.value.observed_at, alerts.clock, 90000) ? alerts.value : null
  const gpuFresh = !!currentAlerts && currentAlerts.checks.gpu !== 'unknown' && !!currentAlerts.gpu_observed_at && fresh(currentAlerts.gpu_observed_at, alerts.clock, 12000)
  const currentIssues = currentAlerts ? currentAlerts.issues.filter(item => item.key !== 'gpu_temperature' || gpuFresh) : null
  const currentReviews = reviews.value && fresh(reviews.value.observed_at, reviews.clock, 30000) ? reviews.value : null
  const localReviews = [
    {kind:'agent-ace-settings' as const, label:'nastavení ACE-Step', state:aceReviews},
    {kind:'agent-dataset-heading' as const, label:'výběr dat', state:datasetReviews},
    {kind:'agent-plugin-heading' as const, label:'textové pluginy', state:pluginReviews},
  ]
  const reviewItems: { kind: ReviewTarget; count: number | null; source?:string; checkedAt?:number|string|null }[] = (currentReviews?.counts ?? []).map(item=>({...item,source:'místní databáze',checkedAt:currentReviews!.observed_at}))
  for (const item of localReviews) {
    const count=item.state.value?.filter(request=>request.status==='pending').length ?? 0
    if (count) reviewItems.push({kind:item.kind,count,source:'místní evidence této instance',checkedAt:item.state.checkedAt})
  }
  if (focusedReview) {
    const index=reviewItems.findIndex(item=>item.kind===focusedReview.kind)
    if (index<0) reviewItems.push({kind:focusedReview.kind,count:null})
    else if (reviewItems[index].count!==focusedReview.count) reviewItems[index]={kind:focusedReview.kind,count:null}
  }
  const baseItems = priorities(currentIssues, playlist.value, jobs.value)
  const insertAt = baseItems.findIndex(item => item.severity !== 'critical')
  const split = insertAt < 0 ? baseItems.length : insertAt
  const operationalItems: Priority[] = operational.map(item => ({ id:`operation-${item.id}`, severity:'warning', text:item.text, page:'stream', source:'operational', sourceLabel:item.source, checkedAt:item.checkedAt }))
  const items = [...baseItems.slice(0, split), ...operationalItems, ...baseItems.slice(split)]
  const displayItems: (Priority & { unverified?: boolean })[] = [...items]
  if (focusedPriority) {
    const index = displayItems.findIndex(item => item.id === focusedPriority.id)
    const current = displayItems[index]
    // Do not silently replace the meaning or navigation target beneath keyboard focus.
    if (!current || current.text !== focusedPriority.text || current.severity !== focusedPriority.severity ||
        current.page !== focusedPriority.page || current.queueFilter !== focusedPriority.queueFilter) {
      if (index >= 0) displayItems.splice(index, 1, {...focusedPriority, unverified:true})
      else displayItems.push({...focusedPriority, unverified:true})
    }
  }
  const loading = alerts.loading || playlist.loading || jobs.loading || reviews.loading || localReviews.some(item=>item.state.loading)
  const unavailable = [!currentAlerts && !alerts.loading && 'upozornění', playlist.error && !playlist.loading && 'playlist', jobs.error && !jobs.loading && 'generování', !currentReviews && !reviews.loading && 'agentní žádosti v databázi', ...localReviews.filter(item=>item.state.error&&!item.state.loading).map(item=>`místní žádosti: ${item.label}`)].filter(Boolean)
  const unknownChecks = currentAlerts ? [currentAlerts.checks.disk === 'unknown' && 'úložiště', (!gpuFresh || currentAlerts.checks.gpu === 'partial') && 'GPU'].filter(Boolean) : []
  const sourceTime = (item: Priority) => item.source === 'alerts' ? (item.id==='alert-gpu_temperature'?currentAlerts?.gpu_observed_at:currentAlerts?.observed_at) : item.source === 'playlist' ? playlist.checkedAt : item.source === 'jobs' ? jobs.checkedAt : item.checkedAt
  const button = { sources:'Zkontrolovat zdroje', music:'Otevřít generování', playlist:'Zkontrolovat playlist', statistics:'Otevřít statistiky', stream:'Otevřít vysílání' }
  return <section className="panel overview-priority" aria-labelledby="overview-priority-title">
    <div className="panel-heading"><div className="heading-icon"><CircleAlert size={20} aria-hidden /><h2 id="overview-priority-title">Co vyžaduje pozornost</h2></div></div>
    <div className="article-content">
      <p id="overview-controls-loading" role="status">{loading ? 'Načítání kontrol…' : ''}</p>
      {!loading && displayItems.length === 0 && !reviewItems.length && !unavailable.length && !unknownChecks.length && <p>Poslední dostupné kontroly nehlásí žádný zásah ani čekající hudební úlohu.</p>}
      {(displayItems.length > 0 || reviewItems.length > 0) && <ul className="overview-priority-list">{displayItems.filter(item=>item.severity!=='active').map(item => { const stamp = item.unverified ? null : sourceTime(item); return <li key={item.id}>
        <div><strong>{item.severity === 'critical' ? 'Kritické' : item.severity === 'warning' ? 'Ke kontrole' : 'Probíhá nebo čeká'}</strong> · {item.text}
          {!item.unverified && (stamp || item.source === 'operational') && <p>Zdroj: {item.source === 'alerts' ? (item.id==='alert-gpu_temperature'?'měření GPU':'upozornění') : item.source === 'playlist' ? 'playlist' : item.source === 'jobs' ? 'hudební fronta' : item.sourceLabel} · {stamp ? `poslední kontrola ${new Date(stamp).toLocaleTimeString('cs-CZ')}` : 'čas kontroly není dostupný'}</p>}
          {item.unverified && <p aria-hidden="true">Stav se změnil nebo jej nelze ověřit. Položka zůstane viditelná do odchodu zaměření.</p>}<span id={`priority-${item.id}-status`} className="sr-only" role="status">{item.unverified ? 'Stav se změnil nebo jej nelze ověřit. Položka zůstane viditelná do odchodu zaměření.' : ''}</span></div>
        {item.page && <button type="button" className="subtle-button enabled-button" aria-describedby={item.unverified ? `priority-${item.id}-status` : undefined} onFocus={()=>setFocusedPriority(item)} onBlur={()=>setFocusedPriority(null)} onClick={() => open(item.page!,item.id==='alert-jobs'?'attention':item.id==='jobs-waiting'?'queued':item.queueFilter)}>{button[item.page]}</button>}
      </li> })}
      {reviewItems.map(item=><li key={`review-${item.kind}`}><div><strong>Ke kontrole</strong> · Agentní žádosti – {reviewTargets[item.kind][1]}{item.count === null ? <p aria-hidden="true">Stav se změnil nebo jej nelze ověřit. Položka zůstane viditelná do odchodu zaměření.</p> : <>: {item.count}<p>Zdroj: {item.source} · kontrola {new Date(item.checkedAt!).toLocaleTimeString('cs-CZ')}</p></>}<span id={`${item.kind}-status`} className="sr-only" role="status">{item.count === null ? 'Stav se změnil nebo jej nelze ověřit. Položka zůstane viditelná do odchodu zaměření.' : ''}</span></div><button type="button" className="subtle-button enabled-button" aria-label={`Zkontrolovat žádosti: ${reviewTargets[item.kind][1]}`} aria-describedby={item.count === null ? `${item.kind}-status` : undefined} onFocus={()=>setFocusedReview({kind:item.kind,count:item.count})} onBlur={()=>setFocusedReview(null)} onClick={()=>open(reviewTargets[item.kind][0],undefined,item.kind)}>Zkontrolovat žádosti</button></li>)}
      {displayItems.filter(item=>item.severity==='active').map(item=>{const stamp=item.unverified?null:sourceTime(item);return <li key={item.id}><div><strong>Probíhá nebo čeká</strong> · {item.text}{stamp&&<p>Zdroj: hudební fronta · kontrola {new Date(stamp).toLocaleTimeString('cs-CZ')}</p>}{item.unverified&&<p aria-hidden="true">Stav se změnil nebo jej nelze ověřit. Položka zůstane viditelná do odchodu zaměření.</p>}<span id={`priority-${item.id}-status`} className="sr-only" role="status">{item.unverified?'Stav se změnil nebo jej nelze ověřit. Položka zůstane viditelná do odchodu zaměření.':''}</span></div>{item.page&&<button type="button" className="subtle-button enabled-button" aria-describedby={item.unverified?`priority-${item.id}-status`:undefined} onFocus={()=>setFocusedPriority(item)} onBlur={()=>setFocusedPriority(null)} onClick={()=>open(item.page!,item.id==='jobs-waiting'?'queued':item.queueFilter)}>{button[item.page]}</button>}</li>})}</ul>}
      {unavailable.length > 0 && <p role="status">Nelze ověřit: {unavailable.join(', ')}. Zobrazené údaje jsou pouze z dostupných kontrol.</p>}
      {unknownChecks.length > 0 && <p>Nedostupné nebo neúplné kontroly: {unknownChecks.join(', ')}. Neznámý stav není potvrzením bezproblémového provozu.</p>}
      <button type="button" className="subtle-button enabled-button" aria-disabled={loading} aria-describedby={loading ? 'overview-controls-loading' : undefined} onClick={() => { if (!loading) { alerts.refresh(); playlist.refresh(); jobs.refresh(); reviews.refresh(); aceReviews.refresh(); datasetReviews.refresh(); pluginReviews.refresh() } }}>Obnovit kontroly</button>
      <p>Kontroly se při otevřené obrazovce obnovují přibližně po 15 s. Agentní souhrn zahrnuje čekající žádosti v databázi a vybrané místní evidence této instance; nezahrnuje evidence jiných procesů. Údaje se načítají odděleně. Stav fronty nepotvrzuje běh procesu ani slyšitelný zvuk.</p>
    </div>
  </section>
}

export function OverviewWorkflow({ open, obsActive, obsReconnecting }: { open: (index: number) => void; obsActive: boolean | null; obsReconnecting: boolean }) {
  const { value, loading, error, checkedAt } = useStatus<WorkflowStatus>('/api/v1/workflow/status', isWorkflowStatus)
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
    { label: 'Stream', icon: Radio, description: obsActive === null ? 'Stav OBS není známý' : obsReconnecting ? 'OBS při kontrole obnovovalo připojení' : obsActive ? 'Při kontrole vysílalo' : 'Při kontrole nevysílalo', action: 'Navrhnout kvalitu' },
  ]
  return <section aria-labelledby="workflow-title">
    <div className="section-heading"><div><h2 id="workflow-title">Průběh tvorby</h2><p id="workflow-suggestion">{recommendation && <>{recommendation.text} </>}Počty mohou zahrnovat různé zprávy. Zdroje a soubory se ověřují zvlášť.</p></div></div>
    {!loading && !error && value && checkedAt !== null && <p>Zdroj počtů: místní aplikace · kontrola {new Date(checkedAt).toLocaleTimeString('cs-CZ')}. Stav OBS se ověřuje samostatně.</p>}
    <div className="workflow">{stages.map(({ label, icon: StageIcon, description, action }, index) => <div className="stage-wrap" key={label}>
      <div className={`stage ${index === recommendation?.index ? 'stage-first' : ''}`}><div className="stage-title"><StageIcon size={21} aria-hidden /><h3>{label}</h3></div><p><span className="mini-dot" />{description}</p><button type="button" className="stage-action" aria-describedby={index === recommendation?.index ? 'workflow-suggestion' : undefined} onClick={() => open(index)}>{action}</button></div>
      {index < stages.length - 1 && <ChevronRight className="stage-arrow" size={18} aria-hidden />}
    </div>)}</div>
  </section>
}

export function OverviewGeneration({ open }: { open: () => void }) {
  const { value, loading, error, checkedAt } = useStatus<MusicStatus>('/api/v1/music/jobs/active', isMusicStatus)
  return <div className="empty-state"><div className="empty-icon purple"><Sparkles size={25} aria-hidden /></div>
    {loading ? <p role="status">Načítání stavu…</p> : error || !value ? <><h3>Stav není dostupný</h3><p>Stav generování se nepodařilo načíst.</p></> : value.active.length === 0 ? <><h3>Ve frontě není rozpracovaná úloha</h3><p>Čekající úlohy: {value.waiting}</p></> : <><h3>{value.active[0].status === 'cancel_requested' ? 'Čeká na zastavení' : 'Rozpracovaná úloha'}: {value.active[0].title}</h3><p>Engine: {value.active[0].engine} · Model: {value.active[0].model}</p><p>Zařízení není dostupné · Čekající úlohy: {value.waiting}</p><p>{musicProgressLabel(value.active[0].progress_stage, value.active[0].progress, value.active[0].steps)}</p>{value.active.length > 1 && <p>Rozpracovaných úloh: {value.active.length === 20 ? 'alespoň ' : ''}{value.active.length}.</p>}</>}
    {!loading && !error && value && checkedAt !== null && <p>Zdroj: hudební fronta · poslední kontrola {new Date(checkedAt).toLocaleTimeString('cs-CZ')}. Stav nepotvrzuje běh procesu.</p>}
    <button className="subtle-button enabled-button" type="button" onClick={open}>Otevřít generování</button>
  </div>
}

export function OverviewPlaylist({ open, currentId, repeat }: { open: () => void; currentId: string | null; repeat: boolean }) {
  const url = `/api/v1/playlist/preview?limit=3${currentId ? `&after=${encodeURIComponent(currentId)}` : ''}`
  const { value, loading, error, checkedAt } = useStatus<PlaylistPreview>(url, currentId ? isPlaylistPreview : isInitialPlaylistPreview)
  return <>
    {loading ? <p role="status">Načítání playlistu…</p> : error || !value ? <p><CircleAlert size={15} aria-hidden /> Playlist nelze načíst.</p> : !value.current_found ? <p>Aktuální skladba byla z playlistu odebrána.</p> : value.entries.length === 0 ? <p>{currentId ? repeat ? 'Na konci se přehrávač pokusí začít znovu.' : 'Žádné další skladby.' : 'Playlist je prázdný.'}</p> : <><ol>{value.entries.map(item => <li key={item.id}>{item.title} · {item.duration_seconds <= 0 ? 'délku nelze určit' : item.duration_seconds < 1 ? 'méně než 1 s' : `${Math.round(item.duration_seconds)} s`}{entryNeedsReview(item) && ' · vyžaduje kontrolu'}</li>)}</ol>{value.total > value.entries.length && <p>Dalších skladeb: {value.total - value.entries.length}</p>}{currentId && repeat && <p>Na konci se přehrávač pokusí začít znovu.</p>}</>}
    {!loading && !error && value && checkedAt !== null && <p>Zdroj: místní playlist · poslední kontrola {new Date(checkedAt).toLocaleTimeString('cs-CZ')}. Stav externího přehrávače se zde nezjišťuje.</p>}
    <button className="subtle-button enabled-button" type="button" onClick={open}>Otevřít playlist</button>
  </>
}
