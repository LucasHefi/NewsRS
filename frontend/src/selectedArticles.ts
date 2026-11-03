import { apiRequest } from './api'

export type ArticleHandoff = { id: string; revisionId: string }
export type SelectedArticle = { id: string; title: string; feed_title: string; current_revision_id: string }

export async function loadSelectedArticles(handoff: ArticleHandoff | null, signal?: AbortSignal) {
  const base = apiRequest('/api/v1/articles?decision=selected&current_only=true&limit=200', { signal })
  const chosen = handoff
    ? apiRequest('/api/v1/articles?decision=selected&current_only=true&article_id=' + encodeURIComponent(handoff.id), { signal })
    : null
  const [baseResponse, chosenResponse] = await Promise.all([base, chosen])
  const [items, found]: [SelectedArticle[], SelectedArticle[]] = await Promise.all([
    baseResponse.json(), chosenResponse ? chosenResponse.json() : Promise.resolve([]),
  ])
  if (!Array.isArray(items) || !Array.isArray(found)) throw new Error('Odpověď serveru není platná.')
  const preferred = handoff && found.length === 1 && found[0].id === handoff.id
    && found[0].current_revision_id === handoff.revisionId ? found[0] : null
  // Use the specifically checked version even when the list changed between reads.
  const combined = preferred ? [preferred, ...items.filter(item => item.id !== preferred.id)] : items
  return { articles: combined, preferredId: preferred?.id || null }
}
