/** Keep controls mounted while a history page is loading so keyboard focus is retained. */
export function HistoryPager({ page, more, ready, label, newer, older, onPage }: {
  page:number; more:boolean; ready:boolean; label:string; newer:string; older:string; onPage:(value:number)=>void
}) {
  const canNewer = ready && page > 0
  const canOlder = ready && more && page < 5000
  return <nav className="feed-actions" aria-label={label}>
    <button type="button" aria-disabled={!canNewer} onClick={() => { if (canNewer) onPage(page - 1) }}>{newer}</button>
    <span aria-live="polite">Strana {page + 1}</span>
    <button type="button" aria-disabled={!canOlder} onClick={() => { if (canOlder) onPage(page + 1) }}>{older}</button>
  </nav>
}
