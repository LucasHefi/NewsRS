import { lyricMutationKey } from './lyricMutationResult'
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState, type ComponentType, type FormEvent, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { Check, ChevronLeft, ChevronRight, ExternalLink, Filter, List, AlignJustify, Info, Archive, Inbox, Layers, Plus, RefreshCw, Search, X, AudioLines, BarChart3, Box, CircleAlert, FileText, Home, ListMusic, LoaderCircle, Moon, Music2, Newspaper, Radio, Rss, Settings, Sparkles, Sun } from 'lucide-react'
import { SectionJump } from './SectionJump'
import { apiRequest as feedRequest } from './api'
import { isArticlePage, type Article, type Decision } from './articleValidation'
import { isArticleHistory, type ArticleHistoryData } from './articleHistoryValidation'
import type { MusicDraft } from './MusicPanel'
import { readPendingTrackDecision, trackDecisionKey, type PendingTrackDecision } from './trackDecisionReceipt'
import { useObsMonitor } from './ObsStatus'
const PromptPanel = lazy(() => import('./PromptPanel').then(module => ({ default: module.PromptPanel })))
const MusicPanel = lazy(() => import('./MusicPanel').then(module => ({ default: module.MusicPanel })))
const PlaylistPanel = lazy(() => import('./PlaylistPanel').then(module => ({ default: module.PlaylistPanel })))
const StreamPanel = lazy(() => import('./StreamPanel').then(module => ({ default: module.StreamPanel })))
const SceneOutput = lazy(() => import('./SceneOutput').then(module => ({ default: module.SceneOutput })))
const ModelsPanel = lazy(() => import('./ModelsPanel').then(module => ({ default: module.ModelsPanel })))
const SettingsPanel = lazy(() => import('./SettingsPanel').then(module => ({ default: module.SettingsPanel })))
const AgentSessionRelay = lazy(() => import('./AgentSessions').then(module => ({ default: module.AgentSessionRelay })))
const StatisticsPanel = lazy(() => import('./StatisticsPanel').then(module => ({ default: module.StatisticsPanel })))
import type { ActivityDestination } from './ActivityPanel'
const OverviewDeck = lazy(() => import('./OverviewDeck').then(module => ({ default: module.OverviewDeck })))
import { PlaybackControls, usePlaylistPlayback } from './PlaylistPlayback'
import { OverviewLibrary, OverviewLyric, OverviewPlaylist, OverviewPriority } from './OverviewStatus'
import type { ReviewTarget } from './agentReviewTargets'
const AlertCenter = lazy(() => import('./AlertCenter').then(module => ({ default: module.AlertCenter })))
import type { OperationalNotice } from './operationalNotice'
import { isObsSnapshotFresh } from './obsAlert'
const FeedConflicts = lazy(() => import('./FeedConflicts').then(module => ({ default: module.FeedConflicts })))
const FeedSelectionRule = lazy(() => import('./FeedSelectionRule').then(module => ({ default: module.FeedSelectionRule })))
import type { ArticleHandoff } from './selectedArticles'
import type { MusicHandoff } from './musicHandoff'
import type { CreationSet, PreparedSet, TextStyleRequest } from './CreationSets'
import './styles.css'
import './studio.css'
import './workspace.css'
import './overviewDeck.css'
import { NewSongDialog, SongPresetShortcuts, SongRuns, useSongStudio } from './SongStudio'

type Icon = ComponentType<{ size?: number; 'aria-hidden'?: boolean }>
type BackendState = 'loading' | 'connected' | 'unavailable'
type AppPage = 'overview' | 'sources' | 'prompts' | 'music' | 'playlist' | 'stream' | 'models' | 'statistics' | 'settings' | 'creation' | 'library'
type Feed = { id: string; title: string; url: string; enabled: boolean; last_fetched_at: string | null; refresh_interval_minutes: number | null; next_refresh_at: string | null; last_refresh_error: string | null; last_refresh_conflicts: number | null; attention_required: boolean; configuration_version: number }
class UnknownDecisionOutcome extends Error {}
async function submitDecision(path: string, payload: object): Promise<unknown> {
  let response: Response
  try {
    response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload), signal: AbortSignal.timeout(10000) })
  } catch { throw new UnknownDecisionOutcome() }
  if (response.status >= 500) throw new UnknownDecisionOutcome()
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null)
    throw new Error(typeof body === 'object' && body !== null && 'detail' in body && typeof body.detail === 'string' ? body.detail : 'Rozhodnutí se nepodařilo uložit.')
  }
  try { return await response.json() } catch { throw new UnknownDecisionOutcome() }
}

const navigation: { label: string; page: AppPage; icon: Icon; children?: AppPage[] }[] = [
  { label: 'Přehled', page: 'overview', icon: Home },
  { label: 'Zprávy', page: 'sources', icon: Newspaper },
  { label: 'Tvorba', page: 'creation', icon: Sparkles, children: ['music'] },
  { label: 'Knihovna', page: 'library', icon: Layers, children: ['playlist', 'prompts'] },
  { label: 'Vysílání', page: 'stream', icon: Radio },
  { label: 'Nastavení', page: 'settings', icon: Settings, children: ['models', 'statistics'] },
]

function readTheme(): 'dark' | 'light' {
  try { return localStorage.getItem('newsrs-theme') === 'light' ? 'light' : 'dark' } catch { return 'dark' }
}

function safeArticleUrl(value: string | null): string | null {
  if (!value) return null
  try {
    const url = new URL(value)
    return (url.protocol === 'https:' || url.protocol === 'http:') && !url.username && !url.password ? url.href : null
  } catch { return null }
}

function ArticleHistory({ articleId }: { articleId: string }) {
  const [open, setOpen] = useState(false)
  const [history, setHistory] = useState<ArticleHistoryData | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setLoading(true); setError('')
    feedRequest(`/api/v1/articles/${encodeURIComponent(articleId)}/history`, { signal: controller.signal })
      .then(response => response.json()).then((data: unknown) => { if (!isArticleHistory(data)) throw new Error('Odpověď historie není platná.'); if (!controller.signal.aborted) setHistory(data) })
      .catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Historii nelze načíst.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [open, articleId])
  const labels: Record<Decision, string> = { selected: 'Vybráno', deferred: 'Odloženo', rejected: 'Zamítnuto' }
  return <div className="article-history"><button type="button" className="subtle-button enabled-button" aria-expanded={open} onClick={() => setOpen(current => !current)}>{open ? 'Skrýt historii' : 'Historie znění a rozhodnutí'}</button>
    {open && <>{error && <p role="alert" className="error-message">{error}{history && ' Zobrazená historie je poslední známá.'}</p>}{loading && <p role="status">{history ? 'Aktualizuji historii; údaje nemusí být aktuální.' : 'Načítání historie…'}</p>}{history && <div className="history-content">
      <h4>Uložená znění</h4><ol>{history.revisions.map(revision => <li key={revision.id}><strong>Znění {revision.sequence}: {revision.title}</strong><br /><time dateTime={revision.captured_at}>{new Date(revision.captured_at).toLocaleString('cs-CZ')}</time>{revision.inferred && <span> · záznam vytvořený při migraci, starší historii nelze určit</span>}{safeArticleUrl(revision.url) && <span> · <a href={safeArticleUrl(revision.url)!} target="_blank" rel="noopener noreferrer">Původní odkaz</a></span>}{revision.summary && <p>{revision.summary}</p>}</li>)}</ol>
      <h4>Rozhodnutí</h4>{history.decisions.length === 0 ? <p>Zatím bez rozhodnutí.</p> : <ol>{history.decisions.map(item => { const revision = history.revisions.find(value => value.id === item.revision_id); return <li key={item.sequence}>{labels[item.decision]}{item.origin === 'automatic' ? ` pravidlem č. ${item.rule_revision} (téma: ${item.matched_term ?? 'všechna témata'}; výrazy: ${item.terms?.length ? item.terms.join(', ') : 'všechna témata'}; stáří: ${item.max_age_hours === null ? 'bez omezení' : `nejvýše ${item.max_age_hours} h`})` : item.origin === 'agent' ? ' přes agentní API' : ' ručně nebo přes běžné API'} · {revision ? `znění ${revision.sequence}` : 'původní znění neznámé'} · <time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString('cs-CZ')}</time></li> })}</ol>}
    </div>}</>}
  </div>
}

