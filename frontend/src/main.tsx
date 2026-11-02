import { useEffect, useState, type ComponentType } from 'react'
import { createRoot } from 'react-dom/client'
import { Activity, AudioLines, BarChart3, Bell, Box, ChevronRight, CircleAlert, FileText, Headphones, Home, ListMusic, LoaderCircle, Moon, Music2, Newspaper, Radio, Rss, Settings, Sparkles, Sun } from 'lucide-react'
import './styles.css'

type Icon = ComponentType<{ size?: number; 'aria-hidden'?: boolean }>
type BackendState = 'loading' | 'connected' | 'unavailable'

const navigation: { label: string; icon: Icon }[] = [
  { label: 'Přehled', icon: Home }, { label: 'Zprávy', icon: Newspaper },
  { label: 'Texty', icon: FileText }, { label: 'Generování', icon: Sparkles },
  { label: 'Playlist', icon: Music2 }, { label: 'Stream', icon: Radio },
  { label: 'Modely', icon: Box }, { label: 'Statistiky', icon: BarChart3 },
  { label: 'Nastavení', icon: Settings },
]

const stages: { label: string; icon: Icon; description: string }[] = [
  { label: 'Zpráva', icon: Rss, description: 'Výběr se připravuje' },
  { label: 'Text', icon: FileText, description: 'Zatím nedostupné' },
  { label: 'Píseň', icon: Music2, description: 'Zatím nedostupné' },
  { label: 'Playlist', icon: ListMusic, description: 'Zatím nedostupné' },
  { label: 'Stream', icon: Radio, description: 'Zatím nedostupné' },
]

function readTheme(): 'dark' | 'light' {
  try { return localStorage.getItem('newsrs-theme') === 'light' ? 'light' : 'dark' } catch { return 'dark' }
}

