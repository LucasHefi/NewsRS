import { ActivityPanel } from './ActivityPanel'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { Archive } from 'lucide-react'
import { apiRequest } from './api'
import { ProviderCredentials } from './ProviderCredentials'

function LocalSession() {
  const [enabled, setEnabled] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    fetch('/auth/status', { cache: 'no-store', signal: controller.signal })
      .then(response => response.ok ? response.json() : null)
      .then(value => { if (value?.enabled === true) setEnabled(true) })
      .catch(() => {})
    return () => controller.abort()
  }, [])
  async function logout() {
    if (busy) return
    setBusy(true); setError('')
    try {
      await apiRequest('/auth/logout', { method:'POST' })
      window.location.assign('/auth/login')
    } catch {
      setError('Odhlášení se nepodařilo potvrdit. Zkontrolujte spojení a zkuste to znovu.')
      setBusy(false)
    }
  }
  return enabled ? <section className="panel articles-panel"><div className="panel-heading"><h2>Přihlášení</h2></div>
    <p>Přístup k této instanci je chráněn heslem. Po odhlášení bude nutné přihlásit se znovu.</p>
    <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void logout()}>Odhlásit se</button>
    {error && <p role="alert" className="error-message">{error}</p>}</section> : null
}

type Backup = { id: string; size: number; modified: number }
type BackupList = { backups: Backup[]; restores: { id: string; directory: string; modified: number }[]; status: { state: string; backup_id: string | null; error: string | null; running: boolean } }
type RestoreResult = { directory: string; artifacts: number; visual_assets: number; music_jobs_interrupted: number; lyric_requests_interrupted: number }
const maxUpload = 100 * 1024 ** 3
function bytes(size: number) { return size >= 1024 ** 3 ? `${(size / 1024 ** 3).toLocaleString('cs-CZ', { maximumFractionDigits: 2 })} GiB` : `${(size / 1024 ** 2).toLocaleString('cs-CZ', { maximumFractionDigits: 2 })} MiB` }

