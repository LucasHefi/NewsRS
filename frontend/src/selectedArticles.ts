import { apiRequest } from './api'

export type ArticleHandoff = { id: string; revisionId: string; focusLyrics?: boolean }
export type SelectedArticle = { id: string; title: string; feed_title: string; current_revision_id: string; published_at?: string | null }

export async function loadSelectedArticles(handoff: ArticleHandoff | null, signal?: AbortSignal, retain: Pick<SelectedArticle, 'id' | 'current_revision_id'>[] = []) {
  const base = apiRequest('/api/v1/articles?decision=selected&current_only=true&limit=200', { signal })
  const chosen = handoff
    ? apiRequest('/api/v1/articles?decision=selected&current_only=true&article_id=' + encodeURIComponent(handoff.id), { signal })
    : null
  const unique = retain.filter((item, index, all) => all.findIndex(other => other.id === item.id && other.current_revision_id === item.current_revision_id) === index).slice(0, 11)
  const retained = unique.map(item => apiRequest('/api/v1/articles?decision=selected&current_only=true&article_id=' + encodeURIComponent(item.id), { signal }))
  const [baseResponse, chosenResponse, ...retainedResponses] = await Promise.all([base, chosen, ...retained])
  const [items, found, ...retainedResults]: [SelectedArticle[], SelectedArticle[], ...SelectedArticle[][]] = await Promise.all([
    baseResponse.json(), chosenResponse ? chosenResponse.json() : Promise.resolve([]), ...retainedResponses.map(response => response!.json()),
  ])
  if (!Array.isArray(items) || !Array.isArray(found) || retainedResults.some(result => !Array.isArray(result))) throw new Error('Odpověď serveru není platná.')
  const preferred = handoff && found.length === 1 && found[0].id === handoff.id
    && found[0].current_revision_id === handoff.revisionId ? found[0] : null
  // Use the specifically checked version even when the list changed between reads.
  const matching = retainedResults.flatMap((result, index) => result.length === 1 && result[0].id === unique[index].id && result[0].current_revision_id === unique[index].current_revision_id ? [result[0]] : [])
  const pinned = [...(preferred ? [preferred] : []), ...matching].filter((item, index, all) => all.findIndex(other => other.id === item.id) === index)
  const combined = [...pinned, ...items.filter(item => !pinned.some(kept => kept.id === item.id))]
  return { articles: combined, preferredId: preferred?.id || null }
}
