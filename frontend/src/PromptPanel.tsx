import { useEffect, useState, type FormEvent } from 'react'
import { FileText, Sparkles } from 'lucide-react'
import { apiRequest } from './api'
import { LyricsPanel } from './LyricsPanel'

type Revision = { id: string; sequence: number; instruction: string; created_at: string }
type Template = { id: string; name: string; enabled: boolean; current: Revision }
type SelectedArticle = { id: string; title: string; feed_title: string }
type Preview = { prompt_revision_id: string; article_revision_id: string; system_instruction: string; source_message: string }

const example = 'Z dostupných informací napiš český text písně se slokou a refrénem. Nepřidávej neověřená tvrzení.'
const jsonHeaders = { 'Content-Type': 'application/json' }

function TemplateHistory({ template }: { template: Template }) {
  const [open, setOpen] = useState(false)
  const [versions, setVersions] = useState<Revision[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setVersions(null); setError('')
    apiRequest(`/api/v1/prompts/${encodeURIComponent(template.id)}/revisions`, { signal: controller.signal })
      .then(response => response.json()).then((data: Revision[]) => setVersions(data))
      .catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Historii nelze načíst.') })
    return () => controller.abort()
  }, [open, template.id, template.current.id])
  return <div className="article-history"><button type="button" className="subtle-button enabled-button" aria-expanded={open} onClick={() => setOpen(current => !current)}>{open ? 'Skrýt historii' : 'Historie verzí'}</button>
    {open && (error ? <p role="alert" className="error-message">{error}</p> : !versions ? <p role="status">Načítání historie…</p> : <ol className="prompt-history">{versions.map(version => <li key={version.id}><strong>Verze {version.sequence}</strong> · <time dateTime={version.created_at}>{new Date(version.created_at).toLocaleString('cs-CZ')}</time><p>{version.instruction}</p></li>)}</ol>)}
  </div>
}