export function SettingsPanel() {
  const [data, setData] = useState<BackupList | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [pollError, setPollError] = useState(false)
  const [message, setMessage] = useState('')
  const [restored, setRestored] = useState<RestoreResult | null>(null)
  const sequence = useRef(0)
  const active = useRef(false)
  const load = useCallback(async (signal?: AbortSignal, quiet = false) => {
    const request = ++sequence.current
    if (!quiet) setLoading(true)
    try {
      const response = await apiRequest('/api/v1/backups', { signal, cache: 'no-store' })
      const result: unknown = await response.json()
      if (!result || typeof result !== 'object' || !('backups' in result) || !Array.isArray(result.backups) || !('restores' in result) || !Array.isArray(result.restores) || !('status' in result)) throw new Error('Odpověď serveru není platná.')
      if (!signal?.aborted && request === sequence.current) { setData(result as BackupList); setPollError(false); if (!quiet) setError('') }
    } catch (err) {
      if (!signal?.aborted && request === sequence.current) {
        if (quiet) setPollError(true)
        else setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Zálohy nelze načíst.')
      }
    } finally { if (!signal?.aborted && request === sequence.current) setLoading(false) }
  }, [])
  useEffect(() => { const controller = new AbortController(); void load(controller.signal); const timer = window.setInterval(() => void load(controller.signal, true), 3000); return () => { controller.abort(); window.clearInterval(timer) } }, [load])
  async function create() {
    if (active.current) return
    active.current = true; setBusy(true); setError(''); setMessage('')
    try { await apiRequest('/api/v1/backups', { method: 'POST' }); setMessage('Požadavek na vytvoření zálohy byl přijat.'); await load(undefined, true) }
    catch (err) { setError(err instanceof TypeError ? 'Spojení selhalo; před opakováním obnovte seznam.' : err instanceof Error ? err.message : 'Zálohu nelze vytvořit.') }
    finally { active.current = false; setBusy(false) }
  }
  async function restore(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file || active.current) return
    if (file.size > maxUpload) { setError('Pro obnovu v rozhraní zvolte soubor do 100 GiB.'); return }
    active.current = true; setBusy(true); setError(''); setMessage(''); setRestored(null)
    try {
      const response = await apiRequest('/api/v1/backups/restore', { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: file })
      const result: unknown = await response.json()
      if (!result || typeof result !== 'object' || !('directory' in result) || typeof result.directory !== 'string') throw new Error('Odpověď serveru není platná.')
      setRestored(result as RestoreResult); setMessage('Obnova do nové složky je dokončena.'); await load(undefined, true)
    } catch (err) { setError(err instanceof TypeError ? 'Spojení se přerušilo. Obnova mohla pokračovat; před opakováním zkontrolujte složku restores.' : err instanceof Error ? err.message : 'Zálohu nelze obnovit.') }
    finally { active.current = false; setBusy(false) }
  }
  return <>
    <div className="page-heading"><p className="eyebrow">PROVOZ A DATA</p><h1>Nastavení</h1><p>Spravujte přístup ke službám a zálohy dat.</p></div>
    <LocalSession />
    <ProviderCredentials />
    <ActivityPanel />
    <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><Archive size={20} aria-hidden /><h2>Záloha a obnova</h2></div><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => void load()}>Obnovit seznam</button></div>
      <div className="article-content"><p>Záloha obsahuje databázi, texty, zaznamenané skladby a importované obrázky a videa. Neobsahuje systémovou klíčenku, stažené modely, engine ani rozpracované soubory. Není šifrovaná a může obsahovat soukromý obsah; uložte ji na vhodné místo.</p>
        <p>Záloha se nejdříve uloží do místní datové složky aplikace. Odtud si ji můžete stáhnout jinam; aplikace je zatím automaticky nemaže. Obnovení vytvoří novou složku a nepřepíše běžící data.</p>
        {error && <p role="alert" className="error-message">{error}</p>}{pollError && <p role="alert" className="error-message">Stav záloh se nyní nedaří aktualizovat.</p>}{message && <p role="status">{message}</p>}
        <button type="button" className="primary-button" disabled={busy || loading || Boolean(data?.status?.running)} onClick={() => void create()}>Vytvořit zálohu</button>
        {data?.status?.running && <p role="status">Záloha se vytváří; při ukončení aplikace může být nutné ji spustit znovu.</p>}{!data?.status?.running && data?.status?.state === 'complete' && <p role="status">Poslední záloha byla vytvořena.</p>}{!data?.status?.running && data?.status?.state === 'failed' && <p role="alert" className="error-message">{data.status.error || 'Zálohu nelze vytvořit.'}</p>}
        <h3>Místní zálohy</h3>{loading && !data ? <p>Načítání…</p> : !data?.backups?.length ? <p>Zatím nejsou žádné zálohy.</p> : <><ul className="article-list">{data.backups.map(item => <li key={item.id}><strong>{new Date(item.modified * 1000).toLocaleString('cs-CZ')}</strong> · {bytes(item.size)} · {item.id.slice(0, 8)} <a href={`/api/v1/backups/${encodeURIComponent(item.id)}/download`} download>Stáhnout zálohu</a></li>)}</ul><p>Zobrazuje se nejvýše 200 posledních místních záloh.</p></>}
        <h3>Obnovit zálohu</h3><p>Vyberte soubor ZIP do 100 GiB. Databáze, skladby a obrazová média se zkontrolují; načítání i obnova mohou trvat. Rozpracované úlohy budou v obnovených datech označeny jako přerušené. Klíče a modely je třeba připravit zvlášť.</p>
        <form className="feed-form" onSubmit={event => void restore(event)}><label htmlFor="restore-file">Soubor zálohy NewsRS</label><input id="restore-file" type="file" accept=".zip,application/zip" disabled={busy} onChange={event => setFile(event.target.files?.[0] ?? null)} /><button type="submit" className="subtle-button enabled-button" disabled={busy || !file}>Obnovit do nové složky</button></form>
        {busy && <p role="status">Probíhá načítání nebo ověřování, vyčkejte…</p>}{restored && <div><p>Obnovená data: <code>{restored.directory}</code></p><p>Skladby: {restored.artifacts} · obrázky a videa: {restored.visual_assets} · přerušené hudební úlohy: {restored.music_jobs_interrupted} · přerušené textové požadavky: {restored.lyric_requests_interrupted}.</p></div>}
        {Boolean(data?.restores?.length) && <><h3>Obnovené složky</h3><ul>{data?.restores?.map(item => <li key={item.id}>{new Date(item.modified * 1000).toLocaleString('cs-CZ')} · <code>{item.directory}</code></li>)}</ul><p>Zobrazuje se nejvýše 200 posledních obnovených složek. Pro práci s obnovou spusťte aplikaci samostatně s vybranou datovou složkou; uložené plány RSS se mohou po spuštění začít obnovovat.</p></>}
        <p>Další provozní nastavení se připravuje.</p>
      </div></section>
  </>
}
