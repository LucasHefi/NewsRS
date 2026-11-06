import { useEffect, useRef, useState, type FormEvent } from 'react'
import { FileText } from 'lucide-react'
import { apiRequest } from './api'
import { AdditionalSources } from './AdditionalSources'
import { ArticleSearch } from './ArticleSearch'
import { loadSelectedArticles, type ArticleHandoff } from './selectedArticles'
import type { MusicHandoff } from './musicHandoff'

type Article = { id: string; title: string; feed_title: string; current_revision_id: string }
type Revision = { id: string; sequence: number; title: string; body: string; status: 'draft' | 'approved'; created_at: string; editor: 'agent' | 'unknown' }
type Source = {
  article_id: string; article_revision_id: string; revision_sequence: number; title: string; summary: string | null
  url: string | null; feed_title: string; feed_url: string; confirmed_current: boolean; inferred: boolean; captured_at: string
}
type Lyric = { id: string; origin: 'manual' | 'local_ai' | 'cloud_ai' | 'plugin' | 'agent'; created_at: string; current: Revision; sources_current: boolean; sources: Source[]; generation: null | {
  provider: 'local' | 'openai' | 'anthropic' | 'plugin'; prompt_revision_id: string; prompt_name: string; prompt_sequence: number; model_requested: string; model_returned: string | null; input_tokens: number | null; output_tokens: number | null
  plugin_id: string | null; plugin_version: string | null; plugin_manifest_sha256: string | null; plugin_entrypoint_sha256: string | null
}; source: Source }
const headers = { 'Content-Type': 'application/json' }

function safeUrl(value: string | null): string | null {
  if (!value) return null
  try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null }
  catch { return null }
}

function LyricComparison({ lyric, draft }: { lyric: Lyric; draft: string | null }) {
  return <details className="lyric-comparison">
    <summary aria-label={'Porovnat text ' + lyric.current.title + ' se zprávami'}>Porovnat text se zprávami</summary>
    <p>Porovnejte návrh s uloženými titulky a souhrny zpráv.{lyric.generation && ' Model může přidat nebo změnit informace.'}</p>
    <div className="lyric-comparison-grid">
      <section aria-label="Podklady textu">
        <h3>Podklady</h3>
        {lyric.sources.map(source => <div className="lyric-comparison-source" key={source.article_revision_id}>
          <strong>{source.title}</strong><p>{source.feed_title} · verze {source.revision_sequence}{!source.confirmed_current && ' · neaktuální'}</p>
          <p className="prompt-instruction">{source.summary || 'U tohoto znění není uložen souhrn.'}</p>
          {safeUrl(source.url) && <a href={safeUrl(source.url)!} target="_blank" rel="noopener noreferrer">Otevřít původní článek</a>}
        </div>)}
      </section>
      <section aria-label="Porovnávaný text písně">
        <h3>{draft === null ? 'Uložený text písně' : 'Rozpracované změny'}</h3>
        {draft !== null && <p>Úpravy ještě nejsou uložené.</p>}
        <p className="prompt-instruction">{draft === null ? lyric.current.body : draft}</p>
      </section>
    </div>
  </details>
}

