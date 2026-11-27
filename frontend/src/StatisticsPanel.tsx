import { SectionJump } from './SectionJump'
import { useCallback, useEffect, useRef, useState } from 'react'
import { BarChart3, FileText, ListMusic, Music2, Newspaper } from 'lucide-react'
import { ActivityPanel, type ActivityDestination } from './ActivityPanel'
import { HardwareStatus } from './HardwareStatus'
import { apiRequest } from './api'
import { isWorkflowStatus, type WorkflowStatus } from './overviewPreview'

export function StatisticsPanel({ onOpenActivity }: { onOpenActivity?: (page: ActivityDestination, articleId?: string) => void }) {
  const [summary, setSummary] = useState<WorkflowStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [checkedAt, setCheckedAt] = useState<Date | null>(null)
  const [version, setVersion] = useState(0)
  const sequence = useRef(0)
  const refresh = useCallback(() => setVersion(value => value + 1), [])
  useEffect(() => {
    const controller = new AbortController(), current = ++sequence.current
    setLoading(true); setError(false)
    async function load() {
      try {
        const response = await apiRequest('/api/v1/workflow/status', {cache:'no-store', signal:AbortSignal.any([controller.signal, AbortSignal.timeout(5000)])})
        const result: unknown = await response.json()
        if (!isWorkflowStatus(result)) throw new Error('Neplatná odpověď.')
        if (!controller.signal.aborted && current === sequence.current) { setSummary(result); setCheckedAt(new Date()) }
      } catch { if (!controller.signal.aborted && current === sequence.current) setError(true) }
      finally { if (!controller.signal.aborted && current === sequence.current) setLoading(false) }
    }
    void load()
    return () => { sequence.current++; controller.abort() }
  }, [version])

  return <>
    <div className="text-page-heading"><div className="page-heading"><h1>Statistiky</h1><p>Souhrn uložených záznamů a stav počítače.</p></div><SectionJump /></div>
    <section className="panel articles-panel statistics-summary" aria-labelledby="statistics-summary">
      <div className="panel-heading"><div className="heading-icon"><BarChart3 size={20} aria-hidden /><h2 id="statistics-summary">Souhrn knihovny</h2></div><button type="button" className="subtle-button enabled-button statistics-summary-refresh" aria-disabled={loading} aria-describedby={loading ? 'statistics-summary-loading' : undefined} onClick={() => { if (!loading) refresh() }}>Obnovit souhrn</button></div>
      <div className="article-content">
        {loading && <p id="statistics-summary-loading" role="status">Načítání souhrnu…</p>}{error && <p role="alert">Souhrn nelze ověřit. {summary ? 'Zobrazeny jsou poslední známé hodnoty.' : 'Zkuste jej obnovit.'}</p>}{summary && <>
          <dl className="statistics-cards"><div><dt><Newspaper size={19} aria-hidden />Vybrané zprávy s aktuálním zněním</dt><dd>{summary.selected_articles.toLocaleString('cs-CZ')}</dd></div>
            <div><dt><FileText size={19} aria-hidden />Uložené texty</dt><dd>{summary.lyric_documents.toLocaleString('cs-CZ')}</dd><dt className="statistics-secondary-label">Schválené poslední verze textů</dt><dd className="statistics-secondary-value">{summary.approved_lyrics.toLocaleString('cs-CZ')}</dd></div>
            <div><dt><Music2 size={19} aria-hidden />Záznamy dokončených skladeb</dt><dd>{summary.track_records.toLocaleString('cs-CZ')}</dd></div>
            <div><dt><ListMusic size={19} aria-hidden />Položky playlistu</dt><dd>{summary.playlist_entries.toLocaleString('cs-CZ')}</dd></div></dl>
        </>}
        <div className="statistics-footnotes">{summary && checkedAt && <p>Načteno {checkedAt.toLocaleString('cs-CZ')}; souhrn se automaticky neobnovuje.</p>}<p>Počty jsou nezávislé; neověřují aktuálnost zdrojů ani dostupnost souborů.</p><details><summary>Jak číst údaje</summary><p>Počty nemusejí patřit k jedné zprávě. Schválení textu ani existence skladby či položky playlistu nezaručují aktuální zdroj nebo dostupný soubor.</p><p>Údaje o posluchačích, dosahu a doručení vysílání jednotlivými platformami zatím nejsou dostupné.</p></details></div>
      </div>
    </section>
    <section className="panel articles-panel" aria-labelledby="hardware-status-heading"><HardwareStatus /></section>
    <ActivityPanel onOpen={onOpenActivity} />
  </>
}
