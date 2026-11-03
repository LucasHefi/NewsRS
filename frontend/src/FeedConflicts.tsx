import { useEffect, useState } from 'react'
import { apiRequest } from './api'

type Candidate = { id: string; revision_id: string; title: string; url: string | null; external_id: string | null; matched_by: string[] }
type Conflict = { id: string; state: 'pending' | 'skipped'; first_seen: string; last_seen: string; skipped_at: string | null;
  snapshot: { item: { title: string; summary: string | null; url: string | null; external_id: string | null }; candidates: Candidate[];
    batch_peers?: { count: number; items: { title: string; matched_by: string[] }[] } } }
type Page = { items: Conflict[]; next_offset: number | null }
const reason: Record<string, string> = { identity: 'identita položky', external_id: 'identifikátor zdroje', url: 'adresa', stored_article: 'stejná uložená zpráva' }

export function FeedConflicts({ feedId, onCount }: { feedId: string; onCount: (value: number | null) => void }) {
  const [open, setOpen] = useState(false)
  const [state, setState] = useState<'pending' | 'skipped'>('pending')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<Page | null>(null)
  const [version, setVersion] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setPage(null); setError('')
    void apiRequest(`/api/v1/feeds/${encodeURIComponent(feedId)}/conflicts?state=${state}&offset=${offset}`, { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((data: Page) => { if (!controller.signal.aborted) setPage(data) })
      .catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Sporné položky se nepodařilo načíst.') })
    return () => controller.abort()
  }, [open, feedId, state, offset, version])
  async function decide(conflict: Conflict) {
    if (busy) return
    setBusy(true); setError('')
    try {
      const response = await apiRequest(`/api/v1/feeds/${encodeURIComponent(feedId)}/conflicts/${encodeURIComponent(conflict.id)}/decision`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: state === 'pending' ? 'skip' : 'reopen', expected_state: state }),
      })
      const result: { last_refresh_conflicts: number | null } = await response.json()
      onCount(result.last_refresh_conflicts)
      setVersion(value => value + 1)
    } catch (err) {
      setError(err instanceof TypeError ? 'Spojení se přerušilo. Obnovte seznam; rozhodnutí se mohlo uložit.' : err instanceof Error ? err.message : 'Rozhodnutí se nepodařilo uložit.')
    } finally { setBusy(false) }
  }
  return <div className="feed-conflicts">
    <button type="button" className="subtle-button enabled-button" aria-expanded={open} onClick={() => setOpen(value => !value)}>{open ? 'Skrýt sporné položky' : 'Prověřit sporné položky'}</button>
    {open && <div>
      <p>Položky se stejnými identifikátory a adresami mohou odpovídat různým zprávám nebo se lišit v jedné odpovědi zdroje. Přeskočení platí jen pro uvedenou podobu a zaznamená se; původní zprávy se neslučují ani nemění. Změněná položka může vyžadovat nové posouzení.</p>
      <div className="feed-actions"><button type="button" aria-pressed={state === 'pending'} disabled={busy} onClick={() => { setState('pending'); setOffset(0) }}>K prověření</button><button type="button" aria-pressed={state === 'skipped'} disabled={busy} onClick={() => { setState('skipped'); setOffset(0) }}>Přeskočené</button></div>
      {error && <p role="alert" className="error-message">{error}</p>}
      {!page && !error ? <p role="status">Načítání sporných položek…</p> : page && !page.items.length ? <p>Žádné položky v této části.</p> : null}
      {page && <ul className="article-list">{page.items.map(item => <li key={item.id}>
        <strong>{item.snapshot.item.title}</strong><p>Zachyceno {new Date(item.first_seen).toLocaleString('cs-CZ')}; naposledy viděno {new Date(item.last_seen).toLocaleString('cs-CZ')}.</p>
        {item.snapshot.item.external_id && <p>Identifikátor zdroje: <code>{item.snapshot.item.external_id}</code></p>}
        {item.snapshot.item.url && <p>Adresa položky: <code>{item.snapshot.item.url}</code></p>}
        {item.snapshot.item.summary && <p className="prompt-instruction">{item.snapshot.item.summary}</p>}
        {item.snapshot.batch_peers && <><p>Ve stejné odpovědi zdroje nalezeno dalších podob: {item.snapshot.batch_peers.count}. Při tomto načtení nebyly lišící se podoby automaticky uloženy jako zprávy.</p><ul>{item.snapshot.batch_peers.items.map((peer, index) => <li key={index}><strong>{peer.title}</strong> · shoda: {peer.matched_by.map(key => reason[key] ?? key).join(', ')}</li>)}</ul>{item.snapshot.batch_peers.count > item.snapshot.batch_peers.items.length && <p>Další podoby nejsou v tomto přehledu vypsané.</p>}</>}
        {item.snapshot.candidates.length ? <><p>Odpovídající uložené verze v době zachycení:</p><ul>{item.snapshot.candidates.map(candidate => <li key={candidate.id}><strong>{candidate.title}</strong> · shoda: {candidate.matched_by.map(key => reason[key] ?? key).join(', ')}{candidate.url && <p>Adresa: <code>{candidate.url}</code></p>}{candidate.external_id && <p>Identifikátor: <code>{candidate.external_id}</code></p>}</li>)}</ul></> : <p>V době zachycení nebyla nalezena odpovídající uložená zpráva.</p>}
        <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void decide(item)}>{state === 'pending' ? 'Přeskočit tuto podobu' : 'Vrátit k prověření'}</button>
      </li>)}</ul>}
      {page && <div className="feed-actions"><button type="button" disabled={busy || offset === 0} onClick={() => setOffset(value => Math.max(0, value - 50))}>Předchozí</button><span>Strana {Math.floor(offset / 50) + 1}</span><button type="button" disabled={busy || page.next_offset === null} onClick={() => { if (page.next_offset !== null) setOffset(page.next_offset) }}>Další</button></div>}
    </div>}
  </div>
}