function LyricHistory({ lyric }: { lyric: Lyric }) {
  const [open, setOpen] = useState(false)
  const [versions, setVersions] = useState<Revision[] | null>(null)
  const [error, setError] = useState('')
  const [cursors, setCursors] = useState<(number | null)[]>([null])
  const [page, setPage] = useState(0)
  useEffect(() => { setCursors([null]); setPage(0) }, [lyric.id, lyric.current.id])
  useEffect(() => {
    if (!open) return
    const controller = new AbortController(); setVersions(null); setError('')
    const params = new URLSearchParams({ limit: '21' })
    if (cursors[page] !== null) params.set('before', String(cursors[page]))
    apiRequest(`/api/v1/lyrics/${encodeURIComponent(lyric.id)}/revisions?${params}`, { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((data: unknown) => {
        if (!Array.isArray(data) || data.length > 21 || data.some((item, index) => !item ||
            typeof item.id !== 'string' || !Number.isSafeInteger(item.sequence) || item.sequence < 1 ||
            (cursors[page] !== null && item.sequence >= cursors[page]!) || (index > 0 && item.sequence >= data[index - 1].sequence) ||
            typeof item.title !== 'string' || typeof item.body !== 'string' || !['draft', 'approved'].includes(item.status) ||
            !['agent', 'unknown'].includes(item.editor) || typeof item.created_at !== 'string' || !Number.isFinite(Date.parse(item.created_at))))
          throw new Error('Odpověď historie není platná.')
        if (!controller.signal.aborted) setVersions(data as Revision[])
      })
      .catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Historii nelze načíst.') })
    return () => controller.abort()
  }, [open, lyric.id, lyric.current.id, page, cursors])
  return <div className="article-history"><button className="subtle-button enabled-button" type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}>{open ? 'Skrýt historii textu' : 'Historie textu'}</button>
    {open && (error ? <p role="alert" className="error-message">{error}</p> : !versions ? <p role="status">Načítání historie…</p> : <><ol className="prompt-history">{versions.slice(0, 20).map(item => <li key={item.id}><strong>Verze {item.sequence} · {item.status === 'approved' ? 'Schváleno' : 'Návrh'} · {item.title}</strong>{item.editor === 'agent' && ' · přes agentní API'} · <time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString('cs-CZ')}</time><p className="prompt-instruction">{item.body}</p></li>)}</ol><div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={page === 0} onClick={() => setPage(value => value - 1)}>Novější verze</button><span>Strana {page + 1}</span><button type="button" className="subtle-button enabled-button" disabled={versions.length <= 20} onClick={() => { setCursors(value => [...value.slice(0, page + 1), versions[19].sequence]); setPage(value => value + 1) }}>Starší verze</button></div></>)}
  </div>
}

function GenerationInput({ lyric }: { lyric: Lyric }) {
  const [open, setOpen] = useState(false)
  const [value, setValue] = useState<{system_instruction: string; source_message: string; output_limit: number; timeout_seconds: number} | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    if (!open || !lyric.generation) return
    const controller = new AbortController()
    setValue(null); setError('')
    apiRequest(`/api/v1/lyrics/${encodeURIComponent(lyric.id)}/generation-input`, { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((data: unknown) => {
        if (!data || typeof data !== 'object') throw new Error('Uložené zadání nelze ověřit.')
        const item = data as Record<string, unknown>
        if (item.prompt_revision_id !== lyric.generation?.prompt_revision_id || typeof item.system_instruction !== 'string' || typeof item.source_message !== 'string' || !Number.isInteger(item.output_limit) || !Number.isInteger(item.timeout_seconds)) throw new Error('Uložené zadání nelze ověřit.')
        if (!controller.signal.aborted) setValue(item as typeof value)
      }).catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Zadání nelze načíst.') })
    return () => controller.abort()
  }, [open, lyric.id, lyric.generation?.prompt_revision_id])
  return <div className="article-history"><button className="subtle-button enabled-button" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Skrýt původní zadání' : 'Zobrazit původní zadání'}</button>
    {open && (error ? <p role="alert" className="error-message">{error}</p> : !value ? <p role="status">Načítání zadání…</p> : <div>
      <p>Takto aplikace připravila vstup při vzniku návrhu. Pozdější úpravy promptu nebo zdrojů jej nemění. Poskytovatel nebo plugin mohl vstup dále zpracovat.</p>
      <h4>Pokyny</h4><pre className="prompt-instruction">{value.system_instruction}</pre>
      <h4>Předané podklady a styl</h4><pre className="prompt-instruction">{value.source_message}</pre>
      <p>Limit výstupu: {value.output_limit} tokenů · časový limit: {value.timeout_seconds} s.</p>
    </div>)}
  </div>
}