export function PromptPanel() {
  const [templates, setTemplates] = useState<Template[]>([])
  const [articles, setArticles] = useState<SelectedArticle[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [name, setName] = useState('')
  const [instruction, setInstruction] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const [renaming, setRenaming] = useState<string | null>(null)
  const [editName, setEditName] = useState('')
  const [editInstruction, setEditInstruction] = useState('')
  const [expectedRevision, setExpectedRevision] = useState('')
  const [articleId, setArticleId] = useState('')
  const [style, setStyle] = useState('')
  const [preview, setPreview] = useState<{ templateId: string; data: Preview } | null>(null)

  async function load(signal?: AbortSignal) {
    setLoading(true)
    try {
      const [promptResponse, articleResponse] = await Promise.all([
        apiRequest('/api/v1/prompts', { signal }),
        apiRequest('/api/v1/articles?decision=selected&current_only=true&limit=200', { signal }),
      ])
      const [prompts, selected]: [Template[], SelectedArticle[]] = await Promise.all([promptResponse.json(), articleResponse.json()])
      if (!Array.isArray(prompts) || !Array.isArray(selected)) throw new Error('Odpověď serveru není platná.')
      setTemplates(prompts); setArticles(selected); setError('')
      setArticleId(current => selected.some(item => item.id === current) ? current : '')
    } catch (err) {
      if (!signal?.aborted) setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Data nelze načíst.')
    } finally { if (!signal?.aborted) setLoading(false) }
  }

  useEffect(() => { const controller = new AbortController(); void load(controller.signal); return () => controller.abort() }, [])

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
    if (await mutate(`/api/v1/prompts/${encodeURIComponent(template.id)}`, 'PATCH', { name: editName })) setRenaming(null)
  }

  async function makePreview(template: Template) {
    setBusy(true); setError(''); setPreview(null)
    try {
      const response = await apiRequest(`/api/v1/prompts/${encodeURIComponent(template.id)}/preview`, {
        method: 'POST', headers: jsonHeaders, body: JSON.stringify({ article_id: articleId, style }),
      })
      setPreview({ templateId: template.id, data: await response.json() as Preview })
    } catch (err) { setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Náhled nelze vytvořit.') }
    finally { setBusy(false) }
  }

  return <>
    <div className="page-heading"><p className="eyebrow">TVORBA OBSAHU</p><h1>Texty a prompty</h1><p>Pište texty ke zprávám a připravujte pokyny pro budoucí generování.</p></div>
    <div className="lyrics-area"><LyricsPanel /></div>
    <div className="sources-grid">
      <section className="panel"><div className="panel-heading"><div className="heading-icon"><FileText size={20} aria-hidden /><h2>Nový prompt</h2></div></div>
        <form className="feed-form" onSubmit={create}>
          <label htmlFor="prompt-name">Název</label><input id="prompt-name" value={name} maxLength={160} required onChange={event => setName(event.target.value)} placeholder="Například Zpravodajská píseň" />
          <label htmlFor="prompt-instruction">Pokyny pro tvorbu textu</label><textarea id="prompt-instruction" value={instruction} maxLength={12000} required onChange={event => setInstruction(event.target.value)} placeholder={example} rows={7} />
          <p>Při každé úpravě pokynů vznikne nová verze. Zpráva se v náhledu přidá odděleně.</p>
          <button className="primary-button" type="submit" disabled={busy || loading}>Uložit prompt</button>
        </form>
      </section>
      <section className="panel"><div className="panel-heading"><div className="heading-icon"><Sparkles size={20} aria-hidden /><h2>Náhled vstupu</h2></div><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => void load()}>Obnovit</button></div>
        <div className="feed-form"><label htmlFor="prompt-article">Potvrzená zpráva</label><select id="prompt-article" value={articleId} onChange={event => { setArticleId(event.target.value); setPreview(null) }}><option value="">Vyberte zprávu</option>{articles.map(article => <option key={article.id} value={article.id}>{article.feed_title}: {article.title}</option>)}</select>
          <label htmlFor="prompt-style">Požadovaný styl (volitelné)</label><input id="prompt-style" value={style} maxLength={500} onChange={event => { setStyle(event.target.value); setPreview(null) }} placeholder="Například jemný pop" />
          <p>{articles.length ? 'U vybraného promptu zvolte Náhled.' : 'Nejprve ve Zprávách potvrďte aktuální znění alespoň jedné zprávy.'}</p>
          <p>Náhled je místní a nic neodesílá. Připojení AI a generování textu se připravuje.</p>
        </div>
      </section>
    </div>
    <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><FileText size={20} aria-hidden /><h2>Uložené prompty</h2></div></div>
      <div className="article-content">{error && <p role="alert" className="error-message">{error}</p>}{loading ? <p role="status">Načítání promptů…</p> : templates.length === 0 ? <p>Zatím nemáte uložený žádný prompt.</p> : <ul className="article-list">{templates.map(template => <li key={template.id}>
        {renaming === template.id ? <form className="edit-feed" onSubmit={event => void rename(event, template)}><label htmlFor={`prompt-name-${template.id}`}>Název promptu</label><input id={`prompt-name-${template.id}`} value={editName} maxLength={160} required onChange={event => setEditName(event.target.value)} /><div className="feed-actions"><button className="subtle-button enabled-button" disabled={busy}>Uložit název</button><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => setRenaming(null)}>Zrušit</button></div></form> : <div className="feed-row-title"><strong>{template.name}</strong><span className="tag">{template.enabled ? 'Zapnutý' : 'Pozastavený'} · verze {template.current.sequence}</span></div>}
        {editing === template.id ? <form className="edit-feed prompt-edit" onSubmit={event => void saveRevision(event, template)}><label htmlFor={`prompt-edit-${template.id}`}>Pokyny</label><textarea id={`prompt-edit-${template.id}`} rows={7} maxLength={12000} required value={editInstruction} onChange={event => setEditInstruction(event.target.value)} /><div className="feed-actions"><button className="subtle-button enabled-button" disabled={busy}>Uložit novou verzi</button><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => setEditing(null)}>Zrušit</button></div></form> : <><p className="prompt-instruction">{template.current.instruction}</p><div className="feed-actions">
          <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => { setEditing(template.id); setEditInstruction(template.current.instruction); setExpectedRevision(template.current.id) }}>Upravit pokyny</button>
          <button type="button" className="subtle-button enabled-button" disabled={busy || renaming !== null} onClick={() => { setRenaming(template.id); setEditName(template.name) }}>Přejmenovat</button>
          <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void mutate(`/api/v1/prompts/${encodeURIComponent(template.id)}`, 'PATCH', { enabled: !template.enabled })}>{template.enabled ? 'Pozastavit' : 'Zapnout'}</button>
          <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void mutate('/api/v1/prompts', 'POST', { name: `${template.name.slice(0, 150)} – kopie`, instruction: template.current.instruction })}>Duplikovat</button>
          <button type="button" className="subtle-button enabled-button" disabled={busy || !template.enabled || !articleId} onClick={() => void makePreview(template)}>Náhled</button>
        </div></>}
        <TemplateHistory template={template} />
        {preview?.templateId === template.id && <div className="prompt-preview"><h3>Systémové pokyny</h3><pre>{preview.data.system_instruction}</pre><h3>Oddělená zpráva a styl</h3><pre>{preview.data.source_message}</pre><p>Jde pouze o náhled. Obsah zprávy může obsahovat nedůvěryhodné pokyny a fakta nejsou automaticky ověřena.</p></div>}
      </li>)}</ul>}</div>
    </section>
    <p className="footer-note">Automatické generování, poskytovatelé a nastavení klíčů zatím nejsou dostupné.</p>
  </>
}
