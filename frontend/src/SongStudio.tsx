import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { Check, ChevronLeft, ChevronRight, CircleAlert, FileText, ListMusic, Music2, Search, X } from 'lucide-react'
import { presetDurationLabel, type CreationSet } from './CreationSets'
import { compatibleMusicDuration, MusicDurationField } from './MusicDurationField'
import { MusicFormatField, readMusicFormats, type MusicFormat } from './MusicFormatField'
import { musicModelLabel, musicModels } from './musicModels'
import { advanceSong, listPresets, listRuns, listSources, listStyles, readLyricReview, readRun, startSong, type Mode, type SongInput, type SongRun, type SongStart } from './songStudioApi'
export type { SongLyric } from './songStudioApi'
import './songStudio.css'

const preferencesKey = 'newsrs-song-studio-preferences'
const localEndpoint = 'http://127.0.0.1:11434'
type Preferences = { pinned: string[]; preferred: string; mode: Mode; endpoint: string; model: string }
const initialPreferences: Preferences = { pinned: [], preferred: '', mode: 'manual', endpoint: localEndpoint, model: '' }

function styleSearchText(value: string) {
  return value.normalize('NFD').replace(/\p{M}/gu, '').toLocaleLowerCase('cs')
}

function readPreferences(): Preferences {
  try {
    const saved = JSON.parse(localStorage.getItem(preferencesKey) ?? 'null') as Partial<Preferences> | null
    if (!saved) return initialPreferences
    return {
      pinned: Array.isArray(saved.pinned) ? [...new Set(saved.pinned.filter(id => typeof id === 'string'))].slice(0, 3) : [],
      preferred: typeof saved.preferred === 'string' ? saved.preferred : '',
      mode: saved.mode === 'direct' ? 'direct' : 'manual',
      endpoint: typeof saved.endpoint === 'string' && saved.endpoint ? saved.endpoint : localEndpoint,
      model: typeof saved.model === 'string' ? saved.model : '',
    }
  } catch {
    return initialPreferences
  }
}

function problem(error: unknown, fallback: string) {
  return error instanceof Error && error.name !== 'TimeoutError' && error.name !== 'TypeError' ? error.message : fallback
}

export function useSongStudio() {
  const [dialog, setDialog] = useState<{ input: SongInput; serial: number } | null>(null)
  const [preferences, setPreferences] = useState(readPreferences)
  const [presets, setPresets] = useState<CreationSet[]>([])
  const [presetsLoading, setPresetsLoading] = useState(true)
  const [presetsError, setPresetsError] = useState('')
  const [runs, setRuns] = useState<SongRun[]>([])
  const [runsError, setRunsError] = useState('')
  const [presetCheck, setPresetCheck] = useState(0)
  const [runCheck, setRunCheck] = useState(0)
  const serial = useRef(0)
  const invoker = useRef<HTMLElement | null>(null)
  const publishRun = useCallback((run: SongRun) => {
    setRuns(items => [run, ...items.filter(item => item.request_id !== run.request_id)])
    setRunCheck(value => value + 1)
  }, [])
  const refreshPresets = useCallback(() => setPresetCheck(value => value + 1), [])
  const open = useCallback((input: SongInput = {}) => {
    invoker.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    setDialog({ input, serial: ++serial.current })
    refreshPresets()
  }, [refreshPresets])
  const close = useCallback((restoreFocus = true) => {
    setDialog(null)
    if (restoreFocus) requestAnimationFrame(() => { if (invoker.current?.getClientRects().length) invoker.current.focus() })
  }, [])
  useEffect(() => {
    try { localStorage.setItem(preferencesKey, JSON.stringify(preferences)) } catch { /* Still usable in this tab. */ }
  }, [preferences])
  useEffect(() => {
    const controller = new AbortController()
    setPresetsLoading(true)
    void listPresets(controller.signal).then(result => {
      if (!controller.signal.aborted) { setPresets(result); setPresetsError('') }
    }).catch(error => {
      if (!controller.signal.aborted) setPresetsError(problem(error, 'Předvolby se nepodařilo načíst.'))
    }).finally(() => { if (!controller.signal.aborted) setPresetsLoading(false) })
    return () => controller.abort()
  }, [presetCheck])
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    async function refresh() {
      try {
        const result = await listRuns(controller.signal)
        if (!controller.signal.aborted) { setRuns(result); setRunsError('') }
      } catch (error) {
        if (!controller.signal.aborted) setRunsError(problem(error, 'Rozpracované skladby se nepodařilo načíst.'))
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(() => { void refresh() }, document.hidden ? 10000 : 2500)
      }
    }
    void refresh()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [runCheck])
  return { dialog, open, close, preferences, setPreferences, presets, presetsLoading, presetsError, refreshPresets, runs, runsError, publishRun }
}

