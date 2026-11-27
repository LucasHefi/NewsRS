import { articleChoiceLabel } from './articleChoiceLabel'
import { useEffect, useId, useRef, useState } from 'react'
import { apiRequest } from './api'
import type { SelectedArticle } from './selectedArticles'

const pageSize = 25

/** Explicit search across all current editorial selections; no background fetch per keystroke. */
export function ArticleSearch({ onPrimary, onAdditional, busy = false }: {
  onPrimary: (article: SelectedArticle) => void
  onAdditional?: (article: SelectedArticle) => void
  busy?: boolean
}) {
  const id = useId()
  const [query, setQuery] = useState('')
  const [committed, setCommitted] = useState<string | null>(null)
  const [page, setPage] = useState(0)
  const [items, setItems] = useState<SelectedArticle[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const sequence = useRef(0)
  const request = useRef<AbortController | null>(null)

  useEffect(() => {
    if (committed === null) return
    const controller = new AbortController()
    request.current = controller
    const active = ++sequence.current
    let timedOut = false
    const timeout = window.setTimeout(() => { timedOut = true; controller.abort() }, 10000)
    setItems(null); setLoading(true); setError('')
    const params = new URLSearchParams({ decision: 'selected', current_only: 'true', limit: String(pageSize + 1), offset: String(page * pageSize) })
    if (committed) params.set('q', committed)
    apiRequest('/api/v1/articles?' + params, { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((value: unknown) => {
        if (!Array.isArray(value) || !value.every(item => item && typeof item.id === 'string' && typeof item.title === 'string' && typeof item.feed_title === 'string' && typeof item.current_revision_id === 'string')) throw new Error('Odpověď serveru není platná.')
        if (!controller.signal.aborted && active === sequence.current) setItems(value as SelectedArticle[])
      }).catch(err => { if (active === sequence.current && (timedOut || !controller.signal.aborted)) setError(timedOut ? 'Hledání trvalo příliš dlouho. Zkuste jej znovu.' : err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Zprávy nelze vyhledat.') })
      .finally(() => { window.clearTimeout(timeout); if (active === sequence.current && (timedOut || !controller.signal.aborted)) { request.current = null; setLoading(false) } })
    return () => { window.clearTimeout(timeout); controller.abort(); if (request.current === controller) request.current = null }
  }, [committed, page, refresh])

  function search() { setPage(0); setCommitted(query.trim()); setRefresh(value => value + 1) }
  function cancelSearch() { sequence.current++; request.current?.abort(); request.current = null; setLoading(false); setError('Hledání bylo zrušeno. Můžete jej spustit znovu.') }
  return <details className="article-search">
    <summary>Vyhledat mezi všemi potvrzenými zprávami</summary>
    <label htmlFor={id}>Název zprávy, souhrn nebo zdroj</label>
    <input id={id} value={query} maxLength={200} disabled={busy || loading} onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); if (!busy && !loading) search() } }} />
    <button type="button" className="subtle-button enabled-button article-search-submit" aria-disabled={busy || loading} onClick={() => { if (!busy && !loading) search() }}>Hledat zprávy</button>
    <p>Prázdné hledání zobrazí všechny potvrzené zprávy po stránkách.</p>
    {loading && <div role="status">Vyhledávám zprávy… <button type="button" onClick={cancelSearch}>Zrušit hledání</button></div>}
    {error && <p role="alert" className="error-message">{error}</p>}
    {items && <>
      <p>Výsledky hledání: {committed || 'všechny potvrzené zprávy'}.</p>
      {items.length === 0 ? <p>Na této stránce nejsou žádné odpovídající zprávy.</p> : <ul className="article-list">{items.slice(0, pageSize).map((article, index) => <li key={article.id}>
        <strong>{articleChoiceLabel(article, index)}</strong>
        <div className="feed-actions"><button type="button" className="subtle-button enabled-button" aria-label={`Použít jako hlavní: ${articleChoiceLabel(article, index)}`} disabled={busy} onClick={() => onPrimary(article)}>Použít jako hlavní</button>
          {onAdditional && <button type="button" className="subtle-button enabled-button" aria-label={`Přidat jako další: ${articleChoiceLabel(article, index)}`} disabled={busy} onClick={() => onAdditional(article)}>Přidat jako další</button>}</div>
      </li>)}</ul>}
      <div className="article-pagination"><button type="button" className="subtle-button enabled-button" disabled={busy || loading || page === 0} onClick={() => setPage(value => value - 1)}>Předchozí zprávy</button><span>Strana {page + 1}</span><button type="button" className="subtle-button enabled-button" disabled={busy || loading || items.length <= pageSize} onClick={() => setPage(value => value + 1)}>Další zprávy</button></div>
      <p>Při souběžném přidávání nebo změně výběru se zprávy mezi stránkami mohou přesunout.</p>
    </>}
  </details>
}
