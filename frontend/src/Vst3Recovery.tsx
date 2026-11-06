import { useState } from 'react'
import { apiRequest } from './api'

type Item = { request_id: string; title: string; file_state: 'busy' | 'candidate' | 'missing' | 'needs_review' | 'committed' }
type Page = { items: Item[]; offset: number; next_offset: number | null }

/** Recovery is always an explicit operator action and never approves audio. */
export function Vst3Recovery({ onChanged }: { onChanged: () => void }) {
  const [page, setPage] = useState<Page | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  async function load(offset: number) {
    if (busy) return
    setBusy(true); setError('')
    try {
      const response = await apiRequest(`/api/v1/vst3/recovery?offset=${offset}`, { cache: 'no-store' })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('items' in value) || !Array.isArray(value.items) || value.items.length > 50 ||
          !('offset' in value) || value.offset !== offset || !('next_offset' in value) ||
          !(value.next_offset === null || value.next_offset === offset + 50) ||
          !value.items.every((item: unknown) => !!item && typeof item === 'object' && 'request_id' in item &&
            typeof item.request_id === 'string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(item.request_id) &&
            'title' in item && typeof item.title === 'string' && 'file_state' in item &&
            ['busy','candidate','missing','needs_review','committed'].includes(String(item.file_state)))) throw new Error('Přehled není platný.')
      setPage(value as Page)
    } catch (reason) { setPage(null); setError(reason instanceof Error ? reason.message : 'Záznamy nelze načíst.') }
    finally { setBusy(false) }
  }
  async function action(item: Item, mode: 'recover' | 'discard') {
    if (busy) return
    const prompt = mode === 'recover'
      ? item.file_state === 'committed' ? 'Ověřit již uloženou kopii a uklidit její dočasný soubor?' : 'Ověřit přerušený výsledek a uložit jej jako nový neschválený návrh?'
      : 'Odstranit tento rozpracovaný záznam a jeho soubory z datové složky? Dokončená skladba se nesmaže.'
    if (!window.confirm(prompt)) return
    setBusy(true); setError(''); setMessage('')
    try {
      const response = await apiRequest(`/api/v1/vst3/recovery/${encodeURIComponent(item.request_id)}/${mode}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirmed: true }),
      })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('state' in value) || value.state !== (mode === 'recover' ? 'saved' : 'discarded') ||
          !('request_id' in value) || value.request_id !== item.request_id ||
          (value.state === 'saved' && (!('artifact_id' in value) || typeof value.artifact_id !== 'string' ||
            !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(value.artifact_id)))) throw new Error('Výsledek nelze ověřit.')
      setMessage(value.state === 'saved' ? 'Kopie je v knihovně. Před použitím ověřte její stav a zvuk.' : 'Rozpracované uložení bylo odstraněno.')
      setPage(null); onChanged()
    } catch (reason) { setPage(null); setError(reason instanceof Error ? `${reason.message} Obnovte přehled a zkontrolujte stav.` : 'Operaci nelze potvrdit. Obnovte přehled a zkontrolujte stav.') }
    finally { setBusy(false) }
  }
  return <section className="panel articles-panel"><div className="panel-heading"><h2>Přerušená VST3 uložení</h2></div><div className="article-content">
    <p>Po pádu může zůstat rozpracovaná kopie. Obnovení kontroluje soubor, jeho otisk a původní schválení a uloží jej jako neschválený návrh. Samotná kontrola není důkazem, jak efekt zvuk vytvořil. Nedostupné nebo nejasné soubory vyžadují další kontrolu.</p>
    <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void load(page?.offset ?? 0)}>Zkontrolovat VST3 uložení</button>
    {busy && <p role="status">Kontroluji uložení…</p>}{error && <p role="alert" className="error-message">{error}</p>}{message && <p role="status">{message}</p>}
    {page && <>{page.items.length ? <ul className="article-list">{page.items.map(item => <li key={item.request_id}><strong>{item.title}</strong> · {item.request_id}
      <p>{item.file_state === 'busy' ? 'Probíhá jiné VST3 uložení nebo obnova; zkuste kontrolu později.' : item.file_state === 'candidate' ? 'Soubor lze zkusit ověřit a obnovit.' : item.file_state === 'committed' ? 'Kopie je již uložená; její dočasný záznam lze uklidit.' : item.file_state === 'missing' ? 'Soubor není dostupný; záznam lze odstranit.' : 'Soubor vyžaduje ruční kontrolu; bezpečné odstranění nemusí být možné.'}</p>
      {(item.file_state === 'candidate' || item.file_state === 'committed') && <button type="button" disabled={busy} onClick={() => void action(item,'recover')}>{item.file_state === 'committed' ? 'Ověřit dokončenou kopii' : 'Obnovit jako návrh'}</button>}{' '}
      {item.file_state !== 'busy' && item.file_state !== 'committed' && <button type="button" disabled={busy} onClick={() => void action(item,'discard')}>Odstranit rozpracované uložení</button>}
    </li>)}</ul> : <p>Na této stránce nejsou rozpracovaná VST3 uložení.</p>}
    <div className="article-pagination"><button type="button" disabled={busy || page.offset === 0} onClick={() => void load(Math.max(0,page.offset-50))}>Předchozí uložení</button><span>Strana {Math.floor(page.offset/50)+1}</span><button type="button" disabled={busy || page.next_offset === null} onClick={() => { if (page.next_offset !== null) void load(page.next_offset) }}>Další uložení</button></div></>}
  </div></section>
}
