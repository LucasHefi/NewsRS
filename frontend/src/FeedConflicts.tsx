import { useEffect, useState } from 'react'
import { apiRequest } from './api'

type Candidate = { id: string; revision_id: string; title: string; url: string | null; external_id: string | null; matched_by: string[] }
type Revision = { id: string; sequence: number; title: string; summary: string | null; url: string | null; external_id: string | null; published_at: string | null; inferred: boolean }
type Item = { title: string; summary: string | null; url: string | null; external_id: string | null; published_at: string | null }
type Proposal = { available: boolean; latest_observation: boolean; candidates_unchanged: boolean; blocked_url: boolean; blocked_external_id: boolean; result: Item }
type Comparison = { captured: Revision; current: Revision; changed_since_capture: boolean; decision: 'selected' | 'deferred' | 'rejected' | null; decision_stale: boolean; assignment_proposal: Proposal }
type Conflict = { id: string; state: 'pending' | 'skipped' | 'assigned'; first_seen: string; last_seen: string; skipped_at: string | null; creation_available?: boolean; assignment: { article_id: string; revision_id: string; created_at: string; created_article: boolean } | null;
  snapshot: { item: Item; candidates: Candidate[];
    batch_peers?: { count: number; items: { title: string; matched_by: string[] }[] } } }
type Page = { items: Conflict[]; next_offset: number | null }
const reason: Record<string, string> = { identity: 'identita položky', external_id: 'identifikátor zdroje', url: 'adresa', stored_article: 'stejná uložená zpráva' }

function VersionDetails({ item }: { item: Item }) {
  return <><strong>{item.title}</strong><p className="prompt-instruction">{item.summary || 'Souhrn není k dispozici.'}</p>
    {item.published_at && <p>Datum vydání: <time dateTime={item.published_at}>{new Date(item.published_at).toLocaleString('cs-CZ')}</time></p>}
    {item.external_id && <p>Identifikátor: <code>{item.external_id}</code></p>}
    {item.url && <p>Adresa: <code>{item.url}</code></p>}</>
}

