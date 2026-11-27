import { useState } from 'react'
import { apiRequest } from './api'

type Candidate = { job_id: string; title: string; status: 'failed' | 'interrupted' | 'cancelled'; file_state: 'candidate' | 'needs_review' | 'no_final' }
type Scan = { items: Candidate[]; scanned: number; offset: number; next_offset: number | null; truncated: boolean }
const labels = { failed: 'Chyba', interrupted: 'Přerušeno', cancelled: 'Zrušeno' }

function PartialResults({ jobId, noFinal }: { jobId: string; noFinal: boolean }) {
  const [items, setItems] = useState<{ id: string; file_state: 'candidate' | 'needs_review' }[] | null>(null)
  const [truncated, setTruncated] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState('')
  async function inspect() {
    if (busy) return
    setBusy(true); setError(''); setItems(null)
    try {
      const response = await apiRequest(`/api/v1/music/recovery/unregistered/${encodeURIComponent(jobId)}/partials`, {cache:'no-store'})
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('items' in value) || !Array.isArray(value.items) || value.items.length > 25 || !('truncated' in value) || typeof value.truncated !== 'boolean' || !value.items.every((item: unknown) => {
        if (!item || typeof item !== 'object') return false
        const row = item as Record<string, unknown>
        return typeof row.id === 'string' && /^[0-9a-f]{64}$/.test(row.id) && (row.file_state === 'candidate' || row.file_state === 'needs_review')
      })) throw new Error('Přehled nedokončených souborů není platný.')
      setItems(value.items); setTruncated(value.truncated)
    } catch { setError('Nedokončené soubory nelze zkontrolovat. Zkuste kontrolu později.') }
    finally { setBusy(false) }
  }
  return <div><p>{noFinal ? 'Konečný soubor nebyl nalezen. ' : ''}Lze samostatně zkontrolovat i soubory, jejichž zápis mohl být přerušen.</p>
    <button type="button" disabled={busy} onClick={() => void inspect()}>Zkontrolovat nedokončené soubory</button>
    {busy && <p role="status">Kontroluji soubory…</p>}{error && <p role="alert">{error}</p>}
    {items && <>{items.length ? <ol>{items.map((item, index) => <li key={item.id}>Možný soubor {index + 1}: {item.file_state === 'candidate' ? <a href={`/api/v1/music/recovery/unregistered/${encodeURIComponent(jobId)}/partials/${item.id}/download`}>Stáhnout po kontrole úplnosti souboru</a> : 'Nelze bezpečně nabídnout ke stažení.'}</li>)}</ol> : <p>Nebyl nalezen žádný nedokončený soubor.</p>}{truncated && <p>Další soubory nejsou zobrazeny.</p>}
      <p>Kontrola formátu nedokazuje dokončení generování, původ ani kvalitu. Soubor zůstává neschválený a mimo knihovnu.</p></>}
  </div>
}

