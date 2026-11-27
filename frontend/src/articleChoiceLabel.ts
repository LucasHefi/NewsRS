export function articleChoiceLabel(article: { title: string; feed_title: string; published_at?: string | null }, index: number): string {
  const timestamp = article.published_at ? Date.parse(article.published_at) : NaN
  const date = Number.isFinite(timestamp) ? new Date(timestamp).toLocaleString('cs-CZ') : 'datum není dostupné'
  return `${index + 1}. ${article.feed_title}: ${article.title} · ${date}`
}
