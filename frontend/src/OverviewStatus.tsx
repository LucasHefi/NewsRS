import { useEffect, useRef, useState, type ReactNode } from 'react'
import { BarChart3, ChevronRight, CircleAlert, ExternalLink, FileText, ListMusic, Music2, Play, Radio, Rss, Sparkles } from 'lucide-react'
import { apiRequest } from './api'
import { entryNeedsReview, isPlaylist, type Playlist, type Entry } from './playlistValidation'
import { isWorkflowStatus, type WorkflowStatus } from './overviewPreview'
import { priorities, type AlertIssue, type Priority } from './overviewPriority'
import { isReviewSummary, isLocalReviewList, reviewTargets, type ReviewTarget } from './agentReviewTargets'
import type { OperationalNotice } from './operationalNotice'

import { musicProgressLabel } from './musicProgress'
import { isMusicStatus, type MusicStatus } from './overviewMusicStatus'
import { UpdatedValue } from './UpdatedValue'

function useStatus<T>(url: string, valid: (value: unknown) => value is T, interval = 5000): { value: T | null; loading: boolean; error: boolean; checkedAt: number | null; clock: number; lastValue: T | null; refresh: () => void } {
  const [value, setValue] = useState<T | null>(null)
  const valueUrl = useRef(url)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [checkedAt, setCheckedAt] = useState<number | null>(null)
  const [clock, setClock] = useState(() => Date.now())
  const [refreshVersion, setRefreshVersion] = useState(0)
  useEffect(() => {
    if (valueUrl.current !== url) { valueUrl.current = url; setValue(null); setCheckedAt(null) }
    setLoading(true); setError(false)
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
        if (!ended && request === serial) { const now = Date.now(); setValue(current => JSON.stringify(current) === JSON.stringify(data) ? current : data); setError(false); setCheckedAt(now); setClock(now) }
      } catch {
        if (!ended && request === serial) setError(true)
      } finally { window.clearTimeout(timeout); if (!ended && request === serial) setLoading(false) }
    }
    const onVisibility = () => {
      serial++
      controller?.abort()
      setLoading(true); setError(true); setClock(Date.now())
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
      setLoading(true); setError(true); setClock(Date.now())
      void poll()
    }
    window.addEventListener('focus', onFocus)
    return () => { ended = true; controller?.abort(); window.clearInterval(timer); window.clearInterval(clockTimer); window.removeEventListener('focus', onFocus); document.removeEventListener('visibilitychange', onVisibility) }
  }, [url, valid, interval, refreshVersion])
  const stale = checkedAt !== null && (clock - checkedAt > Math.max(15000, interval * 3) || checkedAt - clock > 2000)
  const currentValue = valueUrl.current === url ? value : null
  return { value: stale || error || loading ? null : currentValue, lastValue: currentValue, loading, error: error || stale, checkedAt, clock, refresh: () => setRefreshVersion(version => version + 1) }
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
  const shownReviews = currentReviews ?? reviews.lastValue
  const reviewItems: { kind: ReviewTarget; count: number | null; source?:string; checkedAt?:number|string|null; unverified?:boolean }[] = (shownReviews?.counts ?? []).map(item=>({...item,source:'místní databáze',checkedAt:shownReviews!.observed_at,unverified:!currentReviews}))
  for (const item of localReviews) {
    const count=(item.state.value ?? item.state.lastValue)?.filter(request=>request.status==='pending').length ?? 0
    if (count) reviewItems.push({kind:item.kind,count,source:'místní evidence této instance',checkedAt:item.state.checkedAt,unverified:!item.state.value})
  }
  if (focusedReview) {
    const index=reviewItems.findIndex(item=>item.kind===focusedReview.kind)
    if (index<0) reviewItems.push({kind:focusedReview.kind,count:null})
    else if (reviewItems[index].count!==focusedReview.count) reviewItems[index]={kind:focusedReview.kind,count:null}
  }
  const baseItems = priorities(currentIssues ?? alerts.lastValue?.issues ?? null, playlist.value ?? playlist.lastValue, jobs.value ?? jobs.lastValue)
  const insertAt = baseItems.findIndex(item => item.severity !== 'critical')
  const split = insertAt < 0 ? baseItems.length : insertAt
  const operationalItems: Priority[] = operational.map(item => ({ id:`operation-${item.id}`, severity:'warning', text:item.text, page:'stream', source:'operational', sourceLabel:item.source, checkedAt:item.checkedAt }))
  const items = [...baseItems.slice(0, split), ...operationalItems, ...baseItems.slice(split)]
  const displayItems: (Priority & { unverified?: boolean })[] = items.map(item => ({ ...item, unverified: item.source === 'alerts' ? !currentAlerts : item.source === 'playlist' ? !playlist.value : item.source === 'jobs' ? !jobs.value : false }))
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
  const attentionCount = reviewItems.length + displayItems.filter(item => item.severity !== 'active').length
  return <details className="workspace-details priority-details" data-attention={attentionCount > 0}>
    <summary><CircleAlert size={17}/> {attentionCount ? 'Položky ke kontrole · ' + attentionCount : unavailable.length || unknownChecks.length ? 'Některé provozní kontroly nejsou dostupné' : 'Provozní upozornění a agentní žádosti'}</summary>
    <section className="panel overview-priority" aria-labelledby="overview-priority-title">
    <div className="panel-heading"><div className="heading-icon"><CircleAlert size={20} aria-hidden /><h2 id="overview-priority-title">Co vyžaduje pozornost</h2></div></div>
    <div className="article-content">
      <p id="overview-controls-loading" role="status">{loading ? 'Načítání kontrol…' : ''}</p>
      {!loading && displayItems.length === 0 && !reviewItems.length && !unavailable.length && !unknownChecks.length && <p>Poslední dostupné kontroly nehlásí žádný zásah ani čekající hudební úlohu.</p>}
      {(displayItems.length > 0 || reviewItems.length > 0) && <ul className="overview-priority-list">{displayItems.filter(item=>item.severity!=='active').map(item => { const stamp = item.unverified ? null : sourceTime(item); return <li key={item.id}>
        <div><strong>{item.severity === 'critical' ? 'Kritické' : item.severity === 'warning' ? 'Ke kontrole' : 'Probíhá nebo čeká'}</strong> · {item.text}
          {!item.unverified && (stamp || item.source === 'operational') && <p>Zdroj: {item.source === 'alerts' ? (item.id==='alert-gpu_temperature'?'měření GPU':'upozornění') : item.source === 'playlist' ? 'playlist' : item.source === 'jobs' ? 'hudební fronta' : item.sourceLabel} · {stamp ? `poslední kontrola ${new Date(stamp).toLocaleTimeString('cs-CZ')}` : 'čas kontroly není dostupný'}</p>}
          {item.unverified && <p aria-hidden="true">Poslední známý stav; aktuálnost není ověřena.</p>}<span id={`priority-${item.id}-status`} className="sr-only" role="status">{item.unverified ? 'Poslední známý stav; aktuálnost není ověřena.' : ''}</span></div>
        {item.page && <button type="button" className="subtle-button enabled-button" aria-describedby={item.unverified ? `priority-${item.id}-status` : undefined} onFocus={()=>setFocusedPriority(item)} onBlur={()=>setFocusedPriority(null)} onClick={() => open(item.page!,item.id==='alert-jobs'?'attention':item.id==='jobs-waiting'?'queued':item.queueFilter)}>{button[item.page]}</button>}
      </li> })}
      {reviewItems.map(item=><li key={`review-${item.kind}`}><div><strong>Ke kontrole</strong> · Agentní žádosti – {reviewTargets[item.kind][1]}{item.count === null ? <p aria-hidden="true">Poslední známý stav; aktuálnost není ověřena.</p> : <>: {item.count}<p>Zdroj: {item.source} · kontrola {new Date(item.checkedAt!).toLocaleTimeString('cs-CZ')}{item.unverified && ' · údaj není aktuálně ověřen'}</p></>}<span id={`${item.kind}-status`} className="sr-only" role="status">{item.count === null ? 'Poslední známý stav; aktuálnost není ověřena.' : ''}</span></div><button type="button" className="subtle-button enabled-button" aria-label={`Zkontrolovat žádosti: ${reviewTargets[item.kind][1]}`} aria-describedby={item.count === null ? `${item.kind}-status` : undefined} onFocus={()=>setFocusedReview({kind:item.kind,count:item.count})} onBlur={()=>setFocusedReview(null)} onClick={()=>open(reviewTargets[item.kind][0],undefined,item.kind)}>Zkontrolovat žádosti</button></li>)}
      {displayItems.filter(item=>item.severity==='active').map(item=>{const stamp=item.unverified?null:sourceTime(item);return <li key={item.id}><div><strong>Probíhá nebo čeká</strong> · {item.text}{stamp&&<p>Zdroj: hudební fronta · kontrola {new Date(stamp).toLocaleTimeString('cs-CZ')}</p>}{item.unverified&&<p aria-hidden="true">Stav se změnil nebo jej nelze ověřit. Položka zůstane viditelná do odchodu zaměření.</p>}<span id={`priority-${item.id}-status`} className="sr-only" role="status">{item.unverified?'Stav se změnil nebo jej nelze ověřit. Položka zůstane viditelná do odchodu zaměření.':''}</span></div>{item.page&&<button type="button" className="subtle-button enabled-button" aria-describedby={item.unverified?`priority-${item.id}-status`:undefined} onFocus={()=>setFocusedPriority(item)} onBlur={()=>setFocusedPriority(null)} onClick={()=>open(item.page!,item.id==='jobs-waiting'?'queued':item.queueFilter)}>{button[item.page]}</button>}</li>})}</ul>}
      {unavailable.length > 0 && <p role="status">Nelze ověřit: {unavailable.join(', ')}. Zobrazené údaje jsou pouze z dostupných kontrol.</p>}
      {unknownChecks.length > 0 && <p>Nedostupné nebo neúplné kontroly: {unknownChecks.join(', ')}. Neznámý stav není potvrzením bezproblémového provozu.</p>}
      <button type="button" className="subtle-button enabled-button" aria-disabled={loading} aria-describedby={loading ? 'overview-controls-loading' : undefined} onClick={() => { if (!loading) { alerts.refresh(); playlist.refresh(); jobs.refresh(); reviews.refresh(); aceReviews.refresh(); datasetReviews.refresh(); pluginReviews.refresh() } }}>Obnovit kontroly</button>
      <p>Kontroly se při otevřené obrazovce obnovují přibližně po 15 s. Agentní souhrn zahrnuje čekající žádosti v databázi a vybrané místní evidence této instance; nezahrnuje evidence jiných procesů. Údaje se načítají odděleně. Stav fronty nepotvrzuje běh procesu ani slyšitelný zvuk.</p>
    </div>
  </section></details>
}

