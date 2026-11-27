import { articleChoiceLabel } from './articleChoiceLabel'
import { SectionJump } from './SectionJump'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { FileText, Sparkles } from 'lucide-react'
import { apiRequest } from './api'
import { LyricsPanel } from './LyricsPanel'
import { LocalTextGeneration } from './LocalTextGeneration'
import type { CreationSet, PreparedSet } from './CreationSets'
import { ArticleSearch } from './ArticleSearch'
import { loadSelectedArticles, type ArticleHandoff } from './selectedArticles'
import type { MusicHandoff } from './musicHandoff'
import type { SongLyric } from './songStudioApi'

type Revision = { id: string; sequence: number; instruction: string; origin: 'local' | 'imported'; created_at: string }
type Template = { id: string; name: string; enabled: boolean; current: Revision }
type SelectedArticle = { id: string; title: string; feed_title: string; current_revision_id: string }
type Preview = { prompt_revision_id: string; article_revision_id: string; system_instruction: string; source_message: string }

const textTabs = [
  { id: 'library', label: 'Seznam textů' },
  { id: 'manual', label: 'Napsat ručně' },
  { id: 'ai', label: 'Návrh pomocí AI' },
  { id: 'prompts', label: 'Prompty a přenos' },
] as const
type TextTab = typeof textTabs[number]['id']
type TransferPreview = { count: number; total_revisions: number; prompts: { name: string; enabled: boolean; revisions: number; current_instruction: string }[] }

const examples = [
  { id: 'news', name: 'Zpravodajská píseň', description: 'Sloka a refrén vycházející z vybrané zprávy.',
    instruction: 'Napiš český text písně určený ke zpěvu. Vrať pouze text písně: nejprve [verse] a čtyři krátké verše, pak [chorus] a čtyři krátké verše. Piš konkrétně o informacích ve zprávě. Nevymýšlej jména, místa ani další fakta, která nejsou v podkladu. Nepopisuj úkol, zdroj, metadata ani jejich důvěryhodnost. Nepiš komentář před textem ani po něm.' },
  { id: 'short', name: 'Krátká píseň', description: 'Kratší návrh se slokou a refrénem.',
    instruction: 'Napiš krátký český text písně určený ke zpěvu. Vrať pouze [verse] se čtyřmi krátkými verši a [chorus] se dvěma krátkými verši. Vycházej z dostupných údajů; nevymýšlej jména, místa, čísla ani jiná fakta. Nepopisuj zadání ani zdroj a nepřidávej úvod nebo vysvětlení.' },
  { id: 'multiple', name: 'Píseň z více zpráv', description: 'Společné téma z více vybraných zpráv.',
    instruction: 'Napiš český text písně určený ke zpěvu podle vybraných zpráv. Vrať pouze [verse] se čtyřmi krátkými verši a [chorus] se čtyřmi krátkými verši. Spoj zprávy společným tématem, ale nevytvářej mezi nimi nepotvrzené souvislosti ani další fakta. Pokud se zprávy liší, nepředstírej, že jsou rozdíly ověřené. Nepopisuj zadání, zdroje ani jejich metadata.' },
] as const
const jsonHeaders = { 'Content-Type': 'application/json' }
function isPreview(value: unknown): value is Preview {
  if (!value || typeof value !== 'object') return false
  const data = value as Record<string, unknown>
  return ['prompt_revision_id', 'article_revision_id', 'system_instruction', 'source_message'].every(key => typeof data[key] === 'string')
}