function App() {
  const [backend, setBackend] = useState<BackendState>('loading')
  const [theme, setTheme] = useState(readTheme)

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    try { localStorage.setItem('newsrs-theme', theme) } catch { /* Theme still works in memory. */ }
  }, [theme])

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    async function checkBackend() {
      try {
        const response = await fetch('/api/v1/health', { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(4000)]), cache: 'no-store' })
        if (!response.ok) throw new Error('Backend unavailable')
        const data: unknown = await response.json()
        if (typeof data !== 'object' || data === null || !('status' in data) || data.status !== 'ok' || !('service' in data) || data.service !== 'newsrs-backend') throw new Error('Unexpected backend response')
        setBackend('connected')
      } catch {
        if (!controller.signal.aborted) setBackend('unavailable')
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(checkBackend, 5000)
      }
    }
    void checkBackend()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [])

  const status = backend === 'connected' ? 'Backend dostupný' : backend === 'loading' ? 'Ověřuji backend' : 'Backend nedostupný'

  return <div className="app-shell">
    <a className="skip-link" href="#main">Přejít na obsah</a>
    <header className="topbar">
      <div className="brand"><AudioLines size={26} aria-hidden /><strong>NewsRS</strong></div>
      <span className="product-name">Hudební zpravodajské studio</span>
      <div className="top-actions">
        <div className={`connection ${backend}`} role="status"><span className="status-dot" />{status}</div>
        <button className="icon-button" type="button" aria-label={theme === 'dark' ? 'Zapnout světlý motiv' : 'Zapnout tmavý motiv'} onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
          {theme === 'dark' ? <Sun size={20} aria-hidden /> : <Moon size={20} aria-hidden />}
        </button>
        <button className="icon-button" type="button" disabled aria-label="Upozornění zatím nejsou dostupná"><Bell size={20} aria-hidden /></button>
      </div>
    </header>

    <aside className="sidebar" aria-label="Hlavní navigace">
      <nav><ul>{navigation.map(({ label, icon: ItemIcon }, index) => <li key={label}>
        {index === 0 ? <a className="nav-item active" href="#main" aria-current="page"><ItemIcon size={20} aria-hidden /><span>{label}</span></a> :
          <button className="nav-item" type="button" disabled title="Připravujeme"><ItemIcon size={20} aria-hidden /><span>{label}</span><span className="sr-only"> – zatím nedostupné</span></button>}
      </li>)}</ul></nav>
      <div className="sidebar-note"><span className="eyebrow">VÝVOJOVÁ VERZE</span><p>Další funkce postupně doplňujeme.</p></div>
    </aside>

    <main id="main" tabIndex={-1}>
      <div className="page-heading"><div><p className="eyebrow">VAŠE ZPRÁVY V HUDBĚ</p><h1>Přehled</h1><p>Od vybrané zprávy až k živému vysílání.</p></div></div>
      <div className="dashboard">
        <div className="primary-column">
          <section aria-labelledby="workflow-title">
            <div className="section-heading"><div><h2 id="workflow-title">Průběh tvorby</h2><p>Jednotlivé kroky zpřístupníme postupně.</p></div></div>
            <div className="workflow">{stages.map(({ label, icon: StageIcon, description }, index) => <div className="stage-wrap" key={label}>
              <div className={`stage ${index === 0 ? 'stage-first' : ''}`}><div className="stage-title"><StageIcon size={21} aria-hidden /><h3>{label}</h3></div><p><span className="mini-dot" />{description}</p><button type="button" disabled>Brzy k dispozici</button></div>
              {index < stages.length - 1 && <ChevronRight className="stage-arrow" size={18} aria-hidden />}
            </div>)}</div>
          </section>
          <div className="content-grid">
            <section className="panel news-panel" aria-labelledby="news-title"><div className="panel-heading"><div className="heading-icon"><Rss size={20} aria-hidden /><h2 id="news-title">Vybrané RSS zprávy</h2></div><button className="subtle-button" disabled>+ Přidat zdroj</button></div>
              <div className="empty-state"><div className="empty-icon"><Newspaper size={25} aria-hidden /></div><h3>Zprávy se připravují</h3><p>Správu zdrojů a ruční výběr zpráv teprve doplníme.</p><span className="tag">Zatím nedostupné</span></div>
            </section>
            <section className="panel generation-panel" aria-labelledby="generation-title"><div className="panel-heading"><div className="heading-icon"><Sparkles size={20} aria-hidden /><h2 id="generation-title">Aktuální generování</h2></div></div>
              <div className="empty-state"><div className="empty-icon purple"><Sparkles size={25} aria-hidden /></div><h3>Generování se připravuje</h3><p>Stav úlohy, model a průběh se zde zobrazí po zprovoznění.</p><span className="tag">Zatím nedostupné</span></div>
            </section>
          </div>
        </div>
        <aside className="panel stream-panel" aria-labelledby="stream-title"><div className="panel-heading"><div className="heading-icon"><Radio size={21} aria-hidden /><h2 id="stream-title">Stav streamu</h2></div></div>
          <div className="stream-status"><span className="status-icon"><CircleAlert size={20} aria-hidden /></span><div><strong>Stav není dostupný</strong><p>Propojení s OBS se připravuje.</p></div></div>
          <dl className="metrics">{['Platforma', 'Rozlišení', 'Snímková frekvence', 'Datový tok'].map(label => <div key={label}><dt>{label}</dt><dd>Nedostupné</dd></div>)}</dl>
          <div className="hardware"><div className="heading-icon"><Activity size={18} aria-hidden /><h3>Stav počítače</h3></div><p>Údaje o CPU, GPU a paměti budou dostupné po připojení monitorování.</p></div>
        </aside>
        <section className="panel player-panel" aria-labelledby="player-title"><div className="player-empty"><div className="album-placeholder"><Headphones size={36} aria-hidden /></div><div><p className="eyebrow">PŘEHRÁVAČ</p><h2 id="player-title">Zatím nic nehraje</h2><p>Přehrávání a knihovna skladeb se připravují.</p><button className="subtle-button" type="button" disabled>Přehrát</button></div></div><div className="queue-empty"><div className="heading-icon"><ListMusic size={20} aria-hidden /><h2>Ve frontě</h2></div><p>Playlist zatím není dostupný.</p></div></section>
      </div>
      <p className="footer-note"><LoaderCircle size={15} aria-hidden /> NewsRS je ve vývoji. Zobrazené nedostupné funkce zatím nelze používat.</p>
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
