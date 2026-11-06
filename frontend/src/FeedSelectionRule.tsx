import { useEffect, useState, type FormEvent } from 'react'
import { apiRequest } from './api'

type Rule = { enabled: boolean; terms: string[]; max_age_hours: number | null; revision: number }

export function FeedSelectionRule({ feedId, onDirtyChange }: { feedId: string; onDirtyChange: (id: string, dirty: boolean) => void }) {
  const [open, setOpen] = useState(false)
  const [rule, setRule] = useState<Rule | null>(null)
  const [enabled, setEnabled] = useState(false)
  const [terms, setTerms] = useState('')
  const [age, setAge] = useState('24')
  const [loading, setLoading] = useState(false)
  const [needsReload, setNeedsReload] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [loadVersion, setLoadVersion] = useState(0)
  const path = `/api/v1/feeds/${encodeURIComponent(feedId)}/selection-rule`
  const dirty = !!rule && (enabled !== rule.enabled || terms !== rule.terms.join('\n') || age !== (rule.max_age_hours === null ? '' : String(rule.max_age_hours)))
  useEffect(() => { onDirtyChange(feedId, dirty || (loading && !!rule)) }, [feedId, dirty, loading, rule, onDirtyChange])
  useEffect(() => () => onDirtyChange(feedId, false), [feedId, onDirtyChange])

  useEffect(() => {
    if (!open) return
    // A draft belongs to this mounted editor; reopening it must not overwrite edits.
    if (dirty) return
    const controller = new AbortController()
    setLoading(true); setError(''); setNotice('')
    apiRequest(path, { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((data: Rule) => {
        if (controller.signal.aborted) return
        setRule(data); setEnabled(data.enabled); setTerms(data.terms.join('\n'))
        setAge(data.max_age_hours === null ? '' : String(data.max_age_hours)); setNeedsReload(false)
      }).catch(err => {
        if (!controller.signal.aborted) { setNeedsReload(true); setError(err instanceof Error ? err.message : 'Pravidlo nelze načíst.') }
      }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [open, path, loadVersion])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!rule || loading || needsReload) return
    const lines = terms.split('\n').map(term => term.trim()).filter(Boolean)
    const hours = age === '' ? null : Number(age)
    if (lines.length > 10 || lines.some(line => line.length > 80) || (hours !== null && (!Number.isInteger(hours) || hours < 1 || hours > 720))) {
      setError('Zadejte nejvýše deset výrazů do 80 znaků a stáří mezi 1 a 720 hodinami.'); return
    }
    setLoading(true); setError(''); setNotice('')
    try {
      const response = await apiRequest(path, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled, terms: lines, max_age_hours: hours, expected_revision: rule.revision }) })
      const data: Rule = await response.json()
      setRule(data); setEnabled(data.enabled); setTerms(data.terms.join('\n')); setAge(data.max_age_hours === null ? '' : String(data.max_age_hours))
      setNotice('Pravidlo je uložené. Použije se při dalším načtení nových zpráv.')
    } catch (err) {
      setNeedsReload(true)
      setError(`${err instanceof Error ? err.message : 'Uložení se nezdařilo.'} Před dalším uložením pravidlo znovu načtěte; výsledek předchozího požadavku nemusí být známý. Nové načtení zahodí rozepsané změny.`)
    } finally { setLoading(false) }
  }

  return <details className="selection-rule" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary onClick={event => { if (loading) event.preventDefault() }}>Automatický výběr zpráv</summary>
    <p>Pravidlo platí pouze pro nové zprávy tohoto zdroje při dalším načtení. Dosavadní výběr a změněné zprávy nepřepisuje. Nevytváří text ani nespouští vysílání.</p>
    {loading && !rule ? <p role="status">Načítání pravidla…</p> : rule && <form onSubmit={event => void save(event)}>
      <label><input type="checkbox" checked={enabled} disabled={loading || needsReload} onChange={event => setEnabled(event.target.checked)} /> Zapnout automatický výběr pro tento zdroj</label>
      <label>Témata: výrazy v titulku nebo souhrnu, každý na samostatný řádek<textarea value={terms} disabled={loading || needsReload} onChange={event => setTerms(event.target.value)} rows={3} maxLength={810} /></label>
      <p>Stačí shoda s jedním výrazem, bez ohledu na velikost písmen. Prázdné pole zahrnuje všechna témata.</p>
      <label>Nejvyšší stáří zprávy v hodinách <input type="number" min={1} max={720} step={1} value={age} disabled={loading || needsReload} onChange={event => setAge(event.target.value)} /></label>
      <p>Prázdné pole zahrnuje zprávy bez ohledu na datum. Při vyplněném stáří se zprávy bez data nebo s datem v budoucnosti nevyberou.</p>
      <button className="subtle-button enabled-button" disabled={loading || needsReload}>Uložit pravidlo</button>
    </form>}
    {error && <p role="alert" className="error-message">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {needsReload && <button type="button" className="subtle-button enabled-button" disabled={loading} onClick={() => { setRule(null); setLoadVersion(value => value + 1) }}>Znovu načíst pravidlo</button>}
  </details>
}