function TemplateHistory({ template }: { template: Template }) {
  const toggleRef = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState(false)
  const [versions, setVersions] = useState<Revision[] | null>(null)
  const [error, setError] = useState('')
  const [page, setPage] = useState(0)
  const [hasMore, setHasMore] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => { setPage(0) }, [template.id, template.current.id])
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setVersions(null); setError('')
    const timeout = AbortSignal.timeout(10000)
    apiRequest(`/api/v1/prompts/${encodeURIComponent(template.id)}/revisions?limit=21&offset=${page * 20}`, { signal: AbortSignal.any([controller.signal, timeout]), cache: 'no-store' })
      .then(response => response.json()).then((data: Revision[]) => {
        if (controller.signal.aborted) return
        if (!Array.isArray(data) || data.length > 21 || data.some(item => !item || typeof item.id !== 'string' || !Number.isSafeInteger(item.sequence) || item.sequence < 1 || typeof item.instruction !== 'string' || !['local', 'imported'].includes(item.origin) || typeof item.created_at !== 'string' || !Number.isFinite(Date.parse(item.created_at)))) throw new Error('Odpověď historie není platná.')
        setVersions(data.slice(0, 20)); setHasMore(data.length > 20)
      })
      .catch(err => { if (!controller.signal.aborted) setError(timeout.aborted ? 'Načítání historie trvalo příliš dlouho.' : err instanceof Error ? err.message : 'Historii nelze načíst.') })
    return () => controller.abort()
  }, [open, template.id, template.current.id, page, attempt])
  return <div className="article-history"><button ref={toggleRef} type="button" className="subtle-button enabled-button" aria-expanded={open} onClick={() => setOpen(current => !current)}>{open ? 'Skrýt historii' : 'Historie verzí'}</button>
    {open && <>
      {error ? <p role="alert" className="error-message">{error} <button type="button" onClick={() => { toggleRef.current?.focus(); setAttempt(value => value + 1) }}>Zkusit historii znovu</button></p> : !versions ? <p role="status">Načítání historie…</p> : <ol className="prompt-history">{versions.map(version => <li key={version.id}><strong>Verze {version.sequence}</strong> · {version.origin === 'imported' ? 'Importováno' : 'Uloženo'} <time dateTime={version.created_at}>{new Date(version.created_at).toLocaleString('cs-CZ')}</time><p>{version.instruction}</p></li>)}</ol>}
      <nav className="feed-actions" aria-label={`Stránky historie promptu ${template.name}`}>
        <button type="button" className="subtle-button enabled-button" aria-disabled={page === 0 || !versions} onClick={() => { if (page > 0 && versions) setPage(value => value - 1) }}>Novější verze</button>
        <span aria-live="polite">Strana {page + 1}</span>
        <button type="button" className="subtle-button enabled-button" aria-disabled={!versions || !hasMore || page >= 50000} onClick={() => { if (versions && hasMore && page < 50000) setPage(value => value + 1) }}>Starší verze</button>
      </nav><p>Nové verze mohou při souběžné úpravě změnit pořadí stránek.</p>
    </>}
  </div>
}

