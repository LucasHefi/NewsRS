import { useRef, useState, type FormEvent } from 'react'
import { Sparkles } from 'lucide-react'
import { apiRequest } from './api'

type Article = { id: string; title: string; feed_title: string; current_revision_id: string }
type Template = { id: string; name: string; enabled: boolean; current: { id: string; sequence: number } }
type Generation = { id: string; status: 'running' | 'uncertain' | 'completed' | 'failed' | 'interrupted'; failure_code: string | null; document_id: string | null }
const storageKey = 'newsrs-last-local-text-request'
const failures: Record<string, string> = {
  configuration: 'Zkontrolujte adresu, model a limity.', network: 'Ke službě se nelze připojit.',
  timeout: 'Služba neodpověděla v časovém limitu. Její vlastní výpočet může pokračovat.',
  authentication: 'Služba odmítla přístup. Zkontrolujte klíč a oprávnění.', rate_limit: 'Služba je momentálně vytížená.',
  credential_missing: 'Nejprve uložte klíč poskytovatele v Nastavení.', credential_unavailable: 'Systémovou klíčenku nelze otevřít.',
  remote: 'Služba nevrátila úplný platný text.', source_changed: 'Zdrojová zpráva se změnila nebo již není vybraná; výsledek se neuložil.',
  invalid_output: 'Vygenerovaný text je pro editor příliš dlouhý.',
  incomplete: 'Model nedokončil odpověď v nastaveném limitu. Zkuste vyšší limit nebo kratší zadání.',
  refused: 'Model odmítl odpovědět na toto zadání.',
}

function readLastKey(): string {
  try { return sessionStorage.getItem(storageKey) || '' } catch { return '' }
}