export function OverviewWorkflow({ open, obsActive, obsReconnecting }: { open: (index: number) => void; obsActive: boolean | null; obsReconnecting: boolean }) {
  const { value, lastValue, loading, error, checkedAt } = useStatus<WorkflowStatus>('/api/v1/workflow/status', isWorkflowStatus)
  const shown = value ?? lastValue
  const status = (count: number | undefined, label: string) =>
    count === undefined ? loading ? 'Načítání stavu…' : 'Stav není dostupný' : `${label}: ${count}`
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
    { label: 'Zpráva', icon: Rss, description: status(shown?.selected_articles, 'Vybraných zpráv'), action: 'Vybrat zprávy' },
    { label: 'Text', icon: FileText, description: status(shown?.approved_lyrics, 'Schválených textů'), action: 'Spravovat texty' },
    { label: 'Píseň', icon: Music2, description: status(shown?.track_records, 'Záznamů skladeb'), action: 'Spravovat hudbu' },
    { label: 'Playlist', icon: ListMusic, description: status(shown?.playlist_entries, 'Položek playlistu'), action: 'Spravovat playlist' },
    { label: 'Stream', icon: Radio, description: obsActive === null ? 'Stav OBS není známý' : obsReconnecting ? 'OBS při kontrole obnovovalo připojení' : obsActive ? 'Při kontrole vysílalo' : 'Při kontrole nevysílalo', action: 'Navrhnout kvalitu' },
  ]
  return <section aria-labelledby="workflow-title">
    <div className="section-heading"><div><h2 id="workflow-title">Průběh tvorby</h2><p id="workflow-suggestion">{recommendation && <>{recommendation.text} </>}Počty mohou zahrnovat různé zprávy. Zdroje a soubory se ověřují zvlášť.</p></div></div>
    {shown && !value && <p role="status">Poslední známé počty; aktuálnost není ověřena.</p>}
    {shown && checkedAt !== null && <p>Zdroj počtů: místní aplikace · kontrola {new Date(checkedAt).toLocaleTimeString('cs-CZ')}. Stav OBS se ověřuje samostatně.</p>}
    <div className="workflow">{stages.map(({ label, icon: StageIcon, description, action }, index) => <div className="stage-wrap" key={label}>
      <div className={`stage ${index === recommendation?.index ? 'stage-first' : ''}`}><div className="stage-title"><StageIcon size={21} aria-hidden /><h3>{label}</h3></div><p><span className="mini-dot" />{description}</p><button type="button" className="stage-action" aria-describedby={index === recommendation?.index ? 'workflow-suggestion' : undefined} onClick={() => open(index)}>{action}</button></div>
      {index < stages.length - 1 && <ChevronRight className="stage-arrow" size={18} aria-hidden />}
    </div>)}</div>
  </section>
}