function CompletedWorkLinks() {
  const [result, setResult] = useState<{count: number; truncated: boolean} | null>(null)
  const [busy, setBusy] = useState(false), [message, setMessage] = useState('')
  async function run(remove: boolean) {
    if (busy) return
    if (remove && !window.confirm('Odstranit nalezené nadbytečné pracovní odkazy? Uložené skladby zůstanou zachovány.')) return
    setBusy(true); setMessage(''); setResult(null)
    try {
      const response = await apiRequest('/api/v1/music/recovery/completed-work-links' + (remove ? '/cleanup' : ''), { method: remove ? 'POST' : 'GET', cache: 'no-store', signal: AbortSignal.timeout(10000) })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('count' in value) || !Number.isInteger(value.count) || (value.count as number) < 0 || (value.count as number) > 25 || !('truncated' in value) || typeof value.truncated !== 'boolean') throw new Error('Neplatná odpověď.')
      if (remove) setMessage(`Odstraněno pracovních odkazů: ${value.count}.${value.truncated ? ' Další mohou zůstat; spusťte kontrolu znovu.' : ''}`)
      else setResult(value as {count: number; truncated: boolean})
    } catch { setMessage(remove ? 'Výsledek úklidu není známý. Před dalším pokusem spusťte kontrolu znovu.' : 'Kontrola není dostupná. Ukončete hudební dohled i pracovníka a zkuste ji později.') }
    finally { setBusy(false) }
  }
  return <div><h3>Pracovní odkazy dokončených úloh</h3>
    <p>Po přerušení ukládání mohou zůstat nadbytečné pracovní odkazy. Kontrola na Linuxu vyhledá pouze odkazy na již uložené skladby a vyžaduje zastavený hudební dohled i pracovníka. Samotná skladba zůstane zachována; odstraněním odkazu se nemusí ihned uvolnit místo.</p>
    <button type="button" disabled={busy} onClick={() => void run(false)}>Zkontrolovat pracovní odkazy</button>
    {result && <><p>Nalezeno pracovních odkazů: {result.count}.{result.truncated && ' Další odkazy mohou zůstat; po úklidu spusťte kontrolu znovu.'}</p>{result.count > 0 && <button type="button" disabled={busy} onClick={() => void run(true)}>Odstranit pracovní odkazy</button>}</>}
    {message && <p role="status">{message}</p>}
  </div>
}

export function OrphanResults() {
  const [scan, setScan] = useState<Scan | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function inspect(offset: number) {
    if (busy) return
    setBusy(true); setError(''); setScan(null)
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
              (row.file_state === 'candidate' || row.file_state === 'needs_review' || row.file_state === 'no_final')
          })) throw new Error('Přehled výsledků není platný.')
      setScan(value as Scan)
    } catch (err) {
      setScan(null); setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Výsledky nelze zkontrolovat.')
    } finally { setBusy(false) }
  }
  return <section className="panel articles-panel"><div className="panel-heading"><h2>Výsledky k ruční kontrole</h2></div>
    <div className="article-content"><CompletedWorkLinks /><p>Po přerušení může zůstat zvukový soubor mimo knihovnu. Kontrola hledá soubory u ukončených úloh. Jejich původ ani správnost nejsou potvrzené; stažením se nic neschválí ani nepřidá do playlistu. Při stažení se soubor znovu kontroluje, proto může operace chvíli trvat nebo být odmítnuta.</p>
      <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void inspect(scan?.offset ?? 0)}>Zkontrolovat výsledky</button>
      {busy && <p role="status">Kontroluji ukončené úlohy…</p>}{error && <p role="alert" className="error-message">{error}</p>}
      {scan && <><p>Prohledáno úloh na této stránce: {scan.scanned}.</p>{scan.items.length ? <ul className="article-list">{scan.items.map(item => <li key={item.job_id}>
        <strong>{item.title}</strong> · {labels[item.status]} · {item.job_id.slice(0, 8)}
        {item.file_state === 'candidate' ? <p><a href={`/api/v1/music/recovery/unregistered/${encodeURIComponent(item.job_id)}/download`}>Stáhnout soubor k ruční kontrole</a></p>
          : item.file_state === 'needs_review' ? <p>Soubor nelze bezpečně nabídnout ke stažení; vyžaduje další kontrolu.</p> : null}
        <PartialResults jobId={item.job_id} noFinal={item.file_state === 'no_final'} />
      </li>)}</ul> : <p>Na této stránce nebyl nalezen žádný nezapsaný výsledek.</p>}
      {scan.truncated && <p>Seznam dosáhl limitu procházení; další úlohy nejsou zobrazené.</p>}
      <div className="article-pagination"><button type="button" disabled={busy || scan.offset === 0} onClick={() => void inspect(Math.max(0, scan.offset - 100))}>Předchozí úlohy</button><span>Strana {Math.floor(scan.offset / 100) + 1}</span><button type="button" disabled={busy || scan.next_offset === null} onClick={() => { if (scan.next_offset !== null) void inspect(scan.next_offset) }}>Další úlohy</button></div></>}
    </div>
  </section>
}
