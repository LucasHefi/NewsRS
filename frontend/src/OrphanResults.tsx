import { useState } from 'react'
import { apiRequest } from './api'

type Candidate = { job_id: string; title: string; status: 'failed' | 'interrupted' | 'cancelled'; file_state: 'candidate' | 'needs_review' }
type Scan = { items: Candidate[]; scanned: number; offset: number; next_offset: number | null; truncated: boolean }
const labels = { failed: 'Chyba', interrupted: 'Přerušeno', cancelled: 'Zrušeno' }

export function OrphanResults() {
  const [scan, setScan] = useState<Scan | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function inspect(offset: number) {
    if (busy) return
    setBusy(true); setError('')
    try {
      const response = await apiRequest(`/api/v1/music/recovery/unregistered?offset=${offset}`, { cache: 'no-store' })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('items' in value) || !Array.isArray(value.items) || value.items.length > 100 ||
          !('offset' in value) || value.offset !== offset || !('scanned' in value) || !Number.isInteger(value.scanned) ||
          !('next_offset' in value) || (value.next_offset !== null && value.next_offset !== offset + 100) || !('truncated' in value) || typeof value.truncated !== 'boolean' ||
          !value.items.every((item: unknown) => {
            if (!item || typeof item !== 'object') return false
            const row = item as Record<string, unknown>
            return typeof row.job_id === 'string' && /^[0-9a-f-]{36}$/.test(row.job_id) && typeof row.title === 'string' &&
              (row.status === 'failed' || row.status === 'interrupted' || row.status === 'cancelled') &&
              (row.file_state === 'candidate' || row.file_state === 'needs_review')
          })) throw new Error('Přehled výsledků není platný.')
      setScan(value as Scan)
    } catch (err) {
      setScan(null); setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Výsledky nelze zkontrolovat.')
    } finally { setBusy(false) }
  }
  return <section className="panel articles-panel"><div className="panel-heading"><h2>Výsledky k ruční kontrole</h2></div>
    <div className="article-content"><p>Po přerušení může zůstat zvukový soubor mimo knihovnu. Kontrola hledá soubory u ukončených úloh. Jejich původ ani správnost nejsou potvrzené; stažením se nic neschválí ani nepřidá do playlistu. Při stažení se soubor znovu kontroluje, proto může operace chvíli trvat nebo být odmítnuta.</p>
      <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void inspect(scan?.offset ?? 0)}>Zkontrolovat výsledky</button>
      {busy && <p role="status">Kontroluji ukončené úlohy…</p>}{error && <p role="alert" className="error-message">{error}</p>}
      {scan && <><p>Prohledáno úloh na této stránce: {scan.scanned}.</p>{scan.items.length ? <ul className="article-list">{scan.items.map(item => <li key={item.job_id}>
        <strong>{item.title}</strong> · {labels[item.status]} · {item.job_id.slice(0, 8)}
        {item.file_state === 'candidate' ? <p><a href={`/api/v1/music/recovery/unregistered/${encodeURIComponent(item.job_id)}/download`}>Stáhnout soubor k ruční kontrole</a></p>
          : <p>Soubor nelze bezpečně nabídnout ke stažení; vyžaduje další kontrolu.</p>}
      </li>)}</ul> : <p>Na této stránce nebyl nalezen žádný nezapsaný výsledek.</p>}
      {scan.truncated && <p>Seznam dosáhl limitu procházení; další úlohy nejsou zobrazené.</p>}
      <div className="article-pagination"><button type="button" disabled={busy || scan.offset === 0} onClick={() => void inspect(Math.max(0, scan.offset - 100))}>Předchozí úlohy</button><span>Strana {Math.floor(scan.offset / 100) + 1}</span><button type="button" disabled={busy || scan.next_offset === null} onClick={() => { if (scan.next_offset !== null) void inspect(scan.next_offset) }}>Další úlohy</button></div></>}
    </div>
  </section>
}
