import { articleChoiceLabel } from './articleChoiceLabel'
import type { SelectedArticle } from './selectedArticles'

export function AdditionalSources({ articles, primaryId, selectedIds, onChange, note, disabled = false }: {
  articles: SelectedArticle[]; primaryId: string; selectedIds: string[]; onChange: (ids: string[]) => void; note: string; disabled?: boolean
}) {
  if (!primaryId) return null
  const available = articles.filter(item => item.id !== primaryId)
  const missing = selectedIds.filter(id => !available.some(item => item.id === id))
  return <fieldset className="generation-sources" disabled={disabled}><legend>Další potvrzené zprávy (nejvýše 9)</legend><p>{note}</p>
    {missing.length > 0 && <p role="alert">Některé dříve zvolené zprávy již nejsou dostupné. <button type="button" onClick={() => onChange(selectedIds.filter(id => !missing.includes(id)))}>Odebrat nedostupné zprávy</button></p>}
    {available.map((item, index) => <label key={item.id}><input type="checkbox" checked={selectedIds.includes(item.id)} disabled={!selectedIds.includes(item.id) && selectedIds.length >= 9} onChange={event => onChange(event.target.checked ? [...selectedIds, item.id] : selectedIds.filter(id => id !== item.id))} /> {articleChoiceLabel(item, index)}</label>)}
  </fieldset>
}