export function PromptPanel({ active, styleReturnRequest, trackLyricRequest, onOpenTextStyle, savedTextStyle, handoff = null, onCreateMusic, onCreateSong, onOpenTracks, onLyricDirtyChange, onPromptDirtyChange, preparedSet, onClearSet, lyricUnknownOutcome, setLyricUnknownOutcome, lyricMutationPending, setLyricMutationPending, lyricDetachedError, setLyricDetachedError }: { active: boolean; styleReturnRequest: number; trackLyricRequest: { id: string } | null; onOpenTextStyle: (setId?: string) => void; savedTextStyle: CreationSet | null; handoff?: ArticleHandoff | null; onCreateMusic: (value: MusicHandoff) => void; onCreateSong: (value: SongLyric) => void; onOpenTracks: () => void; onLyricDirtyChange: (dirty: boolean) => void; onPromptDirtyChange: (dirty: boolean) => void; preparedSet:PreparedSet|null; onClearSet:()=>void; lyricUnknownOutcome:boolean; setLyricUnknownOutcome:(value:boolean)=>void; lyricMutationPending:boolean; setLyricMutationPending:(value:boolean)=>void; lyricDetachedError:string; setLyricDetachedError:(value:string)=>void }) {
  const [templates, setTemplates] = useState<Template[]>([])
  const [promptQuery, setPromptQuery] = useState('')
  const [promptFilter, setPromptFilter] = useState('')
  const [promptEnabled, setPromptEnabled] = useState<'all' | 'active' | 'paused'>('all')
  const [promptPage, setPromptPage] = useState(0)
  const [hasMorePrompts, setHasMorePrompts] = useState(false)
  const [articles, setArticles] = useState<SelectedArticle[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [name, setName] = useState('')
  const [instruction, setInstruction] = useState('')
  const [exampleId, setExampleId] = useState<string>(examples[0].id)
  const [editing, setEditing] = useState<string | null>(null)
  const [renaming, setRenaming] = useState<string | null>(null)
  const [editName, setEditName] = useState('')
  const [editInstruction, setEditInstruction] = useState('')
  const [expectedRevision, setExpectedRevision] = useState('')
  const editBaseline = useRef('')
  const editTemplate = useRef<Template | null>(null)
  const renameTemplate = useRef<Template | null>(null)
  const [renameBaseline, setRenameBaseline] = useState('')
  const [articleId, setArticleId] = useState('')
  const [articleRevision, setArticleRevision] = useState('')
  const [previewArticleChanged, setPreviewArticleChanged] = useState(false)
  const [generationSelection, setGenerationSelection] = useState<Pick<SelectedArticle, 'id' | 'current_revision_id'>[]>([])
  const [style, setStyle] = useState('')
  const [preview, setPreview] = useState<{ templateId: string; data: Preview } | null>(null)
  const [transferFile, setTransferFile] = useState<File | null>(null)
  const [transferText, setTransferText] = useState<string | null>(null)
  const [transferPreview, setTransferPreview] = useState<TransferPreview | null>(null)
  const [transferNotice, setTransferNotice] = useState('')
  const [transferError, setTransferError] = useState('')
  const [fileKey, setFileKey] = useState(0)
  const [lyricsVersion, setLyricsVersion] = useState(0)
  const [lyricTarget, setLyricTarget] = useState<{ id: string; edit: boolean } | null>(null)
  const [textTab, setTextTab] = useState<TextTab>(handoff && !handoff.focusLyrics ? 'ai' : 'library')
  const tabList = useRef<HTMLDivElement>(null)
  const activeHandoff = useRef(handoff)
  const loadSequence = useRef(0)
  const [checkedHandoff, setCheckedHandoff] = useState<{ article: ArticleHandoff; status: 'ready' | 'changed' | 'unavailable' } | null>(null)
  const handoffState = !handoff ? 'none' : checkedHandoff?.article === handoff ? checkedHandoff.status : 'loading'
  const [generationDirty, setGenerationDirty] = useState(false)
  const promptDirty = !!name || !!instruction || (editing !== null && editInstruction !== editBaseline.current) || (renaming !== null && editName !== renameBaseline)
  // Keep an open editor reachable if another request moves its template out
  // of the current filtered page. Its saved snapshot is not a fresh read.
  const visibleTemplates = [...templates]
  for (const [id, saved] of [[editing, editTemplate.current], [renaming, renameTemplate.current]] as const) {
    if (id && saved?.id === id && !visibleTemplates.some(template => template.id === id)) visibleTemplates.push(saved)
  }

  useEffect(() => { onPromptDirtyChange(promptDirty || generationDirty) }, [promptDirty, generationDirty, onPromptDirtyChange])
  useEffect(() => { if (!active) { setTextTab('library'); setLyricTarget(null) } }, [active])
  useEffect(() => { if (handoff) setTextTab(handoff.focusLyrics ? 'library' : 'ai') }, [handoff])
  useEffect(() => {
    if (!styleReturnRequest) return
    setTextTab('ai')
    const frame = requestAnimationFrame(() => {
      const style = document.getElementById('local-gen-style')
      style?.focus({ preventScroll: true })
      style?.scrollIntoView({ block: 'center' })
    })
    return () => cancelAnimationFrame(frame)
  }, [styleReturnRequest])
  useEffect(() => () => onPromptDirtyChange(false), [onPromptDirtyChange])
  useEffect(() => {
    if (!promptDirty) return
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [promptDirty])

  async function load(signal?: AbortSignal) {
    const request = ++loadSequence.current
    const source = activeHandoff.current
    setLoading(true); setPreview(null)
    try {
      const [promptResponse, selectedResult] = await Promise.all([
        apiRequest(`/api/v1/prompts?limit=51&offset=${promptPage * 50}&q=${encodeURIComponent(promptFilter)}${promptEnabled === 'all' ? '' : `&enabled=${promptEnabled === 'active'}`}`, { signal, cache: 'no-store' }),
        loadSelectedArticles(source, signal, [...(articleId && articleRevision ? [{ id: articleId, current_revision_id: articleRevision }] : []), ...generationSelection]),
      ])
      const prompts: Template[] = await promptResponse.json()
      const selected: SelectedArticle[] = selectedResult.articles
      if (signal?.aborted || request !== loadSequence.current) return
      if (!Array.isArray(prompts) || !Array.isArray(selected)) throw new Error('Odpověď serveru není platná.')
      setTemplates(prompts.slice(0, 50)); setHasMorePrompts(prompts.length > 50); setArticles(selected); setError('')
      setCheckedHandoff(source ? { article: source, status: selectedResult.preferredId ? 'ready' : 'changed' } : null)
      if (articleId && !selected.some(item => item.id === articleId && item.current_revision_id === articleRevision)) {
        setArticleId(''); setArticleRevision(''); setPreviewArticleChanged(true)
      }
    } catch (err) {
      if (!signal?.aborted && request === loadSequence.current) {
        if (source) setCheckedHandoff({ article: source, status: 'unavailable' })
        setTemplates([]); setHasMorePrompts(false)
        setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Data nelze načíst.')
      }
    } finally { if (!signal?.aborted && request === loadSequence.current) setLoading(false) }
  }

  useEffect(() => {
    activeHandoff.current = handoff
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [promptPage, promptFilter, promptEnabled, handoff])
  useEffect(() => {
    if (handoff?.focusLyrics && handoffState === 'ready') document.getElementById('lyrics-list')?.focus({ preventScroll: true })
  }, [handoff?.focusLyrics, handoffState])
  useEffect(() => {
    if (!trackLyricRequest) return
    setTextTab('library')
    setLyricTarget({ id: trackLyricRequest.id, edit: false })
  }, [trackLyricRequest])

  async function mutate(path: string, method: string, payload: object) {
    setBusy(true); setError('')
    try {
      await apiRequest(path, { method, headers: jsonHeaders, body: JSON.stringify(payload) })
      setPreview(null)
      await load()
      return true
    } catch (err) {
      setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Změnu se nepodařilo uložit.')
      return false
    } finally { setBusy(false) }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (await mutate('/api/v1/prompts', 'POST', { name, instruction })) { setName(''); setInstruction('') }
  }

  async function saveRevision(event: FormEvent<HTMLFormElement>, template: Template) {
    event.preventDefault()
    if (await mutate(`/api/v1/prompts/${encodeURIComponent(template.id)}/revisions`, 'POST', { expected_revision_id: expectedRevision, instruction: editInstruction })) setEditing(null)
  }

  async function rename(event: FormEvent<HTMLFormElement>, template: Template) {
    event.preventDefault()
    if (await mutate(`/api/v1/prompts/${encodeURIComponent(template.id)}`, 'PATCH', { name: editName, expected_name: renameBaseline })) setRenaming(null)
  }

  async function makePreview(template: Template) {
    setBusy(true); setError(''); setPreview(null)
    try {
      const signal = AbortSignal.timeout(10000)
      const response = await apiRequest(`/api/v1/prompts/${encodeURIComponent(template.id)}/preview`, {
        method: 'POST', signal, headers: jsonHeaders, body: JSON.stringify({ article_id: articleId, style }),
      })
      const data: unknown = await response.json()
      signal.throwIfAborted()
      if (!isPreview(data)) throw new Error('Odpověď náhledu není platná.')
      if (data.article_revision_id !== articleRevision) {
        setArticleId(''); setArticleRevision(''); setPreviewArticleChanged(true)
        throw new Error('Zpráva se mezitím změnila. Obnovte data a vyberte její aktuální znění znovu.')
      }
      if (data.prompt_revision_id !== template.current.id) throw new Error('Prompt se mezitím změnil. Obnovte seznam a zkontrolujte aktuální verzi.')
      setPreview({ templateId: template.id, data })
    } catch (err) { setError(err instanceof DOMException && err.name === 'TimeoutError' ? 'Načítání náhledu trvalo příliš dlouho. Zkuste to znovu.' : err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Náhled nelze vytvořit.') }
    finally { setBusy(false) }
  }

  async function previewImport() {
    if (!transferFile) return
    setBusy(true); setTransferError(''); setTransferNotice(''); setTransferPreview(null); setTransferText(null)
    try {
      if (transferFile.size > 512 * 1024) throw new Error('Soubor je příliš velký; maximum je 512 KiB.')
      const contents = await transferFile.text()
      const response = await apiRequest('/api/v1/prompts/import-preview', { method: 'POST', headers: jsonHeaders, body: contents })
      setTransferPreview(await response.json() as TransferPreview); setTransferText(contents)
    } catch (err) { setTransferError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Soubor nelze načíst.') }
    finally { setBusy(false) }
  }

  async function importPrompts() {
    if (transferText === null || !transferPreview) return
    setBusy(true); setTransferError(''); setTransferNotice('')
    try {
      const response = await apiRequest('/api/v1/prompts/import', { method: 'POST', headers: jsonHeaders, body: transferText })
      const result: { added: number; revisions: number } = await response.json()
      setTransferFile(null); setTransferText(null); setTransferPreview(null); setFileKey(value => value + 1)
      setTransferNotice(`Importováno: ${result.added} promptů, ${result.revisions} verzí.`)
      await load()
    } catch (err) { setTransferError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Import se nezdařil.') }
    finally { setBusy(false) }
  }

  async function exportPrompts(split = false) {
    setBusy(true); setTransferError(''); setTransferNotice('')
    try {
      const response = await apiRequest(split ? '/api/v1/prompts/export-parts' : '/api/v1/prompts/export')
      const url = URL.createObjectURL(await response.blob())
      try { const link = document.createElement('a'); link.href = url; link.download = split ? 'newsrs-prompty-casti.zip' : 'newsrs-prompty.json'; link.click() }
      finally { window.setTimeout(() => URL.revokeObjectURL(url), 30_000) }
      setTransferNotice('Export promptů byl připraven ke stažení.')
    } catch (err) { setTransferError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Export se nezdařil.') }
    finally { setBusy(false) }
  }

  function activateTextTab(tab: TextTab) {
    setTextTab(tab)
    tabList.current?.closest('main')?.scrollTo({ top: 0 })
  }

  function startPromptEdit(template: Template) {
    editTemplate.current = template
    editBaseline.current = template.current.instruction
    setEditing(template.id)
    setEditInstruction(template.current.instruction)
    setExpectedRevision(template.current.id)
  }

  function openPromptEditor(id: string) {
    activateTextTab('prompts')
    const template = templates.find(item => item.id === id)
    if (!template || busy || editing !== null || renaming !== null) return
    startPromptEdit(template)
    requestAnimationFrame(() => {
      const field = document.getElementById(`prompt-edit-${id}`)
      field?.focus({ preventScroll: true })
      field?.scrollIntoView({ block: 'center' })
    })
  }

  return <>
    <header className="text-workspace-header">
      <div className="text-page-heading"><div className="page-heading"><h1>Texty</h1>
        <nav className="workspace-tabs" aria-label="Knihovna"><button type="button" onClick={onOpenTracks}>Skladby</button><button type="button" aria-current="page" onClick={() => activateTextTab('library')}>Texty</button></nav>
      </div><SectionJump /></div>
      <div className="workspace-tabs text-workspace-tabs" role="tablist" aria-label="Práce s texty" ref={tabList}>
        {textTabs.map(({ id, label }, index) => <button key={id} type="button" role="tab" id={`text-tab-${id}`} aria-selected={textTab === id}
          aria-controls={`text-panel-${id}`} tabIndex={textTab === id ? 0 : -1} onClick={() => activateTextTab(id)} onKeyDown={event => {
            let nextIndex: number
            switch (event.key) {
              case 'ArrowRight': nextIndex = (index + 1) % textTabs.length; break
              case 'ArrowLeft': nextIndex = (index + textTabs.length - 1) % textTabs.length; break
              case 'Home': nextIndex = 0; break
              case 'End': nextIndex = textTabs.length - 1; break
              default: return
            }
            event.preventDefault()
            activateTextTab(textTabs[nextIndex].id)
            tabList.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[nextIndex]?.focus({ preventScroll: true })
          }}>{label}</button>)}
      </div>
    </header>
    {handoffState === 'loading' && <p role="status">Ověřuji vybranou zprávu…</p>}
    {handoffState === 'ready' && !handoff?.focusLyrics && <p role="status">Vybraná zpráva je předvyplněná ve formulářích pro tvorbu textu.</p>}
    {handoffState === 'changed' && <p role="alert" className="error-message">Zpráva se změnila nebo už není vybraná. Zkontrolujte ji ve Zprávách a poté vyberte aktuální znění.</p>}
    {handoffState === 'unavailable' && <p role="alert" className="error-message">Vybranou zprávu se nepodařilo ověřit. Obnovte data nebo zkuste akci znovu.</p>}
    <div className="lyrics-area"><LyricsPanel active={active} lyricTarget={lyricTarget} onClearLyricTarget={() => setLyricTarget(null)} libraryVisible={textTab === 'library'} manualVisible={textTab === 'manual'} refreshVersion={lyricsVersion} handoff={handoff} onCreateMusic={onCreateMusic} onCreateSong={onCreateSong} onDirtyChange={onLyricDirtyChange} unknownOutcome={lyricUnknownOutcome} setUnknownOutcome={setLyricUnknownOutcome} mutationPending={lyricMutationPending} setMutationPending={setLyricMutationPending} detachedError={lyricDetachedError} setDetachedError={setLyricDetachedError} />
      <div role="tabpanel" id="text-panel-ai" aria-labelledby="text-tab-ai" hidden={textTab !== 'ai'}>
        <LocalTextGeneration articles={articles} templates={templates} preparedSet={preparedSet} onClearSet={onClearSet} onOpenTextStyle={onOpenTextStyle} savedTextStyle={savedTextStyle} promptScope={`${promptPage}:${promptFilter}:${promptEnabled}`} handoff={handoffState === 'ready' ? handoff : null} onOpenPrompt={openPromptEditor} onOpenLyric={id => { activateTextTab('library'); setLyricTarget(id ? { id, edit: true } : null) }} onCreated={() => setLyricsVersion(value => value + 1)} onSelection={setGenerationSelection} onDirtyChange={setGenerationDirty} articleLoading={loading} onDiscover={article => setArticles(previous => [article, ...previous.filter(item => item.id !== article.id)])} />
      </div>
    </div>
    <div className="text-prompt-tools" role="tabpanel" id="text-panel-prompts" aria-labelledby="text-tab-prompts" hidden={textTab !== 'prompts'}>
    <section className="panel" aria-labelledby="prompt-search-title"><h2 id="prompt-search-title">Výběr promptů</h2>
      <form className="feed-form" onSubmit={event => { event.preventDefault(); setPromptPage(0); setPromptFilter(promptQuery.trim()) }}>
        <label htmlFor="prompt-search">Hledat podle názvu</label><input id="prompt-search" value={promptQuery} maxLength={160} disabled={busy || editing !== null || renaming !== null} onChange={event => setPromptQuery(event.target.value)} />
        <label htmlFor="prompt-enabled">Stav promptu</label><select id="prompt-enabled" value={promptEnabled} disabled={busy || loading || editing !== null || renaming !== null} onChange={event => { setPromptPage(0); setPromptEnabled(event.target.value as 'all' | 'active' | 'paused') }}><option value="all">Všechny</option><option value="active">Aktivní</option><option value="paused">Pozastavené</option></select>
        <button className="subtle-button enabled-button" disabled={busy || loading || editing !== null || renaming !== null}>Hledat</button>
      </form>
      <p>Výběr pro generování i seznam uložených promptů zobrazují stejnou stránku výsledků. Změnou stránky nebo hledání se dosavadní výběr promptu zruší; připnutý prompt připravené sady zůstane zachován.</p>
      <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy || loading || editing !== null || renaming !== null || promptPage === 0} onClick={() => setPromptPage(value => value - 1)}>Předchozí prompty</button><span>Strana {promptPage + 1}</span><button type="button" className="subtle-button enabled-button" disabled={busy || loading || editing !== null || renaming !== null || !hasMorePrompts || promptPage >= 2000} onClick={() => setPromptPage(value => value + 1)}>Další prompty</button></div>
    </section>
    <div className="sources-grid">
      <section className="panel"><div className="panel-heading"><div className="heading-icon"><FileText size={20} aria-hidden /><h2>Nový prompt</h2></div></div>
        <form className="feed-form" onSubmit={create}>
          <label htmlFor="prompt-name">Název</label><input id="prompt-name" value={name} maxLength={160} required onChange={event => setName(event.target.value)} placeholder="Například Zpravodajská píseň" />
          <label htmlFor="prompt-instruction">Pokyny pro tvorbu textu</label><textarea id="prompt-instruction" value={instruction} maxLength={12000} required onChange={event => setInstruction(event.target.value)} placeholder="Popište, jak má návrh písně vzniknout." rows={7} />
          <p>Při každé úpravě pokynů vznikne nová verze. Zpráva se v náhledu přidá odděleně.</p>
          <label htmlFor="prompt-example">Příklad pokynů</label><select id="prompt-example" value={exampleId} onChange={event => setExampleId(event.target.value)}>{examples.map(example => <option key={example.id} value={example.id}>{example.name}</option>)}</select>
          <p>{examples.find(example => example.id === exampleId)?.description} Výsledek závisí na modelu a je potřeba jej zkontrolovat. Vložení nahradí aktuální neuložený název a pokyny.</p>
          <button className="subtle-button enabled-button" type="button" disabled={busy} onClick={() => { const example = examples.find(item => item.id === exampleId); if (example) { setName(example.name); setInstruction(example.instruction) } }}>Vložit vybraný příklad</button>
          <button className="primary-button" type="submit" disabled={busy || loading}>Uložit prompt</button>
        </form>
      </section>
      <section className="panel"><div className="panel-heading"><div className="heading-icon"><Sparkles size={20} aria-hidden /><h2>Náhled vstupu</h2></div><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => void load()}>Obnovit</button></div>
        <div className="feed-form"><label htmlFor="prompt-article">Potvrzená zpráva</label><select id="prompt-article" disabled={busy || loading} value={articleId} onChange={event => { const id = event.target.value; setArticleId(id); setArticleRevision(articles.find(item => item.id === id)?.current_revision_id || ''); setPreviewArticleChanged(false); setPreview(null) }}><option value="">Vyberte zprávu</option>{articles.map((article, index) => <option key={article.id} value={article.id}>{articleChoiceLabel(article, index)}</option>)}</select>
          {previewArticleChanged && <p role="status">Vybraná zpráva se změnila nebo již není potvrzená. Vyberte ji znovu.</p>}
          <ArticleSearch busy={busy || loading} onPrimary={article => { setArticles(previous => [article, ...previous.filter(item => item.id !== article.id)]); setArticleId(article.id); setArticleRevision(article.current_revision_id); setPreviewArticleChanged(false); setPreview(null); setError('') }} />
          <label htmlFor="prompt-style">Požadovaný styl (volitelné)</label><input id="prompt-style" value={style} maxLength={500} disabled={busy || loading} onChange={event => { setStyle(event.target.value); setPreview(null) }} placeholder="Například jemný pop" />
          <p>{articles.length ? 'U vybraného promptu zvolte Náhled.' : 'Nejprve ve Zprávách potvrďte aktuální znění alespoň jedné zprávy.'}</p>
          <p>Náhled je místní a nic neodesílá. Generování vyžaduje výslovné spuštění výše.</p>
        </div>
      </section>
    </div>
    <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><FileText size={20} aria-hidden /><h2>Uložené prompty</h2></div></div>
      <div className="article-content">{error && <p role="alert" className="error-message">{error}</p>}{loading ? <p role="status">Načítání promptů…</p> : visibleTemplates.length === 0 ? <p>{promptFilter || promptEnabled !== 'all' || promptPage > 0 ? 'Žádný prompt neodpovídá zadanému výběru.' : 'Zatím nemáte uložený žádný prompt.'}</p> : <ul className="article-list">{visibleTemplates.map(template => <li key={template.id}>
        {!templates.some(item => item.id === template.id) && <p role="status">Upravovaný prompt není v načtené stránce. Zobrazené údaje jsou poslední známé; rozepsanou změnu můžete uložit s původní kontrolou verze nebo zrušit.</p>}
        {renaming === template.id ? <form className="edit-feed" onSubmit={event => void rename(event, template)}><label htmlFor={`prompt-name-${template.id}`}>Název promptu</label><input id={`prompt-name-${template.id}`} value={editName} maxLength={160} required onChange={event => setEditName(event.target.value)} />{templates.some(item => item.id === template.id) && template.name !== renameBaseline && <p role="status">Aktuálně uložený název je „{template.name}“. <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => { setRenameBaseline(template.name); setError('') }}>Použít aktuální název jako základ změny</button></p>}<div className="feed-actions"><button className="subtle-button enabled-button" disabled={busy}>Uložit název</button><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => setRenaming(null)}>Zrušit</button></div></form> : <div className="feed-row-title"><strong>{template.name}</strong><span className="tag">{template.enabled ? 'Zapnutý' : 'Pozastavený'} · verze {template.current.sequence}</span></div>}
        {editing === template.id ? <form className="edit-feed prompt-edit" onSubmit={event => void saveRevision(event, template)}><label htmlFor={`prompt-edit-${template.id}`}>Pokyny</label><textarea id={`prompt-edit-${template.id}`} rows={7} maxLength={12000} required value={editInstruction} onChange={event => setEditInstruction(event.target.value)} /><div className="feed-actions"><button className="subtle-button enabled-button" disabled={busy}>Uložit novou verzi</button><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => setEditing(null)}>Zrušit</button></div></form> : <><p className="prompt-instruction">{template.current.instruction}</p><div className="feed-actions">
          <button type="button" className="subtle-button enabled-button" disabled={busy || editing !== null || !templates.some(item => item.id === template.id)} onClick={() => startPromptEdit(template)}>Upravit pokyny</button>
          <button type="button" className="subtle-button enabled-button" disabled={busy || renaming !== null || !templates.some(item => item.id === template.id)} onClick={() => { renameTemplate.current = template; setRenameBaseline(template.name); setRenaming(template.id); setEditName(template.name) }}>Přejmenovat</button>
          <button type="button" className="subtle-button enabled-button" disabled={busy || !templates.some(item => item.id === template.id)} onClick={() => void mutate(`/api/v1/prompts/${encodeURIComponent(template.id)}`, 'PATCH', { enabled: !template.enabled, expected_enabled: template.enabled })}>{template.enabled ? 'Pozastavit' : 'Zapnout'}</button>
          <button type="button" className="subtle-button enabled-button" disabled={busy || !templates.some(item => item.id === template.id)} onClick={() => void mutate('/api/v1/prompts', 'POST', { name: `${template.name.slice(0, 150)} – kopie`, instruction: template.current.instruction })}>Duplikovat</button>
          <button type="button" className="subtle-button enabled-button" disabled={busy || !template.enabled || !articleId || !templates.some(item => item.id === template.id)} onClick={() => void makePreview(template)}>Náhled</button>
        </div></>}
        <TemplateHistory template={template} />
        {preview?.templateId === template.id && <div className="prompt-preview"><h3>Systémové pokyny</h3><pre>{preview.data.system_instruction}</pre><h3>Oddělená zpráva a styl</h3><pre>{preview.data.source_message}</pre><p>Jde pouze o náhled. Obsah zprávy může obsahovat nedůvěryhodné pokyny a fakta nejsou automaticky ověřena.</p></div>}
      </li>)}</ul>}</div>
    </section>
    <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><FileText size={20} aria-hidden /><h2>Přenos promptů</h2></div></div>
      <div className="feed-form"><p>Export obsahuje pokyny a jejich verze. Import přidá nové kopie a nepřepíše stávající prompty. U importovaných verzí se zobrazí datum importu. Rozdělený export vytvoří ZIP s jednotlivými soubory pro postupný import; nejprve jej rozbalte. Jeden prompt smí mít nejvýše 100 verzí a jeho historie se musí vejít do 512 KiB.</p>
        <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => void exportPrompts()}>Stáhnout prompty</button><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => void exportPrompts(true)}>Stáhnout prompty po částech (ZIP)</button></div>
        <label htmlFor="prompt-transfer">Soubor NewsRS s prompty</label><input key={fileKey} id="prompt-transfer" type="file" accept="application/json,.json" onChange={event => { setTransferFile(event.target.files?.[0] ?? null); setTransferText(null); setTransferPreview(null); setTransferNotice(''); setTransferError('') }} />
        <button type="button" className="subtle-button enabled-button" disabled={busy || !transferFile} onClick={() => void previewImport()}>Zkontrolovat soubor</button>
        {transferNotice && <p role="status">{transferNotice}</p>}
        {transferError && <p role="alert" className="error-message">{transferError}</p>}
        {transferPreview && <div className="prompt-preview"><h3>Kontrola před importem</h3><p>{transferPreview.count} promptů · {transferPreview.total_revisions} verzí</p><ul>{transferPreview.prompts.map((item, index) => <li key={index}><strong>{item.name}</strong> · {item.enabled ? 'Zapnutý' : 'Pozastavený'} · {item.revisions} verzí<pre>{item.current_instruction}</pre></li>)}</ul><button type="button" className="primary-button" disabled={busy || !transferPreview.count} onClick={() => void importPrompts()}>Importovat zkontrolované prompty</button></div>}
      </div>
    </section>
    <p className="footer-note">Cloudové generování je experimentální a zatím nebylo ověřeno se skutečnými účty.</p>
    </div>
  </>
}
