type Decision = 'selected' | 'rejected' | 'deferred'
export type ArticleHistoryData = { revisions: { id: string; sequence: number; title: string; summary: string | null; url: string | null; captured_at: string; inferred: boolean }[]; decisions: { sequence: number; revision_id: string | null; decision: Decision; created_at: string; origin: 'manual' | 'automatic' | 'agent'; rule_revision: number | null; terms: string[] | null; matched_term: string | null; max_age_hours: number | null }[] }

export function isArticleHistory(value: unknown): value is ArticleHistoryData {
  if (!value || typeof value !== 'object') return false
  const data = value as ArticleHistoryData
  const optionalText = (item: unknown) => item === null || typeof item === 'string'
  const optionalNumber = (item: unknown) => item === null || (typeof item === 'number' && Number.isFinite(item))
  return Array.isArray(data.revisions) && Array.isArray(data.decisions) &&
    data.revisions.every(item => item && typeof item.id === 'string' && Number.isSafeInteger(item.sequence) && typeof item.title === 'string' && optionalText(item.summary) && optionalText(item.url) && typeof item.captured_at === 'string' && Number.isFinite(Date.parse(item.captured_at)) && typeof item.inferred === 'boolean') &&
    data.decisions.every(item => item && Number.isSafeInteger(item.sequence) && optionalText(item.revision_id) && ['selected', 'deferred', 'rejected'].includes(item.decision) && typeof item.created_at === 'string' && Number.isFinite(Date.parse(item.created_at)) && ['manual', 'automatic', 'agent'].includes(item.origin) && optionalNumber(item.rule_revision) && (item.terms === null || (Array.isArray(item.terms) && item.terms.every(term => typeof term === 'string'))) && optionalText(item.matched_term) && optionalNumber(item.max_age_hours))
}

