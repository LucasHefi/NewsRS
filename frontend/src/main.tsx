import { SectionJump } from './SectionJump'
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ComponentType, type FormEvent, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { AudioLines, BarChart3, Box, CircleAlert, FileText, Home, ListMusic, LoaderCircle, Moon, Music2, Newspaper, Radio, Rss, Settings, Sparkles, Sun } from 'lucide-react'
import { apiRequest as feedRequest } from './api'
import { PromptPanel } from './PromptPanel'
import { MusicPanel } from './MusicPanel'
import { PlaylistPanel } from './PlaylistPanel'
import { StreamPanel } from './StreamPanel'
import { useObsMonitor } from './ObsStatus'
import { SceneOutput } from './SceneOutput'
import { HardwareStatus } from './HardwareStatus'
import { ModelsPanel } from './ModelsPanel'
import { SettingsPanel } from './SettingsPanel'
import { AgentSessionRelay } from './AgentSessions'
import { StatisticsPanel } from './StatisticsPanel'
import { PlaybackControls, usePlaylistPlayback } from './PlaylistPlayback'
import { OverviewGeneration, OverviewPlaylist, OverviewPriority, OverviewWorkflow } from './OverviewStatus'
import type { ReviewTarget } from './agentReviewTargets'
import { AlertCenter } from './AlertCenter'
import type { OperationalNotice } from './operationalNotice'
import { isObsSnapshotFresh } from './obsAlert'
import { FeedConflicts } from './FeedConflicts'
import { FeedSelectionRule } from './FeedSelectionRule'
import type { ArticleHandoff } from './selectedArticles'
import type { MusicHandoff } from './musicHandoff'
import type { PreparedSet } from './CreationSets'
import './styles.css'

type Icon = ComponentType<{ size?: number; 'aria-hidden'?: boolean }>
type BackendState = 'loading' | 'connected' | 'unavailable'
type AppPage = 'overview' | 'sources' | 'prompts' | 'music' | 'playlist' | 'stream' | 'models' | 'statistics' | 'settings'
type Feed = { id: string; title: string; url: string; enabled: boolean; last_fetched_at: string | null; refresh_interval_minutes: number | null; next_refresh_at: string | null; last_refresh_error: string | null; last_refresh_conflicts: number | null; attention_required: boolean }
type Decision = 'selected' | 'rejected' | 'deferred'
type Article = { id: string; feed_title: string; title: string; url: string | null; summary: string | null; published_at: string | null; decision: Decision | null; decision_origin: 'manual' | 'automatic' | 'agent' | null; decision_stale: boolean; current_revision_id: string | null }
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
type ArticleHistoryData = { revisions: { id: string; sequence: number; title: string; summary: string | null; url: string | null; captured_at: string; inferred: boolean }[]; decisions: { sequence: number; revision_id: string | null; decision: Decision; created_at: string; origin: 'manual' | 'automatic' | 'agent'; rule_revision: number | null; terms: string[] | null; matched_term: string | null; max_age_hours: number | null }[] }

const navigation: { label: string; icon: Icon }[] = [
  { label: 'Přehled', icon: Home }, { label: 'Zprávy', icon: Newspaper },
  { label: 'Texty', icon: FileText }, { label: 'Generování', icon: Sparkles },
  { label: 'Playlist', icon: Music2 }, { label: 'Stream', icon: Radio },
  { label: 'Modely', icon: Box }, { label: 'Statistiky', icon: BarChart3 },
  { label: 'Nastavení', icon: Settings },
]
const navigationPages: AppPage[] = ['overview', 'sources', 'prompts', 'music', 'playlist', 'stream', 'models', 'statistics', 'settings']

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
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setHistory(null); setError('')
    feedRequest(`/api/v1/articles/${encodeURIComponent(articleId)}/history`, { signal: controller.signal })
      .then(response => response.json()).then((data: ArticleHistoryData) => setHistory(data))
      .catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Historii nelze načíst.') })
    return () => controller.abort()
  }, [open, articleId])
  const labels: Record<Decision, string> = { selected: 'Vybráno', deferred: 'Odloženo', rejected: 'Zamítnuto' }
  return <div className="article-history"><button type="button" className="subtle-button enabled-button" aria-expanded={open} onClick={() => setOpen(current => !current)}>{open ? 'Skrýt historii' : 'Historie znění a rozhodnutí'}</button>
    {open && (error ? <p role="alert" className="error-message">{error}</p> : !history ? <p role="status">Načítání historie…</p> : <div className="history-content">
      <h4>Uložená znění</h4><ol>{history.revisions.map(revision => <li key={revision.id}><strong>Znění {revision.sequence}: {revision.title}</strong><br /><time dateTime={revision.captured_at}>{new Date(revision.captured_at).toLocaleString('cs-CZ')}</time>{revision.inferred && <span> · záznam vytvořený při migraci, starší historii nelze určit</span>}{safeArticleUrl(revision.url) && <span> · <a href={safeArticleUrl(revision.url)!} target="_blank" rel="noopener noreferrer">Původní odkaz</a></span>}{revision.summary && <p>{revision.summary}</p>}</li>)}</ol>
      <h4>Rozhodnutí</h4>{history.decisions.length === 0 ? <p>Zatím bez rozhodnutí.</p> : <ol>{history.decisions.map(item => { const revision = history.revisions.find(value => value.id === item.revision_id); return <li key={item.sequence}>{labels[item.decision]}{item.origin === 'automatic' ? ` pravidlem č. ${item.rule_revision} (téma: ${item.matched_term ?? 'všechna témata'}; výrazy: ${item.terms?.length ? item.terms.join(', ') : 'všechna témata'}; stáří: ${item.max_age_hours === null ? 'bez omezení' : `nejvýše ${item.max_age_hours} h`})` : item.origin === 'agent' ? ' přes agentní API' : ' ručně nebo přes běžné API'} · {revision ? `znění ${revision.sequence}` : 'původní znění neznámé'} · <time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString('cs-CZ')}</time></li> })}</ol>}
    </div>)}
  </div>
}

