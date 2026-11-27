import { articleChoiceLabel } from './articleChoiceLabel'
import { lyricMutationConfirmed, lyricMutationKey, readLyricMutation, verifiedLyricReceipt,
  type ExpectedLyricResult, type PendingLyricMutation } from './lyricMutationResult'
import { storeReview } from './verifiedSessionTracking'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { FileText } from 'lucide-react'
import { apiRequest } from './api'
import { AdditionalSources } from './AdditionalSources'
import { ArticleSearch } from './ArticleSearch'
import { CatalogDeleteButton } from './CatalogDeleteButton'
import { loadSelectedArticles, type ArticleHandoff } from './selectedArticles'
import type { MusicHandoff } from './musicHandoff'
import type { SongLyric } from './songStudioApi'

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

export function LyricsPanel({ active, lyricTarget, onClearLyricTarget, libraryVisible, manualVisible, refreshVersion = 0, handoff = null, onCreateMusic, onCreateSong, onDirtyChange, unknownOutcome, setUnknownOutcome, mutationPending, setMutationPending, detachedError, setDetachedError }: { active: boolean; lyricTarget: { id: string; edit: boolean } | null; onClearLyricTarget: () => void; libraryVisible: boolean; manualVisible: boolean; refreshVersion?: number; handoff?: ArticleHandoff | null; onCreateMusic: (value: MusicHandoff) => void; onCreateSong: (value: SongLyric) => void; onDirtyChange: (dirty: boolean) => void; unknownOutcome:boolean; setUnknownOutcome:(value:boolean)=>void; mutationPending:boolean; setMutationPending:(value:boolean)=>void; detachedError:string; setDetachedError:(value:string)=>void }) {
  const [articles, setArticles] = useState<Article[]>([])
  const [lyrics, setLyrics] = useState<Lyric[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [targetLyric, setTargetLyric] = useState<Lyric | null>(null)
  const handledLyricTarget = useRef<typeof lyricTarget>(null)
  const editButtonRef = useRef<HTMLButtonElement>(null)
  const detailHeadingRef = useRef<HTMLHeadingElement>(null)
  const restoreEditFocus = useRef(false)
  const [articleId, setArticleId] = useState('')
  const [additionalIds, setAdditionalIds] = useState<string[]>([])
  const [additionalRevisions, setAdditionalRevisions] = useState<Record<string, string>>({})
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const [editTitle, setEditTitle] = useState('')
  const [editBody, setEditBody] = useState('')
  const [expected, setExpected] = useState('')
  const [editConflict, setEditConflict] = useState<{ latest: Revision | null; checking: boolean; error: string } | null>(null)
  const editBaseline = useRef({ title:'', body:'' })
  const [page, setPage] = useState(0)
  const [queryDraft, setQueryDraft] = useState('')
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState<'' | 'draft' | 'approved'>('')
  const [onlySource, setOnlySource] = useState(Boolean(handoff?.focusLyrics))
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [reviewReady, setReviewReady] = useState(false)
  const [pendingMutation, setPendingMutation] = useState(readLyricMutation)
  const [receiptError, setReceiptError] = useState('')
  const [receiptLoading, setReceiptLoading] = useState(false)
  const formBusy = busy || receiptLoading
  const submittedText = useRef<{ title: string; body: string } | null>(null)
  const [reviewVersion, setReviewVersion] = useState(0)
  const mutationInFlight = useRef(false)
  const mounted = useRef(false)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])
  const previousMutationPending = useRef(mutationPending)
  const pendingAtMount = useRef(mutationPending)
  const approvalRefreshInFlight = useRef(false)
  const [error, setError] = useState('')
  const [approvalError, setApprovalError] = useState<{id:string; message:string} | null>(null)
  const [sourceLoadError, setSourceLoadError] = useState('')
  const [lyricsLoadError, setLyricsLoadError] = useState('')
  const [notice, setNotice] = useState('')
  const handoffApplied = useRef(false)
  const loadSequence = useRef(0)
  const [pinnedArticle, setPinnedArticle] = useState<ArticleHandoff | null>(null)
  const pageSize = 20
  const dirty = !!title || !!body || (editing !== null && (editTitle !== editBaseline.current.title || editBody !== editBaseline.current.body))

  useEffect(() => {
    if (editing && !loading) document.getElementById(`lyric-edit-title-${editing}`)?.focus()
    else if (!editing && !loading && restoreEditFocus.current) { restoreEditFocus.current = false; editButtonRef.current?.focus() }
  }, [editing, loading])

  useEffect(() => { onDirtyChange(dirty) }, [dirty, onDirtyChange])
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])
  useEffect(() => {
    if (!dirty) return
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [dirty])

  useEffect(() => { if (refreshVersion > 0) setPage(0) }, [refreshVersion])
  useEffect(() => { handoffApplied.current = false; setPinnedArticle(null) }, [handoff?.id, handoff?.revisionId])

  function resetFilters(related = false) {
    setOnlySource(related)
    setSelectedId(null)
    setPage(0)
    setQueryDraft('')
    setQuery('')
    setStatusFilter('')
  }

  useEffect(() => { resetFilters(Boolean(handoff?.focusLyrics)) }, [handoff])
  useEffect(() => { if (!active) resetFilters() }, [active])

  async function load(signal?: AbortSignal) {
    const request = ++loadSequence.current
    setLoading(true)
    try {
      const requestSignal = signal ? AbortSignal.any([signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000)
      const params = new URLSearchParams({ limit:String(pageSize + 1), offset:String(page * pageSize) })
      if (onlySource && handoff) params.set('source_article_id',handoff.id)
      if (query) params.set('q',query)
      if (statusFilter) params.set('status',statusFilter)
      const [selectedResult, documents, target] = await Promise.allSettled([
        loadSelectedArticles(handoff, requestSignal, [...(articleId && pinnedArticle ? [{ id: articleId, current_revision_id: pinnedArticle.revisionId }] : []), ...additionalIds.map(id => ({ id, current_revision_id: additionalRevisions[id] || '' }))]),
        apiRequest(`/api/v1/lyrics?${params}`, { signal: requestSignal, cache:'no-store' }).then(response => response.json()),
        lyricTarget ? apiRequest(`/api/v1/lyrics/${encodeURIComponent(lyricTarget.id)}`, { signal: requestSignal, cache: 'no-store' }).then(response => response.json()) : Promise.resolve(null),
      ])
      if (signal?.aborted || request !== loadSequence.current) return
      setError('')
      if (lyricTarget) {
        if (target.status === 'fulfilled' && lyricMutationConfirmed(target.value, { documentId: lyricTarget.id })) {
          const item = target.value as Lyric
          setTargetLyric(item)
          if (handledLyricTarget.current !== lyricTarget) {
            handledLyricTarget.current = lyricTarget
            if (editing && editing !== item.id) setError('Dokončete rozepsanou úpravu textu před otevřením jiného.')
            else {
              setSelectedId(item.id)
              if (lyricTarget.edit && !editing && !busy && !unknownOutcome) beginEdit(item)
              requestAnimationFrame(() => detailHeadingRef.current?.scrollIntoView({ block: 'center' }))
            }
          }
        } else {
          setTargetLyric(null)
          setError('Vybraný text se nepodařilo načíst.')
        }
      } else setTargetLyric(null)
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
          setAdditionalIds(ids => ids.filter(id => id !== handoff.id))
        } else {
          setArticleId(value => selected.some(item => item.id === value) ? value : '')
        }
      } else {
        setArticles([]); setSourceLoadError('Potvrzené zprávy se nepodařilo načíst. Před uložením návrhu je znovu ověřte.')
      }
    } catch { if (!signal?.aborted && request === loadSequence.current) { setArticles([]); setLyrics([]); setSourceLoadError('Potvrzené zprávy se nepodařilo načíst. Před uložením návrhu je znovu ověřte.'); setLyricsLoadError('Seznam textů není dostupný. Zkuste jej obnovit.') } }
    finally { if (!signal?.aborted && request === loadSequence.current) setLoading(false) }
  }
  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [active, page, refreshVersion, onlySource, query, statusFilter, reviewVersion, handoff?.id, handoff?.revisionId, lyricTarget])
  useEffect(() => {
    const finished = previousMutationPending.current && !mutationPending
    previousMutationPending.current = mutationPending
    if (finished && pendingAtMount.current) {
      pendingAtMount.current = false
      if (!unknownOutcome) void load()
    }
  }, [mutationPending, unknownOutcome])

  function clearTrackedMutation() {
    if (!storeReview(lyricMutationKey, null)) {
      setReceiptError('Identifikátor zápisu nelze z karty odstranit.')
      return false
    }
    setPendingMutation(null)
    setUnknownOutcome(false)
    setReceiptError('')
    return true
  }

  async function findMutationReceipt(button: HTMLButtonElement) {
    if (!pendingMutation || mutationPending || mutationInFlight.current || receiptLoading) return
    const hadFocus = document.activeElement === button
    setReceiptLoading(true)
    setReceiptError('')
    try {
      const response = await fetch(`/api/v1/lyrics/mutation-receipts/${encodeURIComponent(pendingMutation.requestId)}`,
        { cache: 'no-store', signal: AbortSignal.timeout(10000) })
      if (response.status === 404) {
        setReceiptError('Potvrzení zatím není dostupné. Zkuste dohledání znovu nebo zkontrolujte texty ručně.')
        return
      }
      const receipt = response.ok ? verifiedLyricReceipt(await response.json(), pendingMutation) : null
      if (!receipt) throw new Error()
      if (!clearTrackedMutation()) return
      if (hadFocus && (document.activeElement === button || document.activeElement === document.body)) {
        const library = document.getElementById('lyrics-list')
        if (library?.getClientRects().length) library.focus()
      }
      const original = submittedText.current
      if (pendingMutation.operation === 'create' && original && title === original.title && body === original.body) {
        setTitle(''); setBody('')
      } else if (pendingMutation.operation === 'edit' && original && editing === receipt.documentId &&
                 editTitle === original.title && editBody === original.body) {
        restoreEditFocus.current = true
        setEditing(null)
      }
      setSelectedId(receipt.documentId)
      setNotice('Server potvrdil uložení předchozí změny textu.')
      await load()
    } catch {
      setReceiptError('Výsledek zápisu se nepodařilo ověřit.')
    } finally {
      setReceiptLoading(false)
    }
  }

  async function mutate(path: string, payload: { title?: string; body?: string; expected_revision_id?: string } & Record<string, unknown>,
                        message: string, expected: ExpectedLyricResult, approvalId?: string, onConflict?: () => void) {
    if (mutationInFlight.current || unknownOutcome || receiptLoading) return false
    const tracking: PendingLyricMutation = {
      requestId: crypto.randomUUID(),
      operation: approvalId ? 'approve' : expected.documentId ? 'edit' : 'create',
      documentId: expected.documentId ?? null,
      expectedRevisionId: payload.expected_revision_id ?? null,
    }
    if (!storeReview(lyricMutationKey, tracking)) {
      setError('Prohlížeč neumožňuje bezpečně uložit identifikátor zápisu textu.')
      return false
    }
    setPendingMutation(tracking)
    setReceiptError('')
    submittedText.current = typeof payload.title === 'string' && typeof payload.body === 'string'
      ? { title: payload.title, body: payload.body } : null
    mutationInFlight.current = true
    ++loadSequence.current
    setBusy(true); setError(''); setApprovalError(null); setDetachedError(''); setNotice('')
    setMutationPending(true); setUnknownOutcome(true)
    let confirmed = false
    try {
      let response: Response
      try { response = await fetch(path, { method: 'POST', headers: { ...headers, 'X-NewsRS-Request-ID': tracking.requestId }, body: JSON.stringify(payload), signal: AbortSignal.timeout(10000) }) }
      catch { throw new Error('unknown-outcome') }
      if (response.status === 408 || response.status >= 500) throw new Error('unknown-outcome')
      if (response.status === 409 && onConflict) {
        confirmed = true
        onConflict()
        return false
      }
      if (!response.ok) {
        const data: unknown = await response.json().catch(() => null)
        throw new Error(typeof data === 'object' && data !== null && 'detail' in data && typeof data.detail === 'string' ? data.detail : 'Změnu nelze uložit.')
      }
      const result: unknown = await response.json().catch(() => { throw new Error('unknown-outcome') })
      if (!lyricMutationConfirmed(result, expected)) throw new Error('unknown-outcome')
      confirmed = true; setNotice(message)
      await load()
      return true
    } catch (err) {
      if (err instanceof Error && err.message === 'unknown-outcome') {
        ++loadSequence.current; setLoading(false); setLyrics([]); setReviewReady(false); setUnknownOutcome(true)
      } else {
        confirmed = true
        const message = err instanceof Error ? err.message : 'Změnu nelze uložit.'
        if (!mounted.current) setDetachedError(message)
        else if (approvalId) setApprovalError({id:approvalId, message})
        else setError(message)
      }
      return false
    }
    finally { mutationInFlight.current = false; setBusy(false); setMutationPending(false); if (confirmed) clearTrackedMutation() }
  }
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || loading || unknownOutcome || sourceLoadError || !articleId || changedPrimary || changedAdditional) return
    const source = articles.find(article => article.id === articleId)
    if (pinnedArticle && (!source || source.id !== pinnedArticle.id || source.current_revision_id !== pinnedArticle.revisionId)) {
      setArticleId(''); setPinnedArticle(null); setError('Zpráva se mezitím změnila. Zkontrolujte ji a vyberte znovu.'); return
    }
    const additional = additionalIds.map(id => articles.find(article => article.id === id))
    if (!source || additional.some(item => !item || item.id === articleId || additionalRevisions[item.id] !== item.current_revision_id)) { setError('Některá další zpráva se změnila nebo není dostupná. Odeberte ji a zvolte znovu.'); return }
    if (await mutate('/api/v1/lyrics', { article_id: source.id, article_revision_id: source.current_revision_id,
      additional_sources: additional.map(item => ({ article_id: item!.id, article_revision_id: item!.current_revision_id })), title, body }, 'Návrh je uložený.', {sourceRevisionId:source.current_revision_id, status:'draft'})) {
      setTitle(''); setBody(''); setAdditionalIds([]); setAdditionalRevisions({}); if (page !== 0) setPage(0)
    }
  }
  async function save(event: FormEvent<HTMLFormElement>, lyricId: string) {
    event.preventDefault()
    if (busy || editConflict) return
    if (await mutate(`/api/v1/lyrics/${encodeURIComponent(lyricId)}/revisions`, { expected_revision_id: expected, title: editTitle, body: editBody }, 'Text je uložený.', {documentId:lyricId}, undefined, () => void checkEditConflict(lyricId))) {
      restoreEditFocus.current = true; setEditing(null)
    }
  }
  async function removeLyric(lyric: Lyric) {
    if (mutationInFlight.current || busy || loading || unknownOutcome || editing !== null) return
    mutationInFlight.current = true; setBusy(true); setError(''); setNotice('')
    try {
      const response = await apiRequest(`/api/v1/lyrics/${encodeURIComponent(lyric.id)}`, {
        method: 'DELETE', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify({ expected_revision_id: lyric.current.id }),
      })
      if (response.status !== 204) throw new Error('Smazání se nepodařilo ověřit.')
      setLyrics(previous => previous.filter(item => item.id !== lyric.id))
      setSelectedId(null)
      setNotice(`Text „${lyric.current.title}“ byl smazán z knihovny.`)
      const resetsPage = page > 0 && lyrics.length === 1 && lyrics[0].id === lyric.id
      if (resetsPage) setPage(value => value - 1)
      if (lyricTarget?.id === lyric.id) {
        setTargetLyric(null)
        onClearLyricTarget()
      } else if (!resetsPage) await load()
      requestAnimationFrame(() => document.getElementById('lyrics-list')?.focus({ preventScroll: true }))
    } catch (reason) {
      setError(reason instanceof TypeError || reason instanceof DOMException ? 'Výsledek smazání není známý. Obnovte knihovnu textů.'
        : reason instanceof Error ? reason.message : 'Text se nepodařilo smazat.')
    } finally { mutationInFlight.current = false; setBusy(false) }
  }
  async function checkEditConflict(lyricId: string) {
    setEditConflict({ latest: null, checking: true, error: '' })
    try {
      const response = await apiRequest(`/api/v1/lyrics/${encodeURIComponent(lyricId)}`, { cache: 'no-store', signal: AbortSignal.timeout(10000) })
      const result: unknown = await response.json()
      if (!lyricMutationConfirmed(result, { documentId: lyricId })) throw new Error()
      const latest = (result as Lyric).current
      if (latest.id === expected) throw new Error()
      setEditConflict({ latest, checking: false, error: '' })
    } catch {
      setEditConflict({ latest: null, checking: false, error: 'Aktuální verzi textu se nepodařilo ověřit.' })
    }
  }
  function renderEditConflict(lyricId: string, inputId: string) {
    return editConflict && <section aria-label="Souběžná úprava textu">
      <p role="alert">Text mezitím někdo změnil. Vaše rozpracovaná úprava zůstala ve formuláři.</p>
      {editConflict.checking && <p role="status">Načítám aktuálně uloženou verzi…</p>}
      {editConflict.error && <p role="alert">{editConflict.error}</p>}
      {editConflict.latest ? <><h3>Uložená verze {editConflict.latest.sequence} · {editConflict.latest.title}</h3>
        <p className="prompt-instruction">{editConflict.latest.body}</p>
        <button type="button" onClick={() => {
          const latest = editConflict.latest!
          editBaseline.current = { title: latest.title, body: latest.body }
          setExpected(latest.id); setEditConflict(null)
          document.getElementById(inputId)?.focus()
        }}>Použít uloženou verzi jako základ dalšího uložení</button>
      </> : <button type="button" disabled={editConflict.checking} onClick={() => void checkEditConflict(lyricId)}>Znovu načíst aktuální verzi</button>}
    </section>
  }

  async function approve(lyric: Lyric, button: HTMLButtonElement) {
    if (busy || unknownOutcome || !lyric.sources_current || lyric.current.status === 'approved') return
    const wasFocused = document.activeElement === button
    await mutate(`/api/v1/lyrics/${encodeURIComponent(lyric.id)}/approval`, { expected_revision_id: lyric.current.id }, 'Text je schválený.', {documentId:lyric.id, status:'approved'}, lyric.id)
    requestAnimationFrame(() => {
      if (wasFocused && !button.isConnected && document.activeElement === document.body) {
        const selected = document.querySelector<HTMLElement>('.lyric-detail [data-lyric-id]')
        const target = selected?.dataset.lyricId === lyric.id ? editButtonRef.current ?? detailHeadingRef.current : document.getElementById('lyrics-list')
        if (target?.getClientRects().length) target.focus()
      }
    })
  }
  async function refreshFromError(button: HTMLButtonElement) {
    if (busy || loading || approvalRefreshInFlight.current) return
    approvalRefreshInFlight.current = true
    const wasFocused = document.activeElement === button
    try { await load(); setApprovalError(null); setDetachedError('') }
    finally {
      approvalRefreshInFlight.current = false
      requestAnimationFrame(() => {
        if (wasFocused && !button.isConnected && document.activeElement === document.body) document.getElementById('lyrics-list')?.focus()
      })
    }
  }

  function chooseAdditional(ids: string[]) {
    setAdditionalRevisions(previous => Object.fromEntries(ids.map(id => [id, previous[id] || articles.find(item => item.id === id)?.current_revision_id || ''])))
    setAdditionalIds(ids)
  }
  function discover(article: Article) {
    setArticles(previous => [article, ...previous.filter(item => item.id !== article.id)])
  }
  function beginEdit(lyric: Lyric) {
    editBaseline.current = { title: lyric.current.title, body: lyric.current.body }
    setEditing(lyric.id)
    setEditTitle(lyric.current.title)
    setEditBody(lyric.current.body)
    setExpected(lyric.current.id)
  }
  const changedAdditional = additionalIds.some(id => articles.find(item => item.id === id)?.current_revision_id !== additionalRevisions[id])
  const changedPrimary = !!pinnedArticle && (!articleId || articles.find(item => item.id === articleId)?.current_revision_id !== pinnedArticle.revisionId)
  const visibleLyrics = lyrics.slice(0, pageSize)
  const selectedLyric = visibleLyrics.find(item => item.id === selectedId) ?? (targetLyric?.id === selectedId ? targetLyric : null) ?? visibleLyrics[0] ?? null
  const filtersLocked = busy || loading || editing !== null || unknownOutcome
  const hasFilters = Boolean(onlySource || query || queryDraft || statusFilter)

  return <>
    {(libraryVisible || manualVisible) && <>
      {error && <p className="error-message" role="alert">{error}</p>}
      {detachedError && <div><p className="error-message" role="alert">Předchozí požadavek nebyl proveden: {detachedError}</p><button type="button" className="subtle-button enabled-button" aria-disabled={busy || loading} onClick={event => void refreshFromError(event.currentTarget)}>Obnovit texty po chybě</button></div>}
      {notice && <p role="status">{notice}</p>}
    </>}
      {unknownOutcome && !busy && <div role="alert" className="error-message"><p>Výsledek uložení není dosud potvrzen. Požadavek může ještě dobíhat.</p>
        {pendingMutation && <button type="button" className="subtle-button enabled-button" aria-disabled={mutationPending || receiptLoading} onClick={event => void findMutationReceipt(event.currentTarget)}>Dohledat potvrzení zápisu</button>}
        {receiptError && <p>{receiptError}</p>}<button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => { setReviewReady(false); resetFilters(); setReviewVersion(value => value + 1) }}>Obnovit seznam textů</button>{libraryVisible && reviewReady && !mutationPending && <button type="button" className="subtle-button enabled-button" disabled={busy || loading || receiptLoading} onClick={() => {
          if (clearTrackedMutation()) { setReviewReady(false); document.getElementById('lyrics-list')?.focus() }
        }}>Zkontroloval(a) jsem texty</button>}</div>}
    <div role="tabpanel" id="text-panel-library" aria-labelledby="text-tab-library" hidden={!libraryVisible}>
    <div className="lyrics-workspace">
    <section id="lyrics-list" tabIndex={-1} aria-labelledby="lyrics-list-heading" className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><FileText size={20} aria-hidden /><h2 id="lyrics-list-heading">Knihovna textů</h2></div></div><div className="article-content">
      {lyricsLoadError && <div><p className="error-message" role="alert">{lyricsLoadError}</p><button type="button" className="subtle-button enabled-button" aria-label="Znovu načíst nedostupný seznam textů" aria-disabled={busy || loading} onClick={event => void refreshFromError(event.currentTarget)}>Obnovit seznam textů</button></div>}
      <form className="feed-form" onSubmit={event => {
        event.preventDefault()
        if (filtersLocked) return
        setOnlySource(false)
        setSelectedId(null)
        setPage(0)
        setQuery(queryDraft.trim())
      }}>
        <label htmlFor="lyric-search">Hledat podle názvu textu</label>
        <input id="lyric-search" maxLength={200} value={queryDraft} disabled={busy || editing !== null || unknownOutcome} onChange={event => setQueryDraft(event.target.value)} />
        <label htmlFor="lyric-status">Stav textu</label>
        <select id="lyric-status" value={statusFilter} disabled={filtersLocked} onChange={event => {
          setOnlySource(false)
          setSelectedId(null)
          setPage(0)
          setStatusFilter(event.target.value as typeof statusFilter)
        }}><option value="">Všechny</option><option value="draft">Návrhy</option><option value="approved">Schválené</option></select>
        <div className="article-pagination">
          <button type="submit" disabled={filtersLocked}>Hledat texty</button>
          <button type="button" disabled={filtersLocked || !hasFilters} onClick={() => resetFilters()}>Zrušit filtry textů</button>
        </div>
        {query && <p>Aktivní hledání: {query}.</p>}
      </form>
      {handoff && <div className="feed-actions">
        {onlySource && <span role="status">Texty k předané zprávě</span>}
        <button type="button" className="subtle-button enabled-button" disabled={filtersLocked} onClick={() => resetFilters(!onlySource)}>
          {onlySource ? 'Zobrazit všechny texty' : 'Jen texty k předané zprávě'}
        </button>
      </div>}
      {editing && !loading && selectedLyric?.id !== editing && !lyrics.some(lyric => lyric.id === editing) && <form className="edit-feed prompt-edit" onSubmit={event => void save(event, editing)}><p role="status">Upravovaný text nyní není v načteném seznamu. Rozpracovaná úprava zůstala zachovaná.</p><label htmlFor="lyric-edit-missing-title">Název rozpracovaného textu</label><input id="lyric-edit-missing-title" required maxLength={200} readOnly={formBusy} value={editTitle} onChange={event => setEditTitle(event.target.value)} /><label htmlFor="lyric-edit-missing-body">Rozpracovaný text písně</label><textarea id="lyric-edit-missing-body" rows={8} required maxLength={20000} readOnly={formBusy} value={editBody} onChange={event => setEditBody(event.target.value)} />{renderEditConflict(editing, 'lyric-edit-missing-title')}<button type="submit" disabled={formBusy || unknownOutcome || !!lyricsLoadError || !!editConflict}>Uložit změny</button>{' '}<button type="button" disabled={formBusy || editConflict?.checking} onClick={() => { setEditing(null); setEditConflict(null) }}>Zahodit úpravu</button></form>}
      {loading ? <p role="status">Načítání textů…</p> : lyricsLoadError ? null : visibleLyrics.length === 0 ? <p>{unknownOutcome && !reviewReady ? 'Seznam textů je třeba znovu načíst a zkontrolovat.' : query || statusFilter ? 'Filtrům neodpovídají žádné texty.' : onlySource && handoff ? 'K této zprávě zatím nejsou uložené žádné texty.' : 'Zatím zde nejsou žádné texty.'}</p> : <ul className="lyrics-list">{visibleLyrics.map((lyric, index) => <li key={lyric.id}>
        <button type="button" className="lyrics-list-item" aria-controls="lyric-detail" aria-pressed={selectedLyric?.id === lyric.id} disabled={busy || (editing !== null && editing !== lyric.id)} onClick={() => { setSelectedId(lyric.id); if (window.matchMedia('(max-width: 850px)').matches) requestAnimationFrame(() => detailHeadingRef.current?.focus()) }}>
          <FileText size={19} aria-hidden /><span><strong>{index + 1}. {lyric.current.title}</strong><small>{lyric.source.feed_title} · {lyric.source.title} · verze {lyric.current.sequence}{!lyric.sources_current && ' · zdroj vyžaduje kontrolu'}</small></span><span className="tag">{lyric.current.status === 'approved' ? 'Schváleno' : 'Návrh'}</span>
        </button></li>)}</ul>}
      <span className="sr-only" role="status">{selectedId && selectedLyric ? `Vybraný text ${visibleLyrics.findIndex(item => item.id === selectedLyric.id) + 1}: ${selectedLyric.current.title}, ${selectedLyric.source.feed_title}, ${selectedLyric.source.title}` : ''}</span>
      <div className="article-pagination"><button className="subtle-button enabled-button" type="button" disabled={busy || loading || editing !== null || page === 0} onClick={() => setPage(value => value - 1)}>Předchozí</button><span>Strana {page + 1}</span><button className="subtle-button enabled-button" type="button" disabled={busy || loading || editing !== null || lyrics.length <= pageSize} onClick={() => setPage(value => value + 1)}>Další</button></div>
    </div></section>
    <section id="lyric-detail" className="panel lyric-detail" aria-label="Detail vybraného textu"><div className="panel-heading"><div className="heading-icon"><FileText size={20} aria-hidden /><h2 ref={detailHeadingRef} tabIndex={-1}>Detail textu</h2></div></div><div className="article-content">
      {loading ? <p role="status">Načítání textu…</p> : lyricsLoadError ? <p>Detail není dostupný.</p> : !selectedLyric ? <p>Vyberte text v knihovně.</p> : ((lyric) => <div key={lyric.id} data-lyric-id={lyric.id}>
        <div className="lyric-editor-column">
        <div className="feed-row-title"><strong>{lyric.current.title}</strong><span className="tag">{lyric.current.status === 'approved' ? 'Schváleno' : 'Návrh'} · {lyric.origin === 'agent' ? 'agentní API' : lyric.origin === 'manual' ? 'ručně' : lyric.origin === 'plugin' ? 'plugin' : lyric.origin === 'cloud_ai' ? 'cloudová AI' : 'místní AI'} · verze {lyric.current.sequence}{lyric.current.editor === 'agent' && lyric.origin !== 'agent' ? ' · úprava agentním API' : ''}</span></div>
        {!lyric.sources_current && <p className="error-message">Některý zdroj se změnil, není vybraný nebo byl po vytvoření návrhu odmítnut či odložen. Ani opětovný výběr starý návrh neobnoví; pro další použití vytvořte nový návrh z aktuálně potvrzených zpráv.</p>}
        {editing === lyric.id ? <form className="edit-feed prompt-edit" onSubmit={event => void save(event, lyric.id)}>
          <label htmlFor={`lyric-edit-title-${lyric.id}`}>Název textu</label>
          <input id={`lyric-edit-title-${lyric.id}`} required maxLength={200} readOnly={formBusy} value={editTitle} onChange={event => setEditTitle(event.target.value)} />
          <label htmlFor={`lyric-edit-body-${lyric.id}`}>Text písně</label>
          <textarea id={`lyric-edit-body-${lyric.id}`} rows={8} required maxLength={20000} readOnly={formBusy} value={editBody} onChange={event => setEditBody(event.target.value)} />
          <p>Změna schváleného textu vytvoří nový návrh.</p>
          {renderEditConflict(lyric.id, `lyric-edit-title-${lyric.id}`)}
          <div className="feed-actions">
            <button className="subtle-button enabled-button" disabled={busy || loading || unknownOutcome || !!editConflict}>Uložit změny</button>
            <button className="subtle-button enabled-button" type="button" disabled={busy || editConflict?.checking} onClick={() => {
              const refresh = editConflict !== null || expected !== lyric.current.id
              restoreEditFocus.current = true; setEditing(null); setEditConflict(null)
              if (refresh) void load()
            }}>Zrušit</button>
          </div>
        </form> : <><p className="prompt-instruction">{lyric.current.body}</p><div className="feed-actions"><button ref={editButtonRef} className="subtle-button enabled-button" type="button" disabled={busy || unknownOutcome || editing !== null} onClick={() => beginEdit(lyric)}>Upravit</button><button className="subtle-button enabled-button" type="button" aria-describedby={approvalError?.id === lyric.id ? "lyric-approval-error" : undefined} aria-disabled={busy || unknownOutcome || !lyric.sources_current || lyric.current.status === 'approved'} onClick={event => void approve(lyric, event.currentTarget)}>Schválit text</button>{lyric.current.status === "approved" && lyric.sources_current && <><button className="primary-button" type="button" disabled={busy || unknownOutcome || editing !== null} onClick={() => onCreateSong({ id: lyric.id, revisionId: lyric.current.id, title: lyric.current.title, sourceTitle: lyric.source.feed_title, articleId: lyric.source.article_id, articleRevisionId: lyric.source.article_revision_id })}>Vytvořit skladbu</button><button className="subtle-button enabled-button" type="button" disabled={busy || unknownOutcome || editing !== null} aria-label={"Vytvořit hudbu z textu " + lyric.current.title} onClick={() => onCreateMusic({ documentId: lyric.id, revisionId: lyric.current.id })}>Vytvořit hudbu</button></>}<button className="subtle-button enabled-button" type="button" disabled={busy || editing !== null} aria-label={"Zobrazit skladby k textu " + lyric.current.title} onClick={() => onCreateMusic({ documentId: lyric.id, revisionId: lyric.current.id, intent: 'browse' })}>Zobrazit skladby</button><button className="subtle-button enabled-button" type="button" disabled={busy || editing !== null} aria-label={"Zobrazit úlohy k textu " + lyric.current.title} onClick={() => onCreateMusic({ documentId: lyric.id, revisionId: lyric.current.id, intent: 'jobs' })}>Zobrazit úlohy</button><CatalogDeleteButton label="Smazat text" name={lyric.current.title} description="zmizí z knihovny a z nabídky pro generování. Hotové skladby si ponechají použité znění." disabled={busy || loading || unknownOutcome || editing !== null} onConfirm={() => void removeLyric(lyric)} /></div></>}
        {approvalError?.id === lyric.id && <div><p id="lyric-approval-error" role="alert" className="error-message">{approvalError.message}</p><button type="button" className="subtle-button enabled-button" aria-disabled={busy || loading} onClick={event => void refreshFromError(event.currentTarget)}>Obnovit texty</button></div>}
        <LyricComparison lyric={lyric} draft={editing === lyric.id ? editBody : null} />
        </div>

      </div>)(selectedLyric)}
    </div></section>
    {!loading && !lyricsLoadError && selectedLyric && ((lyric) => (
        <aside key={lyric.id} className="lyric-context" aria-label="Zdroje a historie textu"><section className="lyric-context-section"><h3>Zdroj zprávy</h3>
        {lyric.sources.map((source, index) => <details key={source.article_revision_id}><summary>{index === 0 ? 'Hlavní zdroj' : `Další zdroj ${index}`}: {source.feed_title} · {source.title}{!source.confirmed_current && ' · neaktuální'}</summary><p>Znění zprávy {source.revision_sequence} · zachyceno <time dateTime={source.captured_at}>{new Date(source.captured_at).toLocaleString('cs-CZ')}</time>{source.inferred && ' · záznam vytvořený při migraci'}</p>{source.summary && <p>{source.summary}</p>}{safeUrl(source.url) && <a href={safeUrl(source.url)!} target="_blank" rel="noopener noreferrer">Otevřít původní článek</a>}</details>)}
        {lyric.generation && <details><summary>Původ návrhu</summary><p>Poskytovatel: {lyric.generation.provider === 'plugin' ? `plugin ${lyric.generation.plugin_id} · verze ${lyric.generation.plugin_version}` : lyric.generation.provider === 'local' ? 'místní služba' : lyric.generation.provider === 'openai' ? 'OpenAI' : 'Anthropic'}. Prompt: {lyric.generation.prompt_name}, verze {lyric.generation.prompt_sequence}. Model: {lyric.generation.model_returned || lyric.generation.model_requested}.</p>{lyric.generation.provider === 'plugin' && <p>Otisk manifestu: {lyric.generation.plugin_manifest_sha256}<br />Otisk kódu: {lyric.generation.plugin_entrypoint_sha256}</p>}<p>Vstupní tokeny: {lyric.generation.input_tokens ?? 'nezjištěno'} · výstupní tokeny: {lyric.generation.output_tokens ?? 'nezjištěno'}.</p><GenerationInput lyric={lyric} /><p>Výstup je třeba redakčně zkontrolovat.</p></details>}
        </section><section className="lyric-context-section"><h3>Verze textu</h3><LyricHistory lyric={lyric} /></section></aside>
    ))(selectedLyric)}
    </div>
    </div>
    <div role="tabpanel" id="text-panel-manual" aria-labelledby="text-tab-manual" hidden={!manualVisible}>
    <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><FileText size={20} aria-hidden /><h2>Ručně napsat text</h2></div><button type="button" className="subtle-button enabled-button" disabled={busy || loading || editing !== null} onClick={() => void load()}>Obnovit</button></div>
      <form className="feed-form" onSubmit={event => void create(event)}>
        <label htmlFor="lyric-article">Hlavní potvrzená zpráva</label><select id="lyric-article" required disabled={formBusy || loading || !!sourceLoadError} value={articleId} onChange={event => { const id = event.target.value; const item = articles.find(article => article.id === id); handoffApplied.current = true; setArticleId(id); setPinnedArticle(item ? { id, revisionId: item.current_revision_id } : null); chooseAdditional(additionalIds.filter(existing => existing !== id)) }}><option value="">Vyberte zprávu</option>{articles.map((article, index) => <option key={article.id} value={article.id}>{articleChoiceLabel(article, index)}</option>)}</select>
        <ArticleSearch busy={formBusy || loading || !!sourceLoadError} onPrimary={article => { discover(article); handoffApplied.current = true; setArticleId(article.id); setPinnedArticle({ id: article.id, revisionId: article.current_revision_id }); chooseAdditional(additionalIds.filter(id => id !== article.id)); setError('') }} onAdditional={article => { if (!articleId || article.id === articleId) { setError('Nejprve zvolte jinou hlavní zprávu.'); return } if (!additionalIds.includes(article.id) && additionalIds.length >= 9) { setError('Lze vybrat nejvýše devět dalších zpráv.'); return } discover(article); setAdditionalIds(ids => ids.includes(article.id) ? ids : [...ids, article.id]); setAdditionalRevisions(previous => ({ ...previous, [article.id]: article.current_revision_id })); setError('') }} />
        <AdditionalSources articles={articles} primaryId={articleId} selectedIds={additionalIds} onChange={chooseAdditional} disabled={formBusy || loading || !!sourceLoadError} note="Každá zpráva se uloží jako podklad textu. Pokud se některá změní, bude pro další použití nutný nový návrh." />
        {sourceLoadError && <p role="alert" className="error-message">{sourceLoadError}</p>}
        {!sourceLoadError && changedPrimary && <p role="alert" className="error-message">Hlavní zpráva se změnila nebo není dostupná. Vyberte ji znovu.</p>}
        {!sourceLoadError && changedAdditional && <p role="alert" className="error-message">Některá další zpráva se změnila nebo není dostupná. Odeberte ji a zvolte znovu.</p>}
        {!sourceLoadError && !articles.length && <p>Nejprve ve Zprávách vyberte aktuální znění zprávy.</p>}
        <label htmlFor="lyric-title">Název textu</label><input id="lyric-title" required maxLength={200} readOnly={formBusy} value={title} onChange={event => setTitle(event.target.value)} />
        <label htmlFor="lyric-body">Text písně</label><textarea id="lyric-body" required rows={8} maxLength={20000} readOnly={formBusy} value={body} onChange={event => setBody(event.target.value)} />
        <p>Text se uloží jako ruční návrh společně s původním zněním vybraných zpráv.</p>
        <button className="primary-button lyric-save-action" type="submit" aria-disabled={busy || loading || unknownOutcome || !!sourceLoadError || !articleId || changedPrimary || changedAdditional}>Uložit návrh</button>
      </form>
    </section>
    </div>
  </>
}
