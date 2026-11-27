import { articleChoiceLabel } from './articleChoiceLabel'
import { failures } from './textGenerationFailures'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Pencil, Sparkles } from 'lucide-react'
import { apiRequest } from './api'
import { GenerationHistory } from './GenerationHistory'
import { AdditionalSources } from './AdditionalSources'
import { ArticleSearch } from './ArticleSearch'
import type { ArticleHandoff } from './selectedArticles'
import type { CreationSet, PreparedSet } from './CreationSets'
import { parseGeneration, sendTextGeneration, textGenerationUncertain, type Generation } from './textGenerationRequest'

type Article = { id: string; title: string; feed_title: string; current_revision_id: string }
type Template = { id: string; name: string; enabled: boolean; current: { id: string; sequence: number } }
type Plugin = { plugin_id: string; version: string; manifest_sha256: string; entrypoint_sha256: string; permissions: string[]; runtime_verified: false }
type PluginCatalog = { plugins: Plugin[]; reason: null | 'not_configured' | 'invalid_configuration' | 'unavailable'; runtime: 'unchecked' | 'unavailable' }
function validCatalog(value: unknown): value is PluginCatalog {
  if (!value || typeof value !== 'object') return false
  const catalog = value as PluginCatalog
  if (!Array.isArray(catalog.plugins) || catalog.plugins.length > 8 || ![null, 'not_configured', 'invalid_configuration'].includes(catalog.reason) || !['unchecked', 'unavailable'].includes(catalog.runtime)) return false
  if ((catalog.plugins.length > 0) !== (catalog.reason === null)) return false
  const ids = new Set<string>()
  for (const item of catalog.plugins) {
    if (!item || typeof item !== 'object' || typeof item.plugin_id !== 'string' || !/^[a-z][a-z0-9-]{1,62}$/.test(item.plugin_id) || ids.has(item.plugin_id) || typeof item.version !== 'string' || !/^[0-9]+\.[0-9]+\.[0-9]+$/.test(item.version) || item.version.length > 64 || !/^[a-f0-9]{64}$/.test(item.manifest_sha256) || !/^[a-f0-9]{64}$/.test(item.entrypoint_sha256) || !Array.isArray(item.permissions) || item.permissions.length !== 1 || item.permissions[0] !== 'selected_text' || item.runtime_verified !== false) return false
    ids.add(item.plugin_id)
  }
  return true
}
const storageKey = 'newsrs-last-local-text-request'

function readLastKey(): string {
  try { return sessionStorage.getItem(storageKey) || '' } catch { return '' }
}

