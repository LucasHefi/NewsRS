export type Decision = 'selected' | 'rejected' | 'deferred'
export type Article = { id: string; feed_title: string; title: string; url: string | null; summary: string | null; published_at: string | null; decision: Decision | null; decision_origin: 'manual' | 'automatic' | 'agent' | null; decision_stale: boolean; current_revision_id: string | null; decision_sequence: number }

export function isArticlePage(value: unknown, maximum: number): value is Article[] {
  if (!Array.isArray(value) || value.length > maximum) return false
  const ids = new Set<string>()
  const nullableString = (item: unknown) => item === null || typeof item === 'string'
  return value.every((item: unknown) => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return false
    const article = item as Article
    if (typeof article.id !== 'string' || !article.id || article.id.length > 36 || ids.has(article.id) ||
      typeof article.feed_title !== 'string' || typeof article.title !== 'string' ||
      !nullableString(article.url) || !nullableString(article.summary) ||
      !(article.published_at === null || (typeof article.published_at === 'string' && Number.isFinite(Date.parse(article.published_at)))) ||
      !(article.decision === null || ['selected', 'rejected', 'deferred'].includes(article.decision)) ||
      !(article.decision_origin === null || ['manual', 'automatic', 'agent'].includes(article.decision_origin)) ||
      typeof article.decision_stale !== 'boolean' ||
      !(article.current_revision_id === null || (typeof article.current_revision_id === 'string' && article.current_revision_id.length > 0 && article.current_revision_id.length <= 36)) ||
      !Number.isSafeInteger(article.decision_sequence) || article.decision_sequence < 0) return false
    ids.add(article.id)
    return true
  })
}