function CandidateComparison({ feedId, conflictId, candidate, incoming, canAssign, busy, onAssign }: { feedId: string; conflictId: string; candidate: Candidate; incoming: Item; canAssign: boolean; busy: boolean; onAssign: (revisionId: string) => void }) {
  const [open, setOpen] = useState(false)
  const [comparison, setComparison] = useState<Comparison | null>(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [confirming, setConfirming] = useState(false)
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setComparison(null); setError(''); setConfirming(false)
    const url = '/api/v1/feeds/' + encodeURIComponent(feedId) + '/conflicts/' + encodeURIComponent(conflictId) + '/candidates/' + encodeURIComponent(candidate.id)
    void apiRequest(url, { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((data: Comparison) => { if (!controller.signal.aborted) setComparison(data) })
      .catch(err => { if (!controller.signal.aborted) setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Porovnání se nepodařilo načíst.') })
    return () => controller.abort()
  }, [open, feedId, conflictId, candidate.id, attempt])
  const decision = comparison?.decision === 'selected' ? 'Vybraná' : comparison?.decision === 'deferred' ? 'Odložená' : comparison?.decision === 'rejected' ? 'Zamítnutá' : 'Bez rozhodnutí'
  return <div className="lyric-comparison">
    <button type="button" className="subtle-button enabled-button" aria-expanded={open} aria-label={(open ? 'Skrýt porovnání' : 'Porovnat') + ' zprávy ' + candidate.title} onClick={() => setOpen(value => !value)}>{open ? 'Skrýt porovnání' : 'Porovnat znění'}</button>
    {open && (error ? <><p role="alert" className="error-message">{error}</p><button type="button" onClick={() => setAttempt(value => value + 1)}>Zkusit znovu</button></> : !comparison ? <p role="status">Načítání porovnání…</p> : <>
      <div className="lyric-comparison-grid">
        <section aria-label="Příchozí podoba"><h4>Příchozí podoba</h4><VersionDetails item={incoming} /></section>
        <section aria-label="Uložené znění při zachycení"><h4>Uložené znění při zachycení · verze {comparison.captured.sequence}</h4><VersionDetails item={comparison.captured} />{comparison.captured.inferred && <p>Historie tohoto znění byla dodatečně odvozena.</p>}</section>
      </div>
      <p>Současné rozhodnutí: {decision}{comparison.decision_stale ? ' · vztahuje se ke staršímu znění' : ''}.</p>
      {comparison.changed_since_capture && <section className="lyric-comparison-source" aria-label="Současné znění zprávy"><h4>Zpráva se od zachycení změnila · současná verze {comparison.current.sequence}</h4><VersionDetails item={comparison.current} /></section>}
      <p>Stav odpovídá okamžiku načtení porovnání.</p><button type="button" className="subtle-button enabled-button" onClick={() => setAttempt(value => value + 1)}>Obnovit porovnání</button>
      {canAssign && (comparison.assignment_proposal.available ? confirming ? <div className="delete-confirm" role="group" aria-label={'Potvrzení přiřazení ke zprávě ' + candidate.title}>
        <h4>Nové znění vybrané zprávy</h4><VersionDetails item={comparison.assignment_proposal.result} />
        {comparison.assignment_proposal.blocked_url && <p>Adresa z příchozí položky patří jiné zprávě; v novém znění nebude uvedena.</p>}
        {comparison.assignment_proposal.blocked_external_id && <p>Identifikátor z příchozí položky patří jiné zprávě; v novém znění nebude uveden.</p>}
        <p>Ostatní zprávy zůstanou beze změny. Při změně obsahu bude nutné dřívější výběr zprávy potvrdit znovu. Starší znění zůstane v historii.</p>
        <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => onAssign(comparison.captured.id)}>Potvrdit přiřazení</button><button type="button" disabled={busy} onClick={() => setConfirming(false)}>Zrušit</button></div>
      </div> : <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => setConfirming(true)}>Přiřadit k této zprávě</button> : <p>Přiřazení není nyní dostupné. Podklady se změnily nebo položka nebyla v posledním načtení; načtěte zdroj a porovnání znovu.</p>)}
    </>)}
  </div>
}

export function FeedConflicts({ feedId, onCount, onArticlesChanged }: { feedId: string; onCount: (value: number | null) => void; onArticlesChanged: () => void }) {
  const [open, setOpen] = useState(false)
  const [state, setState] = useState<'pending' | 'skipped' | 'assigned'>('pending')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<Page | null>(null)
  const [version, setVersion] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [confirmCreate, setConfirmCreate] = useState<string | null>(null)
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setPage(null); setError(''); setConfirmCreate(null)
    void apiRequest(`/api/v1/feeds/${encodeURIComponent(feedId)}/conflicts?state=${state}&offset=${offset}`, { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((data: Page) => { if (!controller.signal.aborted) setPage(data) })
      .catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Sporné položky se nepodařilo načíst.') })
    return () => controller.abort()
  }, [open, feedId, state, offset, version])
  async function decide(conflict: Conflict) {
    if (busy) return
    setBusy(true); setError(''); setNotice('')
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
  async function assign(conflict: Conflict, candidate: Candidate, revisionId: string) {
    if (busy) return
    setBusy(true); setError(''); setNotice('')
    try {
      const url = '/api/v1/feeds/' + encodeURIComponent(feedId) + '/conflicts/' + encodeURIComponent(conflict.id) + '/assign'
      const response = await apiRequest(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ article_id: candidate.id, expected_revision_id: revisionId }) })
      const result: { last_refresh_conflicts: number | null } = await response.json()
      onCount(result.last_refresh_conflicts); onArticlesChanged(); setVersion(value => value + 1)
      setNotice('Položka byla přiřazena. Zkontrolujte nové znění a případně potvrďte výběr zprávy znovu.')
    } catch (err) {
      setError(err instanceof TypeError ? 'Spojení se přerušilo. Obnovte seznam; přiřazení se mohlo uložit.' : err instanceof Error ? err.message : 'Přiřazení se nepodařilo uložit.')
    } finally { setBusy(false) }
  }
  async function createArticle(conflict: Conflict) {
    if (busy) return
    setBusy(true); setError(''); setNotice('')
    try {
      const url = '/api/v1/feeds/' + encodeURIComponent(feedId) + '/conflicts/' + encodeURIComponent(conflict.id) + '/create-article'
      const response = await apiRequest(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ expected_state: 'pending' }) })
      const result: { last_refresh_conflicts: number | null } = await response.json()
      onCount(result.last_refresh_conflicts); onArticlesChanged(); setVersion(value => value + 1); setConfirmCreate(null)
      setNotice('Nová zpráva byla vytvořena a zatím není vybraná.')
    } catch (err) {
      setError(err instanceof TypeError ? 'Spojení se přerušilo. Obnovte seznam; zpráva se mohla uložit.' : err instanceof Error ? err.message : 'Zprávu se nepodařilo vytvořit.')
    } finally { setBusy(false) }
  }
  return <div className="feed-conflicts">
    <button type="button" className="subtle-button enabled-button" aria-expanded={open} onClick={() => setOpen(value => !value)}>{open ? 'Skrýt sporné položky' : 'Prověřit sporné položky'}</button>
    {open && <div>
      <p>Položky se stejnými identifikátory a adresami mohou odpovídat různým zprávám nebo se lišit v jedné odpovědi zdroje. Přeskočení platí jen pro uvedenou podobu. Můžete ji přiřadit k existující zprávě nebo z ní při chybějícím kandidátovi vytvořit novou. Jiné zprávy se neslučují. Změněná položka může vyžadovat nové posouzení.</p>
      <div className="feed-actions"><button type="button" aria-pressed={state === 'pending'} disabled={busy} onClick={() => { setState('pending'); setOffset(0) }}>K prověření</button><button type="button" aria-pressed={state === 'skipped'} disabled={busy} onClick={() => { setState('skipped'); setOffset(0) }}>Přeskočené</button><button type="button" aria-pressed={state === 'assigned'} disabled={busy} onClick={() => { setState('assigned'); setOffset(0) }}>Přiřazené</button></div>
      {error && <p role="alert" className="error-message">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {!page && !error ? <p role="status">Načítání sporných položek…</p> : page && !page.items.length ? <p>Žádné položky v této části.</p> : null}
      {page && <ul className="article-list">{page.items.map(item => <li key={item.id}>
        <strong>{item.snapshot.item.title}</strong><p>Zachyceno {new Date(item.first_seen).toLocaleString('cs-CZ')}; naposledy viděno {new Date(item.last_seen).toLocaleString('cs-CZ')}.</p>
        {item.snapshot.item.external_id && <p>Identifikátor zdroje: <code>{item.snapshot.item.external_id}</code></p>}
        {item.snapshot.item.url && <p>Adresa položky: <code>{item.snapshot.item.url}</code></p>}
        {item.snapshot.item.summary && <p className="prompt-instruction">{item.snapshot.item.summary}</p>}
        {item.snapshot.batch_peers && <><p>Ve stejné odpovědi zdroje nalezeno dalších podob: {item.snapshot.batch_peers.count}. Při tomto načtení nebyly lišící se podoby automaticky uloženy jako zprávy.</p><ul>{item.snapshot.batch_peers.items.map((peer, index) => <li key={index}><strong>{peer.title}</strong> · shoda: {peer.matched_by.map(key => reason[key] ?? key).join(', ')}</li>)}</ul>{item.snapshot.batch_peers.count > item.snapshot.batch_peers.items.length && <p>Další podoby nejsou v tomto přehledu vypsané.</p>}</>}
        {item.snapshot.candidates.length ? <><p>Odpovídající uložené verze v době zachycení:</p><ul>{item.snapshot.candidates.map(candidate => <li key={candidate.id}><strong>{candidate.title}</strong> · shoda: {candidate.matched_by.map(key => reason[key] ?? key).join(', ')}{candidate.url && <p>Adresa: <code>{candidate.url}</code></p>}{candidate.external_id && <p>Identifikátor: <code>{candidate.external_id}</code></p>}<CandidateComparison feedId={feedId} conflictId={item.id} candidate={candidate} incoming={item.snapshot.item} canAssign={state === 'pending'} busy={busy} onAssign={revisionId => void assign(item, candidate, revisionId)} /></li>)}</ul></> : <><p>V době zachycení nebyla nalezena odpovídající uložená zpráva.</p>{state === 'pending' && (item.creation_available ? confirmCreate === item.id ? <div className="delete-confirm" role="group" aria-label={'Vytvoření zprávy ' + item.snapshot.item.title}><h4>Nová zpráva</h4><VersionDetails item={item.snapshot.item} /><p>Ostatní sporné podoby zůstanou k prověření. Nová zpráva nebude automaticky vybraná.</p><div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void createArticle(item)}>Potvrdit vytvoření zprávy</button><button type="button" disabled={busy} onClick={() => setConfirmCreate(null)}>Zrušit</button></div></div> : <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => setConfirmCreate(item.id)}>Vytvořit z této podoby zprávu</button> : <p>Od zachycení vznikla odpovídající zpráva nebo zdroj nebyl naposledy načten s touto položkou. Položku můžete přeskočit; pro nové porovnání zdroj znovu načtěte.</p>)}</>}
        {item.assignment && <p>{item.assignment.created_article ? 'Z této podoby byla vytvořena nová zpráva.' : 'Přiřazeno ke zprávě: ' + (item.snapshot.candidates.find(candidate => candidate.id === item.assignment?.article_id)?.title ?? 'uložená zpráva') + '.'} Vrácení k prověření ponechá již vytvořené znění beze změny.</p>}
        <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void decide(item)}>{state === 'pending' ? 'Přeskočit tuto podobu' : 'Vrátit k prověření'}</button>
      </li>)}</ul>}
      {page && <div className="feed-actions"><button type="button" disabled={busy || offset === 0} onClick={() => setOffset(value => Math.max(0, value - 50))}>Předchozí</button><span>Strana {Math.floor(offset / 50) + 1}</span><button type="button" disabled={busy || page.next_offset === null} onClick={() => { if (page.next_offset !== null) setOffset(page.next_offset) }}>Další</button></div>}
    </div>}
  </div>
}