export function OverviewGeneration({ open }: { open: () => void }) {
  const { value, lastValue, loading, error, checkedAt } = useStatus<MusicStatus>('/api/v1/music/jobs/active', isMusicStatus)
  const shown = value ?? lastValue
  return <div className="empty-state"><div className="empty-icon purple"><Sparkles size={25} aria-hidden /></div>
    {(error || loading) && shown && <p role="status">Poslední známý stav; aktuálnost není ověřena.</p>}{loading && !shown ? <p role="status">Načítání stavu…</p> : !shown ? <><h3>Stav není dostupný</h3><p>Stav generování se nepodařilo načíst.</p></> : shown.active.length === 0 ? <><h3>Ve frontě není rozpracovaná úloha</h3><p>Čekající úlohy: {shown.waiting}</p></> : <><h3>{shown.active[0].status === 'cancel_requested' ? 'Čeká na zastavení' : 'Rozpracovaná úloha'}: {shown.active[0].title}</h3><p>Engine: {shown.active[0].engine} · Model: {shown.active[0].model}</p><p>Zařízení není dostupné · Čekající úlohy: {shown.waiting}</p><p>{musicProgressLabel(shown.active[0].progress_stage, shown.active[0].progress, shown.active[0].steps)}</p>{shown.active.length > 1 && <p>Rozpracovaných úloh: {shown.active.length === 20 ? 'alespoň ' : ''}{shown.active.length}.</p>}</>}
    {!loading && !error && value && checkedAt !== null && <p>Zdroj: hudební fronta · poslední kontrola {new Date(checkedAt).toLocaleTimeString('cs-CZ')}. Stav nepotvrzuje běh procesu.</p>}
    <button className="subtle-button enabled-button" type="button" onClick={open}>Otevřít generování</button>
  </div>
}