type Studio = ReturnType<typeof useSongStudio>

function presetDetails(preset: CreationSet) {
  return `${presetDurationLabel(preset)}${preset.description ? ' · ' + preset.description : ''}`
}

export function SongPresetShortcuts({ studio, onSettings }: { studio: Studio; onSettings: () => void }) {
  const pinned = studio.preferences.pinned.flatMap(id => studio.presets.find(item => item.set_id === id) ?? [])
  const visible = pinned.length ? pinned : studio.presets.slice(0, 3)
  return <section className="panel song-shortcuts">
    <h2>{pinned.length ? 'Připnuté předvolby' : 'Předvolby'}</h2>
    <div className="song-preset-grid">{visible.map(preset => <button key={preset.set_id} className="song-preset-card" type="button" onClick={() => studio.open({ presetId: preset.set_id })}>
      <Music2 size={24} aria-hidden /><strong>{preset.name}</strong><small>{presetDetails(preset)}</small>
    </button>)}</div>
    {!visible.length && <p className="song-muted">{studio.presetsLoading ? 'Načítám předvolby…' : studio.presetsError || 'Přidejte první předvolbu pro rychlou tvorbu.'}</p>}
    <button className="song-link" type="button" onClick={onSettings}>Upravit předvolby</button>
  </section>
}

export function SongPresetPreferences({ studio }: { studio: Studio }) {
  const { preferences, setPreferences } = studio
  return <section className="panel song-preferences">
    <details className="song-details"><summary>Výchozí volby průvodce</summary>
      <label>Výchozí předvolba<select value={studio.presets.some(item => item.set_id === preferences.preferred) ? preferences.preferred : ''} onChange={event => setPreferences(current => ({ ...current, preferred: event.target.value }))}>
        <option value="">Vybrat při tvorbě</option>
        {studio.presets.map(item => <option key={item.set_id} value={item.set_id}>{item.name}</option>)}
      </select></label>
      <label className="song-checkbox"><input type="checkbox" checked={preferences.mode === 'direct'} onChange={event => setPreferences(current => ({ ...current, mode: event.target.checked ? 'direct' : 'manual' }))} /> Po dokončení automaticky schválit a přidat do fronty přehrávání</label>
      <label>Adresa místního textového modelu<input value={preferences.endpoint} maxLength={128} onChange={event => setPreferences(current => ({ ...current, endpoint: event.target.value }))} /></label>
      <label>Název místního textového modelu<input value={preferences.model} maxLength={200} onChange={event => setPreferences(current => ({ ...current, model: event.target.value }))} placeholder="Např. qwen2.5:7b" /></label>
    </details>
  </section>
}