export function LyricsPanel({ refreshVersion = 0, handoff = null, onCreateMusic, onDirtyChange }: { refreshVersion?: number; handoff?: ArticleHandoff | null; onCreateMusic: (value: MusicHandoff) => void; onDirtyChange: (dirty: boolean) => void }) {
  const [articles, setArticles] = useState<Article[]>([])
  const [lyrics, setLyrics] = useState<Lyric[]>([])
  const [articleId, setArticleId] = useState('')
  const [additionalIds, setAdditionalIds] = useState<string[]>([])
  const [additionalRevisions, setAdditionalRevisions] = useState<Record<string, string>>({})
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const [editTitle, setEditTitle] = useState('')
  const [editBody, setEditBody] = useState('')
  const [expected, setExpected] = useState('')
  const editBaseline = useRef({ title:'', body:'' })
  const [page, setPage] = useState(0)
  const [queryDraft, setQueryDraft] = useState('')
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState<'' | 'draft' | 'approved'>('')
  const [onlySource, setOnlySource] = useState(Boolean(handoff))
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [unknownOutcome, setUnknownOutcome] = useState(false)
  const [reviewReady, setReviewReady] = useState(false)
  const [reviewVersion, setReviewVersion] = useState(0)
  const mutationInFlight = useRef(false)
  const [error, setError] = useState('')
  const [sourceLoadError, setSourceLoadError] = useState('')
  const [lyricsLoadError, setLyricsLoadError] = useState('')
  const [notice, setNotice] = useState('')
  const handoffApplied = useRef(false)
  const loadSequence = useRef(0)
  const [pinnedArticle, setPinnedArticle] = useState<ArticleHandoff | null>(null)
  const pageSize = 20
  const dirty = !!title || !!body || (editing !== null && (editTitle !== editBaseline.current.title || editBody !== editBaseline.current.body))

  useEffect(() => { onDirtyChange(dirty) }, [dirty, onDirtyChange])
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])
  useEffect(() => {
    if (!dirty) return
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [dirty])

  useEffect(() => { if (refreshVersion > 0) setPage(0) }, [refreshVersion])
  useEffect(() => { handoffApplied.current = false; setPinnedArticle(null); setOnlySource(Boolean(handoff)); setPage(0) }, [handoff?.id, handoff?.revisionId])

  async function load(signal?: AbortSignal) {
    const request = ++loadSequence.current
    setLoading(true)
    try {
      const requestSignal = signal ? AbortSignal.any([signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000)
      const params = new URLSearchParams({ limit:String(pageSize + 1), offset:String(page * pageSize) })
      if (onlySource && handoff) params.set('source_article_id',handoff.id)
      if (query) params.set('q',query)
      if (statusFilter) params.set('status',statusFilter)
      const [selectedResult, documents] = await Promise.allSettled([
        loadSelectedArticles(handoff, requestSignal, [...(articleId && pinnedArticle ? [{ id: articleId, current_revision_id: pinnedArticle.revisionId }] : []), ...additionalIds.map(id => ({ id, current_revision_id: additionalRevisions[id] || '' }))]),
        apiRequest(`/api/v1/lyrics?${params}`, { signal: requestSignal, cache:'no-store' }).then(response => response.json()),
      ])
      if (signal?.aborted || request !== loadSequence.current) return
      setError('')
      if (documents.status === 'fulfilled' && Array.isArray(documents.value)) {
        setLyrics(documents.value as Lyric[]); setLyricsLoadError('')
        if (unknownOutcome && !onlySource && !query && !statusFilter && page === 0) setReviewReady(true)
      } else {
        setLyrics([]); setLyricsLoadError('Seznam textů není dostupný. Zkuste jej obnovit.')
      }
      if (selectedResult.status === 'fulfilled' && Array.isArray(selectedResult.value.articles)) {
        const selected: Article[] = selectedResult.value.articles
        setArticles(selected); setSourceLoadError('')
        if (!handoffApplied.current && selectedResult.value.preferredId && handoff) {
          handoffApplied.current = true; setArticleId(selectedResult.value.preferredId); setPinnedArticle(handoff)
        } else {
          setArticleId(value => selected.some(item => item.id === value) ? value : '')
        }
      } else {
        setArticles([]); setSourceLoadError('Potvrzené zprávy se nepodařilo načíst. Před uložením návrhu je znovu ověřte.')
      }
    } catch { if (!signal?.aborted && request === loadSequence.current) { setArticles([]); setLyrics([]); setSourceLoadError('Potvrzené zprávy se nepodařilo načíst. Před uložením návrhu je znovu ověřte.'); setLyricsLoadError('Seznam textů není dostupný. Zkuste jej obnovit.') } }
    finally { if (!signal?.aborted && request === loadSequence.current) setLoading(false) }
  }
  useEffect(() => { const controller = new AbortController(); void load(controller.signal); return () => controller.abort() }, [page, refreshVersion, onlySource, query, statusFilter, reviewVersion, handoff?.id, handoff?.revisionId])

  async function mutate(path: string, payload: object, message: string) {
    if (mutationInFlight.current || unknownOutcome) return false
    mutationInFlight.current = true
    ++loadSequence.current
    setBusy(true); setError(''); setNotice('')
    try {
      let response: Response
      try { response = await fetch(path, { method: 'POST', headers, body: JSON.stringify(payload), signal: AbortSignal.timeout(10000) }) }
      catch { throw new Error('unknown-outcome') }
      if (response.status >= 500) throw new Error('unknown-outcome')
      if (!response.ok) {
        const data: unknown = await response.json().catch(() => null)
        throw new Error(typeof data === 'object' && data !== null && 'detail' in data && typeof data.detail === 'string' ? data.detail : 'Změnu nelze uložit.')
      }
      setNotice(message)
      await load()
      return true
    } catch (err) {
      if (err instanceof Error && err.message === 'unknown-outcome') {
        ++loadSequence.current; setLoading(false); setLyrics([]); setReviewReady(false); setUnknownOutcome(true)
      } else setError(err instanceof Error ? err.message : 'Změnu nelze uložit.')
      return false
    }
    finally { mutationInFlight.current = false; setBusy(false) }
  }
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (sourceLoadError) return
    const source = articles.find(article => article.id === articleId)
    if (pinnedArticle && (!source || source.id !== pinnedArticle.id || source.current_revision_id !== pinnedArticle.revisionId)) {
      setArticleId(''); setPinnedArticle(null); setError('Zpráva se mezitím změnila. Zkontrolujte ji a vyberte znovu.'); return
    }
    const additional = additionalIds.map(id => articles.find(article => article.id === id))
    if (!source || additional.some(item => !item || item.id === articleId || additionalRevisions[item.id] !== item.current_revision_id)) { setError('Některá další zpráva se změnila nebo není dostupná. Odeberte ji a zvolte znovu.'); return }
    if (await mutate('/api/v1/lyrics', { article_id: source.id, article_revision_id: source.current_revision_id,
      additional_sources: additional.map(item => ({ article_id: item!.id, article_revision_id: item!.current_revision_id })), title, body }, 'Návrh je uložený.')) {
      setTitle(''); setBody(''); setAdditionalIds([]); setAdditionalRevisions({}); if (page !== 0) setPage(0)
    }
  }
  async function save(event: FormEvent<HTMLFormElement>, lyricId: string) {
    event.preventDefault()
    if (await mutate(`/api/v1/lyrics/${encodeURIComponent(lyricId)}/revisions`, { expected_revision_id: expected, title: editTitle, body: editBody }, 'Text je uložený.')) setEditing(null)
  }
  async function approve(lyric: Lyric) {
    await mutate(`/api/v1/lyrics/${encodeURIComponent(lyric.id)}/approval`, { expected_revision_id: lyric.current.id }, 'Text je schválený.')
  }

  function chooseAdditional(ids: string[]) {
    setAdditionalRevisions(previous => Object.fromEntries(ids.map(id => [id, previous[id] || articles.find(item => item.id === id)?.current_revision_id || ''])))
    setAdditionalIds(ids)
  }
  function discover(article: Article) {
    setArticles(previous => [article, ...previous.filter(item => item.id !== article.id)])
  }
  const changedAdditional = additionalIds.some(id => articles.find(item => item.id === id)?.current_revision_id !== additionalRevisions[id])
  const changedPrimary = !!pinnedArticle && (!articleId || articles.find(item => item.id === articleId)?.current_revision_id !== pinnedArticle.revisionId)

  return <>
    <section className="panel"><div className="panel-heading"><div className="heading-icon"><FileText size={20} aria-hidden /><h2>Ručně napsat text</h2></div><button type="button" className="subtle-button enabled-button" disabled={busy || loading || editing !== null} onClick={() => void load()}>Obnovit</button></div>
      <form className="feed-form" onSubmit={event => void create(event)}>
        <label htmlFor="lyric-article">Hlavní potvrzená zpráva</label><select id="lyric-article" required disabled={busy || loading || !!sourceLoadError} value={articleId} onChange={event => { const id = event.target.value; const item = articles.find(article => article.id === id); handoffApplied.current = true; setArticleId(id); setPinnedArticle(item ? { id, revisionId: item.current_revision_id } : null); chooseAdditional(additionalIds.filter(existing => existing !== id)) }}><option value="">Vyberte zprávu</option>{articles.map(article => <option key={article.id} value={article.id}>{article.feed_title}: {article.title}</option>)}</select>
        <ArticleSearch busy={busy || loading || !!sourceLoadError} onPrimary={article => { discover(article); handoffApplied.current = true; setArticleId(article.id); setPinnedArticle({ id: article.id, revisionId: article.current_revision_id }); chooseAdditional(additionalIds.filter(id => id !== article.id)); setError('') }} onAdditional={article => { if (!articleId || article.id === articleId) { setError('Nejprve zvolte jinou hlavní zprávu.'); return } if (!additionalIds.includes(article.id) && additionalIds.length >= 9) { setError('Lze vybrat nejvýše devět dalších zpráv.'); return } discover(article); setAdditionalIds(ids => ids.includes(article.id) ? ids : [...ids, article.id]); setAdditionalRevisions(previous => ({ ...previous, [article.id]: article.current_revision_id })); setError('') }} />
        <AdditionalSources articles={articles} primaryId={articleId} selectedIds={additionalIds} onChange={chooseAdditional} disabled={busy || loading || !!sourceLoadError} note="Každá zpráva se uloží jako podklad textu. Pokud se některá změní, bude pro další použití nutný nový návrh." />
        {sourceLoadError && <p role="alert" className="error-message">{sourceLoadError}</p>}
        {!sourceLoadError && changedPrimary && <p role="alert" className="error-message">Hlavní zpráva se změnila nebo není dostupná. Vyberte ji znovu.</p>}
        {!sourceLoadError && changedAdditional && <p role="alert" className="error-message">Některá další zpráva se změnila nebo není dostupná. Odeberte ji a zvolte znovu.</p>}
        {!sourceLoadError && !articles.length && <p>Nejprve ve Zprávách vyberte aktuální znění zprávy.</p>}
        <label htmlFor="lyric-title">Název textu</label><input id="lyric-title" required maxLength={200} value={title} onChange={event => setTitle(event.target.value)} />
        <label htmlFor="lyric-body">Text písně</label><textarea id="lyric-body" required rows={8} maxLength={20000} value={body} onChange={event => setBody(event.target.value)} />
        <p>Text se uloží jako ruční návrh společně s původním zněním vybraných zpráv.</p>
        <button className="primary-button" type="submit" disabled={busy || loading || unknownOutcome || !!sourceLoadError || !articleId || changedPrimary || changedAdditional}>Uložit návrh</button>
      </form>
    </section>
    <section id="lyrics-list" tabIndex={-1} className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><FileText size={20} aria-hidden /><h2>Texty písní</h2></div></div><div className="article-content">
      {error && <p className="error-message" role="alert">{error}</p>}{lyricsLoadError && <p className="error-message" role="alert">{lyricsLoadError}</p>}{notice && <p role="status">{notice}</p>}
      {unknownOutcome && <div role="alert" className="error-message"><p>Výsledek uložení není známý. Rozepsaný text zůstal zachovaný. Obnovte a zkontrolujte seznam textů a jejich historie, než budete pokračovat.</p><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => { setReviewReady(false); setOnlySource(false); setQueryDraft(''); setQuery(''); setStatusFilter(''); setPage(0); setReviewVersion(value => value + 1) }}>Obnovit seznam textů</button>{reviewReady && <button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => { setUnknownOutcome(false); setReviewReady(false) }}>Zkontroloval(a) jsem texty</button>}</div>}
      <form className="feed-form" onSubmit={event => { event.preventDefault(); setPage(0); setQuery(queryDraft.trim()) }}><label htmlFor="lyric-search">Hledat podle názvu textu</label><input id="lyric-search" maxLength={200} value={queryDraft} disabled={busy || editing !== null || unknownOutcome} onChange={event => setQueryDraft(event.target.value)} /><label htmlFor="lyric-status">Stav textu</label><select id="lyric-status" value={statusFilter} disabled={busy || editing !== null || unknownOutcome} onChange={event => { setPage(0); setStatusFilter(event.target.value as typeof statusFilter) }}><option value="">Všechny</option><option value="draft">Návrhy</option><option value="approved">Schválené</option></select><div className="article-pagination"><button type="submit" disabled={busy || loading || editing !== null || unknownOutcome}>Hledat texty</button><button type="button" disabled={busy || loading || editing !== null || unknownOutcome || (!query && !queryDraft && !statusFilter)} onClick={() => { setPage(0); setQueryDraft(''); setQuery(''); setStatusFilter('') }}>Zrušit filtry textů</button></div>{query && <p>Aktivní hledání: {query}.</p>}</form>
      {handoff && <><label><input type="checkbox" checked={onlySource} disabled={busy || editing !== null || unknownOutcome} onChange={event => { setLyrics([]); setLoading(true); setPage(0); setOnlySource(event.target.checked) }} /> Jen texty k předané zprávě</label>{onlySource && <p>Včetně textů ze starších znění a textů, kde je zpráva dalším zdrojem.</p>}</>}
      {editing && !loading && !lyrics.some(lyric => lyric.id === editing) && <form className="edit-feed prompt-edit" onSubmit={event => void save(event, editing)}><p role="status">Upravovaný text nyní není v načteném seznamu. Rozpracovaná úprava zůstala zachovaná.</p><label htmlFor="lyric-edit-missing-title">Název rozpracovaného textu</label><input id="lyric-edit-missing-title" required maxLength={200} value={editTitle} onChange={event => setEditTitle(event.target.value)} /><label htmlFor="lyric-edit-missing-body">Rozpracovaný text písně</label><textarea id="lyric-edit-missing-body" rows={8} required maxLength={20000} value={editBody} onChange={event => setEditBody(event.target.value)} /><button type="submit" disabled={busy || unknownOutcome || !!lyricsLoadError}>Uložit změny</button>{' '}<button type="button" disabled={busy} onClick={() => setEditing(null)}>Zahodit úpravu</button></form>}
      {loading ? <p role="status">Načítání textů…</p> : lyricsLoadError ? null : lyrics.length === 0 ? <p>{query || statusFilter ? 'Filtrům neodpovídají žádné texty.' : onlySource && handoff ? 'K této zprávě zatím nejsou uložené žádné texty.' : 'Zatím zde nejsou žádné texty.'}</p> : <ul className="article-list">{lyrics.slice(0, pageSize).map(lyric => <li key={lyric.id}>
        <div className="feed-row-title"><strong>{lyric.current.title}</strong><span className="tag">{lyric.current.status === 'approved' ? 'Schváleno' : 'Návrh'} · {lyric.origin === 'agent' ? 'agentní API' : lyric.origin === 'manual' ? 'ručně' : lyric.origin === 'plugin' ? 'plugin' : lyric.origin === 'cloud_ai' ? 'cloudová AI' : 'místní AI'} · verze {lyric.current.sequence}{lyric.current.editor === 'agent' && lyric.origin !== 'agent' ? ' · úprava agentním API' : ''}</span></div>
        {!lyric.sources_current && <p className="error-message">Některý zdroj se změnil, není vybraný nebo byl po vytvoření návrhu odmítnut či odložen. Ani opětovný výběr starý návrh neobnoví; pro další použití vytvořte nový návrh z aktuálně potvrzených zpráv.</p>}
        {lyric.sources.map(source => <details key={source.article_revision_id}><summary>Zdroj: {source.feed_title} · {source.title}{!source.confirmed_current && ' · neaktuální'}</summary><p>Znění zprávy {source.revision_sequence} · zachyceno <time dateTime={source.captured_at}>{new Date(source.captured_at).toLocaleString('cs-CZ')}</time>{source.inferred && ' · záznam vytvořený při migraci'}</p>{source.summary && <p>{source.summary}</p>}{safeUrl(source.url) && <a href={safeUrl(source.url)!} target="_blank" rel="noopener noreferrer">Otevřít původní článek</a>}</details>)}
        {lyric.generation && <details><summary>Původ návrhu</summary><p>Poskytovatel: {lyric.generation.provider === 'plugin' ? `plugin ${lyric.generation.plugin_id} · verze ${lyric.generation.plugin_version}` : lyric.generation.provider === 'local' ? 'místní služba' : lyric.generation.provider === 'openai' ? 'OpenAI' : 'Anthropic'}. Prompt: {lyric.generation.prompt_name}, verze {lyric.generation.prompt_sequence}. Model: {lyric.generation.model_returned || lyric.generation.model_requested}.</p>{lyric.generation.provider === 'plugin' && <p>Otisk manifestu: {lyric.generation.plugin_manifest_sha256}<br />Otisk kódu: {lyric.generation.plugin_entrypoint_sha256}</p>}<p>Vstupní tokeny: {lyric.generation.input_tokens ?? 'nezjištěno'} · výstupní tokeny: {lyric.generation.output_tokens ?? 'nezjištěno'}.</p><GenerationInput lyric={lyric} /><p>Výstup je třeba redakčně zkontrolovat.</p></details>}
        {editing === lyric.id ? <form className="edit-feed prompt-edit" onSubmit={event => void save(event, lyric.id)}><label htmlFor={`lyric-edit-title-${lyric.id}`}>Název textu</label><input id={`lyric-edit-title-${lyric.id}`} required maxLength={200} value={editTitle} onChange={event => setEditTitle(event.target.value)} /><label htmlFor={`lyric-edit-body-${lyric.id}`}>Text písně</label><textarea id={`lyric-edit-body-${lyric.id}`} rows={8} required maxLength={20000} value={editBody} onChange={event => setEditBody(event.target.value)} /><p>Změna schváleného textu vytvoří nový návrh.</p><div className="feed-actions"><button className="subtle-button enabled-button" disabled={busy || unknownOutcome}>Uložit změny</button><button className="subtle-button enabled-button" type="button" disabled={busy} onClick={() => setEditing(null)}>Zrušit</button></div></form> : <><p className="prompt-instruction">{lyric.current.body}</p><div className="feed-actions"><button className="subtle-button enabled-button" type="button" disabled={busy || unknownOutcome || editing !== null} onClick={() => { editBaseline.current = { title:lyric.current.title, body:lyric.current.body }; setEditing(lyric.id); setEditTitle(lyric.current.title); setEditBody(lyric.current.body); setExpected(lyric.current.id) }}>Upravit</button><button className="subtle-button enabled-button" type="button" disabled={busy || unknownOutcome || !lyric.sources_current || lyric.current.status === 'approved'} onClick={() => void approve(lyric)}>Schválit text</button>{lyric.current.status === "approved" && lyric.sources_current && <button className="subtle-button enabled-button" type="button" disabled={busy || unknownOutcome || editing !== null} aria-label={"Vytvořit hudbu z textu " + lyric.current.title} onClick={() => onCreateMusic({ documentId: lyric.id, revisionId: lyric.current.id })}>Vytvořit hudbu</button>}<button className="subtle-button enabled-button" type="button" disabled={busy || editing !== null} aria-label={"Zobrazit skladby k textu " + lyric.current.title} onClick={() => onCreateMusic({ documentId: lyric.id, revisionId: lyric.current.id, intent: 'browse' })}>Zobrazit skladby</button><button className="subtle-button enabled-button" type="button" disabled={busy || editing !== null} aria-label={"Zobrazit úlohy k textu " + lyric.current.title} onClick={() => onCreateMusic({ documentId: lyric.id, revisionId: lyric.current.id, intent: 'jobs' })}>Zobrazit úlohy</button></div></>}
        <LyricComparison lyric={lyric} draft={editing === lyric.id ? editBody : null} />
        <LyricHistory lyric={lyric} />
      </li>)}</ul>}
      <div className="article-pagination"><button className="subtle-button enabled-button" type="button" disabled={busy || loading || editing !== null || page === 0} onClick={() => setPage(value => value - 1)}>Předchozí</button><span>Strana {page + 1}</span><button className="subtle-button enabled-button" type="button" disabled={busy || loading || editing !== null || lyrics.length <= pageSize} onClick={() => setPage(value => value + 1)}>Další</button></div>
    </div></section>
  </>
}