export function OverviewPlaylist({ currentId, repeat, playFrom, playbackIdle, renderEntry, onFirstEntry }: { currentId: string | null; repeat: boolean; playFrom?: (id:string)=>void; playbackIdle?: boolean; renderEntry?: (entry: Entry, fresh: boolean) => ReactNode; onFirstEntry?: (entry: Entry | null) => void }) {
  const { value, lastValue, loading, error, checkedAt } = useStatus<Playlist>('/api/v1/playlist', isPlaylist)
  const [visibleCount, setVisibleCount] = useState(20)
  const scrollRef = useRef<HTMLDivElement>(null)
  const moreRef = useRef<HTMLDivElement>(null)
  const shown = value ?? lastValue
  useEffect(() => { onFirstEntry?.(value?.entries[0] ?? null) }, [value, onFirstEntry])
  const currentIndex = currentId && shown ? shown.entries.findIndex(entry => entry.id === currentId) : -1
  const missingCurrent = !!currentId && !!shown && currentIndex < 0
  const entries = shown && !missingCurrent ? shown.entries.slice(currentId ? currentIndex + 1 : 0) : []
  const more = entries.length > visibleCount
  useEffect(() => { setVisibleCount(20); if (scrollRef.current) scrollRef.current.scrollTop = 0 }, [currentId])
  useEffect(() => {
    const root = scrollRef.current, target = moreRef.current
    if (!root || !target || !more || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(([item]) => { if (item.isIntersecting) setVisibleCount(count => count + 20) }, { root, rootMargin: '0px 0px 80px 0px' })
    observer.observe(target)
    return () => observer.disconnect()
  }, [more, visibleCount, shown])
  return <>
    {(error || loading) && shown && <p role="status">Poslední známé pořadí; aktuálnost není ověřena.</p>}
    {loading && !shown ? <p role="status">Načítání playlistu…</p> : !shown ? <p><CircleAlert size={15} aria-hidden /> Playlist nelze načíst.</p> : missingCurrent ? <p>Aktuální skladba byla z playlistu odebrána.</p> : entries.length === 0 ? <p>{currentId ? repeat ? 'Na konci se přehrávač pokusí začít znovu.' : 'Žádné další skladby.' : 'Playlist je prázdný.'}</p> : <><div className="overview-queue-scroll" ref={scrollRef} tabIndex={0} role="region" aria-label="Následující skladby v playlistu"><ol className="overview-queue-list">{entries.slice(0, visibleCount).map(item => renderEntry ? <li key={item.id}>{renderEntry(item, !!value)}</li> : <li key={item.id}><div><strong>{item.title}</strong><span>{item.duration_seconds <= 0 ? 'délku nelze určit' : item.duration_seconds < 1 ? 'méně než 1 s' : `${Math.round(item.duration_seconds)} s`}</span>{playFrom && <button type="button" className="queue-play" aria-label={'Přehrát od skladby ' + item.title} disabled={!playbackIdle || !value || !item.approved || !item.file_present || !item.source_current || !item.lyric_current} onClick={() => playFrom(item.id)}><Play size={16}/></button>}</div>{entryNeedsReview(item) && <p>Vyžaduje kontrolu</p>}</li>)}</ol>{more && <div ref={moreRef}><button type="button" className="subtle-button enabled-button" onClick={() => setVisibleCount(count => count + 20)}>Zobrazit dalších až 20 skladeb</button></div>}</div><p aria-live="polite">Zobrazeno {Math.min(visibleCount, entries.length)} z {entries.length} skladeb.</p>{currentId && repeat && <p>Na konci se přehrávač pokusí začít znovu.</p>}</>}
    {!loading && !error && value && checkedAt !== null && <details className="queue-observation"><summary>Údaje o frontě</summary><p>Místní playlist · poslední kontrola {new Date(checkedAt).toLocaleTimeString('cs-CZ')}. Stav externího přehrávače se zde nezjišťuje.</p></details>}
  </>
}

export function OverviewLibrary({ openPlaylist, openStatistics }: { openPlaylist: () => void; openStatistics: () => void }) {
  const { value, lastValue, loading, checkedAt } = useStatus<WorkflowStatus>('/api/v1/workflow/status', isWorkflowStatus)
  const shown = value ?? lastValue
  const status = !shown ? <p role="status">{loading ? 'Načítání souhrnu…' : 'Souhrn není dostupný.'}</p> : !value ? <p role="status">Poslední známé počty; aktuálnost není ověřena.</p> : null
  const source = value && checkedAt !== null ? <p>Zdroj: místní aplikace · kontrola {new Date(checkedAt).toLocaleTimeString('cs-CZ')}.</p> : null
  return <div className="overview-library">
    <section className="panel overview-summary-card"><div className="panel-heading"><div className="heading-icon"><ListMusic size={20} aria-hidden /><h2>Přehled playlistu</h2></div><button className="overview-summary-link" type="button" onClick={openPlaylist} aria-label="Otevřít playlist" title="Otevřít playlist"><ExternalLink size={17} aria-hidden /></button></div><div className="article-content">
      {status}{shown && <dl className="overview-counts"><div><dt>Položky playlistu</dt><dd><UpdatedValue value={shown.playlist_entries}/></dd></div></dl>}{source}
    </div></section>
    <section className="panel overview-summary-card"><div className="panel-heading"><div className="heading-icon"><BarChart3 size={20} aria-hidden /><h2>Statistiky knihovny</h2></div><button className="overview-summary-link" type="button" onClick={openStatistics} aria-label="Otevřít statistiky" title="Otevřít statistiky"><ExternalLink size={17} aria-hidden /></button></div><div className="article-content">
      {status}{shown && <dl className="overview-counts"><div><dt>Záznamy skladeb</dt><dd><UpdatedValue value={shown.track_records}/></dd></div><div><dt>Schválené texty</dt><dd><UpdatedValue value={shown.approved_lyrics}/></dd></div></dl>}{source}
    </div></section>
  </div>
}

type PlayingLyric = { entry_id: string; artifact_id: string; revision_id: string; sequence: number; title: string; body: string }
function isPlayingLyric(value: unknown): value is PlayingLyric {
  if (!value || typeof value !== 'object') return false
  const row = value as PlayingLyric
  return typeof row.entry_id === 'string' && typeof row.artifact_id === 'string' && typeof row.revision_id === 'string' && Number.isSafeInteger(row.sequence) && row.sequence > 0 && typeof row.title === 'string' && typeof row.body === 'string' && row.body.length <= 20000
}
export function OverviewLyric({ entryId, artifactId }: { entryId: string; artifactId: string }) {
  const { value, loading, error, checkedAt } = useStatus<PlayingLyric>(`/api/v1/playlist/entries/${encodeURIComponent(entryId)}/lyric`, isPlayingLyric)
  const lyric = value && value.entry_id === entryId && value.artifact_id === artifactId ? value : null
  if (!lyric) return <p role="status">{loading && !error ? 'Ověřuji text skladby…' : 'Odpovídající text skladby není dostupný nebo jej nelze ověřit.'}</p>
  return <><div className="overview-lyric-body" role="region" aria-label="Text právě hrané skladby" tabIndex={0}>{lyric.body}</div><p>Podklad použitý pro skladbu · verze {lyric.sequence}{checkedAt !== null && ` · kontrola ${new Date(checkedAt).toLocaleTimeString('cs-CZ')}`}. Zpívaný obsah se může lišit.</p></>
}
