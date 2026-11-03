import { useState } from 'react'
import { apiRequest } from './api'

type Item = { name: string; state: 'ready' | 'manual'; token: string | null; size_bytes: number | null }
type Page = { supported: boolean; busy: boolean; truncated: boolean; items: Item[] }

export function Vst3Snapshots() {
  const [page, setPage] = useState<Page | null>(null)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  async function load() {
    if (working) return
    setWorking(true); setError(''); setMessage('')
    try {
      const response = await apiRequest('/api/v1/vst3/snapshots', { cache: 'no-store' })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('supported' in value) || typeof value.supported !== 'boolean' ||
          !('busy' in value) || typeof value.busy !== 'boolean' || !('truncated' in value) || typeof value.truncated !== 'boolean' ||
          !('items' in value) || !Array.isArray(value.items) || value.items.length > 50 ||
          !value.items.every((item: unknown) => !!item && typeof item === 'object' && 'name' in item &&
            typeof item.name === 'string' && /^newsrs-vst3-snapshot-[a-z0-9_]{8}$/.test(item.name) && 'state' in item &&
            'token' in item && 'size_bytes' in item &&
            ((item.state === 'ready' && typeof item.token === 'string' && /^[a-f0-9]{32}$/.test(item.token) &&
              typeof item.size_bytes === 'number' && Number.isSafeInteger(item.size_bytes) && item.size_bytes >= 0) ||
             (item.state === 'manual' && item.token === null && item.size_bytes === null)))) throw new Error('Přehled není platný.')
      setPage(value as Page)
    } catch (reason) { setPage(null); setError(reason instanceof Error ? reason.message : 'Dočasné kopie nelze zkontrolovat.') }
    finally { setWorking(false) }
  }

  async function remove(item: Item) {
    if (working || !item.token || !window.confirm(`Odstranit dočasnou VST3 kopii ${item.name}?`)) return
    setWorking(true); setError(''); setMessage('')
    try {
      const response = await apiRequest(`/api/v1/vst3/snapshots/${encodeURIComponent(item.name)}/remove`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirmed: true, token: item.token }),
      })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('removed' in value) || value.removed !== item.name) throw new Error('Výsledek nelze ověřit.')
      setPage(previous => previous ? { ...previous, items: previous.items.filter(candidate => candidate.name !== item.name) } : null)
      setMessage('Dočasná kopie byla odstraněna.')
    } catch (reason) {
      setPage(null)
      setError(reason instanceof Error ? `${reason.message} Znovu zkontrolujte přehled.` : 'Odstranění nelze ověřit.')
    } finally { setWorking(false) }
  }

  return <section className="panel articles-panel"><div className="panel-heading"><h2>Dočasné VST3 kopie</h2></div><div className="article-content">
    <p>Po pádu aplikace mohou ve Flatpaku zůstat pracovní kopie hostitele a efektu. Zkontrolované kopie můžete odstranit jednotlivě.</p>
    <button type="button" className="subtle-button enabled-button" disabled={working} onClick={() => void load()}>Zkontrolovat dočasné kopie</button>
    {working && <p role="status">Kontroluji dočasné kopie…</p>}{error && <p role="alert" className="error-message">{error}</p>}{message && <p role="status">{message}</p>}
    {page && (!page.supported ? <p>Tato kontrola je dostupná ve Flatpaku.</p> : page.busy ? <p>Probíhá jiné VST3 zpracování nebo úklid. Zkuste kontrolu později.</p> : <>
      {page.items.length ? <ul className="article-list">{page.items.map(item => <li key={item.name}><strong>{item.name}</strong>
        <p>{item.state === 'ready' ? `Pracovní kopie · ${Math.ceil((item.size_bytes ?? 0) / 1024 / 1024)} MB` : 'Tuto kopii nelze bezpečně rozpoznat; vyžaduje ruční kontrolu datové složky.'}</p>
        {item.state === 'ready' && <button type="button" disabled={working} onClick={() => void remove(item)}>Odstranit dočasnou kopii</button>}
      </li>)}</ul> : <p>Nebyly nalezeny žádné dočasné VST3 kopie.</p>}
      {page.truncated && <p>Zobrazeno je nejvýše 50 položek. Po odstranění kopie spusťte kontrolu znovu; další nejasné položky mohou vyžadovat ruční kontrolu datové složky.</p>}
    </>)}
  </div></section>
}