export function LocalTextGeneration({ articles, templates, onCreated }: { articles: Article[]; templates: Template[]; onCreated: () => void }) {
  const [articleId, setArticleId] = useState('')
  const [additionalIds, setAdditionalIds] = useState<string[]>([])
  const [templateId, setTemplateId] = useState('')
  const [title, setTitle] = useState('')
  const [endpoint, setEndpoint] = useState('http://127.0.0.1:11434')
  const [provider, setProvider] = useState<'local' | 'openai' | 'anthropic'>('local')
  const [confirmExternal, setConfirmExternal] = useState(false)
  const [model, setModel] = useState('')
  const [style, setStyle] = useState('')
  const [limit, setLimit] = useState('1024')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<Generation | null>(null)
  const [lastKey, setLastKey] = useState(readLastKey)
  const inFlight = useRef(false)
  const available = templates.filter(item => item.enabled)

  function remember(key: string) {
    setLastKey(key)
    try { sessionStorage.setItem(storageKey, key) } catch { /* Identifikátor zůstává zobrazený v tomto okně. */ }
  }

  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (inFlight.current) return
    const article = articles.find(item => item.id === articleId)
    const additional = additionalIds.map(id => articles.find(item => item.id === id))
    const template = available.find(item => item.id === templateId)
    if (!article || !template || additional.some(item => !item || item.id === articleId)) { setError('Obnovte výběr zpráv.'); return }
    if (!globalThis.crypto?.randomUUID) { setError('Prohlížeč nedokáže bezpečně vytvořit identifikátor požadavku.'); return }
    const key = globalThis.crypto.randomUUID()
    if (provider !== 'local' && !confirmExternal) return
    inFlight.current = true; setBusy(true); setResult(null); setError(''); remember(key); setConfirmExternal(false)
    try {
      const response = await apiRequest(provider === 'local' ? '/api/v1/lyric-generations' : '/api/v1/lyric-generations/cloud', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_key: key, article_id: article.id, article_revision_id: article.current_revision_id,
          additional_sources: additional.map(item => ({ article_id: item!.id, article_revision_id: item!.current_revision_id })),
          prompt_id: template.id, prompt_revision_id: template.current.id, title, model, style,
          ...(provider === 'local' ? { endpoint } : { provider, confirm_external: true }),
          output_limit: Number(limit), timeout_seconds: 120 }) })
      const data = await response.json() as Generation
      setResult(data)
      if (data.status === 'completed') onCreated()
    } catch (err) { setError(err instanceof TypeError ? 'Spojení s aplikací selhalo. Pomocí identifikátoru níže zkontrolujte stav; požadavek se sám neopakuje.' : err instanceof Error ? err.message : 'Generování se nezdařilo.') }
    finally { inFlight.current = false; setBusy(false) }
  }

  async function checkStatus() {
    if (!lastKey || inFlight.current) return
    inFlight.current = true; setBusy(true); setError('')
    try {
      const response = await apiRequest(`/api/v1/lyric-generations/by-request/${encodeURIComponent(lastKey)}`)
      const data = await response.json() as Generation
      setResult(data)
      if (data.status === 'completed') onCreated()
    } catch (err) { setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Stav nelze zjistit.') }
    finally { inFlight.current = false; setBusy(false) }
  }

  return <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><Sparkles size={20} aria-hidden /><h2>Navrhnout text pomocí AI</h2></div></div>
    <form className="feed-form" onSubmit={event => void generate(event)}>
      <label htmlFor="text-gen-provider">Poskytovatel</label><select id="text-gen-provider" value={provider} onChange={event => { setProvider(event.target.value as typeof provider); setConfirmExternal(false) }}><option value="local">Místní služba</option><option value="openai">OpenAI</option><option value="anthropic">Anthropic</option></select>
      {provider === 'local' ? <p>Funkce vyžaduje samostatně spuštěnou místní službu kompatibilní s OpenAI API. Aplikace jí po stisku tlačítka předá pokyny, titulek, souhrn a odkazy zprávy. Místní služba může podle svého nastavení komunikovat dál a účtovat náklady.</p> : <p>Experimentální propojení zatím nebylo ověřeno se skutečným účtem. Generování odešle službě {provider === 'openai' ? 'OpenAI' : 'Anthropic'} vybraný prompt, styl, titulek a souhrn zprávy a odkazy na zprávu a zdroj. Zpracování se řídí podmínkami poskytovatele a může být zpoplatněno. Klíč nastavíte v Nastavení.</p>}
      <label htmlFor="local-gen-article">Hlavní potvrzená zpráva</label><select id="local-gen-article" required value={articleId} onChange={event => { const id = event.target.value; setArticleId(id); setAdditionalIds(ids => ids.filter(existing => existing !== id)) }}><option value="">Vyberte zprávu</option>{articles.map(item => <option key={item.id} value={item.id}>{item.feed_title}: {item.title}</option>)}</select>
      {articleId && <fieldset className="generation-sources"><legend>Další potvrzené zprávy (nejvýše 9)</legend><p>Každá zpráva se spolu se souhrnem předá vybrané službě. Po změně kteréhokoli zdroje bude nutné vytvořit nový návrh.</p>{articles.filter(item => item.id !== articleId).map(item => <label key={item.id}><input type="checkbox" checked={additionalIds.includes(item.id)} disabled={!additionalIds.includes(item.id) && additionalIds.length >= 9} onChange={event => { const checked = event.target.checked; setAdditionalIds(ids => checked ? [...ids, item.id] : ids.filter(id => id !== item.id)) }} /> {item.feed_title}: {item.title}</label>)}</fieldset>}
      <label htmlFor="local-gen-prompt">Prompt</label><select id="local-gen-prompt" required value={templateId} onChange={event => setTemplateId(event.target.value)}><option value="">Vyberte prompt</option>{available.map(item => <option key={item.id} value={item.id}>{item.name} · verze {item.current.sequence}</option>)}</select>
      <label htmlFor="local-gen-title">Název návrhu</label><input id="local-gen-title" required maxLength={200} value={title} onChange={event => setTitle(event.target.value)} />
      {provider === 'local' && <><label htmlFor="local-gen-endpoint">Adresa místní služby</label><input id="local-gen-endpoint" required maxLength={128} value={endpoint} onChange={event => setEndpoint(event.target.value)} /></>}
      <label htmlFor="local-gen-model">Název modelu ve službě</label><input id="local-gen-model" required maxLength={200} value={model} onChange={event => setModel(event.target.value)} />
      <label htmlFor="local-gen-style">Styl (volitelně)</label><input id="local-gen-style" maxLength={500} value={style} onChange={event => setStyle(event.target.value)} />
      <label htmlFor="local-gen-limit">Nejvýše výstupních tokenů</label><input id="local-gen-limit" type="number" required min={provider === 'local' ? 1 : 16} max={8192} step={1} value={limit} onChange={event => setLimit(event.target.value)} />
      <p>Výsledek se uloží jako neschválený návrh. Model může doplnit neověřené údaje; před schválením text porovnejte se zdrojem.</p>
      {provider !== 'local' && <p><label><input type="checkbox" required checked={confirmExternal} onChange={event => setConfirmExternal(event.target.checked)} /> Chci předat uvedené údaje vybranému poskytovateli pro tento návrh.</label></p>}
      <button className="primary-button" type="submit" disabled={busy || !articleId || !templateId || (provider !== 'local' && !confirmExternal)}>Vytvořit návrh</button>
      {busy && <p role="status">Čekám na odpověď…</p>}
      {error && <p role="alert" className="error-message">{error}</p>}
      {result?.status === 'completed' && <p role="status">Návrh je uložený mezi texty písní.</p>}
      {result?.status === 'running' && <p role="status">Požadavek se zpracovává.</p>}
      {result?.status === 'uncertain' && <p role="status">Výsledek zatím není známý. Požadavek se automaticky neopakuje.</p>}
      {result?.status === 'interrupted' && <p role="status">Zpracování bylo přerušeno; služba mohla výpočet zahájit.</p>}
      {result?.status === 'failed' && <p role="alert" className="error-message">{failures[result.failure_code || ''] || 'Návrh se nepodařilo vytvořit.'}</p>}
      {lastKey && <div><p>Identifikátor posledního pokusu: {lastKey}</p><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void checkStatus()}>Zjistit stav posledního pokusu</button></div>}
    </form>
  </section>
}