function SourcePicker({ onChoose }: { onChoose: (input: SongInput) => void }) {
  const [kind, setKind] = useState<'articles' | 'lyrics'>('articles')
  const [draft, setDraft] = useState('')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(0)
  const [items, setItems] = useState<Awaited<ReturnType<typeof listSources>>>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true); setError(''); setItems([])
    void listSources(kind, query, page * 20, controller.signal).then(result => {
      if (!controller.signal.aborted) setItems(result)
    }).catch(reason => {
      if (!controller.signal.aborted) setError(problem(reason, 'Podklady se nepodařilo načíst.'))
    }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [kind, query, page])
  return <>
    <div className="song-source-tabs" role="group" aria-label="Typ podkladu">
      <button className="song-secondary" type="button" aria-pressed={kind === 'articles'} onClick={() => { setKind('articles'); setPage(0) }}>Vybrané zprávy</button>
      <button className="song-secondary" type="button" aria-pressed={kind === 'lyrics'} onClick={() => { setKind('lyrics'); setPage(0) }}>Schválené texty</button>
    </div>
    <form className="song-search" onSubmit={event => { event.preventDefault(); setQuery(draft.trim()); setPage(0) }}>
      <input type="search" aria-label="Hledat podklad" placeholder="Hledat podklad…" value={draft} maxLength={200} onChange={event => setDraft(event.target.value)} />
      <button className="song-secondary" type="submit" aria-label="Hledat"><Search size={18} aria-hidden /></button>
    </form>
    {error && <p role="alert">{error}</p>}
    {loading && <p role="status">Načítám podklady…</p>}
    {!items.length && !loading && !error && <p role="status">{kind === 'articles' ? 'Žádná vybraná zpráva. Zprávu lze nejdřív vybrat ve Zprávách.' : 'Žádný schválený text s aktuálním zdrojem.'}</p>}
    <ul className="song-source-list">{items.slice(0, 20).map(item => <li key={item.id}>
      <button type="button" className="song-source-row" onClick={() => onChoose(item.input)}><FileText size={18} aria-hidden /><span><strong>{item.title}</strong><small>{item.source}</small></span><ChevronRight size={18} aria-hidden /></button>
    </li>)}</ul>
    {(page > 0 || items.length > 20) && <div className="song-source-tabs">
      <button type="button" className="song-secondary" disabled={!page || loading} onClick={() => setPage(value => value - 1)}>Předchozí</button>
      <span>Strana {page + 1}</span>
      <button type="button" className="song-secondary" disabled={items.length <= 20 || loading} onClick={() => setPage(value => value + 1)}>Další</button>
    </div>}
  </>
}

type SongDialogLinks = { onOpenPresets: () => void; onOpenQueue: () => void; onOpenStudio: () => void }

export function NewSongDialog({ studio, ...links }: { studio: Studio } & SongDialogLinks) {
  if (!studio.dialog) return null
  return <SongDialog key={studio.dialog.serial} initial={studio.dialog.input} studio={studio} {...links} />
}