function RelatedLyrics({ article, open }: { article: Article; open: (article: Article, focusLyrics?: boolean) => void }) {
  const [state, setState] = useState<'loading' | 'present' | 'absent' | 'error'>('loading')
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    async function poll() {
      try {
        const response = await feedRequest(`/api/v1/workflow/articles/${encodeURIComponent(article.id)}/lyrics`, { cache:'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]) })
        const value: unknown = await response.json()
        if (!value || typeof value !== 'object' || !('related_lyrics_exist' in value) || typeof value.related_lyrics_exist !== 'boolean') throw new Error()
        if (!controller.signal.aborted) setState(value.related_lyrics_exist ? 'present' : 'absent')
      } catch { if (!controller.signal.aborted) setState('error') }
      finally { if (!controller.signal.aborted) timer = window.setTimeout(poll, 15000) }
    }
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [article.id])
  if (state === 'loading') return <p role="status">Zjišťuji související texty…</p>
  if (state === 'error') return <p>Stav souvisejících textů není dostupný.</p>
  if (state === 'absent') return <p>K této zprávě zatím není uložený text.</p>
  return <div><p>K této zprávě jsou uložené texty, včetně případných starších znění. Zkontrolujte jejich aktuálnost.</p><button type="button" className="subtle-button enabled-button" aria-label={'Zobrazit texty ke zprávě ' + article.title} onClick={() => open(article, true)}>Zobrazit související texty</button></div>
}

function ArticleList({ version, selectedOnly = false, feeds = [], onCreateText }: { version: number; selectedOnly?: boolean; feeds?: Feed[]; onCreateText: (article: Article, focusLyrics?: boolean) => void }) {
  const [articles, setArticles] = useState<Article[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [uncertain, setUncertain] = useState(false)
  const decisionInFlight = useRef(false)
  const readEpoch = useRef(0)
  const reloadAfterDecision = useRef(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [draft, setDraft] = useState('')
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('')
  const [feedId, setFeedId] = useState('')
  const [page, setPage] = useState(0)
  const [revision, setRevision] = useState(0)
  const [checked, setChecked] = useState<string[]>([])
  const pageSize = 25

  useEffect(() => {
    if (!selectedOnly) return
    const timer = window.setInterval(() => { if (!document.hidden) setRevision(value => value + 1) }, 5000)
    const onVisibility = () => {
      // Do not offer a previously selected article as current when returning
      // from a background tab before the new server response arrives.
      ++readEpoch.current
      setArticles([]); setLoading(true); setError('')
      setRevision(value => value + 1)
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', onVisibility) }
  }, [selectedOnly])

  useEffect(() => {
    if (selectedOnly && document.hidden) return
    const controller = new AbortController()
    const epoch = ++readEpoch.current
    if (decisionInFlight.current) reloadAfterDecision.current = true
    const requestSignal = AbortSignal.any([controller.signal, AbortSignal.timeout(selectedOnly ? 4000 : 10000)])
    setLoading(true)
    if (!selectedOnly) { setArticles([]); setChecked([]) }
    const params = new URLSearchParams(selectedOnly ? { decision: 'selected', current_only: 'true', limit: '5' } : { limit: String(pageSize + 1), offset: String(page * pageSize) })
    if (!selectedOnly && filter) params.set('decision', filter)
    if (!selectedOnly && feedId) params.set('feed_id', feedId)
    if (!selectedOnly && query) params.set('q', query)
    feedRequest(`/api/v1/articles?${params}`, { signal: requestSignal, cache: 'no-store' })
      .then(response => response.json())
      .then((result: unknown) => {
        requestSignal.throwIfAborted()
        if (epoch !== readEpoch.current || decisionInFlight.current) return
        if (!Array.isArray(result)) throw new Error('Odpověď serveru není platná.')
        setArticles(result as Article[]); setError(''); setUncertain(false)
      })
      .catch(err => { if (!controller.signal.aborted && epoch === readEpoch.current && !decisionInFlight.current) { setArticles([]); setError(err instanceof DOMException && err.name === 'TimeoutError' ? 'Načítání zpráv trvalo příliš dlouho. Zkuste to znovu.' : err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Zprávy nelze načíst.') } })
      .finally(() => { if (!controller.signal.aborted && epoch === readEpoch.current) setLoading(false) })
    return () => controller.abort()
  }, [version, selectedOnly, query, filter, feedId, page, revision])

  async function decide(article: Article, decision: Decision) {
    if (decisionInFlight.current || uncertain) return
    if (!article.current_revision_id) { setError('Znění zprávy nelze ověřit. Obnovte zprávy.'); return }
    decisionInFlight.current = true
    ++readEpoch.current
    let unknown = false
    setBusy(true); setError('')
    try {
      const changed = await submitDecision(`/api/v1/articles/${encodeURIComponent(article.id)}/decision`, { decision, expected_revision_id: article.current_revision_id }) as Article
      if (!changed || changed.id !== article.id || changed.decision !== decision || changed.current_revision_id !== article.current_revision_id) throw new UnknownDecisionOutcome()
      setArticles(current => current.map(item => item.id === changed.id ? changed : item))
      if (filter) setRevision(current => current + 1)
    } catch (err) { if (err instanceof UnknownDecisionOutcome) { unknown = true; setUncertain(true); setArticles([]); setChecked([]); setError('Výsledek rozhodnutí není známý. Obnovte zprávy a ověřte jejich stav před dalším rozhodováním.') } else setError(err instanceof Error ? err.message : 'Výběr se nepodařilo uložit.') }
    finally { decisionInFlight.current = false; ++readEpoch.current; if (reloadAfterDecision.current && !unknown) setRevision(current => current + 1); reloadAfterDecision.current = false; setLoading(false); setBusy(false) }
  }

  async function decideMany(decision: Decision) {
    if (decisionInFlight.current || uncertain) return
    const selected = checked.map(id => articles.find(article => article.id === id))
    if (selected.some(article => !article?.current_revision_id)) { setError('Znění některé označené zprávy nelze ověřit. Obnovte zprávy.'); return }
    const expectedRevisions = Object.fromEntries(selected.map(article => [article!.id, article!.current_revision_id!]))
    decisionInFlight.current = true
    ++readEpoch.current
    let unknown = false
    setBusy(true); setError(''); setNotice('')
    try {
      const result = await submitDecision('/api/v1/articles/decisions', { article_ids: checked, expected_revisions: expectedRevisions, decision }) as { changed: number }
      if (!result || !Number.isInteger(result.changed) || result.changed < 0 || result.changed > checked.length) throw new UnknownDecisionOutcome()
      setNotice(`Uloženo rozhodnutí u ${result.changed} ${result.changed === 1 ? 'zprávy' : 'zpráv'}.`)
      setRevision(current => current + 1)
    } catch (err) { if (err instanceof UnknownDecisionOutcome) { unknown = true; setUncertain(true); setArticles([]); setChecked([]); setError('Výsledek rozhodnutí není známý. Obnovte zprávy a ověřte jejich stav před dalším rozhodováním.') } else setError(err instanceof Error ? err.message : 'Hromadné rozhodnutí se nepodařilo uložit.') }
    finally { decisionInFlight.current = false; ++readEpoch.current; if (reloadAfterDecision.current && !unknown) setRevision(current => current + 1); reloadAfterDecision.current = false; setLoading(false); setBusy(false) }
  }

  const visible = selectedOnly ? articles.slice(0, 5) : articles.slice(0, pageSize)
  const allChecked = visible.length > 0 && visible.every(article => checked.includes(article.id))
  return <>
    {!selectedOnly && <><form className="article-filters" onSubmit={event => { event.preventDefault(); setPage(0); setQuery(draft.trim()) }}>
      <label>Hledat ve zprávách<input type="search" value={draft} maxLength={200} onChange={event => setDraft(event.target.value)} /></label>
      <button className="subtle-button enabled-button" type="submit" disabled={busy}>Hledat</button>
      <label>Stav<select value={filter} onChange={event => { setPage(0); setFilter(event.target.value) }}><option value="">Všechny</option><option value="unreviewed">Nerozhodnuté</option><option value="selected">Vybrané</option><option value="deferred">Odložené</option><option value="rejected">Zamítnuté</option></select></label>
      <label>Zdroj<select value={feedId} onChange={event => { setPage(0); setFeedId(event.target.value) }}><option value="">Všechny zdroje</option>{feeds.map(feed => <option key={feed.id} value={feed.id}>{feed.title}</option>)}</select></label>
    </form>
    <div className="bulk-actions"><label><input type="checkbox" checked={allChecked} disabled={loading || busy || visible.length === 0} onChange={event => setChecked(event.target.checked ? visible.map(article => article.id) : [])} /> Označit vše na stránce</label><span>Označeno: {checked.length}</span>
      {([['selected', 'Vybrat označené'], ['deferred', 'Odložit označené'], ['rejected', 'Zamítnout označené']] as [Decision, string][]).map(([value, label]) => <button key={value} type="button" className="subtle-button enabled-button" disabled={busy || checked.length === 0} onClick={() => void decideMany(value)}>{label}</button>)}
    </div></>}
    {notice && <p role="status">{notice}</p>}{error && <p role="alert" className="error-message">{error}</p>}{uncertain && <button type="button" className="subtle-button enabled-button" disabled={loading || busy} onClick={() => setRevision(current => current + 1)}>Obnovit stav zpráv</button>}
    {loading && (!selectedOnly || !visible.length) ? <p role="status">Načítání zpráv…</p> : visible.length === 0 ? !error && <p>{selectedOnly ? 'Žádná vybraná zpráva nemá potvrzené aktuální znění.' : 'Žádné zprávy neodpovídají výběru.'}</p> : <ul className="article-list">{visible.map(article => <li key={article.id}>
    {!selectedOnly && <label className="article-check"><input type="checkbox" checked={checked.includes(article.id)} disabled={busy} onChange={event => setChecked(current => event.target.checked ? [...current, article.id] : current.filter(id => id !== article.id))} /> <span>Označit pro hromadnou akci<span className="sr-only">: {article.title}</span></span></label>}
    <div className="article-meta"><span>{article.feed_title}</span>{article.published_at && <time dateTime={article.published_at}>{new Date(article.published_at).toLocaleString('cs-CZ')}</time>}</div>
    <h3>{safeArticleUrl(article.url) ? <a href={safeArticleUrl(article.url)!} target="_blank" rel="noopener noreferrer">{article.title}</a> : article.title}</h3>
    {!selectedOnly && article.summary && <p>{article.summary}</p>}
    {article.decision_origin === 'automatic' && <p>Vybráno pravidlem zdroje.</p>}
    {article.decision_origin === 'agent' && <p>Rozhodnutí přes agentní API.</p>}
    {!selectedOnly && article.decision_stale && <p className="revision-warning">Znění zprávy se změnilo nebo není známé znění původního rozhodnutí. Před dalším zpracováním rozhodnutí potvrďte znovu.</p>}
    {!selectedOnly && <div className="feed-actions" aria-label={`Rozhodnutí pro zprávu ${article.title}`}>
      {([['selected', 'Vybrat'], ['deferred', 'Odložit'], ['rejected', 'Zamítnout']] as [Decision, string][]).map(([value, label]) => <button key={value} type="button" className="subtle-button enabled-button" disabled={busy} aria-pressed={article.decision === value && !article.decision_stale} onClick={() => void decide(article, value)}>{label}</button>)}
    </div>}
    {article.decision === "selected" && !article.decision_stale && article.current_revision_id && <button type="button" className="subtle-button enabled-button" disabled={busy} aria-label={"Vytvořit text ke zprávě " + article.title} onClick={() => onCreateText(article)}>Vytvořit text</button>}
    {selectedOnly && article.decision === 'selected' && !article.decision_stale && article.current_revision_id && <RelatedLyrics article={article} open={onCreateText} />}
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

function SourcesPanel({ onCreateText, onDirtyChange, attentionOnOpen }: { onCreateText: (article: Article, focusLyrics?: boolean) => void; onDirtyChange: (dirty: boolean) => void; attentionOnOpen: boolean }) {
  const [feeds, setFeeds] = useState<Feed[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [title, setTitle] = useState('')
  const [url, setUrl] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const [feedQuery, setFeedQuery] = useState('')
  const [feedFilter, setFeedFilter] = useState<'all' | 'paused' | 'problem'>(attentionOnOpen ? 'problem' : 'all')
  useEffect(() => { if (attentionOnOpen) { const id = requestAnimationFrame(() => document.getElementById('feed-filter')?.focus()); return () => cancelAnimationFrame(id) } }, [attentionOnOpen])
  const [feedPage, setFeedPage] = useState(0)
  const [editTitle, setEditTitle] = useState('')
  const [editUrl, setEditUrl] = useState('')
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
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
    onDirtyChange(dirtyRules.current.size > 0)
  }, [onDirtyChange])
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
    if (!Array.isArray(value) || !value.every(item => typeof item === 'object' && item !== null && typeof item.id === 'string' && typeof item.title === 'string' && typeof item.url === 'string' && typeof item.enabled === 'boolean' && typeof item.attention_required === 'boolean' && (item.last_fetched_at === null || typeof item.last_fetched_at === 'string'))) throw new Error('Odpověď serveru není platná.')
    const next = value as Feed[]
    const versions = new Map(next.map(item => [item.id, item.last_fetched_at]))
    const previous = feedVersions.current
    if (notify && previous && (versions.size !== previous.size || [...versions].some(([id, date]) => !previous.has(id) || previous.get(id) !== date))) setNewArticlesAvailable(true)
    feedVersions.current = versions
    setFeeds(next); setMonitorError(false)
  }

  async function refresh(signal?: AbortSignal, notify = true) {
    const request = ++feedRequestNumber.current
    setLoading(true)
    try {
      const result = await loadFeeds(signal)
      if (signal?.aborted || request !== feedRequestNumber.current) return
      acceptFeeds(result, notify)
      setError('')
    } catch (err) {
      if (!signal?.aborted && request === feedRequestNumber.current) setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Backend není dostupný.')
    } finally {
      if (!signal?.aborted && request === feedRequestNumber.current) setLoading(false)
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    void refresh(controller.signal)
    return () => controller.abort()
  }, [])

  useEffect(() => {
    if (busy || loading || hasRuleDraft) return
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
  }, [busy, loading, hasRuleDraft])

  function reloadArticles() { setNewArticlesAvailable(false); setArticleVersion(value => value + 1) }

  async function mutate(path: string, options: RequestInit) {
    if (!confirmDiscardRule()) return false
    setBusy(true)
    setError('')
    try {
      await feedRequest(path, options)
      await refresh()
      return true
    } catch (err) {
      setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Backend není dostupný.')
      return false
    } finally { setBusy(false) }
  }

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (await mutate('/api/v1/feeds', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title, url }) })) {
      setTitle(''); setUrl('')
    }
  }

  async function setFeed(feed: Feed, values: { title?: string; url?: string; enabled?: boolean; refresh_interval_minutes?: number | null }) {
    if (await mutate(`/api/v1/feeds/${encodeURIComponent(feed.id)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values) })) setEditing(null)
  }

  async function remove(feed: Feed) {
    if (await mutate(`/api/v1/feeds/${encodeURIComponent(feed.id)}`, { method: 'DELETE' })) setConfirmDelete(null)
  }

  async function fetchArticles(feed: Feed) {
    if (!confirmDiscardRule()) return
    setBusy(true); setError(''); setNotice('')
    try {
      const response = await feedRequest(`/api/v1/feeds/${encodeURIComponent(feed.id)}/refresh`, { method: 'POST' })
      const result: { added: number; auto_selected: number; updated: number; changed: number; selections_stale: number; conflicts: number; unchanged: boolean } = await response.json()
      setNotice(result.unchanged ? 'Zdroj se od posledního načtení nezměnil.' : `Nové položky: ${result.added}, z toho vybráno pravidlem: ${result.auto_selected}. Již uložené položky: ${result.updated}. Změněné zprávy: ${result.changed}. Nově k potvrzení výběru: ${result.selections_stale}. Nerozhodnuté duplicity: ${result.conflicts}.`)
      setNewArticlesAvailable(false)
      setArticleVersion(current => current + 1)
      await refresh(undefined, false)
    } catch (err) {
      const message = err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Zdroj se nepodařilo načíst.'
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
    if (!importFile || !confirmDiscardRule()) return
    setBusy(true); setImportError(''); setImportNotice('')
    try {
      if (importFile.size > 512 * 1024) throw new Error('Soubor OPML může mít nejvýše 512 kB.')
      let content: string
      try { content = new TextDecoder('utf-8', { fatal: true }).decode(await importFile.arrayBuffer()) }
      catch { throw new Error('Soubor nelze přečíst jako UTF-8.') }
      const response = await feedRequest('/api/v1/feeds/import-opml', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ content }) })
      const result: { added: number; skipped: number } = await response.json()
      setImportNotice(`Import dokončen: přidáno ${result.added}, přeskočeno ${result.skipped}.`)
      setImportFile(null); setFileKey(current => current + 1)
      await refresh()
    } catch (err) { setImportError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Import se nepodařil.') }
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
    <div className="page-heading"><p className="eyebrow">SPRÁVA OBSAHU</p><h1>Zprávy</h1><p>Přidejte zdroj, načtěte zprávy a vyberte témata k dalšímu zpracování.</p></div>
    <SectionJump />
    <div className="sources-grid">
      <section className="panel" aria-labelledby="add-feed-title"><div className="panel-heading"><div className="heading-icon"><Rss size={20} aria-hidden /><h2 id="add-feed-title">Přidat RSS nebo Atom zdroj</h2></div></div>
        <form className="feed-form" onSubmit={add}>
          <label htmlFor="feed-title">Název zdroje</label><input id="feed-title" value={title} onChange={event => setTitle(event.target.value)} required maxLength={300} placeholder="Například Zpravodajství" />
          <label htmlFor="feed-url">Adresa zdroje</label><input id="feed-url" type="url" value={url} onChange={event => setUrl(event.target.value)} required maxLength={2048} placeholder="https://example.org/rss" />
          <p>Po přidání můžete zdroj ručně načíst nebo u něj nastavit automatické obnovování.</p>
          <button className="primary-button" type="submit" disabled={busy || loading}>Přidat zdroj</button>
        </form>
      </section>
      <section className="panel" aria-labelledby="feeds-title"><div className="panel-heading"><div className="heading-icon"><Newspaper size={20} aria-hidden /><h2 id="feeds-title">Uložené zdroje</h2></div><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => { if (confirmDiscardRule()) void refresh() }}>Obnovit seznam</button></div>
        <div className="feed-list">
          <div className="article-filters">
            <label htmlFor="feed-search">Hledat zdroj podle názvu nebo adresy<input id="feed-search" type="search" maxLength={300} value={feedQuery} disabled={busy} onChange={event => { setFeedQuery(event.target.value); setFeedPage(0) }} /></label>
            <label htmlFor="feed-filter">Stav zdroje<select id="feed-filter" value={feedFilter} disabled={busy} onChange={event => { setFeedFilter(event.target.value as typeof feedFilter); setFeedPage(0) }}><option value="all">Všechny zdroje</option><option value="paused">Pozastavené</option><option value="problem">Zapnuté vyžadující kontrolu</option></select></label>
          </div>
          {!loading && !error && <><p>Filtru odpovídá {matchingFeeds.length} z {feeds.length} zdrojů. Hledání rozlišuje diakritiku.{(editing || confirmDelete) && ' Rozpracovaná úprava nebo potvrzení zůstává viditelné.'}</p><div className="article-pagination"><button type="button" disabled={busy || currentFeedPage === 0} onClick={() => setFeedPage(currentFeedPage - 1)}>Předchozí zdroje</button><span>Strana {currentFeedPage + 1} z {maxFeedPage + 1}</span><button type="button" disabled={busy || currentFeedPage >= maxFeedPage} onClick={() => setFeedPage(currentFeedPage + 1)}>Další zdroje</button></div></>}
          {error && <p role="alert" className="error-message">{error}</p>}
          {notice && <p role="status">{notice}</p>}
          {loading ? <p role="status">Načítání zdrojů…</p> : !error && feeds.length === 0 ? <p>Žádné zdroje zatím nejsou uložené.</p> : null}
          {!loading && !error && feeds.length > 0 && matchingFeeds.length === 0 && <p>Aktuálně žádný zdroj filtru neodpovídá. Stav se mohl mezitím změnit.</p>}
          <ul>{!loading && feeds.map(feed => <PreservedFeedRow key={feed.id} visible={pageFeedIds.has(feed.id) || editing === feed.id || confirmDelete === feed.id} render={() => (
            editing === feed.id ? <form onSubmit={event => { event.preventDefault(); void setFeed(feed, { title: editTitle, url: editUrl }) }} className="edit-feed"><label htmlFor={`edit-${feed.id}`}>Název zdroje</label><input id={`edit-${feed.id}`} value={editTitle} onChange={event => setEditTitle(event.target.value)} required maxLength={300} /><label htmlFor={`edit-url-${feed.id}`}>Adresa zdroje</label><input id={`edit-url-${feed.id}`} type="url" value={editUrl} onChange={event => setEditUrl(event.target.value)} required maxLength={2048} /><p>Adresu lze změnit pouze u zdroje, ze kterého zatím nejsou uložené zprávy.</p><div className="feed-actions"><button className="subtle-button enabled-button" disabled={busy}>Uložit</button><button type="button" className="subtle-button enabled-button" onClick={() => setEditing(null)} disabled={busy}>Zrušit</button></div></form> : <><div className="feed-row-title"><strong>{feed.title}</strong><span className="tag">{feed.enabled ? 'Zapnutý' : 'Pozastavený'}</span></div><p className="feed-url">{feed.url}</p><label className="schedule-label">Automatická obnova<select value={feed.refresh_interval_minutes ?? ''} disabled={busy} onChange={event => void setFeed(feed, { refresh_interval_minutes: event.target.value ? Number(event.target.value) : null })} aria-label={`Automatická obnova zdroje ${feed.title}`}><option value="">Ručně</option>{feed.refresh_interval_minutes !== null && ![15, 30, 60, 360, 1440].includes(feed.refresh_interval_minutes) && <option value={feed.refresh_interval_minutes}>Každých {feed.refresh_interval_minutes} minut</option>}<option value="15">Každých 15 minut</option><option value="30">Každých 30 minut</option><option value="60">Každou hodinu</option><option value="360">Každých 6 hodin</option><option value="1440">Každých 24 hodin</option></select></label>{feed.next_refresh_at && feed.enabled && <p>Další obnova nejdříve {new Date(feed.next_refresh_at).toLocaleString('cs-CZ')}.</p>}{feed.last_refresh_error && <p className="error-message">Poslední neúspěšné načtení: {feed.last_refresh_error}</p>}{feed.last_refresh_conflicts !== null && feed.last_refresh_conflicts > 0 && <p className="error-message">Počet položek s nejasným přiřazením při posledním úplném načtení: {feed.last_refresh_conflicts}. Zdroj zkontrolujte; zprávy se neslučují automaticky.</p>}<FeedSelectionRule feedId={feed.id} onDirtyChange={setRuleDirty} /><FeedConflicts feedId={feed.id} onCount={value => setFeeds(current => current.map(item => item.id === feed.id ? { ...item, last_refresh_conflicts: value } : item))} onArticlesChanged={() => setArticleVersion(value => value + 1)} />{confirmDelete === feed.id ? <div className="delete-confirm" role="group" aria-label={`Potvrzení odstranění zdroje ${feed.title}`}><p>Opravdu odstranit tento zdroj? Zdroj s uloženými zprávami nelze smazat.</p><div className="feed-actions"><button className="subtle-button enabled-button" type="button" disabled={busy} onClick={() => setConfirmDelete(null)} ref={node => node?.focus()}>Zrušit</button><button className="subtle-button enabled-button" type="button" disabled={busy} onClick={() => void remove(feed)}>Potvrdit odstranění</button></div></div> : <div className="feed-actions"><button className="subtle-button enabled-button" type="button" disabled={busy || !feed.enabled} onClick={() => void fetchArticles(feed)} aria-label={`Načíst zprávy ze zdroje ${feed.title}`}>Načíst zprávy</button><button className="subtle-button enabled-button" type="button" disabled={busy} onClick={() => { if (!confirmDiscardRule(feed.id)) return; setEditing(feed.id); setEditTitle(feed.title); setEditUrl(feed.url) }} aria-label={`Upravit zdroj ${feed.title}`}>Upravit</button><button className="subtle-button enabled-button" type="button" disabled={busy} onClick={() => void setFeed(feed, { enabled: !feed.enabled })} aria-label={`${feed.enabled ? 'Pozastavit' : 'Zapnout'} zdroj ${feed.title}`}>{feed.enabled ? 'Pozastavit' : 'Zapnout'}</button><button className="subtle-button enabled-button" type="button" disabled={busy} onClick={() => setConfirmDelete(feed.id)} aria-label={`Odstranit zdroj ${feed.title}`}>Odstranit</button></div>}</>
          )} />)}</ul>
        </div>
      </section>
    </div>
    <section className="panel opml-panel" aria-labelledby="opml-title"><div className="panel-heading"><div className="heading-icon"><Rss size={20} aria-hidden /><h2 id="opml-title">Přenos seznamu zdrojů</h2></div></div>
      <form className="opml-form" onSubmit={importSources}><label htmlFor="opml-file">Soubor OPML v UTF-8</label><input key={fileKey} id="opml-file" type="file" accept=".opml,.xml,text/xml,application/xml,text/x-opml" onChange={event => setImportFile(event.target.files?.[0] ?? null)} /><button type="submit" className="subtle-button enabled-button" disabled={busy || !importFile}>Importovat zdroje</button><a className="subtle-button enabled-button opml-export" href="/api/v1/feeds/export-opml" download>Exportovat zdroje</a><a className="subtle-button enabled-button opml-export" href="/api/v1/feeds/export-opml-parts" download>Exportovat po částech (ZIP)</a></form>
      {importNotice && <p role="status">{importNotice}</p>}{importError && <p role="alert" className="error-message">{importError}</p>}
      <p>Import přidá nové zdroje a existující přeskočí. Jeden soubor může mít nejvýše 1 000 zdrojů a 512 kB. Rozdělený export podporuje nejvýše 10 000 zdrojů a obsahuje soubory OPML v ZIPu; nejprve je rozbalte a potom postupně importujte. Přenášejí se názvy a adresy, nikoli uložené zprávy nebo stav pozastavení.</p>
    </section>
    <section className="panel articles-panel" aria-labelledby="articles-title"><div className="panel-heading"><div className="heading-icon"><Newspaper size={20} aria-hidden /><h2 id="articles-title">Načtené zprávy</h2></div><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={reloadArticles}>Obnovit zprávy</button></div><div className="article-content">{newArticlesAvailable && <p role="status">Zdroje se mezitím načetly nebo změnily. Pro aktuální zprávy použijte Obnovit zprávy; tím se zruší označení pro hromadné rozhodnutí.</p>}{monitorError && <p role="status">Průběžnou kontrolu zdrojů se nepodařilo načíst. Zkuste obnovit seznam zdrojů.</p>}<ArticleList version={articleVersion} feeds={feeds} onCreateText={onCreateText} /></div></section>
    <p className="footer-note">Výběr se ukládá místně. Texty a experimentální místní hudbu lze připravit v dalších částech.</p>
  </>
}

function App() {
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
  const [streamInitialArea, setStreamInitialArea] = useState<'operation' | 'profiles'>('operation')
  const [musicDirty, setMusicDirty] = useState(false)
  const [lyricDirty, setLyricDirty] = useState(false)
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
  const [reviewTargetOnOpen, setReviewTargetOnOpen] = useState<ReviewTarget | null>(null)
  const mainRef = useRef<HTMLElement>(null)
  const initialPage = useRef(true)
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
  function navigate(next: typeof page) {
    if (page === 'sources' && next !== 'sources' && sourceDirty && !window.confirm('Máte neuložené pravidlo výběru zpráv nebo probíhá jeho ukládání. Chcete přesto odejít?')) return false
    if (page === 'stream' && next !== 'stream' && streamDirty && !window.confirm('Máte neuložené změny nebo neověřený výsledek uložení ve vysílání. Chcete přesto odejít?')) return false
    if (page === 'music' && next !== 'music' && musicDirty && !window.confirm('Máte rozepsané zadání hudby, neuložený styl nebo probíhá operace. Chcete přesto odejít?')) return false
    if (page === 'prompts' && next !== 'prompts' && (lyricDirty || promptDirty) && !window.confirm(lyricDirty && promptDirty ? 'Máte neuložený text a rozepsaný prompt, sadu nebo zadání generování. Chcete odejít a zahodit změny?' : lyricDirty ? 'Máte neuložený text písně. Chcete odejít a zahodit ho?' : 'Máte rozepsaný prompt, sadu nebo zadání generování. Chcete odejít a zahodit změny?')) return false
    if (next === 'stream' && page !== 'stream') setStreamInitialArea('operation')
    if (next !== 'prompts') setArticleHandoff(null)
    if (next !== 'music') { setMusicHandoff(null); setMusicModel(undefined); setMusicQueueOnOpen('') }
    if (next !== 'playlist') setPlaylistReviewOnOpen(false)
    if (next !== 'sources') setSourcesAttentionOnOpen(false)
    setReviewTargetOnOpen(null)
    if (next === page) {
      mainRef.current?.focus({ preventScroll: true })
      window.scrollTo(0, 0)
    }
    setPage(next)
    return true
  }
  function openText(article: Article, focusLyrics = false) {
    if (!article.current_revision_id || article.decision !== 'selected' || article.decision_stale) return
    if (navigate('prompts')) setArticleHandoff({ id: article.id, revisionId: article.current_revision_id, focusLyrics })
  }
  function openMusic(value: MusicHandoff) {
    if (navigate('music')) setMusicHandoff(value)
  }

  useLayoutEffect(() => {
    const titles: Record<typeof page, string> = { overview: 'Přehled', sources: 'Zprávy', prompts: 'Texty a prompty', music: 'Generování a skladby', playlist: 'Playlist', stream: 'Stream a kvalita', models: 'Modely', statistics: 'Statistiky', settings: 'Nastavení' }
    document.title = `${titles[page]} — NewsRS`
    if (initialPage.current) { initialPage.current = false; return }
    mainRef.current?.focus({ preventScroll: true })
    window.scrollTo(0, 0)
  }, [page])

  useEffect(() => {
    if (!reviewTargetOnOpen) return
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

  const status = backend === 'connected' ? 'Backend dostupný' : backend === 'loading' ? 'Ověřuji backend' : 'Backend nedostupný'

  return <div className="app-shell">
    <a className="skip-link" href="#main">Přejít na obsah</a>
    {sessionExpired && <div role="alert" className="session-expired">
      <p>Přihlášení vypršelo. Rozepsaný obsah zůstává v této kartě; uložení a další načítání vyžaduje nové přihlášení.</p>
      <a href="/auth/login" target="_blank" rel="noopener noreferrer">Přihlásit se v nové kartě</a>{' '}
      <button type="button" disabled={sessionCheck === 'checking'} onClick={() => void resumeSession()}>Ověřit přihlášení</button>
      {sessionCheck === 'error' && <p>Platné přihlášení se nepodařilo ověřit. Přihlaste se znovu a zkuste ověření opakovat.</p>}
    </div>}
    <header className="topbar">
      <div className="brand"><AudioLines size={26} aria-hidden /><strong>NewsRS</strong></div>
      <span className="product-name">Hudební zpravodajské studio</span>
      <div className="top-actions">
        <div className={`connection ${backend}`}><span className="status-dot" aria-hidden="true" />{status}</div>
        <span className="sr-only" role="alert">{backendNotice}</span>
        <button className="icon-button" type="button" aria-label={theme === 'dark' ? 'Zapnout světlý motiv' : 'Zapnout tmavý motiv'} onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
          {theme === 'dark' ? <Sun size={20} aria-hidden /> : <Moon size={20} aria-hidden />}
        </button>
        <AlertCenter obs={obs.state} onNavigate={navigate} onOperationalChange={setOperationalNotices} />
      </div>
    </header>

    <aside className="sidebar" aria-label="Hlavní navigace">
      <nav><ul>{navigation.map(({ label, icon: ItemIcon }, index) => <li key={label}>
        <button className={`nav-item ${page === navigationPages[index] ? 'active' : ''}`} type="button" aria-current={page === navigationPages[index] ? 'page' : undefined} onClick={() => navigate(navigationPages[index])}><ItemIcon size={20} aria-hidden /><span>{label}</span></button>
      </li>)}</ul></nav>
      <div className="sidebar-note"><span className="eyebrow">VÝVOJOVÁ VERZE</span><p>Další funkce postupně doplňujeme.</p></div>
    </aside>

    <main id="main" ref={mainRef} tabIndex={-1}>
      <AgentSessionRelay />
      <audio ref={player.audioRef} hidden preload="none" onEnded={player.ended} onPause={player.paused} onTimeUpdate={player.updated} onLoadedMetadata={player.updated} onWaiting={player.waiting} onPlaying={player.playing} onError={player.failed} />
      {page === 'overview' ? <>
      <div className="page-heading"><div><p className="eyebrow">VAŠE ZPRÁVY V HUDBĚ</p><h1>Přehled</h1><p>Od vybrané zprávy až k živému vysílání.</p></div></div>
      <div className="dashboard">
        <div className="primary-column">
          <OverviewPriority operational={operationalNotices} open={(target,queueFilter,reviewTarget)=>{if(navigate(target)){if(target==='playlist')setPlaylistReviewOnOpen(true);if(target==='music')setMusicQueueOnOpen(queueFilter ?? '');if(target==='sources')setSourcesAttentionOnOpen(true);setReviewTargetOnOpen(reviewTarget ?? null)}}} />
          <OverviewWorkflow obsActive={freshObs?.active ?? null} obsReconnecting={freshObs?.reconnecting ?? false} open={index => { if (index === 4) { if (navigate('stream')) setStreamInitialArea('profiles') } else navigate(index === 0 ? 'sources' : index === 1 ? 'prompts' : index === 2 ? 'music' : 'playlist') }} />
          <div className="content-grid">
            <section className="panel news-panel" aria-labelledby="news-title"><div className="panel-heading"><div className="heading-icon"><Rss size={20} aria-hidden /><h2 id="news-title">Vybrané RSS zprávy</h2></div><button className="subtle-button enabled-button" onClick={() => navigate('sources')}>+ Přidat zdroj</button></div>
              <div className="article-content"><ArticleList version={0} selectedOnly onCreateText={openText} /></div>
            </section>
            <section className="panel generation-panel" aria-labelledby="generation-title"><div className="panel-heading"><div className="heading-icon"><Sparkles size={20} aria-hidden /><h2 id="generation-title">Aktuální generování</h2></div></div>
              <OverviewGeneration open={() => navigate('music')} />
            </section>
          </div>
        </div>
        <aside className="panel stream-panel" aria-labelledby="stream-title"><div className="panel-heading"><div className="heading-icon"><Radio size={21} aria-hidden /><h2 id="stream-title">Stav streamu</h2></div></div>
          <div className="stream-status"><span className="status-icon"><CircleAlert size={20} aria-hidden /></span><div><strong>{freshObs ? freshObs.reconnecting ? 'OBS obnovovalo připojení' : freshObs.active ? 'Při kontrole vysílalo' : 'Při kontrole nevysílalo' : 'Stav není dostupný'}</strong><p>{obsSnapshot ? `Kontrola ${new Date(obsSnapshot.checked_at).toLocaleString('cs-CZ')}; ${!freshObs ? 'údaje již nejsou aktuální.' : obs.state.phase === 'watching' ? 'sledování je zapnuté.' : 'stav se sám neaktualizuje.'}` : obs.state.phase === 'retrying' ? 'Spojení se nezdařilo, další kontrola se připravuje.' : 'Sledování lze zapnout v části Stream.'}</p></div></div>
          <dl className="metrics"><div><dt>Platforma</dt><dd>Nezjištěna</dd></div><div><dt>Nastavené rozlišení OBS</dt><dd>{freshObs ? `${freshObs.width} × ${freshObs.height}` : 'Nedostupné'}</dd></div><div><dt>Nastavená frekvence OBS</dt><dd>{freshObs ? `${freshObs.fps_numerator}/${freshObs.fps_denominator}` : 'Nedostupné'}</dd></div><div><dt>Vykreslování OBS</dt><dd>{freshObs?.render_stats ? `${freshObs.render_stats.active_fps.toLocaleString('cs-CZ', { maximumFractionDigits: 1 })} sn./s` : 'Nedostupné'}</dd></div><div><dt>Celkový tok · odhad</dt><dd>{!freshObs || obs.state.bitrateKbps === null ? 'Nedostupný' : `${obs.state.bitrateKbps.toLocaleString('cs-CZ')} kb/s`}</dd></div></dl>
          <HardwareStatus />
        </aside>
        <section className="panel player-panel" aria-labelledby="player-title"><PlaybackControls player={player} /><div className="queue-empty"><div className="heading-icon"><ListMusic size={20} aria-hidden /><h2>Ve frontě</h2></div><OverviewPlaylist currentId={player.current?.id || null} repeat={player.repeat} open={() => navigate('playlist')} /></div></section>
      </div>
      <p className="footer-note"><LoaderCircle size={15} aria-hidden /> NewsRS je ve vývoji. Zobrazené nedostupné funkce zatím nelze používat.</p>
      </> : page === 'sources' ? <SourcesPanel onCreateText={openText} onDirtyChange={setSourceDirty} attentionOnOpen={sourcesAttentionOnOpen} /> : page === 'prompts' ? <PromptPanel handoff={articleHandoff} onCreateMusic={openMusic} onLyricDirtyChange={setLyricDirty} onPromptDirtyChange={setPromptDirty} preparedSet={preparedSet} onPrepareSet={setPreparedSet} onClearSet={() => setPreparedSet(null)} /> : page === 'music' ? <MusicPanel handoff={musicHandoff} initialModel={musicModel} initialQueueFilter={musicQueueOnOpen} onDirtyChange={setMusicDirty} preparedSet={preparedSet} onClearSet={() => setPreparedSet(null)} /> : page === 'playlist' ? <PlaylistPanel player={player} reviewOnOpen={playlistReviewOnOpen} /> : page === 'stream' ? <StreamPanel onDirtyChange={setStreamDirty} obs={obs} initialArea={streamInitialArea} /> : page === 'models' ? <ModelsPanel onOpenAce={() => { setMusicModel('acestep-v15-turbo'); navigate('music') }} /> : page === 'statistics' ? <StatisticsPanel /> : <SettingsPanel reviewTargetOnOpen={reviewTargetOnOpen} />}
    </main>
  </div>
}

const outputParams = new URLSearchParams(window.location.search)
const outputIds = outputParams.getAll('newsrs_visual_scene')
const currentFlags = outputParams.getAll('now_playing')
createRoot(document.getElementById('root')!).render(outputIds.length ? <SceneOutput id={outputIds.length === 1 ? outputIds[0] : ''} showCurrent={currentFlags.length === 1 && currentFlags[0] === '1'} /> : <App />)
