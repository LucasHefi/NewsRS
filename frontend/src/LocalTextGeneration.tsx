import { useRef, useState, type FormEvent } from 'react'
import { Sparkles } from 'lucide-react'
import { apiRequest } from './api'

type Article = { id: string; title: string; feed_title: string; current_revision_id: string }
type Template = { id: string; name: string; enabled: boolean; current: { id: string; sequence: number } }
type Generation = { id: string; status: 'running' | 'uncertain' | 'completed' | 'failed' | 'interrupted'; failure_code: string | null; document_id: string | null }
const storageKey = 'newsrs-last-local-text-request'
const failures: Record<string, string> = {
  configuration: 'Zkontrolujte adresu, model a limity.', network: 'K místní službě se nelze připojit.',
  timeout: 'Místní služba neodpověděla v časovém limitu. Její vlastní výpočet může pokračovat.',
  authentication: 'Místní služba odmítla přístup.', rate_limit: 'Místní služba je momentálně vytížená.',
  remote: 'Místní služba nevrátila úplný platný text.', source_changed: 'Zdrojová zpráva se změnila nebo již není vybraná; výsledek se neuložil.',
  invalid_output: 'Vygenerovaný text je pro editor příliš dlouhý.',
  incomplete: 'Model nedokončil odpověď v nastaveném limitu. Zkuste vyšší limit nebo kratší zadání.',
  refused: 'Model odmítl odpovědět na toto zadání.',
}

function readLastKey(): string {
  try { return sessionStorage.getItem(storageKey) || '' } catch { return '' }
}

export function LocalTextGeneration({ articles, templates, onCreated }: { articles: Article[]; templates: Template[]; onCreated: () => void }) {
  const [articleId, setArticleId] = useState('')
  const [templateId, setTemplateId] = useState('')
  const [title, setTitle] = useState('')
  const [endpoint, setEndpoint] = useState('http://127.0.0.1:11434')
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
    const template = available.find(item => item.id === templateId)
    if (!article || !template) return
    if (!globalThis.crypto?.randomUUID) { setError('Prohlížeč nedokáže bezpečně vytvořit identifikátor požadavku.'); return }
    const key = globalThis.crypto.randomUUID()
    inFlight.current = true; setBusy(true); setResult(null); setError(''); remember(key)
    try {
      const response = await apiRequest('/api/v1/lyric-generations', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_key: key, article_id: article.id, article_revision_id: article.current_revision_id,
          prompt_id: template.id, prompt_revision_id: template.current.id, title, endpoint, model, style,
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

  return <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><Sparkles size={20} aria-hidden /><h2>Navrhnout text místním modelem</h2></div></div>
    <form className="feed-form" onSubmit={event => void generate(event)}>
      <p>Experimentální funkce vyžaduje samostatně spuštěnou místní službu kompatibilní s OpenAI API. Aplikace jí po stisku tlačítka předá pokyny, titulek, souhrn a odkazy zprávy. Místní služba může podle svého nastavení komunikovat dál a účtovat náklady.</p>
      <label htmlFor="local-gen-article">Potvrzená zdrojová zpráva</label><select id="local-gen-article" required value={articleId} onChange={event => setArticleId(event.target.value)}><option value="">Vyberte zprávu</option>{articles.map(item => <option key={item.id} value={item.id}>{item.feed_title}: {item.title}</option>)}</select>
      <label htmlFor="local-gen-prompt">Prompt</label><select id="local-gen-prompt" required value={templateId} onChange={event => setTemplateId(event.target.value)}><option value="">Vyberte prompt</option>{available.map(item => <option key={item.id} value={item.id}>{item.name} · verze {item.current.sequence}</option>)}</select>
      <label htmlFor="local-gen-title">Název návrhu</label><input id="local-gen-title" required maxLength={200} value={title} onChange={event => setTitle(event.target.value)} />
      <label htmlFor="local-gen-endpoint">Adresa místní služby</label><input id="local-gen-endpoint" required maxLength={128} value={endpoint} onChange={event => setEndpoint(event.target.value)} />
      <label htmlFor="local-gen-model">Název modelu ve službě</label><input id="local-gen-model" required maxLength={200} value={model} onChange={event => setModel(event.target.value)} />
      <label htmlFor="local-gen-style">Styl (volitelně)</label><input id="local-gen-style" maxLength={500} value={style} onChange={event => setStyle(event.target.value)} />
      <label htmlFor="local-gen-limit">Nejvýše výstupních tokenů</label><input id="local-gen-limit" type="number" required min={1} max={8192} step={1} value={limit} onChange={event => setLimit(event.target.value)} />
      <p>Výsledek se uloží jako neschválený návrh. Model může doplnit neověřené údaje; před schválením text porovnejte se zdrojem.</p>
      <button className="primary-button" type="submit" disabled={busy || !articleId || !templateId}>Vytvořit návrh místním modelem</button>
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