function SongDialog({ initial, studio, onOpenPresets, onOpenQueue, onOpenStudio }: { initial: SongInput; studio: Studio } & SongDialogLinks) {
  const dialog = useRef<HTMLDialogElement>(null)
  const closing = useRef(false)
  const closeTimer = useRef<number | null>(null)
  const [isClosing, setClosing] = useState(false)
  const stepHeading = useRef<HTMLHeadingElement>(null)
  const request = useRef<{ signature: string; id: string } | null>(null)
  const submitting = useRef(false)
  const [source, setSource] = useState(initial)
  const [step, setStep] = useState<1 | 2 | 3>(initial.article || initial.lyric ? 2 : 1)
  const [presetId, setPresetId] = useState(initial.presetId || studio.preferences.preferred)
  const [mode, setMode] = useState<Mode>(studio.preferences.mode)
  const [endpoint, setEndpoint] = useState(studio.preferences.endpoint)
  const [textModel, setTextModel] = useState(studio.preferences.model)
  const [duration, setDuration] = useState('')
  const [durationFieldVersion, setDurationFieldVersion] = useState(0)
  const [musicModel, setMusicModel] = useState('')
  const [formatChoice, setFormatChoice] = useState<MusicFormat | null>(null)
  const [flacAvailable, setFlacAvailable] = useState<boolean | null>(null)
  const audioFormat = formatChoice ?? (flacAvailable ? 'flac' : 'wav')
  const [styleId, setStyleId] = useState('')
  const [styleQuery, setStyleQuery] = useState('')
  const [styles, setStyles] = useState<{ id: string; name: string }[]>([])
  const [stylesLoading, setStylesLoading] = useState(false)
  const [stylesError, setStylesError] = useState('')
  const [advanced, setAdvanced] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [created, setCreated] = useState<{ run: SongRun; textModel?: string; musicModel: string; audioFormat: MusicFormat } | null>(null)
  const preset = studio.presets.find(item => item.set_id === presetId)
  const styleSearch = styleSearchText(styleQuery.trim())
  const matchingStyles = styleSearch ? styles.filter(item => styleSearchText(item.name).includes(styleSearch)) : styles
  const selectedStyle = styles.find(item => item.id === styleId)
  const visibleStyles = selectedStyle && !matchingStyles.includes(selectedStyle) ? [selectedStyle, ...matchingStyles] : matchingStyles
  const hasOverrides = Boolean(duration || musicModel || styleId)
  const selectedModel = musicModel || preset?.model || ''
  const selectedDuration = duration === '' ? preset?.duration_seconds ?? 30 : Number(duration)
  const current = created && (studio.runs.find(item => item.request_id === created.run.request_id) ?? created.run)
  const title = source.lyric?.title ?? source.article?.title
  const sourceTitle = source.lyric?.sourceTitle ?? source.article?.feed_title

  useEffect(() => { dialog.current?.showModal() }, [])
  useEffect(() => () => { if (closeTimer.current !== null) window.clearTimeout(closeTimer.current) }, [])
  function finishClose() {
    if (closeTimer.current !== null) { window.clearTimeout(closeTimer.current); closeTimer.current = null }
    if (dialog.current?.open) dialog.current.close()
    studio.close()
  }
  function requestClose() {
    if (closing.current || busy || submitting.current) return
    closing.current = true
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { finishClose(); return }
    setClosing(true)
    closeTimer.current = window.setTimeout(finishClose, 220)
  }
  useEffect(() => {
    const controller = new AbortController()
    void readMusicFormats(controller.signal).then(result => {
      if (!controller.signal.aborted) setFlacAvailable(result)
    }).catch(() => { if (!controller.signal.aborted) setFlacAvailable(false) })
    return () => controller.abort()
  }, [])
  useEffect(() => { stepHeading.current?.focus({ preventScroll: true }) }, [step])
  useEffect(() => {
    if (!advanced) return
    const controller = new AbortController()
    setStylesLoading(true)
    setStylesError('')
    void listStyles(controller.signal).then(result => { if (!controller.signal.aborted) { setStyles(result); setStylesError('') } })
      .catch(() => { if (!controller.signal.aborted) setStylesError('Seznam hudebních stylů se nepodařilo načíst.') })
      .finally(() => { if (!controller.signal.aborted) setStylesLoading(false) })
    return () => controller.abort()
  }, [advanced])

  function choose(input: SongInput) {
    setSource(input); setStep(2); setError('')
  }

  function selectPreset(id: string) {
    setPresetId(id); setDuration(''); setMusicModel(''); setStyleId(''); setStyleQuery(''); setError('')
    setDurationFieldVersion(version => version + 1)
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    const articleId = source.lyric?.articleId ?? source.article?.id
    const articleRevision = source.lyric?.articleRevisionId ?? source.article?.current_revision_id
    if (submitting.current || !preset || !articleId || !articleRevision || flacAvailable === null) return
    const payload: Omit<SongStart, 'request_id'> = {
      article_id: articleId,
      article_revision_id: articleRevision,
      creation_set_revision_id: preset.id,
      mode,
      audio_format: audioFormat,
      ...(source.lyric ? { lyric_document_id: source.lyric.id, lyric_revision_id: source.lyric.revisionId } : { endpoint: endpoint.trim(), model: textModel.trim() }),
      ...(duration ? { duration_seconds: Number(duration) } : {}),
      ...(musicModel ? { music_model: musicModel } : {}),
      ...(styleId ? { style_revision_id: styleId } : {}),
    }
    const signature = JSON.stringify(payload)
    if (request.current?.signature !== signature) request.current = { signature, id: crypto.randomUUID() }
    submitting.current = true; setBusy(true); setError('')
    try {
      const requestId = request.current.id
      let result: SongRun
      try {
        result = await startSong({ ...payload, request_id: requestId })
      } catch (reason) {
        result = await readRun(requestId).catch(() => { throw reason })
      }
      if (!source.lyric) studio.setPreferences(previous => ({ ...previous, endpoint: endpoint.trim(), model: textModel.trim() }))
      studio.publishRun(result)
      setCreated({ run: result, textModel: payload.model, musicModel: payload.music_model ?? preset.model, audioFormat })
      setStep(3)
    } catch (reason) {
      setError(problem(reason, 'Výsledek spuštění se nepodařilo ověřit. Zopakujte stejné zadání nebo zkontrolujte Tvorbu.'))
    } finally { submitting.current = false; setBusy(false) }
  }

  return <dialog ref={dialog} className={`song-dialog${isClosing ? ' song-dialog-closing' : ''}`} aria-labelledby="song-dialog-title"
    onCancel={event => { event.preventDefault(); requestClose() }}
    onKeyDownCapture={event => { if (closing.current) { event.preventDefault(); event.stopPropagation() } }}
    onSubmitCapture={event => { if (closing.current) { event.preventDefault(); event.stopPropagation() } }}
    onAnimationEnd={event => { if (event.target === event.currentTarget && event.animationName === 'newsrs-dialog-exit' && closing.current) finishClose() }}>
    <header className="song-section-title"><h2 id="song-dialog-title">Nová skladba</h2>
      <button type="button" className="song-secondary song-close" aria-label="Zavřít průvodce" disabled={busy} onClick={requestClose}><X size={21} aria-hidden /></button>
    </header>
    <ol className="song-steps" aria-label="Postup průvodce">{['Podklad', 'Předvolba', 'Průběh'].map((label, index) => <li key={label} aria-current={index + 1 === step ? 'step' : undefined}><span>{index + 1}</span>{label}</li>)}</ol>
    {step === 1 && <><h3 ref={stepHeading} tabIndex={-1}>Vyberte podklad</h3><SourcePicker onChoose={choose} /></>}
    {step === 2 && <form onSubmit={event => void submit(event)}>
      <div className="song-source-row song-selected-source"><FileText size={21} aria-hidden /><span><strong>{title}</strong>{sourceTitle && <small>{sourceTitle}</small>}</span><button type="button" className="song-link" disabled={busy} onClick={() => setStep(1)}>Změnit</button></div>
      <h3 ref={stepHeading} tabIndex={-1}>Vyberte předvolbu</h3>
      {studio.presetsLoading && <p role="status">Načítám předvolby…</p>}
      {studio.presetsError && <p role="alert">{studio.presetsError}</p>}
      {!studio.presets.length && !studio.presetsLoading && <p>Nejdřív založte předvolbu. <button type="button" className="song-link" onClick={() => { studio.close(false); onOpenPresets() }}>Otevřít předvolby</button></p>}
      <fieldset className="song-preset-choice" disabled={busy}><legend className="sr-only">Předvolba</legend>
        <div className="song-preset-grid">{studio.presets.map(item => <label key={item.set_id} className="song-preset-card">
          <input type="radio" name="song-preset" value={item.set_id} checked={!hasOverrides && presetId === item.set_id} onChange={() => selectPreset(item.set_id)} />
          <Music2 size={24} aria-hidden /><strong>{item.name}</strong><small>{presetDetails(item)}</small>
        </label>)}</div>
      </fieldset>
      {preset && hasOverrides && <p className="song-muted" role="status">Vlastní nastavení · základ: {preset.name}</p>}
      <fieldset className="song-mode" disabled={busy}><legend>Po dokončení</legend>
        <label><input type="radio" name="song-mode" checked={mode === 'manual'} onChange={() => setMode('manual')} /> Ke schválení</label>
        <label><input type="radio" name="song-mode" checked={mode === 'direct'} onChange={() => setMode('direct')} /> Do fronty přehrávání</label>
      </fieldset>
      {mode === 'direct' && <p className="song-muted">Text i skladba se schválí automaticky. Skladba přibude na konec playlistu.</p>}
      {!source.lyric && (!studio.preferences.model || !studio.preferences.endpoint) && <fieldset className="song-model-setup" disabled={busy}>
        <legend>Místní generování textu</legend>
        <label>Adresa služby<input value={endpoint} required maxLength={128} onChange={event => setEndpoint(event.target.value)} /></label>
        <label>Název modelu<input value={textModel} required maxLength={200} placeholder="Např. qwen2.5:7b" onChange={event => setTextModel(event.target.value)} /></label>
      </fieldset>}
      <details className="song-details" onToggle={event => setAdvanced(event.currentTarget.open)}><summary>Upravit pro tuto skladbu</summary>
        <fieldset className="song-advanced" disabled={busy}>
          <MusicDurationField key={durationFieldVersion} value={selectedDuration} model={selectedModel} onChange={value => setDuration(value === preset?.duration_seconds ? '' : String(value))} />
          <label>Hudební model<select value={musicModel} onChange={event => setMusicModel(event.target.value)}><option value="">Z předvolby</option>{Object.entries(musicModels).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
          <MusicFormatField value={audioFormat} flacAvailable={flacAvailable === true} onChange={setFormatChoice} />
          <div className="song-style-picker">
            {styles.length > 30 && <label>Hledat hudební styl<input type="search" maxLength={160} value={styleQuery}
              onChange={event => setStyleQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') event.preventDefault() }} /></label>}
            <label>Hudební styl<select value={styleId} onChange={event => setStyleId(event.target.value)}>
              <option value="">Z předvolby</option>{visibleStyles.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select></label>
            {stylesLoading && styles.length === 0 && <p className="song-muted" role="status">Načítám hudební styly…</p>}
            {stylesError && <p className="song-muted" role="status">{stylesError}</p>}
            {styleSearch && !matchingStyles.length && <p className="song-muted" role="status">Žádný styl neodpovídá hledání.</p>}
          </div>
        </fieldset>
      </details>
      {error && <p role="alert" className="song-error">{error}</p>}
      <footer className="song-dialog-footer">
        <button type="button" className="song-secondary" disabled={busy} onClick={() => setStep(1)}><ChevronLeft size={17} aria-hidden /> Zpět</button>
        <button type="submit" className="song-primary" disabled={busy || studio.presetsLoading || !!studio.presetsError || !preset || flacAvailable === null || !compatibleMusicDuration(selectedDuration, selectedModel)}>{busy ? 'Spouštím…' : 'Vytvořit skladbu'}</button>
      </footer>
    </form>}
    {step === 3 && created && current && <>
      <h3 ref={stepHeading} tabIndex={-1}>{current.title}</h3>
      <p className="song-muted">{current.preset_name}</p>
      <RunProgress run={current} />
      <p role="status">{runLabel(current)}</p>
      <div className="generation-models">
        {created.textModel && <span>Text: {created.textModel}</span>}
        <span>Hudba: {musicModelLabel(created.musicModel)} · {created.audioFormat.toUpperCase()}</span>
      </div>
      {current.error && <p role="alert" className="song-error">{current.error}</p>}
      <footer className="song-dialog-footer">
        {current.stage === 'queued' && <button className="song-secondary" type="button" onClick={() => { studio.close(false); onOpenQueue() }}>Otevřít frontu</button>}
        {current.stage !== 'queued' && <button className="song-secondary" type="button" onClick={() => { studio.close(false); onOpenStudio() }}>Otevřít tvorbu</button>}
        <button type="button" className="song-primary" onClick={requestClose}>Zavřít</button>
      </footer>
    </>}
  </dialog>
}

function runLabel(run: SongRun) {
  if (run.stage === 'queued') return 'Přidáno do fronty'
  if (run.artifact_id && run.error) return 'Hotovo, čeká na zařazení'
  if (run.error) return 'Tvorba je pozastavená'
  if (run.stage === 'lyric_review') return run.mode === 'manual' ? 'Text čeká na schválení' : 'Připravuji schválení textu'
  if (run.stage === 'music_review') return run.mode === 'manual' ? 'Skladba čeká na schválení' : 'Zařazuji do fronty přehrávání'
  if (run.stage === 'lyrics') return 'Vytváří se text'
  if (run.job_status === 'queued') return 'Hudba čeká na generování'
  return 'Generuje se hudba'
}

function RunProgress({ run }: { run: SongRun }) {
  const states = [
    { label: 'Text vytvořen', complete: !!run.lyric_document_id },
    { label: 'Hudba hotová', complete: !!run.artifact_id },
    { label: 'Přidáno do fronty', complete: run.stage === 'queued' },
  ]
  return <ol className="song-run-progress" aria-label="Průběh skladby">{states.map(({ label, complete }) =>
    <li key={label} data-complete={complete}>{complete && <Check size={16} aria-hidden />}{label}</li>
  )}</ol>
}

function SongRunDetails({ run, studio, onQueue }: { run: SongRun; studio: Studio; onQueue?: () => void }) {
  const [body, setBody] = useState('')
  const [reviewError, setReviewError] = useState('')
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const inFlight = useRef(false)
  const documentId = run.lyric_document_id, revisionId = run.lyric_revision_id
  useEffect(() => {
    if (!open || run.stage !== 'lyric_review' || !documentId || !revisionId) return
    const controller = new AbortController()
    setBody(''); setReviewError('')
    void readLyricReview(documentId, revisionId, controller.signal).then(result => {
      if (!controller.signal.aborted) setBody(result)
    }).catch(reason => {
      if (!controller.signal.aborted) setReviewError(problem(reason, 'Text se nepodařilo načíst.'))
    })
    return () => controller.abort()
  }, [open, run.stage, documentId, revisionId])

  async function advance(approve?: 'lyrics' | 'music') {
    if (inFlight.current) return
    inFlight.current = true; setBusy(true); setReviewError('')
    try {
      const action = approve === 'lyrics' && revisionId ? { approve: 'lyrics', expected_revision_id: revisionId } as const
        : approve === 'music' && run.artifact_id ? { approve: 'music', expected_artifact_id: run.artifact_id, expected_sequence: run.decision_sequence } as const
        : { retry: true } as const
      studio.publishRun(await advanceSong(run.request_id, action))
    } catch (reason) {
      setReviewError(problem(reason, 'Průběh skladby se nepodařilo ověřit.'))
    } finally { inFlight.current = false; setBusy(false) }
  }

  return <article className="song-run" data-done={run.stage === 'queued'}>
    <div className="song-run-heading"><div className="song-run-icon"><Music2 aria-hidden size={22} /></div><div><h3>{run.title}</h3><small>{run.preset_name}{run.stage !== 'queued' && ` · ${runLabel(run)}`}</small></div></div>
    <RunProgress run={run} />
    {run.error && <div className="song-error"><CircleAlert size={18} aria-hidden /><span>{run.error}</span></div>}
    {reviewError && <p role="alert" className="song-error">{reviewError}</p>}
    {run.error && <button className="song-secondary" type="button" disabled={busy} onClick={() => void advance()}>Zkusit pokračovat</button>}
    {run.mode === 'manual' && run.stage === 'lyric_review' && <details className="song-details" onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>Zkontrolovat text</summary>
      {body ? <p className="song-preview-text">{body}</p> : !reviewError && <p role="status">Načítám text…</p>}
      <button className="song-primary" type="button" disabled={busy || !body || !!run.error} onClick={() => void advance('lyrics')}>Schválit text a vytvořit hudbu</button>
    </details>}
    {run.artifact_id && (run.stage === 'queued' || run.stage === 'music_review') && <details className="song-details">
      <summary>Poslechnout</summary>
      <audio controls preload="none" src={`/api/v1/tracks/${encodeURIComponent(run.artifact_id)}/audio`} />
      {run.mode === 'manual' && run.stage === 'music_review' && <button className="song-primary" type="button" disabled={busy || !!run.error} onClick={() => void advance('music')}>Schválit a přidat do fronty</button>}
    </details>}
    {onQueue && run.stage === 'queued' && <button className="song-link" type="button" onClick={onQueue}><ListMusic size={17} aria-hidden /> Otevřít frontu</button>}
  </article>
}

export function SongRuns({ studio, compact = false, onQueue, onOpenStudio }: { studio: Studio; compact?: boolean; onQueue?: () => void; onOpenStudio?: () => void }) {
  const active = studio.runs.filter(run => run.stage !== 'queued')
  const reviewed = active.filter(run => run.mode === 'manual' && (run.stage === 'lyric_review' || run.stage === 'music_review')).length
  const items = compact ? active.slice(0, 3) : [...studio.runs.filter(run => run.stage === 'queued').slice(0, 3), ...active]
  return <section className="panel song-runs" aria-label={compact ? 'Rozpracované skladby' : 'Průběh tvorby'}>
    <div className="song-section-title"><h2>{compact ? 'Rozpracováno' : 'Průběh tvorby'}</h2>
      {compact && onOpenStudio && <button type="button" className="song-link" onClick={onOpenStudio}>Otevřít tvorbu</button>}
    </div>
    {studio.runsError && <p role="status" className="song-muted">{studio.runsError}</p>}
    {!items.length && !studio.runsError && <p className="song-muted">Žádná rozpracovaná skladba.</p>}
    {compact ? <>
      {items.map(run => <button type="button" className="song-source-row song-compact-run" key={run.request_id} onClick={onOpenStudio ?? (() => studio.open())}>
        <Music2 size={21} aria-hidden /><span><strong>{run.title}</strong><small>{run.error ? 'Vyžaduje pozornost' : runLabel(run)}</small></span>
      </button>)}
      {reviewed > 0 && onOpenStudio && <button className="song-attention" type="button" onClick={onOpenStudio}><CircleAlert size={19} aria-hidden /> Ke schválení · {reviewed}</button>}
    </> : items.map(run => <SongRunDetails run={run} key={run.request_id} studio={studio} onQueue={onQueue} />)}
  </section>
}