function RelatedLyrics({ article, open, disabled = false }: { article: Article; open: (article: Article, focusLyrics?: boolean) => void; disabled?: boolean }) {
  const [state, setState] = useState<'loading' | 'present' | 'absent'>('loading')
  const [unavailable, setUnavailable] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    async function poll() {
      try {
        const response = await feedRequest(`/api/v1/workflow/articles/${encodeURIComponent(article.id)}/lyrics`, { cache:'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]) })
        const value: unknown = await response.json()
        if (!value || typeof value !== 'object' || !('related_lyrics_exist' in value) || typeof value.related_lyrics_exist !== 'boolean') throw new Error()
        if (!controller.signal.aborted) { setState(value.related_lyrics_exist ? 'present' : 'absent'); setUnavailable(false) }
      } catch { if (!controller.signal.aborted) setUnavailable(true) }
      finally { if (!controller.signal.aborted) timer = window.setTimeout(poll, 15000) }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [article.id])
  if (state === 'loading') return <p className="related-lyrics-message" role="status">{unavailable ? 'Stav souvisejících textů není dostupný.' : 'Zjišťuji související texty…'}</p>
  if (unavailable) return <p className="related-lyrics-message" role="status">Stav souvisejících textů nelze ověřit. {state === 'present' ? 'Poslední kontrola našla uložené texty.' : 'Při poslední kontrole nebyl nalezen žádný text.'}</p>
  if (state === 'absent') return <p className="related-lyrics-message">K této zprávě zatím není uložený text.</p>
  return <div className="related-lyrics"><p>K této zprávě jsou uložené texty, včetně případných starších znění. Zkontrolujte jejich aktuálnost.</p><button type="button" className="subtle-button enabled-button" aria-label={'Zobrazit texty ke zprávě ' + article.title} disabled={disabled} onClick={() => open(article, true)}>Zobrazit související texty</button></div>
}

function ArticleList({ onCreateSong, version, selectedOnly = false, feeds = [], onCreateText, manageSources, active = true, targetId, onLeaveTarget }: { onCreateSong?: (article: Article) => void; version: number; selectedOnly?: boolean; feeds?: Feed[]; manageSources?: () => void; active?: boolean; targetId?: string; onLeaveTarget?: () => void; onCreateText: (article: Article, focusLyrics?: boolean) => void }) {
  const [articles, setArticles] = useState<Article[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [uncertain, setUncertain] = useState(false)
  const decisionInFlight = useRef(false)
  const readEpoch = useRef(0)
  const reloadAfterDecision = useRef(false)
  const [error, setError] = useState('')
  const [lastArticleCheck, setLastArticleCheck] = useState<Date | null>(null)
  const [notice, setNotice] = useState('')
  const [fetchingFeeds, setFetchingFeeds] = useState(false)
  const fetchingFeedsRef = useRef(false)
  const [draft, setDraft] = useState('')
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('')
  const [feedId, setFeedId] = useState('')
  const [page, setPage] = useState(0)
  const [revision, setRevision] = useState(0)
  const [checked, setChecked] = useState<string[]>([])
  const [reading, setReading] = useState<string | null>(null)
  const [mobileDetail, setMobileDetail] = useState(!!targetId)
  const detailBackRef = useRef<HTMLButtonElement>(null)
  const selectedRowRef = useRef<HTMLButtonElement>(null)
  const returningToList = useRef(false)
  useEffect(() => {
    if (!window.matchMedia('(max-width: 850px)').matches) return
    if (mobileDetail) detailBackRef.current?.focus()
    else if (returningToList.current) { returningToList.current = false; selectedRowRef.current?.focus() }
  }, [mobileDetail])
  const [pageSize, setPageSize] = useState(25)
  const [compact, setCompact] = useState(false)
  const requestKey = JSON.stringify([selectedOnly, targetId, query, filter, feedId, page, pageSize])
  const loadedKey = useRef<string | null>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (selectedOnly || !active) return
    function focusSearch(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && searchInput.current?.getClientRects().length) {
        event.preventDefault()
        searchInput.current.focus()
      }
    }
    document.addEventListener('keydown', focusSearch)
    return () => document.removeEventListener('keydown', focusSearch)
  }, [selectedOnly, active])

  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => { if (!document.hidden) setRevision(value => value + 1) }, selectedOnly ? 5000 : 15000)
    const onVisibility = () => {
      // Do not offer a previously selected article as current when returning
      // from a background tab before the new server response arrives.
      ++readEpoch.current
      if (!document.hidden) { setLoading(true); setError('') }
      setRevision(value => value + 1)
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', onVisibility) }
  }, [selectedOnly, active])

  useEffect(() => {
    if (!active || document.hidden) return
    const controller = new AbortController()
    const epoch = ++readEpoch.current
    if (decisionInFlight.current) reloadAfterDecision.current = true
    const requestSignal = AbortSignal.any([controller.signal, AbortSignal.timeout(selectedOnly ? 4000 : 10000)])
    setLoading(true)

    const params = new URLSearchParams(selectedOnly ? { limit: '5' } : { limit: String(pageSize + 1), offset: String(page * pageSize) })
    if (targetId) params.set('article_id', targetId)
    if (!selectedOnly && !targetId && filter) params.set('decision', filter)
    if (!selectedOnly && !targetId && feedId) params.set('feed_id', feedId)
    if (!selectedOnly && !targetId && query) params.set('q', query)
    feedRequest(`/api/v1/articles?${params}`, { signal: requestSignal, cache: 'no-store' })
      .then(response => response.json())
      .then((result: unknown) => {
        requestSignal.throwIfAborted()
        if (epoch !== readEpoch.current || decisionInFlight.current) return
        if (!isArticlePage(result, selectedOnly ? 5 : pageSize + 1)) throw new Error('Odpověď serveru není platná.')
        loadedKey.current = requestKey
        setChecked(ids => ids.filter(id => result.slice(0, pageSize).some(item => item.id === id))); setArticles(result); setLastArticleCheck(new Date()); setError(''); setUncertain(false)
      })
      .catch(err => { if (!controller.signal.aborted && epoch === readEpoch.current && !decisionInFlight.current) { setError(err instanceof DOMException && err.name === 'TimeoutError' ? 'Načítání zpráv trvalo příliš dlouho. Zkuste to znovu.' : err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Zprávy nelze načíst.') } })
      .finally(() => { if (!controller.signal.aborted && epoch === readEpoch.current) setLoading(false) })
    return () => controller.abort()
  }, [version, selectedOnly, targetId, query, filter, feedId, page, pageSize, revision, active])

  async function decide(article: Article, decision: Decision) {
    if (decisionInFlight.current || uncertain) return
    if (!article.current_revision_id || !Number.isSafeInteger(article.decision_sequence) || article.decision_sequence < 0) { setError('Znění nebo rozhodnutí zprávy nelze ověřit. Obnovte zprávy.'); return }
    decisionInFlight.current = true
    ++readEpoch.current
    let unknown = false
    setBusy(true); setError('')
    try {
      const result = await submitDecision(`/api/v1/articles/${encodeURIComponent(article.id)}/decision`, { decision, expected_revision_id: article.current_revision_id, expected_decision_sequence: article.decision_sequence })
      if (!isArticlePage([result], 1)) throw new UnknownDecisionOutcome()
      const changed = result as Article
      if (changed.id !== article.id || changed.decision !== decision || changed.current_revision_id !== article.current_revision_id || ![article.decision_sequence, article.decision_sequence + 1].includes(changed.decision_sequence)) throw new UnknownDecisionOutcome()
      setArticles(current => current.map(item => item.id === changed.id ? changed : item))
      if (filter) setRevision(current => current + 1)
    } catch (err) { if (err instanceof UnknownDecisionOutcome) { unknown = true; setUncertain(true); setError('Výsledek rozhodnutí není známý. Obnovte zprávy a ověřte jejich stav před dalším rozhodováním.') } else setError(err instanceof Error ? err.message : 'Výběr se nepodařilo uložit.') }
    finally { decisionInFlight.current = false; ++readEpoch.current; if (reloadAfterDecision.current && !unknown) setRevision(current => current + 1); reloadAfterDecision.current = false; setLoading(false); setBusy(false) }
  }

  async function decideMany(decision: Decision) {
    if (decisionInFlight.current || uncertain) return
    const selected = checked.map(id => articles.find(article => article.id === id))
    if (selected.some(article => !article?.current_revision_id || !Number.isSafeInteger(article.decision_sequence) || article.decision_sequence < 0)) { setError('Znění nebo rozhodnutí některé označené zprávy nelze ověřit. Obnovte zprávy.'); return }
    const expectedRevisions = Object.fromEntries(selected.map(article => [article!.id, article!.current_revision_id!]))
    const expectedDecisions = Object.fromEntries(selected.map(article => [article!.id, article!.decision_sequence]))
    decisionInFlight.current = true
    ++readEpoch.current
    let unknown = false
    setBusy(true); setError(''); setNotice('')
    try {
      const result = await submitDecision('/api/v1/articles/decisions', { article_ids: checked, expected_revisions: expectedRevisions, expected_decision_sequences: expectedDecisions, decision }) as { changed: number }
      if (!result || !Number.isInteger(result.changed) || result.changed < 0 || result.changed > checked.length) throw new UnknownDecisionOutcome()
      setNotice(`Uloženo rozhodnutí u ${result.changed} ${result.changed === 1 ? 'zprávy' : 'zpráv'}.`)
      setRevision(current => current + 1)
    } catch (err) { if (err instanceof UnknownDecisionOutcome) { unknown = true; setUncertain(true); setError('Výsledek rozhodnutí není známý. Obnovte zprávy a ověřte jejich stav před dalším rozhodováním.') } else setError(err instanceof Error ? err.message : 'Hromadné rozhodnutí se nepodařilo uložit.') }
    finally { decisionInFlight.current = false; ++readEpoch.current; if (reloadAfterDecision.current && !unknown) setRevision(current => current + 1); reloadAfterDecision.current = false; setLoading(false); setBusy(false) }
  }

  const visible = selectedOnly ? articles.slice(0, 5) : articles.slice(0, pageSize)
  const allChecked = visible.length > 0 && visible.every(article => checked.includes(article.id))
  const article = visible.find(item => item.id === reading) ?? visible[0]
  const viewMismatch = loadedKey.current !== requestKey
  const loadingNewView = loading && (viewMismatch || visible.length === 0)
  const locked = busy || viewMismatch || loadingNewView || uncertain || !!error
  const decisions = { selected: 'Vybráno', deferred: 'Odloženo', rejected: 'Zamítnuto' }
  async function fetchNews() {
    if (fetchingFeedsRef.current) return
    fetchingFeedsRef.current = true; setFetchingFeeds(true); setNotice('Zjišťuji zapnuté zdroje…')
    let added = 0, succeeded = 0
    const failures: string[] = []
    try {
      const value: unknown = await (await feedRequest('/api/v1/feeds/attention-list', { cache: 'no-store', signal: AbortSignal.timeout(10000) })).json()
      if (!Array.isArray(value) || !value.every(item => item && typeof item.id === 'string' && typeof item.title === 'string' && typeof item.enabled === 'boolean')) throw new Error('Seznam zdrojů není platný.')
      const enabled = (value as Feed[]).filter(feed => feed.enabled)
      if (!enabled.length) { setNotice('Žádný zdroj není zapnutý. Zkontrolujte správu zdrojů.'); return }
      for (const [index, feed] of enabled.entries()) {
        setNotice(`Načítám zdroj ${index + 1} z ${enabled.length}: ${feed.title}…`)
        try {
          const result: unknown = await (await feedRequest(`/api/v1/feeds/${encodeURIComponent(feed.id)}/refresh`, { method: 'POST', signal: AbortSignal.timeout(60000) })).json()
          if (!result || typeof result !== 'object' || !('added' in result) || !Number.isSafeInteger(result.added) || (result.added as number) < 0) throw new Error('Výsledek načtení nelze ověřit.')
          added += result.added as number; succeeded++
        } catch (err) { failures.push(`${feed.title}: ${err instanceof Error ? err.message : 'načtení se nepodařilo'}`) }
      }
      setNotice(`Načteno ${succeeded} z ${enabled.length} zdrojů, nových zpráv: ${added}.${failures.length ? ` Nepodařilo se ověřit: ${failures.join('; ')}. Podrobnosti najdete ve správě zdrojů.` : ''}`)
    } catch (err) { setNotice(`Zdroje se nepodařilo načíst: ${err instanceof Error ? err.message : 'backend není dostupný'}.`) }
    finally { setRevision(v => v + 1); fetchingFeedsRef.current = false; setFetchingFeeds(false) }
  }
  if (!selectedOnly) return <div className={`mail-workspace ${mobileDetail ? 'reading' : ''} ${targetId ? 'direct-article' : ''}`}>
    {!targetId && <header className="news-page-heading"><h1>Zprávy</h1></header>}
    <aside className="news-toolbar" aria-label="Filtry zpráv">
      <form className="news-search" onSubmit={event => { event.preventDefault(); setPage(0); setQuery(draft.trim()) }}>
        <button type="submit" title="Hledat" aria-label="Hledat"><Search size={17}/></button>
        <input aria-label="Hledat ve zprávách" ref={searchInput} placeholder="Hledat ve zprávách…" type="search" value={draft} maxLength={200} onChange={event => setDraft(event.target.value)}/>
      </form>
      <select aria-label="Zdroj" value={feedId} onChange={event => { setPage(0); setFeedId(event.target.value) }}><option value="">Všechny zdroje</option>{feeds.map(feed => <option key={feed.id} value={feed.id}>{feed.title}</option>)}</select>
      <select aria-label="Stav zprávy" value={filter} onChange={event => { setPage(0); setFilter(event.target.value) }}><option value="">Všechny stavy</option><option value="unreviewed">Nerozhodnuté</option><option value="selected">Vybrané</option><option value="deferred">Odložené</option><option value="rejected">Zamítnuté</option></select>
      <button type="button" disabled={fetchingFeeds} onClick={() => void fetchNews()}><RefreshCw size={16}/> {fetchingFeeds ? 'Načítám…' : 'Načíst'}</button>
      {(feedId || filter || query || draft) && <button type="button" onClick={() => { setPage(0); setFeedId(''); setFilter(''); setQuery(''); setDraft('') }}>Vymazat filtry</button>}
      <button type="button" className="manage-news" title="Spravovat zdroje" aria-label="Spravovat zdroje" onClick={manageSources}><Settings size={16}/></button>
    </aside>
    <section className="mail-inbox" data-compact={compact}><div className="mail-title"><div><h2>RSS zprávy</h2><small>{visible.length} zpráv na stránce</small></div><div className="inbox-display" role="group" aria-label="Hustota seznamu"><button type="button" title="Podrobný seznam" aria-label="Podrobný seznam" aria-pressed={!compact} onClick={() => setCompact(false)}><List size={17}/></button><button type="button" title="Kompaktní seznam" aria-label="Kompaktní seznam" aria-pressed={compact} onClick={() => setCompact(true)}><AlignJustify size={17}/></button></div></div>
      {notice && <p role="status">{notice}</p>}{error && <p role="alert">{error} {visible.length > 0 && <>Zobrazené zprávy jsou poslední známé a nemusí být aktuální.{lastArticleCheck && <> Poslední ověření: <time dateTime={lastArticleCheck.toISOString()}>{lastArticleCheck.toLocaleTimeString('cs-CZ')}</time>.</>}</>}</p>}
      {loadingNewView && <small role="status">{visible.length ? "Aktualizuji zprávy; zobrazené položky mohou odpovídat předchozímu filtru." : "Načítání zpráv…"}</small>}
      <div className="mail-bulk"><label><input type="checkbox" checked={allChecked} disabled={locked || !visible.length} onChange={event => setChecked(event.target.checked ? visible.map(item => item.id) : [])}/> Označit vše na stránce</label>
      {!!checked.length && <div>{([['selected','Vybrat označené'],['deferred','Odložit označené'],['rejected','Zamítnout označené']] as [Decision,string][]).map(([value,label]) => <button type="button" key={value} disabled={locked} onClick={() => void decideMany(value)}>{label}</button>)}</div>}</div>
      {!visible.length && !loading && !error && <div className="mail-empty"><Inbox size={30}/><strong>{feeds.length ? "Žádné zprávy neodpovídají výběru." : "Zatím tu nejsou žádné zprávy."}</strong>{!feeds.length && <button type="button" onClick={manageSources}>Přidat zdroj</button>}</div>}
      <ul className="mail-rows">{visible.map((item, index) => <li key={item.id} data-active={item.id === article?.id}>
        <input type="checkbox" aria-label={`Označit ${index + 1}. zprávu pro hromadnou akci: ${item.title}, ${item.feed_title}`} checked={checked.includes(item.id)} disabled={locked} onChange={event => setChecked(ids => event.target.checked ? [...ids,item.id] : ids.filter(id => id !== item.id))}/>
        <button type="button" className="mail-row" ref={item.id === reading ? selectedRowRef : undefined} aria-current={item.id === article?.id} aria-label={`${index + 1}. zpráva: ${item.title}, ${item.feed_title}, ${item.published_at ? new Date(item.published_at).toLocaleString('cs-CZ') : 'datum publikování není dostupné'}, ${item.decision_stale ? 'změněno' : item.decision ? decisions[item.decision] : 'k rozhodnutí'}`} onClick={() => { setReading(item.id); setMobileDetail(true) }}><strong>{item.title}</strong><span><Rss size={12} aria-hidden /> {item.feed_title} {item.published_at && <time dateTime={item.published_at}>· {new Date(item.published_at).toLocaleString('cs-CZ',{day:'numeric',month:'numeric',year:'numeric',hour:'2-digit',minute:'2-digit'})}</time>}<small data-decision={item.decision_stale ? 'stale' : item.decision}>{item.decision_stale ? 'Změněno' : item.decision ? decisions[item.decision] : 'K rozhodnutí'}</small></span></button>
      </li>)}</ul>
      <div className="article-pagination"><button title="Předchozí stránka" aria-label="Předchozí stránka" disabled={locked || !page} onClick={() => setPage(p => p-1)}><ChevronLeft size={16}/></button><span>Strana {page+1}</span><button aria-label="Další stránka" title="Další stránka" disabled={locked || articles.length <= pageSize} onClick={() => setPage(p => p+1)}><ChevronRight size={16}/></button><select aria-label="Počet zpráv na stránce" value={pageSize} onChange={event => { setPage(0); setPageSize(Number(event.target.value)) }}>{[25,50].map(size => <option key={size} value={size}>{size} na stránku</option>)}</select></div>
    </section><section className="mail-detail" aria-label="Detail zprávy">{targetId ? <h1 className="sr-only">Zpráva z historie</h1> : <h1 className="sr-only mail-detail-title">Zprávy</h1>}<button ref={detailBackRef} className={targetId ? "mail-back direct-back" : "mail-back"} disabled={!!targetId && (busy || uncertain)} onClick={() => { if (targetId) onLeaveTarget?.(); else { returningToList.current = true; setMobileDetail(false) } }}>← Zpět na zprávy</button>{!targetId && <div className="mail-detail-messages">{notice && <p role="status">{notice}</p>}{error && <p role="alert">{error}{article && ' Zobrazená zpráva je poslední známá a nemusí být aktuální.'}</p>}{(error || uncertain) && <button type="button" disabled={busy || loading} onClick={() => setRevision(value => value + 1)}>Obnovit stav zprávy</button>}</div>}{targetId && <><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => setRevision(value => value + 1)}>Obnovit zprávu</button>{error && <p role="alert">{error}{article && " Zobrazená zpráva je poslední známá a nemusí být aktuální."}</p>}{loadingNewView && <p role="status">Načítání zprávy…</p>}</>}{article ? <>
    <div className="reader-byline"><span><Rss size={14}/> {article.feed_title}</span>{article.published_at && <time dateTime={article.published_at}>{new Date(article.published_at).toLocaleString('cs-CZ')}</time>}{safeArticleUrl(article.url) && <a href={safeArticleUrl(article.url)!} target="_blank" rel="noopener noreferrer">Otevřít zdroj <ExternalLink size={14}/></a>}</div>
    <h2 className="reader-title">{article.title}</h2>
    <span className="reader-status">{article.decision_stale ? 'Změněno' : article.decision ? decisions[article.decision] : 'K rozhodnutí'}</span>
    {article.summary && <p className="reader-summary">{article.summary}</p>}
    {article.decision_origin === 'automatic' && <p>Vybráno pravidlem zdroje.</p>}
    {article.decision_origin === 'agent' && <p>Rozhodnutí přes agentní API.</p>}
    {article.decision_stale && <p className="revision-warning">Znění zprávy se změnilo nebo není známé znění původního rozhodnutí. Před dalším zpracováním rozhodnutí potvrďte znovu.</p>}
    {article.summary?.trim() && <p className="reader-wordcount">Slov v náhledu {article.summary.trim().split(/\s+/u).length}</p>}
    <div className="reader-tools">
      {article.decision === 'selected' && !article.decision_stale && article.current_revision_id && <>
        <button type="button" className="mint-action" disabled={locked} onClick={() => onCreateSong?.(article)}><Music2 size={16}/> Vytvořit skladbu</button>
        <button type="button" disabled={locked} aria-label={'Vytvořit text ke zprávě ' + article.title} onClick={() => onCreateText(article)}><FileText size={16}/> Vytvořit text</button>
      </>}
      <details className="decision-menu"><summary>Změnit stav</summary><div aria-label={'Rozhodnutí pro zprávu ' + article.title}>{([['selected','Vybrat'],['deferred','Odložit'],['rejected','Zamítnout']] as [Decision,string][]).map(([value,label]) => <button key={value} type="button" disabled={locked} aria-pressed={article.decision === value && !article.decision_stale} onClick={event => { event.currentTarget.closest('details')?.removeAttribute('open'); void decide(article,value) }}>{label}</button>)}</div></details>
    </div>
    {article.decision === 'selected' && !article.decision_stale && article.current_revision_id && <RelatedLyrics key={article.id} article={article} open={onCreateText} disabled={locked} />}
    <details className="reader-info"><summary>Další informace</summary><dl>
      <div><dt>Zdroj</dt><dd>{article.feed_title}</dd></div>
      <div><dt>Stav</dt><dd>{article.decision_stale ? 'Změněno' : article.decision ? decisions[article.decision] : 'K rozhodnutí'}</dd></div>
      {article.published_at && <div><dt>Publikováno</dt><dd><time dateTime={article.published_at}>{new Date(article.published_at).toLocaleDateString('cs-CZ')}</time></dd></div>}
      {article.summary?.trim() && <div><dt>Slov v náhledu</dt><dd>{article.summary.trim().split(/\s+/u).length}</dd></div>}
    </dl></details>
    {<ArticleHistory key={`${article.id}-${article.decision}-${article.decision_stale}-${article.decision_origin}`} articleId={article.id} />}
</> : <div className="mail-empty"><Newspaper size={30}/><strong>{targetId ? "Zpráva není dostupná nebo už neexistuje." : "Vyberte zprávu pro čtení."}</strong></div>}</section></div>
  return <>
    {notice && <p role="status">{notice}</p>}{error && <p role="alert" className="error-message">{error}{visible.length > 0 && ' Zobrazené zprávy jsou poslední známé a nemusí být aktuální.'}</p>}{uncertain && <button type="button" className="subtle-button enabled-button" disabled={loading || busy} onClick={() => setRevision(current => current + 1)}>Obnovit stav zpráv</button>}
    {loading && (!selectedOnly || !visible.length) ? <p role="status">Načítání zpráv…</p> : visible.length === 0 ? !error && <p>{selectedOnly ? 'Zatím nejsou načtené žádné zprávy.' : 'Žádné zprávy neodpovídají výběru.'}</p> : <ul className="article-list">{visible.map(article => <li key={article.id}>
    {!selectedOnly && <label className="article-check"><input type="checkbox" checked={checked.includes(article.id)} disabled={busy} onChange={event => setChecked(current => event.target.checked ? [...current, article.id] : current.filter(id => id !== article.id))} /> <span>Označit pro hromadnou akci<span className="sr-only">: {article.title}</span></span></label>}
    <div className="article-meta"><span>{article.feed_title}</span>{article.published_at && <time dateTime={article.published_at}>{new Date(article.published_at).toLocaleString('cs-CZ')}</time>}</div>
    <h3>{safeArticleUrl(article.url) ? <a href={safeArticleUrl(article.url)!} target="_blank" rel="noopener noreferrer">{article.title}</a> : article.title}</h3>
    {!selectedOnly && article.summary && <p className="reader-summary">{article.summary}</p>}
    {article.decision_origin === 'automatic' && <p>Vybráno pravidlem zdroje.</p>}
    {article.decision_origin === 'agent' && <p>Rozhodnutí přes agentní API.</p>}
    {!selectedOnly && article.decision_stale && <p className="revision-warning">Znění zprávy se změnilo nebo není známé znění původního rozhodnutí. Před dalším zpracováním rozhodnutí potvrďte znovu.</p>}
    {!selectedOnly && <div className="feed-actions" aria-label={`Rozhodnutí pro zprávu ${article.title}`}>
      {([['selected', 'Vybrat'], ['deferred', 'Odložit'], ['rejected', 'Zamítnout']] as [Decision, string][]).map(([value, label]) => <button key={value} type="button" className="subtle-button enabled-button" disabled={busy} aria-pressed={article.decision === value && !article.decision_stale} onClick={() => void decide(article, value)}>{label}</button>)}
    </div>}
    {article.decision === "selected" && !article.decision_stale && article.current_revision_id && <button type="button" className="subtle-button enabled-button" disabled={locked} aria-label={"Vytvořit text ke zprávě " + article.title} onClick={() => onCreateText(article)}>Vytvořit text</button>}
    {selectedOnly && article.decision === 'selected' && !article.decision_stale && article.current_revision_id && <RelatedLyrics key={article.id} article={article} open={onCreateText} disabled={locked} />}
    {!selectedOnly && <ArticleHistory key={`${article.id}-${article.decision}-${article.decision_stale}-${article.decision_origin}`} articleId={article.id} />}
  </li>)}</ul>}
    {!selectedOnly && <div className="article-pagination"><button className="subtle-button enabled-button" type="button" disabled={loading || busy || page === 0} onClick={() => setPage(current => current - 1)}>Předchozí</button><span>Strana {page + 1}</span><button className="subtle-button enabled-button" type="button" disabled={loading || busy || articles.length <= pageSize} onClick={() => setPage(current => current + 1)}>Další</button></div>}
  </>
}

function PreservedFeedRow({ visible, render }: { visible: boolean; render: () => ReactNode }) {
  const [visited, setVisited] = useState(visible)
  const [focused, setFocused] = useState(false)
  useEffect(() => { if (visible) setVisited(true) }, [visible])
  return visible || visited ? <li hidden={!visible && !focused} onFocusCapture={() => setFocused(true)} onBlurCapture={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocused(false) }}>
    {!visible && focused && <p role="status">Zdroj již neodpovídá filtru; zůstane zobrazený, dokud z něj neodejdete.</p>}{render()}
  </li> : null
}

function SourcesPanel({ manageRequest, onCreateSong, onCreateText, onDirtyChange, attentionOnOpen, active, targetId, onLeaveTarget }: { manageRequest: number; onCreateSong: (article: Article) => void; active: boolean; onCreateText: (article: Article, focusLyrics?: boolean) => void; onDirtyChange: (dirty: boolean) => void; attentionOnOpen: boolean; targetId: string | null; onLeaveTarget: () => void }) {
  const [feeds, setFeeds] = useState<Feed[]>([])
  const [managing, setManaging] = useState(attentionOnOpen)
  useEffect(() => { if (manageRequest) setManaging(true) }, [manageRequest])
  const originalList = useRef<HTMLDivElement>(null)
  const sourcesHeading = useRef<HTMLHeadingElement>(null)
  const previousListFocus = useRef<HTMLElement | null>(null)
  const directList = useRef<HTMLDivElement>(null)
  useEffect(() => { if (targetId) setManaging(false) }, [targetId])
  useEffect(() => {
    if (!targetId || !active || managing) return
    const frame = requestAnimationFrame(() => {
      const back = directList.current?.querySelector<HTMLButtonElement>('.direct-back')
      if (back) { back.focus({ preventScroll: true }); back.scrollIntoView({ block: 'nearest' }) }
    })
    return () => cancelAnimationFrame(frame)
  }, [targetId, active, managing])
  function leaveTarget() {
    onLeaveTarget()
    requestAnimationFrame(() => {
      const candidates = [previousListFocus.current && originalList.current?.contains(previousListFocus.current) ? previousListFocus.current : null, originalList.current?.querySelector<HTMLElement>('.mail-row[aria-current="true"]'), originalList.current?.querySelector<HTMLElement>('.mail-detail .mail-back'), originalList.current?.querySelector<HTMLElement>('.mail-search input')]
      candidates.find(element => element && element.getClientRects().length > 0 && !element.matches(':disabled'))?.focus({ preventScroll: true })
    })
  }
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [errorScope, setErrorScope] = useState<'add' | 'list'>('list')
  const [mutationUncertain, setMutationUncertain] = useState(false)
  const [title, setTitle] = useState('')
  const [url, setUrl] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const [editVersion, setEditVersion] = useState<number | null>(null)
  const [feedQuery, setFeedQuery] = useState('')
  const [feedFilter, setFeedFilter] = useState<'all' | 'paused' | 'problem'>(attentionOnOpen ? 'problem' : 'all')
  useEffect(() => { if (attentionOnOpen) { setManaging(true); setFeedFilter('problem'); const id = requestAnimationFrame(() => document.getElementById('feed-filter')?.focus()); return () => cancelAnimationFrame(id) } }, [attentionOnOpen])
  const [feedPage, setFeedPage] = useState(0)
  const [editTitle, setEditTitle] = useState('')
  const [editUrl, setEditUrl] = useState('')
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const cancelDeleteButton = useRef<HTMLButtonElement>(null)
  useLayoutEffect(() => { if (confirmDelete) cancelDeleteButton.current?.focus() }, [confirmDelete])
  const [deleteVersion, setDeleteVersion] = useState<number | null>(null)
  const [articleVersion, setArticleVersion] = useState(0)
  const [notice, setNotice] = useState('')
  const [importFile, setImportFile] = useState<File | null>(null)
  const [fileKey, setFileKey] = useState(0)
  const [importNotice, setImportNotice] = useState('')
  const [importError, setImportError] = useState('')
  const [newArticlesAvailable, setNewArticlesAvailable] = useState(false)
  const [monitorError, setMonitorError] = useState(false)
  const dirtyRules = useRef(new Set<string>())
  const [hasRuleDraft, setHasRuleDraft] = useState(false)
  const setRuleDirty = useCallback((id: string, dirty: boolean) => {
    if (dirty) dirtyRules.current.add(id); else dirtyRules.current.delete(id)
    setHasRuleDraft(dirtyRules.current.size > 0)
  }, [])
  useEffect(() => { onDirtyChange(hasRuleDraft || Boolean(title || url || editing || importFile)) }, [hasRuleDraft, title, url, editing, importFile, onDirtyChange])
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])
  function confirmDiscardRule(id?: string) {
    const hasDraft = id ? dirtyRules.current.has(id) : dirtyRules.current.size > 0
    return !hasDraft || window.confirm('Máte neuložené pravidlo výběru zpráv nebo probíhá jeho ukládání. Chcete pokračovat a případně zahodit změny?')
  }
  const feedRequestNumber = useRef(0)
  const feedVersions = useRef<Map<string, string | null> | null>(null)

  async function loadFeeds(signal?: AbortSignal) {
    return (await feedRequest('/api/v1/feeds/attention-list', { signal, cache: 'no-store' })).json()
  }

  function acceptFeeds(value: unknown, notify: boolean) {
    if (!Array.isArray(value) || !value.every(item => typeof item === 'object' && item !== null && typeof item.id === 'string' && typeof item.title === 'string' && typeof item.url === 'string' && typeof item.enabled === 'boolean' && typeof item.attention_required === 'boolean' && Number.isInteger(item.configuration_version) && item.configuration_version >= 0 && (item.last_fetched_at === null || typeof item.last_fetched_at === 'string'))) throw new Error('Odpověď serveru není platná.')
    const next = value as Feed[]
    const versions = new Map(next.map(item => [item.id, item.last_fetched_at]))
    const previous = feedVersions.current
    if (notify && previous && (versions.size !== previous.size || [...versions].some(([id, date]) => !previous.has(id) || previous.get(id) !== date))) setNewArticlesAvailable(true)
    feedVersions.current = versions
    setFeeds(next); setMonitorError(false)
  }

  async function refresh(signal?: AbortSignal, notify = true, resolveUnknown = false) {
    const request = ++feedRequestNumber.current
    setLoading(true)
    try {
      const requestSignal = signal ? AbortSignal.any([signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000)
      const result = await loadFeeds(requestSignal)
      if (signal?.aborted || request !== feedRequestNumber.current) return
      acceptFeeds(result, notify)
      if (!mutationUncertain || resolveUnknown) setError('')
      if (resolveUnknown) { setMutationUncertain(false); setImportError('') }
    } catch (err) {
      if (!signal?.aborted && request === feedRequestNumber.current) { setErrorScope('list'); setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Backend není dostupný.') }
    } finally {
      if (!signal?.aborted && request === feedRequestNumber.current) setLoading(false)
    }
  }

  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    void refresh(controller.signal)
    return () => controller.abort()
  }, [active])

  useEffect(() => {
    if (!active || busy || loading || hasRuleDraft) return
    const controller = new AbortController()
    let running = false
    async function check() {
      if (running || document.visibilityState !== 'visible') return
      running = true
      const request = ++feedRequestNumber.current
      try {
        const value = await loadFeeds(AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]))
        if (!controller.signal.aborted && !dirtyRules.current.size && request === feedRequestNumber.current) acceptFeeds(value, true)
      } catch {
        if (!controller.signal.aborted && request === feedRequestNumber.current) setMonitorError(true)
      } finally { running = false }
    }
    const timer = window.setInterval(() => void check(), 30000)
    const visible = () => { if (document.visibilityState === 'visible') void check() }
    document.addEventListener('visibilitychange', visible)
    return () => { controller.abort(); window.clearInterval(timer); document.removeEventListener('visibilitychange', visible) }
  }, [active, busy, loading, hasRuleDraft])

  function reloadArticles() { setNewArticlesAvailable(false); setArticleVersion(value => value + 1) }

  async function mutate(path: string, options: RequestInit, scope: 'add' | 'list' = 'list') {
    if (mutationUncertain || !confirmDiscardRule()) return false
    setBusy(true); setErrorScope(scope)
    setError('')
    try {
      const response = await fetch(path, { ...options, signal: AbortSignal.timeout(10000) })
      if (!response.ok) {
        if (response.status >= 500) throw new TypeError('Výsledek změny není známý.')
        const body: unknown = await response.json().catch(() => null)
        throw new Error(typeof body === 'object' && body !== null && 'detail' in body && typeof body.detail === 'string' ? body.detail : 'Změnu nelze uložit.')
      }
      await refresh()
      return true
    } catch (err) {
      const unknown = err instanceof TypeError || (err instanceof DOMException && err.name === 'TimeoutError')
      if (unknown) setMutationUncertain(true)
      setError(unknown ? 'Výsledek změny není známý. Obnovte seznam zdrojů a ověřte stav před dalším pokusem.' : err instanceof Error ? err.message : 'Změnu nelze uložit.')
      return false
    } finally { setBusy(false) }
  }

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (await mutate('/api/v1/feeds', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title, url }) }, 'add')) {
      setTitle(''); setUrl('')
    }
    requestAnimationFrame(() => document.getElementById('feed-title')?.focus())
  }

  function focusFeedControl(id: string, editing: boolean) {
    requestAnimationFrame(() => {
      const target = document.getElementById(`${editing ? 'edit' : 'feed-edit'}-${id}`)
      const fallback = document.getElementById('feed-search')
      const visible = (element: HTMLElement | null) => element && element.getClientRects().length > 0 && !element.matches(':disabled')
      if (visible(target)) target?.focus()
      else if (visible(fallback)) fallback?.focus()
    })
  }

  async function setFeed(feed: Feed, values: { title?: string; url?: string; enabled?: boolean; refresh_interval_minutes?: number | null }) {
    const expectedVersion = editing === feed.id ? editVersion : feed.configuration_version
    if (expectedVersion === null) { setErrorScope('list'); setError('Verzi zdroje nelze ověřit. Obnovte seznam.'); return }
    if (await mutate(`/api/v1/feeds/${encodeURIComponent(feed.id)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...values, expected_version: expectedVersion }) })) { if (editing === feed.id) focusFeedControl(feed.id, false); setEditing(null); setEditVersion(null) }
    else if (editing === feed.id) focusFeedControl(feed.id, true)
  }

  async function remove(feed: Feed) {
    if (deleteVersion === null) { setErrorScope('list'); setError('Verzi zdroje nelze ověřit. Obnovte seznam.'); return }
    if (await mutate(`/api/v1/feeds/${encodeURIComponent(feed.id)}?expected_version=${deleteVersion}`, { method: 'DELETE' })) {
      setConfirmDelete(null); setDeleteVersion(null)
      requestAnimationFrame(() => document.getElementById('feed-search')?.focus())
    } else {
      requestAnimationFrame(() => { if (cancelDeleteButton.current && !cancelDeleteButton.current.disabled) cancelDeleteButton.current.focus(); else sourcesHeading.current?.focus() })
    }
  }

  async function fetchArticles(feed: Feed) {
    if (mutationUncertain || !confirmDiscardRule()) return
    setBusy(true); setErrorScope('list'); setError(''); setNotice(`Načítám zdroj ${feed.title}…`)
    try {
      const response = await feedRequest(`/api/v1/feeds/${encodeURIComponent(feed.id)}/refresh`, { method: 'POST' })
      const result: { added: number; auto_selected: number; updated: number; changed: number; selections_stale: number; conflicts: number; unchanged: boolean } = await response.json()
      setNotice(result.unchanged ? 'Zdroj se od posledního načtení nezměnil.' : `Nové položky: ${result.added}, z toho vybráno pravidlem: ${result.auto_selected}. Již uložené položky: ${result.updated}. Změněné zprávy: ${result.changed}. Nově k potvrzení výběru: ${result.selections_stale}. Nerozhodnuté duplicity: ${result.conflicts}.`)
      setNewArticlesAvailable(false)
      setArticleVersion(current => current + 1)
      await refresh(undefined, false)
    } catch (err) {
      const message = err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Zdroj se nepodařilo načíst.'
      setNotice('')
      // The failed request can still have saved a diagnostic. Refresh the
      // source list without hiding the original error or retrying the write.
      const request = ++feedRequestNumber.current
      try {
        const value = await loadFeeds(AbortSignal.timeout(10000))
        if (request === feedRequestNumber.current) acceptFeeds(value, false)
      } catch { if (request === feedRequestNumber.current) setMonitorError(true) }
      setError(message)
    }
    finally { setBusy(false) }
  }

  async function importSources(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!importFile || mutationUncertain || !confirmDiscardRule()) return
    setBusy(true); setImportError(''); setImportNotice('')
    let sent = false
    try {
      if (importFile.size > 512 * 1024) throw new Error('Soubor OPML může mít nejvýše 512 kB.')
      let content: string
      try { content = new TextDecoder('utf-8', { fatal: true }).decode(await importFile.arrayBuffer()) }
      catch { throw new Error('Soubor nelze přečíst jako UTF-8.') }
      sent = true
      const response = await fetch('/api/v1/feeds/import-opml', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ content }), signal: AbortSignal.timeout(10000) })
      if (!response.ok) {
        if (response.status >= 500) throw new TypeError('Výsledek importu není známý.')
        const body: unknown = await response.json().catch(() => null)
        throw new Error(typeof body === 'object' && body !== null && 'detail' in body && typeof body.detail === 'string' ? body.detail : 'Import se nepodařil.')
      }
      const result: { added: number; skipped: number } = await response.json()
      if (!Number.isSafeInteger(result.added) || result.added < 0 || !Number.isSafeInteger(result.skipped) || result.skipped < 0) throw new TypeError('Výsledek importu není známý.')
      setImportNotice(`Import dokončen: přidáno ${result.added}, přeskočeno ${result.skipped}.`)
      setImportFile(null); setFileKey(current => current + 1)
      await refresh()
    } catch (err) {
      const unknown = sent && (err instanceof TypeError || err instanceof SyntaxError || (err instanceof DOMException && err.name === 'TimeoutError'))
      if (unknown) setMutationUncertain(true)
      setImportError(unknown ? 'Výsledek importu není známý. Obnovte seznam zdrojů a ověřte stav před dalším pokusem.' : err instanceof Error ? err.message : 'Import se nepodařil.')
    }
    finally { setBusy(false) }
  }

  const feedNeedle = feedQuery.trim().toLocaleLowerCase('cs-CZ')
  const matchesFeed = (feed: Feed) => (!feedNeedle || `${feed.title}\n${feed.url}`.toLocaleLowerCase('cs-CZ').includes(feedNeedle)) &&
    (feedFilter === 'all' || (feedFilter === 'paused' ? !feed.enabled : feed.attention_required))
  const matchingFeeds = feeds.filter(matchesFeed)
  const maxFeedPage = Math.max(0, Math.ceil(matchingFeeds.length / 25) - 1)
  const currentFeedPage = Math.min(feedPage, maxFeedPage)
  const pageFeedIds = new Set(matchingFeeds.slice(currentFeedPage * 25, (currentFeedPage + 1) * 25).map(feed => feed.id))
  useEffect(() => { setFeedPage(page => Math.min(page, maxFeedPage)) }, [maxFeedPage])

  return <>
    <div hidden={!managing} data-section-scope><div className="mail-title"><h1 ref={sourcesHeading} tabIndex={-1}>Správa zdrojů</h1><button type="button" onClick={() => { setManaging(false); requestAnimationFrame(() => originalList.current?.querySelector<HTMLButtonElement>('.news-page-heading button[aria-label="Spravovat zdroje"]')?.focus()) }}>Zpět na zprávy</button></div><SectionJump />
    <div className="sources-grid">
      <section className="panel" aria-labelledby="add-feed-title"><div className="panel-heading"><div className="heading-icon"><Rss size={20} aria-hidden /><h2 id="add-feed-title">Přidat RSS nebo Atom zdroj</h2></div></div>
        <form className="feed-form" onSubmit={add}>
          <label htmlFor="feed-title">Název zdroje</label><input id="feed-title" value={title} onChange={event => setTitle(event.target.value)} required maxLength={300} placeholder="Například Zpravodajství" aria-describedby={error && errorScope === 'add' ? 'feed-add-error' : undefined} />
          <label htmlFor="feed-url">Adresa zdroje</label><input id="feed-url" type="url" value={url} onChange={event => setUrl(event.target.value)} required maxLength={2048} placeholder="https://example.org/rss" />
          <p>Automatická obnova každých 10 minut. Interval lze změnit.</p>{error && errorScope === 'add' && <p id="feed-add-error" role="alert" className="error-message">{error}</p>}
          <button className="primary-button" type="submit" disabled={busy || loading || mutationUncertain}>Přidat zdroj</button>
        </form>
      </section>
      <section className="panel" aria-labelledby="feeds-title"><div className="panel-heading"><div className="heading-icon"><Newspaper size={20} aria-hidden /><h2 id="feeds-title">Uložené zdroje</h2></div><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => { if (confirmDiscardRule()) void refresh(undefined, true, true) }}>Obnovit seznam</button></div>
        <div className="feed-list">
          <div className="article-filters">
            <label htmlFor="feed-search">Hledat zdroj podle názvu nebo adresy<input id="feed-search" type="search" maxLength={300} value={feedQuery} disabled={busy} onChange={event => { setFeedQuery(event.target.value); setFeedPage(0) }} /></label>
            <label htmlFor="feed-filter">Stav zdroje<select id="feed-filter" value={feedFilter} disabled={busy} onChange={event => { setFeedFilter(event.target.value as typeof feedFilter); setFeedPage(0) }}><option value="all">Všechny zdroje</option><option value="paused">Pozastavené</option><option value="problem">Zapnuté vyžadující kontrolu</option></select></label>
          </div>
          {!loading && !error && <><p>Filtru odpovídá {matchingFeeds.length} z {feeds.length} zdrojů. Hledání rozlišuje diakritiku.{(editing || confirmDelete) && ' Rozpracovaná úprava nebo potvrzení zůstává viditelné.'}</p><div className="article-pagination"><button type="button" disabled={busy || currentFeedPage === 0} onClick={() => setFeedPage(currentFeedPage - 1)}>Předchozí zdroje</button><span>Strana {currentFeedPage + 1} z {maxFeedPage + 1}</span><button type="button" disabled={busy || currentFeedPage >= maxFeedPage} onClick={() => setFeedPage(currentFeedPage + 1)}>Další zdroje</button></div></>}
          {error && errorScope === 'list' && <p role="alert" className="error-message">{error}</p>}
          {notice && <p role="status">{notice}</p>}
          {loading && !feeds.length ? <p role="status">Načítání zdrojů…</p> : !loading && !error && feeds.length === 0 ? <p>Žádné zdroje zatím nejsou uložené.</p> : null}
          {!loading && !error && feeds.length > 0 && matchingFeeds.length === 0 && <p>Aktuálně žádný zdroj filtru neodpovídá. Stav se mohl mezitím změnit.</p>}
          <ul>{feeds.map(feed => <PreservedFeedRow key={feed.id} visible={pageFeedIds.has(feed.id) || editing === feed.id || confirmDelete === feed.id} render={() => (
            editing === feed.id ? <form onSubmit={event => { event.preventDefault(); void setFeed(feed, { title: editTitle, url: editUrl }) }} className="edit-feed"><label htmlFor={`edit-${feed.id}`}>Název zdroje</label><input id={`edit-${feed.id}`} value={editTitle} onChange={event => setEditTitle(event.target.value)} required maxLength={300} /><label htmlFor={`edit-url-${feed.id}`}>Adresa zdroje</label><input id={`edit-url-${feed.id}`} type="url" value={editUrl} onChange={event => setEditUrl(event.target.value)} required maxLength={2048} /><p>Adresu lze změnit pouze u zdroje, ze kterého zatím nejsou uložené zprávy.</p>{editVersion !== feed.configuration_version && <div role="alert"><p>Zdroj se mezitím změnil. Aktuální název: {feed.title}; adresa: {feed.url}. Váš rozepsaný návrh zůstává zachován.</p><button type="button" disabled={busy || loading} onClick={() => { setEditVersion(feed.configuration_version); focusFeedControl(feed.id, true) }}>Použít aktuální verzi pro můj návrh</button></div>}<div className="feed-actions"><button className="subtle-button enabled-button" disabled={busy || mutationUncertain}>Uložit</button><button type="button" className="subtle-button enabled-button" onClick={() => { setEditing(null); focusFeedControl(feed.id, false) }} disabled={busy}>Zrušit</button></div></form> : <><div className="feed-row-title"><strong>{feed.title}</strong><span className="tag">{feed.enabled ? 'Zapnutý' : 'Pozastavený'}</span></div><p className="feed-url">{feed.url}</p><label className="schedule-label">Automatická obnova<select value={feed.refresh_interval_minutes ?? ''} disabled={busy || mutationUncertain} onChange={event => void setFeed(feed, { refresh_interval_minutes: event.target.value ? Number(event.target.value) : null })} aria-label={`Automatická obnova zdroje ${feed.title}`}><option value="">Ručně</option>{feed.refresh_interval_minutes !== null && ![10, 15, 30, 60, 360, 1440].includes(feed.refresh_interval_minutes) && <option value={feed.refresh_interval_minutes}>Každých {feed.refresh_interval_minutes} minut</option>}<option value="10">Každých 10 minut</option><option value="15">Každých 15 minut</option><option value="30">Každých 30 minut</option><option value="60">Každou hodinu</option><option value="360">Každých 6 hodin</option><option value="1440">Každých 24 hodin</option></select></label>{feed.next_refresh_at && feed.enabled && <p>Další obnova nejdříve {new Date(feed.next_refresh_at).toLocaleString('cs-CZ')}.</p>}{feed.last_refresh_error && <p className="error-message">Poslední neúspěšné načtení: {feed.last_refresh_error}</p>}{feed.last_refresh_conflicts !== null && feed.last_refresh_conflicts > 0 && <p className="error-message">Počet položek s nejasným přiřazením při posledním úplném načtení: {feed.last_refresh_conflicts}. Zdroj zkontrolujte; zprávy se neslučují automaticky.</p>}<FeedSelectionRule feedId={feed.id} onDirtyChange={setRuleDirty} /><FeedConflicts feedId={feed.id} onCount={value => setFeeds(current => current.map(item => item.id === feed.id ? { ...item, last_refresh_conflicts: value } : item))} onArticlesChanged={() => setArticleVersion(value => value + 1)} />{confirmDelete === feed.id ? <div className="delete-confirm" role="group" aria-label={`Potvrzení odstranění zdroje ${feed.title}`}><p>Opravdu odstranit tento zdroj? Zdroj s uloženými zprávami nelze smazat.</p><div className="feed-actions"><button className="subtle-button enabled-button" type="button" disabled={busy} onClick={() => { setConfirmDelete(null); requestAnimationFrame(() => { const button = document.getElementById(`feed-delete-${feed.id}`) as HTMLButtonElement | null; if (button && !button.disabled && button.getClientRects().length) button.focus(); else sourcesHeading.current?.focus() }) }} ref={cancelDeleteButton}>Zrušit</button><button className="subtle-button enabled-button" type="button" disabled={busy || mutationUncertain} onClick={() => void remove(feed)}>Potvrdit odstranění</button></div></div> : <div className="feed-actions"><button className="subtle-button enabled-button" type="button" disabled={busy || mutationUncertain || !feed.enabled} onClick={() => void fetchArticles(feed)} aria-label={`Načíst zprávy ze zdroje ${feed.title}`}>Načíst zprávy</button><button className="subtle-button enabled-button" type="button" disabled={busy || mutationUncertain} onClick={() => { if (!confirmDiscardRule(feed.id)) return; setEditing(feed.id); setEditVersion(feed.configuration_version); setEditTitle(feed.title); setEditUrl(feed.url); focusFeedControl(feed.id, true) }} id={`feed-edit-${feed.id}`} aria-label={`Upravit zdroj ${feed.title}`}>Upravit</button><button className="subtle-button enabled-button" type="button" disabled={busy || mutationUncertain} onClick={() => void setFeed(feed, { enabled: !feed.enabled })} aria-label={`${feed.enabled ? 'Pozastavit' : 'Zapnout'} zdroj ${feed.title}`}>{feed.enabled ? 'Pozastavit' : 'Zapnout'}</button><button className="subtle-button enabled-button" type="button" disabled={busy || mutationUncertain} onClick={() => { setDeleteVersion(feed.configuration_version); setConfirmDelete(feed.id) }} id={`feed-delete-${feed.id}`} aria-label={`Odstranit zdroj ${feed.title}`}>Odstranit</button></div>}</>
          )} />)}</ul>
        </div>
      </section>
    </div>
    <section className="panel opml-panel" aria-labelledby="opml-title"><div className="panel-heading"><div className="heading-icon"><Rss size={20} aria-hidden /><h2 id="opml-title">Přenos seznamu zdrojů</h2></div></div>
      <form className="opml-form" onSubmit={importSources}><label htmlFor="opml-file">Soubor OPML v UTF-8</label><input key={fileKey} id="opml-file" type="file" accept=".opml,.xml,text/xml,application/xml,text/x-opml" onChange={event => setImportFile(event.target.files?.[0] ?? null)} /><button type="submit" className="subtle-button enabled-button" disabled={busy || mutationUncertain || !importFile}>Importovat zdroje</button><a className="subtle-button enabled-button opml-export" href="/api/v1/feeds/export-opml" download>Exportovat zdroje</a><a className="subtle-button enabled-button opml-export" href="/api/v1/feeds/export-opml-parts" download>Exportovat po částech (ZIP)</a></form>
      {importNotice && <p role="status">{importNotice}</p>}{importError && <p role="alert" className="error-message">{importError}</p>}
      <p>Nově importované zdroje se automaticky obnovují každých 10 minut. Existující zdroje si ponechají své nastavení. Jeden soubor může mít nejvýše 1 000 zdrojů a 512 kB. Rozdělený export podporuje nejvýše 10 000 zdrojů a obsahuje soubory OPML v ZIPu; nejprve je rozbalte a potom postupně importujte. Přenášejí se názvy a adresy, nikoli uložené zprávy nebo stav pozastavení.</p>
    </section>
    </div><section hidden={managing} className="mail-page">{newArticlesAvailable && <p role="status">Zdroje se mezitím načetly nebo změnily.  <button type="button" onClick={reloadArticles}>Načíst změny</button></p>}{monitorError && <p role="status">Průběžnou kontrolu zdrojů se nepodařilo načíst. Zkuste obnovit seznam zdrojů.</p>}<div ref={originalList} className="mail-list-preserved" hidden={!!targetId} onFocusCapture={event => { previousListFocus.current = event.target as HTMLElement }}><ArticleList onCreateSong={onCreateSong} active={active && !targetId} version={articleVersion} feeds={feeds} onCreateText={onCreateText} manageSources={() => { setManaging(true); requestAnimationFrame(() => sourcesHeading.current?.focus()) }} /></div>{targetId && <div ref={directList} className="mail-direct-container"><ArticleList onCreateSong={onCreateSong} key={targetId} active={active} version={articleVersion} targetId={targetId} onLeaveTarget={leaveTarget} onCreateText={onCreateText} /></div>}</section>

  </>
}

function App() {
  const songs = useSongStudio()
  const [presetRequest, setPresetRequest] = useState(0)
  const [openStyleCatalog, setOpenStyleCatalog] = useState(false)
  const [trackLyricRequest, setTrackLyricRequest] = useState<{ id: string } | null>(null)
  const [trackModel, setTrackModel] = useState<string>()
  const [textStyleRequest, setTextStyleRequest] = useState<TextStyleRequest | null>(null)
  const [savedTextStyle, setSavedTextStyle] = useState<CreationSet | null>(null)
  const [styleReturnRequest, setStyleReturnRequest] = useState(0)
  const [manageRequest, setManageRequest] = useState(0)
  const [operationalNotices, setOperationalNotices] = useState<OperationalNotice[]>([])
  const [sessionExpired, setSessionExpired] = useState(false)
  const [sessionCheck, setSessionCheck] = useState<'idle' | 'checking' | 'error'>('idle')
  const sessionExpiredRef = useRef(false)
  useEffect(() => {
    const controller = new AbortController()
    const enabled = location.hostname === 'newsrs.localhost' && location.port === '18765'
    let lastSent = -Infinity
    const activity = (event: Event) => {
      if (!enabled || sessionExpiredRef.current || !event.isTrusted || document.visibilityState !== 'visible') return
      const now = performance.now()
      if (now - lastSent < 60000) return
      lastSent = now
      void fetch('/auth/activity', { method:'POST', signal:AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]) })
        .then(response => {
          if (controller.signal.aborted) return
          if (response.status === 401) { sessionExpiredRef.current = true; setSessionExpired(true) }
          else if (!response.ok) lastSent = performance.now() - 55000
        })
        .catch(() => { if (!controller.signal.aborted) lastSent = performance.now() - 55000 })
    }
    document.addEventListener('pointerdown', activity, true)
    document.addEventListener('click', activity, true)
    document.addEventListener('keydown', activity, true)
    document.addEventListener('input', activity, true)
    document.addEventListener('wheel', activity, { capture:true, passive:true })
    return () => {
      controller.abort()
      document.removeEventListener('pointerdown', activity, true)
      document.removeEventListener('click', activity, true)
      document.removeEventListener('keydown', activity, true)
      document.removeEventListener('input', activity, true)
      document.removeEventListener('wheel', activity, true)
    }
  }, [])
  async function resumeSession() {
    if (sessionCheck === 'checking') return
    setSessionCheck('checking')
    try {
      const response = await fetch('/auth/activity', { method:'POST', signal:AbortSignal.timeout(10000), cache:'no-store' })
      if (!response.ok) throw new Error('session unavailable')
      sessionExpiredRef.current = false; setSessionExpired(false); setSessionCheck('idle')
    } catch { setSessionCheck('error') }
  }
  const [backend, setBackend] = useState<BackendState>('loading')
  const [backendNotice, setBackendNotice] = useState('')
  const lastBackendNotice = useRef<'connected' | 'unavailable' | null>(null)
  const [theme, setTheme] = useState(readTheme)
  const [page, setPage] = useState<AppPage>('overview')
  const [sourceDirty, setSourceDirty] = useState(false)
  const [streamDirty, setStreamDirty] = useState(false)
  const [streamInitialArea, setStreamInitialArea] = useState<'operation' | 'profiles' | 'scenes'>('operation')
  const [musicDirty, setMusicDirty] = useState(false)
  const musicDraft = useRef<MusicDraft | null>(null)
  const preserveMusicDraft = useCallback((value: MusicDraft) => { musicDraft.current = value }, [])
  useEffect(() => {
    if (page === 'music' || page === 'library') return
    const guard = (event: BeforeUnloadEvent) => {
      if (musicDraft.current?.dirty) { event.preventDefault(); event.returnValue = '' }
    }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [page])
  const [pendingTrackDecision, setPendingTrackDecisionState] = useState(readPendingTrackDecision)
  const setPendingTrackDecision = useCallback((value: PendingTrackDecision | null) => {
    if (value) sessionStorage.setItem(trackDecisionKey, JSON.stringify(value))
    else sessionStorage.removeItem(trackDecisionKey)
    setPendingTrackDecisionState(value)
  }, [])
  const [lyricDirty, setLyricDirty] = useState(false)
  const [lyricUnknownOutcome, setLyricUnknownOutcomeState] = useState(() => {
    try { return sessionStorage.getItem(lyricMutationKey) !== null || sessionStorage.getItem('newsrs-lyric-mutation-needs-check') === '1' } catch { return false }
  })
  const setLyricUnknownOutcome = useCallback((value: boolean) => {
    setLyricUnknownOutcomeState(value)
    try {
      if (value) sessionStorage.setItem('newsrs-lyric-mutation-needs-check', '1')
      else sessionStorage.removeItem('newsrs-lyric-mutation-needs-check')
    } catch { /* Při nedostupném úložišti zůstává upozornění v paměti. */ }
  }, [])
  const [lyricMutationPending, setLyricMutationPending] = useState(false)
  const [lyricDetachedError, setLyricDetachedError] = useState('')
  useEffect(() => {
    if (!sourceDirty) return
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [sourceDirty])
  const [promptDirty, setPromptDirty] = useState(false)
  const [articleHandoff, setArticleHandoff] = useState<ArticleHandoff | null>(null)
  const [musicHandoff, setMusicHandoff] = useState<MusicHandoff | null>(null)
  const [musicModel, setMusicModel] = useState<string | undefined>()
  const [preparedSet, setPreparedSet] = useState<PreparedSet | null>(null)
  const [playlistReviewOnOpen,setPlaylistReviewOnOpen] = useState(false)
  const [musicQueueOnOpen,setMusicQueueOnOpen] = useState<'attention'|'queued'|'running'|'cancel_requested'|''>('')
  const [sourcesAttentionOnOpen, setSourcesAttentionOnOpen] = useState(false)
  const [sourcesVisited, setSourcesVisited] = useState(false)
  const [textsVisited, setTextsVisited] = useState(false)
  const [settingsVisited, setSettingsVisited] = useState(false)
  const settingsRoot = useRef<HTMLDivElement>(null)
  const [focusedArticle, setFocusedArticle] = useState<string | null>(null)
  const [reviewTargetOnOpen, setReviewTargetOnOpen] = useState<ReviewTarget | null>(null)
  const mainRef = useRef<HTMLElement>(null)
  const initialPage = useRef(true)
  useLayoutEffect(() => {
    const main = mainRef.current
    if (!main || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const animations = Array.from(main.children).flatMap(element => {
      if (!(element instanceof HTMLElement) || element.hidden || element.matches('audio, dialog') || !element.getClientRects().length || typeof element.animate !== 'function') return []
      return [element.animate([{ opacity: .92 }, { opacity: 1 }], { duration: 160, easing: 'ease-out' })]
    })
    return () => animations.forEach(animation => animation.cancel())
  }, [page])
  const obs = useObsMonitor()
  const obsSnapshot = obs.state.snapshot
  const [obsClock, setObsClock] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setObsClock(Date.now()), 5000)
    const refresh = () => setObsClock(Date.now())
    window.addEventListener('focus', refresh); document.addEventListener('visibilitychange', refresh)
    return () => { window.clearInterval(timer); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh) }
  }, [])
  const freshObs = obsSnapshot && isObsSnapshotFresh(obsSnapshot.checked_at, obsClock) ? obsSnapshot : null
  const player = usePlaylistPlayback()
  const currentPlayer = useRef(player)
  currentPlayer.current = player
  useEffect(() => {
    // Native review previews remain available, but only one audio element in
    // this tab may play at a time. The playlist keeps its position when paused.
    const onAudioPlay = (event: Event) => {
      const target = event.target
      if (!(target instanceof HTMLAudioElement)) return
      const playback = currentPlayer.current
      if (target !== playback.audioRef.current && playback.phase === 'starting') playback.stop()
      document.querySelectorAll('audio').forEach(audio => { if (audio !== target && !audio.paused) audio.pause() })
    }
    document.addEventListener('play', onAudioPlay, true)
    return () => document.removeEventListener('play', onAudioPlay, true)
  }, [])
  const [queueOpen, setQueueOpen] = useState(false)
  const [queueClosing, setQueueClosing] = useState(false)
  const queueCloseTimer = useRef<number | null>(null)
  const queueButton = useRef<HTMLButtonElement>(null)
  const queueCloseButton = useRef<HTMLButtonElement>(null)
  const assignQueueCloseButton = useCallback((node: HTMLButtonElement | null) => {
    queueCloseButton.current = node
    if (node && queueOpen) node.focus()
  }, [queueOpen])
  const openQueueDrawer = () => {
    if (queueCloseTimer.current !== null) window.clearTimeout(queueCloseTimer.current)
    queueCloseTimer.current = null
    setQueueClosing(false)
    setQueueOpen(true)
  }
  const closeQueue = () => {
    setQueueOpen(false)
    queueButton.current?.focus()
    if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      setQueueClosing(true)
      queueCloseTimer.current = window.setTimeout(() => { setQueueClosing(false); queueCloseTimer.current = null }, 160)
    }
  }
  useEffect(() => () => { if (queueCloseTimer.current !== null) window.clearTimeout(queueCloseTimer.current) }, [])
  const showQueue = () => {
    if (page === 'playlist') queueButton.current?.click()
    else openQueueDrawer()
  }
  useLayoutEffect(() => { if (queueOpen && page !== 'playlist') queueCloseButton.current?.focus() }, [queueOpen, page])
  function navigate(next: typeof page) {
    if (page === 'stream' && next !== 'stream' && streamDirty && !window.confirm('Máte neuložené změny nebo neověřený výsledek uložení ve vysílání. Chcete přesto odejít?')) return false
    if ((page === 'music' || page === 'library') && next !== page && musicDirty && !window.confirm('Máte neuložený styl v knihovně nebo probíhá operace. Chcete přesto odejít?')) return false
    if (next === 'stream' && page !== 'stream') setStreamInitialArea('operation')
    if (next !== 'music') { setMusicHandoff(null); setMusicModel(undefined); setMusicQueueOnOpen('') }
    if (next !== 'playlist') setPlaylistReviewOnOpen(false)
    if (next !== 'sources') setSourcesAttentionOnOpen(false)
    if (next !== 'sources') setFocusedArticle(null)
    if (next !== page) { setQueueOpen(false); setQueueClosing(false); if (queueCloseTimer.current !== null) window.clearTimeout(queueCloseTimer.current); queueCloseTimer.current = null }
    setReviewTargetOnOpen(null)
    if (next === page) {
      mainRef.current?.focus({ preventScroll: true })
      mainRef.current?.scrollTo({ top: 0 })
    }
    if (next === 'sources') setSourcesVisited(true)
    if (next === 'prompts') setTextsVisited(true)
    else setTrackLyricRequest(null)
    if (next !== 'models') setTrackModel(undefined)
    if (next === 'settings') setSettingsVisited(true)
    else setTextStyleRequest(null)
    setPage(next)
    return true
  }
  function openText(article: Article, focusLyrics = false) {
    if (!article.current_revision_id || article.decision !== 'selected' || article.decision_stale) return
    if ((lyricDirty || promptDirty || lyricMutationPending) && !window.confirm('V Textech máte rozpracovaný formulář nebo probíhající zápis. Chcete předat jinou zprávu do formulářů? Rozepsané znění zůstane zachované.')) return
    if (navigate('prompts')) setArticleHandoff({ id: article.id, revisionId: article.current_revision_id, focusLyrics })
  }
  function openActivity(target: ActivityDestination, articleId?: string) {
    if (navigate(target)) setFocusedArticle(target === 'sources' ? articleId ?? null : null)
  }
  function openMusic(value: MusicHandoff) {
    if (navigate('music')) setMusicHandoff(value)
  }

  useLayoutEffect(() => {
    const titles: Record<typeof page, string> = { creation: 'Tvorba', library: 'Knihovna', overview: 'Přehled', sources: 'Zprávy', prompts: 'Texty a prompty', music: 'Generování a skladby', playlist: 'Playlist', stream: 'Stream a kvalita', models: 'Modely', statistics: 'Statistiky', settings: 'Nastavení' }
    document.title = `${titles[page]} — NewsRS`
    if (initialPage.current) { initialPage.current = false; return }
    mainRef.current?.focus({ preventScroll: true })
    mainRef.current?.scrollTo({ top: 0 })
  }, [page])

  useEffect(() => {
    if (!reviewTargetOnOpen || page === 'settings') return
    const frame=requestAnimationFrame(()=>{const target=document.getElementById(reviewTargetOnOpen);if(target){target.tabIndex=-1;target.focus({preventScroll:true});target.scrollIntoView({block:'start'})}})
    return ()=>cancelAnimationFrame(frame)
  }, [page,reviewTargetOnOpen])

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    try { localStorage.setItem('newsrs-theme', theme) } catch { /* Theme still works in memory. */ }
  }, [theme])

  useEffect(() => {
    let controller: AbortController | null = null
    let timer: number | undefined
    let serial = 0
    let ended = false
    let checkedAt: number | null = null
    async function checkBackend() {
      if (ended || document.hidden) return
      window.clearTimeout(timer)
      const request = ++serial
      controller?.abort()
      controller = new AbortController()
      const current = controller
      const started = Date.now()
      try {
        const response = await fetch('/api/v1/health', { signal: AbortSignal.any([current.signal, AbortSignal.timeout(4000)]), cache: 'no-store' })
        if (!response.ok) throw new Error('Backend unavailable')
        const data: unknown = await response.json()
        if (typeof data !== 'object' || data === null || !('status' in data) || data.status !== 'ok' || !('service' in data) || data.service !== 'newsrs-backend') throw new Error('Unexpected backend response')
        const now = Date.now(), elapsed = now - started
        if (elapsed < -2000 || elapsed > 15000) {
          if (!ended && request === serial) { checkedAt = null; setBackend('loading'); setBackendNotice('') }
          return
        }
        if (!ended && request === serial) {
          checkedAt = now; setBackend('connected')
          if (lastBackendNotice.current !== 'connected') { lastBackendNotice.current = 'connected'; setBackendNotice('Backend dostupný') }
        }
      } catch {
        if (!ended && request === serial) {
          checkedAt = null; setBackend('unavailable')
          if (lastBackendNotice.current !== 'unavailable') { lastBackendNotice.current = 'unavailable'; setBackendNotice('Backend nedostupný') }
        }
      } finally {
        if (!ended && request === serial) timer = window.setTimeout(checkBackend, 5000)
      }
    }
    const invalidate = () => {
      serial++; controller?.abort(); window.clearTimeout(timer)
      checkedAt = null; setBackend('loading'); setBackendNotice('')
      if (!document.hidden) void checkBackend()
    }
    const onFocus = () => { if (!document.hidden) invalidate() }
    const freshness = window.setInterval(() => {
      const now = Date.now()
      if (checkedAt !== null && (now - checkedAt > 15000 || checkedAt - now > 2000)) invalidate()
    }, 1000)
    document.addEventListener('visibilitychange', invalidate)
    window.addEventListener('focus', onFocus)
    void checkBackend()
    return () => { ended = true; serial++; controller?.abort(); window.clearTimeout(timer); window.clearInterval(freshness); document.removeEventListener('visibilitychange', invalidate); window.removeEventListener('focus', onFocus) }
  }, [])

  useEffect(() => {
    if (page !== 'settings') settingsRoot.current?.querySelectorAll('audio').forEach(audio => audio.pause())
  }, [page])

  const status = backend === 'connected' ? 'Backend dostupný' : backend === 'loading' ? 'Ověřuji backend' : 'Backend nedostupný'

  function openPresets() {
    if (!navigate('settings')) return
    setOpenStyleCatalog(false)
    setTextStyleRequest(null)
    setPresetRequest(value => value + 1)
  }
  function openTextStyle(setId?: string) {
    if (!navigate('settings')) return
    setOpenStyleCatalog(false)
    setTextStyleRequest({ setId })
    setPresetRequest(value => value + 1)
  }
  function returnToTextStyle() {
    if (navigate('prompts')) setStyleReturnRequest(value => value + 1)
  }
  function openTrackLyric(id: string) {
    if (navigate('prompts')) setTrackLyricRequest({ id })
  }
  function openTrackModel(model: string) {
    if (!navigate('models')) return
    setTrackModel(model)
    requestAnimationFrame(() => {
      const heading = document.getElementById(model === 'acestep-v15-turbo' ? 'model-ace' : 'model-yue')
      heading?.focus({ preventScroll: true })
      heading?.scrollIntoView({ block: 'start' })
    })
  }
  function openMusicStyles() {
    if (!navigate('settings')) return
    setTextStyleRequest(null)
    setOpenStyleCatalog(true)
    setPresetRequest(value => value + 1)
  }
  function openQueue() { if (navigate('playlist')) setPlaylistReviewOnOpen(false) }
  function openSection(next: AppPage, id?: string) {
    if (!navigate(next)) return
    if (next === 'sources') setManageRequest(value => value + 1)
    if (next === 'stream' && id === 'stream-area-profiles') setStreamInitialArea('profiles')
    if (next === 'stream' && id === 'stream-area-scenes') setStreamInitialArea('scenes')
    if (id) requestAnimationFrame(() => {
      const item = document.getElementById(id)
      if (item) {
        const details = item.closest('details')
        if (details) details.open = true
        item.tabIndex = -1; item.focus({ preventScroll: true }); item.scrollIntoView({ block: 'start' })
      }
    })
  }
  return <div className="app-shell studio-shell" data-page={page}>
    <a className="skip-link" href="#main">Přejít na obsah</a>
    {sessionExpired && <div role="alert" className="session-expired">
      <p>Přihlášení vypršelo. Rozepsaný obsah zůstává v této kartě; uložení a další načítání vyžaduje nové přihlášení.</p>
      <a href="/auth/login" target="_blank" rel="noopener noreferrer">Přihlásit se v nové kartě</a>{' '}
      <button type="button" disabled={sessionCheck === 'checking'} onClick={() => void resumeSession()}>Ověřit přihlášení</button>
      {sessionCheck === 'error' && <p>Platné přihlášení se nepodařilo ověřit. Přihlaste se znovu a zkuste ověření opakovat.</p>}
    </div>}
    <header className="topbar">
      <div className="brand"><AudioLines size={26} aria-hidden /><span><strong>NewsRS</strong></span></div>

      <div className="top-actions">
        <div className={`connection ${backend}`} title={status}><span className="status-dot" aria-hidden="true" />{status}</div>
        <span className="sr-only" role="alert">{backendNotice}</span>
        <button className="icon-button" type="button" aria-label={theme === 'dark' ? 'Zapnout světlý motiv' : 'Zapnout tmavý motiv'} onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
          {theme === 'dark' ? <Sun size={20} aria-hidden /> : <Moon size={20} aria-hidden />}
        </button>
        <AlertCenter obs={obs.state} onNavigate={navigate} onOperationalChange={setOperationalNotices} />
        <button type="button" className="mint-action new-song-button" onClick={() => songs.open()}><Plus size={19} aria-hidden /><span className="new-song-label">Nová skladba</span></button>
      </div>
    </header>

    <aside className="sidebar">
      <nav aria-label="Hlavní navigace"><ul>{navigation.map(({ label, page: destination, children, icon: ItemIcon }) => {
        const current = page === destination || children?.includes(page)
        return <li key={destination}><button className={`nav-item ${current ? 'active' : ''}`} type="button" aria-current={current ? 'page' : undefined} onClick={() => navigate(destination)}><ItemIcon size={20} aria-hidden/><span>{label}</span></button></li>
      })}</ul></nav>
    </aside>


    <main className={page === 'sources' ? 'news-main' : undefined} id="main" ref={mainRef} tabIndex={-1}>
      <AgentSessionRelay />
      <NewSongDialog studio={songs} onOpenPresets={openPresets} onOpenQueue={showQueue} onOpenStudio={() => navigate('creation')} />
      <audio ref={player.audioRef} hidden preload="none" onEnded={player.ended} onPause={player.paused} onTimeUpdate={player.updated} onLoadedMetadata={player.updated} onWaiting={player.waiting} onPlaying={player.playing} onError={player.failed} />
      {sourcesVisited && <div className="source-panel-root" hidden={page !== 'sources'}><SourcesPanel manageRequest={manageRequest} onCreateSong={article => songs.open({ article })} active={page === 'sources'} onCreateText={openText} onDirtyChange={setSourceDirty} attentionOnOpen={sourcesAttentionOnOpen} targetId={focusedArticle} onLeaveTarget={() => setFocusedArticle(null)} /></div>}
      {textsVisited && <div hidden={page !== 'prompts'}><PromptPanel active={page === 'prompts'} styleReturnRequest={styleReturnRequest} trackLyricRequest={trackLyricRequest} onOpenTextStyle={openTextStyle} savedTextStyle={savedTextStyle} handoff={articleHandoff} onOpenTracks={() => navigate('library')} onCreateMusic={openMusic} onCreateSong={lyric => songs.open({ lyric })} onLyricDirtyChange={setLyricDirty} onPromptDirtyChange={setPromptDirty} lyricUnknownOutcome={lyricUnknownOutcome} setLyricUnknownOutcome={setLyricUnknownOutcome} lyricMutationPending={lyricMutationPending} setLyricMutationPending={setLyricMutationPending} lyricDetachedError={lyricDetachedError} setLyricDetachedError={setLyricDetachedError} preparedSet={preparedSet} onClearSet={() => setPreparedSet(null)} /></div>}
      {settingsVisited && <div ref={settingsRoot} hidden={page !== 'settings'}><SettingsPanel studio={songs} onPrepareSet={setPreparedSet} presetRequest={presetRequest} openStyleCatalog={openStyleCatalog} textStyleRequest={textStyleRequest} onReturnToTextStyle={returnToTextStyle} onTextStyleSaved={setSavedTextStyle} openSection={openSection} reviewTargetOnOpen={reviewTargetOnOpen} onOpenActivity={openActivity} /></div>}
      {page === 'overview' ? <>
      <div className="page-heading overview-heading"><h1>Přehled</h1></div>
      <OverviewDeck player={player} openOutput={() => { if (navigate('stream')) { setStreamInitialArea('scenes'); requestAnimationFrame(() => document.getElementById('stream-audio-output')?.scrollIntoView()) } }}/>
      <div className="overview-primary">
        <SongPresetShortcuts studio={songs} onSettings={openPresets}/>
        <SongRuns studio={songs} compact onOpenStudio={() => navigate('creation')}/>
        <OverviewPriority operational={operationalNotices} open={(target,queueFilter,reviewTarget)=>{if(navigate(target)){if(target==='playlist')setPlaylistReviewOnOpen(true);if(target==='music')setMusicQueueOnOpen(queueFilter ?? '');if(target==='sources')setSourcesAttentionOnOpen(true);setReviewTargetOnOpen(reviewTarget ?? null)}}} />

      </div>
      <details className="workspace-details"><summary>Podrobnosti studia a statistiky</summary><OverviewLibrary openPlaylist={openQueue} openStatistics={() => navigate('statistics')}/>
        <h3>Text skladby</h3>{player.current ? <OverviewLyric key={player.current.id} entryId={player.current.id} artifactId={player.current.artifact_id}/> : <p>Žádná skladba.</p>}<button type="button" onClick={() => navigate('prompts')}>Otevřít texty</button>
        <button type="button" onClick={() => navigate('stream')}>{freshObs ? freshObs.active ? 'OBS při kontrole vysílalo' : 'OBS při kontrole nevysílalo' : 'Stav OBS není dostupný'}</button>
      </details>
      </> : page === 'sources' ? null : page === 'creation' ? <><div className="page-heading workspace-heading"><h1>Tvorba</h1></div><SongRuns studio={songs} onQueue={showQueue}/><details className="workspace-details"><summary>Ruční tvorba a fronta generování</summary><button type="button" onClick={() => navigate('music')}>Generování a skladby</button><button type="button" onClick={() => navigate('prompts')}>Texty a prompty</button></details></> : page === 'music' || page === 'library' ? <div className={page === 'library' ? 'library-layout' : ''}>
      {page === 'library' && <><div className="library-banner"><h1>Knihovna</h1><nav className="workspace-tabs" aria-label="Knihovna"><button aria-current="page" type="button">Skladby</button><button type="button" onClick={() => navigate('prompts')}>Texty</button></nav></div>
      <aside className="panel library-queue"><h2>Fronta přehrávání</h2><OverviewPlaylist currentId={null} repeat={false} playFrom={player.startFrom} playbackIdle={player.phase === 'idle'}/><button className="outline-action" onClick={openQueue}>Otevřít playlist</button></aside></>}
      <MusicPanel trackLinks={{ onOpenLyric: openTrackLyric, onOpenModels: openTrackModel, onOpenStyles: openMusicStyles }} libraryOnly={page === 'library'} handoff={musicHandoff} initialModel={musicModel} initialQueueFilter={musicQueueOnOpen} initialDraft={musicDraft.current} onDraftChange={preserveMusicDraft} onDirtyChange={setMusicDirty} preparedSet={preparedSet} onClearSet={() => setPreparedSet(null)} onOpenPlaylist={() => navigate('playlist')} pendingTrackDecision={pendingTrackDecision} setPendingTrackDecision={setPendingTrackDecision} /></div> : page === 'playlist' ? <PlaylistPanel player={player} reviewOnOpen={playlistReviewOnOpen} /> : page === 'stream' ? <StreamPanel onDirtyChange={setStreamDirty} obs={obs} initialArea={streamInitialArea} /> : page === 'models' ? <ModelsPanel initialModel={trackModel} onOpenAce={() => { setMusicModel('acestep-v15-turbo'); navigate('music') }} /> : page === 'statistics' ? <StatisticsPanel onOpenActivity={openActivity} /> : null}
    </main>
    {(queueOpen || queueClosing) && page !== 'playlist' && <div className="queue-region"><aside id="queue-drawer" className={`queue-drawer${queueClosing && !queueOpen ? ' queue-drawer-closing' : ''}`} aria-label="Fronta přehrávání" aria-hidden={!queueOpen || undefined} inert={!queueOpen} onKeyDown={event => { if (event.key === 'Escape') closeQueue() }}><button ref={assignQueueCloseButton} className="queue-toggle" type="button" aria-label="Zavřít frontu" title="Zavřít frontu" onClick={closeQueue}><X size={19}/></button><Suspense fallback={<p role="status">Načítám frontu…</p>}><PlaylistPanel compact player={player}/></Suspense></aside></div>}
    <section className="persistent-player" aria-label="Přehrávač"><PlaybackControls player={player} /><button className="queue-toggle" ref={queueButton} type="button" aria-expanded={page === 'playlist' ? undefined : queueOpen} aria-controls={queueOpen && page !== 'playlist' ? 'queue-drawer' : undefined} onClick={() => { if (page === 'playlist') { const heading = document.querySelector<HTMLElement>('[data-queue-order] h2'); if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); heading.scrollIntoView({ block: 'start' }) } } else if (queueOpen) closeQueue(); else openQueueDrawer() }}><ListMusic size={22} aria-hidden/> Fronta</button></section>
  </div>
}

const outputParams = new URLSearchParams(window.location.search)
const outputIds = outputParams.getAll('newsrs_visual_scene')
const currentFlags = outputParams.getAll('now_playing')
createRoot(document.getElementById('root')!).render(
  <Suspense fallback={<div role="status" className="panel-loading">Načítání…</div>}>
    {outputIds.length ? <SceneOutput id={outputIds.length === 1 ? outputIds[0] : ''} showCurrent={currentFlags.length === 1 && currentFlags[0] === '1'} /> : <App />}
  </Suspense>,
)