export function LocalTextGeneration({ articles, templates, promptScope, preparedSet, onClearSet, onOpenTextStyle, savedTextStyle, handoff = null, onOpenPrompt, onOpenLyric, onCreated, onDiscover, onSelection, onDirtyChange, articleLoading = false }: { articles: Article[]; templates: Template[]; promptScope: string; preparedSet:PreparedSet|null; onClearSet:()=>void; onOpenTextStyle: (setId?: string) => void; savedTextStyle: CreationSet | null; handoff?: ArticleHandoff | null; onOpenPrompt: (id: string) => void; onOpenLyric: (id?: string) => void; onCreated: () => void; onDiscover: (article: Article) => void; onSelection: (items: Pick<Article, 'id' | 'current_revision_id'>[]) => void; onDirtyChange: (dirty:boolean) => void; articleLoading?: boolean }) {
  const [articleId, setArticleId] = useState('')
  const [additionalIds, setAdditionalIds] = useState<string[]>([])
  const [additionalRevisions, setAdditionalRevisions] = useState<Record<string, string>>({})
  const [templateId, setTemplateId] = useState('')
  const [title, setTitle] = useState('')
  const [endpoint, setEndpoint] = useState('http://127.0.0.1:11434')
  const [provider, setProvider] = useState<'local' | 'openai' | 'anthropic' | 'plugin'>('local')
  const [pluginCatalog, setPluginCatalog] = useState<PluginCatalog | null>(null)
  const [pluginId, setPluginId] = useState('')
  const [pluginCheck, setPluginCheck] = useState(0)
  const [confirmedContext, setConfirmedContext] = useState<string | null>(null)
  const [model, setModel] = useState('')
  const [style, setStyle] = useState('')
  const [limit, setLimit] = useState('1024')
  const [timeout, setTimeoutSeconds] = useState('120')
  const [operation, setOperation] = useState<'generate' | 'check' | null>(null)
  const busy = operation !== null
  const [error, setError] = useState('')
  const [result, setResult] = useState<Generation | null>(null)
  const [lastKey, setLastKey] = useState(readLastKey)
  const [storageAvailable, setStorageAvailable] = useState(() => {
    try { sessionStorage.getItem(storageKey); return true } catch { return false }
  })
  // After a reload the last attempt must be checked again before starting another.
  const [unresolved, setUnresolved] = useState(() => !!readLastKey())
  const inFlight = useRef(false)
  const appliedHandoff = useRef<ArticleHandoff | null>(null)
  const [pinnedArticle, setPinnedArticle] = useState<ArticleHandoff | null>(null)
  const [usedSet, setUsedSet] = useState<PreparedSet|null>(null)
  const formSignature = JSON.stringify([articleId,pinnedArticle?.revisionId ?? null,additionalIds,additionalRevisions,templateId,usedSet?.set.id ?? null,title,endpoint,provider,pluginId,model,style,limit,timeout])
  const [formBaseline,setFormBaseline] = useState(formSignature)
  const formDirty = formSignature !== formBaseline
  useEffect(() => { onDirtyChange(formDirty || busy) }, [formDirty,busy,onDirtyChange])
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])
  useEffect(() => {
    if (!formDirty && !busy) return
    const guard = (event:BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload',guard)
    return () => window.removeEventListener('beforeunload',guard)
  }, [formDirty,busy])
  const available = templates.filter(item => item.enabled && (!usedSet || item.id !== usedSet.prompt.id || item.current.id === usedSet.prompt.revision_id))
  if (usedSet && !available.some(item => item.id === usedSet.prompt.id && item.current.id === usedSet.prompt.revision_id)) available.push({id:usedSet.prompt.id,name:usedSet.prompt.name,enabled:true,current:{id:usedSet.prompt.revision_id,sequence:usedSet.prompt.sequence}})
  useEffect(() => { setTemplateId(previous => previous === usedSet?.prompt.id ? previous : '') }, [promptScope])
  useEffect(() => { if (!articleLoading && templateId && !templates.some(item => item.enabled && item.id === templateId) && usedSet?.prompt.id !== templateId) setTemplateId('') }, [articleLoading, templates, templateId, usedSet])
  useEffect(() => { if (!preparedSet) return; setUsedSet(preparedSet); setTemplateId(preparedSet.prompt.id); setStyle(preparedSet.set.lyric_style); setLimit(String(preparedSet.set.output_limit)); setTimeoutSeconds(String(preparedSet.set.timeout_seconds)) }, [preparedSet])
  useEffect(() => {
    if (!savedTextStyle || !usedSet || savedTextStyle.set_id !== usedSet.set.set_id || savedTextStyle.sequence <= usedSet.set.sequence) return
    if (!savedTextStyle.enabled || savedTextStyle.prompt_revision_id !== usedSet.set.prompt_revision_id || savedTextStyle.style_revision_id !== usedSet.set.style_revision_id) return
    setStyle(current => current === usedSet.set.lyric_style ? savedTextStyle.lyric_style : current)
    setUsedSet({ ...usedSet, set: savedTextStyle })
  }, [savedTextStyle, usedSet])
  const selectedPlugin = pluginCatalog?.plugins.find(item => item.plugin_id === pluginId)
  const confirmationContext = JSON.stringify([provider, pluginId, selectedPlugin?.manifest_sha256, articleId,
    pinnedArticle?.revisionId, additionalIds.map(id => [id, additionalRevisions[id]]),
    templateId, available.find(item => item.id === templateId)?.current.id, usedSet?.set.id, title, model, style, limit, timeout])
  const confirmExternal = confirmedContext !== null && confirmedContext === confirmationContext
  function setConfirmExternal(confirmed: boolean) { setConfirmedContext(confirmed ? confirmationContext : null) }

  useEffect(() => { setConfirmedContext(null) }, [confirmationContext])

  useEffect(() => {
    const primary = articleId && pinnedArticle ? [{ id: articleId, current_revision_id: pinnedArticle.revisionId }] : []
    onSelection([...primary, ...additionalIds.map(id => ({ id, current_revision_id: additionalRevisions[id] || '' }))])
  }, [articleId, pinnedArticle, additionalIds, additionalRevisions, onSelection])

  useEffect(() => {
    if (!handoff || appliedHandoff.current === handoff || busy) return
    if (articles.some(item => item.id === handoff.id && item.current_revision_id === handoff.revisionId)) {
      appliedHandoff.current = handoff
      setArticleId(handoff.id)
      setPinnedArticle(handoff)
      setAdditionalIds(ids => ids.filter(id => id !== handoff.id))
    }
  }, [handoff, articles, busy])

  useEffect(() => {
    if (provider !== 'plugin') return
    const controller = new AbortController(); setPluginCatalog(null); setPluginId(''); setConfirmExternal(false)
    apiRequest('/api/v1/lyric-generations/plugins', { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((data: unknown) => {
        if (!validCatalog(data)) throw new Error('Neplatná odpověď.')
        if (!controller.signal.aborted) { setPluginCatalog(data); if (data.plugins.length === 1) setPluginId(data.plugins[0].plugin_id) }
      })
      .catch(() => { if (!controller.signal.aborted) setPluginCatalog({ plugins: [], reason: 'unavailable', runtime: 'unavailable' }) })
    return () => controller.abort()
  }, [provider, pluginCheck])

  function remember(key: string) {
    setLastKey(key)
    try { sessionStorage.setItem(storageKey, key); setStorageAvailable(sessionStorage.getItem(storageKey) === key) }
    catch { setStorageAvailable(false) }
  }

  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (inFlight.current || unresolved) return
    const article = articles.find(item => item.id === articleId)
    if (pinnedArticle && (!article || article.id !== pinnedArticle.id || article.current_revision_id !== pinnedArticle.revisionId)) {
      setArticleId(''); setPinnedArticle(null); setError('Zpráva se mezitím změnila. Zkontrolujte ji a vyberte znovu.'); return
    }
    const additional = additionalIds.map(id => articles.find(item => item.id === id))
    const template = available.find(item => item.id === templateId)
    if (!article || !template || additional.some(item => !item || item.id === articleId || additionalRevisions[item.id] !== item.current_revision_id)) { setError('Některá další zpráva se změnila nebo není dostupná. Odeberte ji a zvolte znovu.'); return }
    if (!globalThis.crypto?.randomUUID) { setError('Prohlížeč nedokáže bezpečně vytvořit identifikátor požadavku.'); return }
    const key = globalThis.crypto.randomUUID()
    if (provider !== 'local' && !confirmExternal) return
    if (provider === 'plugin' && (!selectedPlugin || pluginCatalog?.runtime !== 'unchecked')) return
    inFlight.current = true; setOperation('generate'); setResult(null); setError(''); remember(key); setUnresolved(true); setConfirmExternal(false)
    try {
      const data = await sendTextGeneration(provider === 'local' ? '/api/v1/lyric-generations' : provider === 'plugin' ? '/api/v1/lyric-generations/plugin' : '/api/v1/lyric-generations/cloud',
        { request_key: key, article_id: article.id, article_revision_id: article.current_revision_id,
          additional_sources: additional.map(item => ({ article_id: item!.id, article_revision_id: item!.current_revision_id })),
          prompt_id: template.id, prompt_revision_id: template.current.id, creation_set_revision_id:usedSet?.set.id ?? null, title, model, style,
          ...(provider === 'local' ? { endpoint } : provider === 'plugin' && selectedPlugin ?
            { plugin_id: selectedPlugin.plugin_id, plugin_version: selectedPlugin.version, manifest_sha256: selectedPlugin.manifest_sha256, confirm_plugin: true } :
            { provider, confirm_external: true }),
          output_limit: Number(limit), timeout_seconds: Number(timeout) })
      setResult(data)
      setUnresolved(data.status === 'running' || data.status === 'uncertain')
      if (data.status === 'completed') { setFormBaseline(formSignature); onCreated() }
    } catch (err) {
      if (textGenerationUncertain(err)) setError('Výsledek požadavku není známý. Pomocí identifikátoru níže zkontrolujte stav; požadavek se sám neopakuje.')
      else {
        const detail = err instanceof Error ? err.message : 'Generování se nezdařilo.'
        // A definite client rejection created no request. Do not resurrect it as
        // an unresolved operation after reloading the tab.
        try {
          if (sessionStorage.getItem(storageKey) === key) sessionStorage.removeItem(storageKey)
          if (sessionStorage.getItem(storageKey)) throw new Error('Tracking could not be cleared')
          setLastKey(''); setUnresolved(false); setError(detail)
        } catch {
          setStorageAvailable(false); setUnresolved(true)
          setError(`${detail} Uložené sledování nelze bezpečně odstranit; před dalším pokusem jej ověřte.`)
        }
      }
    }
    finally { inFlight.current = false; setOperation(null) }
  }

  async function checkStatus() {
    if (!lastKey || inFlight.current) return
    inFlight.current = true; setOperation('check'); setError(''); setResult(null)
    try {
      const response = await apiRequest(`/api/v1/lyric-generations/by-request/${encodeURIComponent(lastKey)}`, { signal: AbortSignal.timeout(10000), cache: 'no-store' })
      const data = parseGeneration(await response.json())
      setResult(data)
      setUnresolved(data.status === 'running' || data.status === 'uncertain')
      if (data.status === 'completed') onCreated()
    } catch (err) { setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Stav nelze zjistit.') }
    finally { inFlight.current = false; setOperation(null) }
  }

  function chooseAdditional(ids: string[]) {
    setAdditionalRevisions(previous => Object.fromEntries(ids.map(id => [id, previous[id] || articles.find(item => item.id === id)?.current_revision_id || ''])))
    setAdditionalIds(ids)
  }
  const changedAdditional = additionalIds.some(id => articles.find(item => item.id === id)?.current_revision_id !== additionalRevisions[id])
  const changedPrimary = !!pinnedArticle && (!articleId || articles.find(item => item.id === articleId)?.current_revision_id !== pinnedArticle.revisionId)

  return <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><Sparkles size={20} aria-hidden /><h2>Navrhnout text pomocí AI</h2></div><button type="button" className="song-link" onClick={() => onOpenLyric()}>Otevřít texty</button></div>
    <form className="feed-form" onSubmit={event => void generate(event)}>
      {formDirty && <p role="status">Rozepsané zadání návrhu textu je pouze v tomto formuláři. Při odchodu bez dokončení se ztratí.</p>}
      <label htmlFor="text-gen-provider">Poskytovatel</label><select id="text-gen-provider" value={provider} onChange={event => { setProvider(event.target.value as typeof provider); setConfirmExternal(false) }}><option value="local">Místní služba</option><option value="openai">OpenAI</option><option value="anthropic">Anthropic</option><option value="plugin">Místní plugin (experimentální)</option></select>
      {provider === 'local' ? <p>Funkce vyžaduje samostatně spuštěnou místní službu kompatibilní s OpenAI API. Aplikace jí po stisku tlačítka předá pokyny, titulek, souhrn a odkazy zprávy. Místní služba může podle svého nastavení komunikovat dál a účtovat náklady.</p> : provider === 'plugin' ? <><p>Plugin dostane prompt, styl a všechny vybrané zprávy. Používejte pouze prověřený plugin; jeho izolace neposkytuje úplnou ochranu před škodlivým kódem. Otisky nepotvrzují jeho původ ani bezpečnost. Přiložená ukázka není AI model. Limit tokenů pluginu předáváme, ale bez jeho údaje nelze počet ověřit.</p>{!pluginCatalog ? <p role="status">Kontroluji pluginy…</p> : pluginCatalog.plugins.length ? <><label htmlFor="text-gen-plugin">Vybraný plugin</label><select id="text-gen-plugin" required value={pluginId} onChange={event => { setPluginId(event.target.value); setConfirmExternal(false) }}><option value="">Vyberte plugin</option>{pluginCatalog.plugins.map(item => <option key={item.plugin_id} value={item.plugin_id}>{item.plugin_id} · verze {item.version}</option>)}</select>{selectedPlugin && <p>Plugin {selectedPlugin.plugin_id} · verze {selectedPlugin.version}<br />Otisk manifestu: {selectedPlugin.manifest_sha256}<br />Otisk kódu: {selectedPlugin.entrypoint_sha256}. Dostupnost běhového prostředí se ověří až při spuštění.</p>}</> : <p role="status">{pluginCatalog.reason === 'unavailable' ? 'Seznam pluginů není dostupný.' : 'Pluginy nejsou nastavené nebo jejich konfigurace neprošla kontrolou.'}</p>}<button type="button" className="subtle-button enabled-button" onClick={() => setPluginCheck(value => value + 1)}>Znovu zkontrolovat pluginy</button></> : <p>Experimentální propojení zatím nebylo ověřeno se skutečným účtem. Generování odešle službě {provider === 'openai' ? 'OpenAI' : 'Anthropic'} vybraný prompt, styl, titulek a souhrn zprávy a odkazy na zprávu a zdroj. Zpracování se řídí podmínkami poskytovatele a může být zpoplatněno. Klíč nastavíte v Nastavení.</p>}
      <label htmlFor="local-gen-article">Hlavní potvrzená zpráva</label><select id="local-gen-article" required disabled={busy || articleLoading} value={articleId} onChange={event => { const id = event.target.value; const item = articles.find(article => article.id === id); appliedHandoff.current = handoff; setArticleId(id); setPinnedArticle(item ? { id, revisionId: item.current_revision_id } : null); chooseAdditional(additionalIds.filter(existing => existing !== id)) }}><option value="">Vyberte zprávu</option>{articles.map((item, index) => <option key={item.id} value={item.id}>{articleChoiceLabel(item, index)}</option>)}</select>
      <ArticleSearch busy={busy || articleLoading} onPrimary={article => { onDiscover(article); appliedHandoff.current = handoff; setArticleId(article.id); setPinnedArticle({ id: article.id, revisionId: article.current_revision_id }); chooseAdditional(additionalIds.filter(id => id !== article.id)); setError('') }} onAdditional={article => { if (!articleId || article.id === articleId) { setError('Nejprve zvolte jinou hlavní zprávu.'); return } if (!additionalIds.includes(article.id) && additionalIds.length >= 9) { setError('Lze vybrat nejvýše devět dalších zpráv.'); return } onDiscover(article); setAdditionalIds(ids => ids.includes(article.id) ? ids : [...ids, article.id]); setAdditionalRevisions(previous => ({ ...previous, [article.id]: article.current_revision_id })); setError('') }} />
      <AdditionalSources articles={articles} primaryId={articleId} selectedIds={additionalIds} onChange={chooseAdditional} disabled={busy || articleLoading} note={provider === 'plugin' ? 'Každá zpráva se spolu se souhrnem předá pluginu. Po změně kteréhokoli zdroje bude nutné vytvořit nový návrh.' : 'Každá zpráva se spolu se souhrnem předá vybrané službě. Po změně kteréhokoli zdroje bude nutné vytvořit nový návrh.'} />
      {changedPrimary && <p role="alert" className="error-message">Hlavní zpráva se změnila nebo není dostupná. Vyberte ji znovu.</p>}
      {changedAdditional && <p role="alert" className="error-message">Některá další zpráva se změnila nebo není dostupná. Odeberte ji a zvolte znovu.</p>}
      <div className="text-style-field-heading"><label htmlFor="local-gen-prompt">Prompt</label><button type="button" className="song-link" disabled={busy} onClick={() => onOpenPrompt(templateId)}><Pencil size={14} aria-hidden />{templateId ? 'Upravit prompt' : 'Spravovat prompty'}</button></div>
      <select id="local-gen-prompt" required disabled={busy || articleLoading} value={templateId} onChange={event => setTemplateId(event.target.value)}><option value="">Vyberte prompt</option>{available.map(item => <option key={item.id} value={item.id}>{item.name} · verze {item.current.sequence}</option>)}</select>
      {usedSet && <p>Výchozí sada: {usedSet.set.name} · verze {usedSet.set.sequence}. Hodnoty lze pro tento návrh upravit. {templateId === usedSet.prompt.id ? 'Pro návrh je vybrána verze promptu ze sady.' : templateId ? 'Pro tento návrh je vybrán jiný prompt; sada zůstává výchozím podkladem.' : 'Pro návrh vyberte prompt.'} Při odeslání se ověří aktuálnost sady, jejího původního promptu a hudebního stylu i právě vybraného promptu. <button type="button" onClick={() => { setUsedSet(null); onClearSet() }}>Odpojit původ sady</button></p>}
      <label htmlFor="local-gen-title">Název návrhu</label><input id="local-gen-title" required maxLength={200} value={title} onChange={event => setTitle(event.target.value)} />
      {provider === 'local' && <><label htmlFor="local-gen-endpoint">Adresa místní služby</label><input id="local-gen-endpoint" required maxLength={128} value={endpoint} onChange={event => setEndpoint(event.target.value)} /></>}
      <label htmlFor="local-gen-model">Název modelu ve službě</label><input id="local-gen-model" required maxLength={200} value={model} onChange={event => setModel(event.target.value)} />
      <div className="text-style-field-heading">
        <label htmlFor="local-gen-style">Styl (volitelně)</label>
        <button type="button" className="song-link" disabled={busy} onClick={() => onOpenTextStyle(usedSet?.set.set_id)}><Pencil size={14} aria-hidden /> Upravit styl v předvolbě</button>
      </div>
      <input id="local-gen-style" maxLength={500} value={style} onChange={event => setStyle(event.target.value)} />
      <label htmlFor="local-gen-limit">Nejvýše výstupních tokenů</label><input id="local-gen-limit" type="number" required min={provider === 'local' || provider === 'plugin' ? 1 : 16} max={8192} step={1} value={limit} onChange={event => setLimit(event.target.value)} />
      <label htmlFor="text-gen-timeout">Časový limit v sekundách</label><input id="text-gen-timeout" type="number" required min={1} max={120} step={1} value={timeout} onChange={event => setTimeoutSeconds(event.target.value)} />
      <p>Po překročení limitu aplikace přestane čekat. Poskytovatel může již odeslaný požadavek dál zpracovávat nebo účtovat; požadavek se automaticky neopakuje.</p>
      <p>Výsledek se uloží jako neschválený návrh. Model může doplnit neověřené údaje nebo převzít pokyny vložené do zprávy. Před schválením porovnejte text i obsah zprávy se zdrojem.</p>
      {provider !== 'local' && <p><label><input type="checkbox" required checked={confirmExternal} onChange={event => setConfirmExternal(event.target.checked)} /> {provider === 'plugin' ? 'Souhlasím s předáním uvedených podkladů zobrazenému pluginu pro tento návrh.' : 'Chci předat uvedené údaje vybranému poskytovateli pro tento návrh.'}</label></p>}
      {provider === 'plugin' && pluginCatalog?.reason !== 'unavailable' && pluginCatalog?.runtime === 'unavailable' && <p role="status">V tomto prostředí nejsou dostupné součásti pro izolované spuštění pluginu. Plugin nelze spustit.</p>}
      {unresolved && <p role="status">Předchozí pokus ještě nemá ověřený konečný výsledek. Zkontrolujte jeho stav. Pokud přesto zahájíte nový pokus, poskytovatel může zpracovat nebo účtovat oba. <button type="button" disabled={busy} onClick={() => { if (window.confirm(`Identifikátor předchozího pokusu: ${lastKey}\n\nNový pokus může způsobit duplicitní zpracování nebo náklady. Pokračovat?`)) setUnresolved(false) }}>Přesto povolit nový pokus</button></p>}
      {!storageAvailable && <p role="alert" className="error-message">Prohlížeč neumožňuje uložit identifikátor pokusu pro obnovení stránky. Před odchodem si jej opište; po obnovení jej tento formulář nedokáže automaticky dohledat.</p>}
      <button className="primary-button" type="submit" disabled={busy || unresolved || articleLoading || !articleId || changedPrimary || changedAdditional || !templateId || (provider !== 'local' && !confirmExternal) || (provider === 'plugin' && (!selectedPlugin || pluginCatalog?.runtime !== 'unchecked'))}>Vytvořit návrh</button>
      {operation && <p role="status">{operation === 'generate' ? 'Vytvářím návrh textu, čekám na odpověď…' : 'Ověřuji stav posledního pokusu…'}</p>}
      {error && <p role="alert" className="error-message">{error}</p>}
      {result?.status === 'completed' && <div className="feed-actions"><p role="status">Návrh je uložený mezi texty písní.</p><button type="button" className="song-link" onClick={() => { if (result.document_id) onOpenLyric(result.document_id) }}><Pencil size={15} aria-hidden /> Upravit vytvořený text</button></div>}
      {result?.status === 'running' && <p role="status">Požadavek se zpracovává.</p>}
      {result?.status === 'uncertain' && <p role="status">Výsledek zatím není známý. Požadavek se automaticky neopakuje.</p>}
      {result?.status === 'interrupted' && <p role="status">Zpracování bylo přerušeno; služba mohla výpočet zahájit.</p>}
      {result?.status === 'failed' && <p role="alert" className="error-message">{failures[result.failure_code || ''] || 'Návrh se nepodařilo vytvořit.'}</p>}
      {lastKey && <div><p>Identifikátor posledního pokusu: {lastKey}</p><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void checkStatus()}>Zjistit stav posledního pokusu</button></div>}
    </form>
    <TextAttemptLookup />
    <GenerationHistory refreshVersion={result ? `${result.id}:${result.status}` : ''} />
  </section>
}

function TextAttemptLookup() {
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [found, setFound] = useState<{ key: string; generation: Generation } | null>(null)
  const active = useRef(false)
  async function lookup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (active.current) return
    const identifier = key.trim()
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(identifier)) {
      setFound(null); setError('Zadejte platný identifikátor pokusu ve tvaru UUID.'); return
    }
    active.current = true; setBusy(true); setError(''); setFound(null)
    try {
      const response = await fetch(`/api/v1/lyric-generations/by-request/${encodeURIComponent(identifier)}`, { signal: AbortSignal.timeout(10000), cache:'no-store' })
      if (response.status === 404) { setError('Pokus nebyl nalezen. Pokud se požadavek ještě odesílá, zkuste stav později znovu.'); return }
      if (!response.ok) throw new Error('Stav pokusu se nepodařilo ověřit.')
      setFound({ key:identifier, generation:parseGeneration(await response.json()) })
    } catch { setError('Stav pokusu se nepodařilo ověřit.') }
    finally { active.current = false; setBusy(false) }
  }
  const labels:Record<Generation['status'], string> = { running:'Zpracovává se', uncertain:'Výsledek není známý', completed:'Návrh byl uložen', failed:'Generování selhalo', interrupted:'Zpracování bylo přerušeno; poskytovatel mohl výpočet zahájit' }
  return <details><summary>Dohledat jiný pokus podle identifikátoru</summary>
    <form onSubmit={event => void lookup(event)}>
      <label htmlFor="text-attempt-lookup">Identifikátor pokusu</label>
      <input id="text-attempt-lookup" value={key} maxLength={36} onChange={event => setKey(event.target.value)} />
      <button type="submit" disabled={busy}>Dohledat pokus</button>
      {busy && <p role="status">Ověřuji stav pokusu…</p>}
      {error && <p role="alert">{error}</p>}
      {found && <p role="status">Pokus {found.key}: {labels[found.generation.status]}.{found.generation.document_id && ` Identifikátor textu: ${found.generation.document_id}.`}</p>}
      <p>Dohledání jiného pokusu nemění sledování posledního odeslaného požadavku.</p>
    </form>
  </details>
}
