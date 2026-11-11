import { SectionJump } from './SectionJump'
import { useCallback, useEffect, useRef, useState } from 'react'
import { BarChart3 } from 'lucide-react'
import { ActivityPanel } from './ActivityPanel'
import { HardwareStatus } from './HardwareStatus'
import { apiRequest } from './api'

type Summary = { selected_articles: number; approved_lyrics: number; lyric_documents: number; track_records: number; playlist_entries: number }

function validSummary(value: unknown): value is Summary {
  if (!value || typeof value !== 'object') return false
  const data = value as Summary
  return [data.selected_articles, data.approved_lyrics, data.lyric_documents, data.track_records, data.playlist_entries]
    .every(number => Number.isSafeInteger(number) && number >= 0)
}

export function StatisticsPanel() {
  const [summary, setSummary] = useState<Summary | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [checkedAt, setCheckedAt] = useState<Date | null>(null)
  const [version, setVersion] = useState(0)
  const sequence = useRef(0)
  const refresh = useCallback(() => setVersion(value => value + 1), [])
  useEffect(() => {
    const controller = new AbortController(), current = ++sequence.current
    setLoading(true); setError(false); setSummary(null); setCheckedAt(null)
    async function load() {
      try {
        const response = await apiRequest('/api/v1/workflow/status', {cache:'no-store', signal:AbortSignal.any([controller.signal, AbortSignal.timeout(5000)])})
        const result: unknown = await response.json()
        if (!validSummary(result)) throw new Error('Neplatná odpověď.')
        if (!controller.signal.aborted && current === sequence.current) { setSummary(result); setCheckedAt(new Date()) }
      } catch { if (!controller.signal.aborted && current === sequence.current) setError(true) }
      finally { if (!controller.signal.aborted && current === sequence.current) setLoading(false) }
    }
    void load()
    return () => { sequence.current++; controller.abort() }
  }, [version])

  return <>
    <div className="page-heading"><div><p className="eyebrow">PŘEHLED PROVOZU</p><h1>Statistiky</h1><p>Souhrn uložených záznamů a stav počítače.</p></div></div>
    <SectionJump />
    <section className="panel articles-panel" aria-labelledby="statistics-summary">
      <div className="panel-heading"><div className="heading-icon"><BarChart3 size={20} aria-hidden /><h2 id="statistics-summary">Souhrn knihovny</h2></div><button type="button" className="subtle-button enabled-button" disabled={loading} onClick={refresh}>Obnovit souhrn</button></div>
      <div className="article-content">
        <p>Počty jsou nezávislé a nemusejí patřit k jedné zprávě. Schválení textu ani existence skladby či položky playlistu nezaručují aktuální zdroj nebo dostupný soubor.</p>
        {loading ? <p role="status">Načítání souhrnu…</p> : error || !summary ? <p role="alert">Souhrn není dostupný. Zkuste jej obnovit.</p> : <>
          <dl className="metrics"><div><dt>Vybrané zprávy s aktuálním zněním</dt><dd>{summary.selected_articles.toLocaleString('cs-CZ')}</dd></div>
            <div><dt>Uložené texty</dt><dd>{summary.lyric_documents.toLocaleString('cs-CZ')}</dd></div>
            <div><dt>Texty se schváleným posledním zněním</dt><dd>{summary.approved_lyrics.toLocaleString('cs-CZ')}</dd></div>
            <div><dt>Záznamy dokončených skladeb</dt><dd>{summary.track_records.toLocaleString('cs-CZ')}</dd></div>
            <div><dt>Položky playlistu</dt><dd>{summary.playlist_entries.toLocaleString('cs-CZ')}</dd></div></dl>
          {checkedAt && <p>Načteno {checkedAt.toLocaleString('cs-CZ')}; souhrn se automaticky neobnovuje.</p>}
        </>}
        <p>Údaje o posluchačích, dosahu a doručení vysílání jednotlivými platformami zatím nejsou dostupné.</p>
      </div>
    </section>
    <section className="panel articles-panel"><HardwareStatus /></section>
    <ActivityPanel />
  </>
}
