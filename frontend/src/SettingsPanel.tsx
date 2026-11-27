import { SongPresetPreferences, type useSongStudio } from './SongStudio'
import { CreationSets, type CreationSet, type PreparedSet, type TextStyleRequest } from './CreationSets'
import { MusicStyles } from './MusicStyles'
import { AgentBackupUploadsPanel } from './AgentBackupUploadsPanel'
import { parseRestoreResult, type RestoreResult } from './restoreResult'
import { SectionJump } from './SectionJump'
import { LoadingPlaceholder } from './LoadingPlaceholder'
import { AgentBackupCleanupPanel } from './AgentBackupCleanupPanel'
import { AgentWorkLinkCleanupPanel } from './AgentWorkLinkCleanupPanel'
import { AgentReviewPanel } from './AgentReviewPanel'
import { AgentPlaylistRulesPanel } from './AgentPlaylistRulesPanel'
import { AgentFeedUpdatesPanel } from './AgentFeedUpdatesPanel'
import { AgentFeedRulesPanel } from './AgentFeedRulesPanel'
import { AgentFeedDeletesPanel } from './AgentFeedDeletesPanel'
import { AgentVisualDeletesPanel } from './AgentVisualDeletesPanel'
import { AgentVst3ScanPanel } from './AgentVst3ScanPanel'
import { AgentVst3RenderPanel } from './AgentVst3RenderPanel'
import { AgentVst3PreviewPanel } from './AgentVst3PreviewPanel'
import { AgentVst3RecoveryPanel } from './AgentVst3RecoveryPanel'
import { AgentOpmlPanel } from './AgentOpmlPanel'
import { AgentFeedConflictsPanel } from './AgentFeedConflictsPanel'
import { AgentLocalControlPanel } from './AgentLocalControlPanel'
import { AgentLocalStartPanel } from './AgentLocalStartPanel'
import { AgentFeedRefreshPanel } from './AgentFeedRefreshPanel'
import { AgentPlaylistEntryPanel } from './AgentPlaylistEntryPanel'
import { AgentArticleReviewPanel } from './AgentArticleReviewPanel'
import { AgentLyricReviewPanel } from './AgentLyricReviewPanel'
import { AgentObsVideoReviewPanel } from './AgentObsVideoReviewPanel'
import { AgentStreamControlPanel } from './AgentStreamControlPanel'
import { AgentHlsControlPanel } from './AgentHlsControlPanel'
import { AgentVisualControlPanel } from './AgentVisualControlPanel'
import { AgentModelRemovalPanel } from './AgentModelRemovalPanel'
import { AgentSessionsPanel } from './AgentSessions'
import { AgentProviderChangesPanel } from './AgentProviderChangesPanel'
import { AgentModelSelectionPanel } from './AgentModelSelectionPanel'
import { AgentAceSettingsPanel } from './AgentAceSettingsPanel'
import { AgentDatasetSelectionPanel } from './AgentDatasetSelectionPanel'
import { AgentPluginRegistryPanel } from './AgentPluginRegistryPanel'
import { AgentMusicStartPanel } from './AgentMusicStartPanel'
import { AgentSceneControlPanel } from './AgentSceneControlPanel'
import { AgentObsVstPanel } from './AgentObsVstPanel'
import { AgentObsSceneCreatePanel } from './AgentObsSceneCreatePanel'
import { AgentSceneLibraryPanel } from './AgentSceneLibraryPanel'
import { AgentObsSyncPanel } from './AgentObsSyncPanel'
import { ActivityPanel, type ActivityDestination } from './ActivityPanel'
import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import type { ReviewTarget } from './agentReviewTargets'
import { reviewGroups } from './settingsReviewGroups'
import { Archive, Bot, History, KeyRound, Rss, SlidersHorizontal, Box, Play, Radio, BarChart3, FileText, Music2 } from 'lucide-react'
import { apiRequest } from './api'
import { ProviderCredentials } from './ProviderCredentials'
import { TextPlugins } from './TextPlugins'

type AccessEvent = { id: number; created_at: string; action: 'login_accepted' | 'login_rejected' | 'login_limited' | 'login_error' | 'logout'; session_ref: string | null }
type AccessPage = { events: AccessEvent[]; next_before: number | null }
const accessLabels: Record<AccessEvent['action'], string> = {
  login_accepted: 'Přihlášení přijato', login_rejected: 'Nesprávné heslo', login_error: 'Heslo nebylo možné ověřit',
  login_limited: 'Další pokusy byly dočasně omezeny', logout: 'Odhlášení'
}
function validAccessPage(value: unknown): value is AccessPage {
  if (!value || typeof value !== 'object') return false
  const page = value as AccessPage
  return Array.isArray(page.events) && page.events.length <= 30 &&
    (page.next_before === null || (Number.isSafeInteger(page.next_before) && page.next_before > 0)) &&
    page.events.every(event => !!event && Number.isSafeInteger(event.id) && event.id > 0 &&
      typeof event.created_at === 'string' && Number.isFinite(Date.parse(event.created_at)) &&
      Object.hasOwn(accessLabels, event.action) &&
      (event.action === 'login_accepted' || event.action === 'logout'
        ? typeof event.session_ref === 'string' && /^[a-f0-9]{32}$/.test(event.session_ref)
        : event.session_ref === null))
}

function AccessHistory() {
  const [open, setOpen] = useState(false)
  const [events, setEvents] = useState<AccessEvent[]>([])
  const [cursor, setCursor] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const request = useRef<AbortController | null>(null)
  const sequence = useRef(0)
  const load = useCallback(async (before: number | null) => {
    request.current?.abort()
    const controller = new AbortController(); request.current = controller
    const serial = ++sequence.current
    setLoading(true); setError('')
    if (before === null) { setEvents([]); setCursor(null) }
    try {
      const params = new URLSearchParams({limit:'30'})
      if (before !== null) params.set('before', String(before))
      const response = await apiRequest(`/api/v1/access-events?${params}`, {cache:'no-store', signal:AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])})
      const page: unknown = await response.json()
      if (!validAccessPage(page)) throw new Error('Odpověď serveru není platná.')
      if (!controller.signal.aborted && serial === sequence.current) {
        setEvents(previous => before === null ? page.events : [...previous, ...page.events])
        setCursor(page.next_before)
      }
    } catch (err) {
      if (!controller.signal.aborted && serial === sequence.current) setError(err instanceof DOMException && err.name === 'TimeoutError' ? 'Načtení historie přístupů trvalo příliš dlouho.' : err instanceof Error ? err.message : 'Historii přístupů nelze načíst.')
    } finally {
      if (!controller.signal.aborted && serial === sequence.current) { setLoading(false); request.current = null }
    }
  }, [])
  useEffect(() => {
    if (open) void load(null)
    return () => { sequence.current++; request.current?.abort(); request.current = null }
  }, [open, load])
  return <section className="panel articles-panel"><div className="panel-heading"><h2>Historie přístupu</h2><button type="button" className="subtle-button enabled-button" aria-expanded={open} onClick={() => setOpen(value => !value)}>{open ? 'Skrýt historii přístupu' : 'Zobrazit historii přístupu'}</button></div>
    {open && <div><p>Historie obsahuje jen přihlášení sdíleným heslem a odhlášení tohoto režimu. Neurčuje konkrétní osobu ani zařízení a neobsahuje všechny bezpečnostní události. Omezené pokusy se slučují a při chybě databáze mohou některé záznamy chybět. Čas a označení relace mohou být citlivé údaje; bez zapnutého přihlášení je historie dostupná stejně jako zbytek místní aplikace. Agent s oprávněním k historii přístupů ji může číst; označení relace není přihlašovací údaj.</p>
      <button type="button" className="subtle-button enabled-button" disabled={loading} onClick={() => void load(null)}>Obnovit historii přístupu</button>
      {loading && <p role="status">Načítám historii přístupů…</p>}{error && <p role="alert" className="error-message">{error}</p>}
      {!loading && !error && !events.length ? <p>Zatím nejsou zaznamenány žádné přístupy.</p> : <ol className="article-list">{events.map(event => <li key={event.id}><strong>{accessLabels[event.action]}</strong> · <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString('cs-CZ')}</time>{event.session_ref && <> · relace {event.session_ref.slice(0,8)}</>}</li>)}</ol>}
      {cursor !== null && <button type="button" className="subtle-button enabled-button" disabled={loading} onClick={() => void load(cursor)}>Načíst starší přístupy</button>}</div>}</section>
}

type ActiveSession = { id: string; current: boolean; age_seconds: number; idle_seconds: number }
function SessionList() {
  const [sessions, setSessions] = useState<ActiveSession[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [confirm, setConfirm] = useState<string | null>(null)
  const inFlight = useRef(false)
  async function load() {
    if (inFlight.current) return
    inFlight.current = true; setBusy(true); setError(''); setNotice(''); setConfirm(null)
    try {
      const response = await apiRequest('/auth/sessions', { cache:'no-store', signal:AbortSignal.timeout(10000) })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('sessions' in value) || !Array.isArray(value.sessions) || value.sessions.length > 20 ||
          !value.sessions.every((s: ActiveSession) => s && /^[a-f0-9]{32}$/.test(s.id) && typeof s.current === 'boolean' &&
            Number.isSafeInteger(s.age_seconds) && s.age_seconds >= 0 && Number.isSafeInteger(s.idle_seconds) && s.idle_seconds >= 0) ||
          value.sessions.filter((s: ActiveSession) => s.current).length !== 1) throw new Error('Seznam nelze ověřit.')
      setSessions(value.sessions)
    } catch { setSessions(null); setError('Aktivní přihlášení nelze načíst. Zkuste to znovu.') }
    finally { inFlight.current = false; setBusy(false) }
  }
  async function revoke(id: string) {
    if (inFlight.current || confirm !== id) return
    inFlight.current = true; setBusy(true); setError(''); setNotice(''); setConfirm(null)
    try {
      const response = await fetch('/auth/sessions/revoke', {method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({id}), signal:AbortSignal.timeout(10000)})
      const result: unknown = await response.json()
      if (!result || typeof result !== 'object' || !('revoked' in result) || result.revoked !== true ||
          !('recorded' in result) || typeof result.recorded !== 'boolean') throw new Error('Unknown result')
      setSessions(null)
      if (response.ok && result.recorded) setNotice('Přihlášení bylo ukončeno. Seznam načtěte znovu.')
      else if (response.status === 503 && !result.recorded) setError('Přihlášení bylo ukončeno, ale záznam se nepodařilo uložit. Načtěte seznam znovu.')
      else throw new Error('Unknown result')
    } catch { setSessions(null); setError('Ukončení nelze potvrdit. Před dalším pokusem načtěte seznam znovu.') }
    finally { inFlight.current = false; setBusy(false) }
  }
  return <div><h3>Aktivní přihlášení</h3><p>Seznam platí pouze pro tuto běžící instanci. Označení relace neprokazuje osobu ani zařízení; časy jsou orientační. Údaj o činnosti závisí na hlášení prohlížeče a nelze jím prokázat přítomnost člověka. Již zahájené operace mohou doběhnout.</p>
    <button type="button" disabled={busy} onClick={() => void load()}>Načíst aktivní přihlášení</button>
    {error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}
    {sessions && <ul>{sessions.map(session => <li key={session.id}>Relace {session.id.slice(0,12)} · {session.current ? 'toto přihlášení' : `přihlášeno přibližně ${Math.floor(session.age_seconds / 60)} min · poslední hlášená činnost před ${Math.floor(session.idle_seconds / 60)} min`}
      {!session.current && (confirm === session.id ? <> <button type="button" disabled={busy} onClick={() => void revoke(session.id)}>Potvrdit ukončení relace {session.id.slice(0,12)}</button> <button type="button" disabled={busy} onClick={() => setConfirm(null)}>Zrušit</button></> : <> <button type="button" disabled={busy} onClick={() => setConfirm(session.id)}>Ukončit relaci {session.id.slice(0,12)}</button></>)}</li>)}</ul>}
  </div>
}

function LocalSession() {
  const [status, setStatus] = useState<'loading' | 'enabled' | 'disabled' | 'error'>('loading')
  const [statusRevision, setStatusRevision] = useState(0)
  const [busy, setBusy] = useState(false)
  const [signedOut, setSignedOut] = useState(false)
  const [error, setError] = useState('')
  const [confirmAll, setConfirmAll] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    setStatus('loading')
    fetch('/auth/status', { cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]) })
      .then(response => { if (!response.ok) throw new Error('unavailable'); return response.json() })
      .then((value: unknown) => {
        if (!value || typeof value !== 'object' || !('enabled' in value) || typeof value.enabled !== 'boolean') throw new Error('invalid')
        if (!controller.signal.aborted) setStatus(value.enabled ? 'enabled' : 'disabled')
      })
      .catch(() => { if (!controller.signal.aborted) setStatus('error') })
    return () => controller.abort()
  }, [statusRevision])
  async function logout(all = false) {
    if (busy) return
    setBusy(true); setError('')
    try {
      const response = await fetch(all ? '/auth/logout-all' : '/auth/logout', { method:'POST', signal:AbortSignal.timeout(10000) })
      const result: unknown = await response.json().catch(() => null)
      if (response.status === 503 && result && typeof result === 'object' && 'logged_out' in result && result.logged_out === true && 'recorded' in result && result.recorded === false) {
        setSignedOut(true)
        setError(all ? 'Přihlášení byla ukončena, ale některé záznamy se nepodařilo uložit.' : 'Byli jste odhlášeni, ale záznam odhlášení se nepodařilo uložit.')
        setBusy(false)
        return
      }
      if (!response.ok || !result || typeof result !== 'object' || !('logged_out' in result) || result.logged_out !== true || !('recorded' in result) || result.recorded !== true) throw new Error('Odhlášení není potvrzeno.')
      window.location.assign('/auth/login')
    } catch {
      setError('Odhlášení se nepodařilo potvrdit. Zkontrolujte spojení a případně se přihlaste znovu.')
      setBusy(false)
    }
  }
  if (status === 'loading') return <section className="panel articles-panel"><h2>Přihlášení</h2><p role="status">Ověřuji stav přihlášení…</p></section>
  if (status === 'error') return <section className="panel articles-panel"><h2>Přihlášení</h2><p role="alert" className="error-message">Stav přihlášení nelze ověřit.</p><button type="button" onClick={() => setStatusRevision(value => value + 1)}>Znovu ověřit přihlášení</button></section>
  return status === 'enabled' ? <section className="panel articles-panel"><div className="panel-heading"><h2>Přihlášení</h2></div>
    <p>Přístup k této instanci je chráněn heslem. Po 30 minutách bez hlášené činnosti nebo nejpozději po 12 hodinách relace vyprší. Automatické kontroly ji neprodlužují; vypršení může zastavit další načítání a přehrávání v této kartě. Po odhlášení bude nutné přihlásit se znovu.</p>
    {signedOut ? <p><a href="/auth/login">Přejít k přihlášení</a></p> : <><SessionList /><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void logout()}>Odhlásit se</button>{' '}
      {confirmAll ? <><p>Ukončí se všechna současná přihlášení včetně tohoto. Heslo zůstane platné a lze se jím přihlásit znovu. Již spuštěné operace se mohou dokončit.</p><button type="button" disabled={busy} onClick={() => void logout(true)}>Potvrdit odhlášení všech</button>{' '}<button type="button" disabled={busy} onClick={() => setConfirmAll(false)}>Zrušit</button></> : <button type="button" disabled={busy} onClick={() => setConfirmAll(true)}>Odhlásit všechna přihlášení</button>}</>}
    {error && <p role="alert" className="error-message">{error}</p>}</section> : null
}

type Backup = { id: string; size: number; modified: number }
type BackupList = { backups: Backup[]; backup_offset: number; next_backup_offset: number | null; restores: { id: string; directory: string; modified: number }[]; restore_offset: number; next_restore_offset: number | null; status: { state: string; backup_id: string | null; error: string | null; running: boolean }; verification: { state: string; backup_id: string | null; error: string | null; running: boolean }; restore_available: boolean; verification_available: boolean; verification_cleanup_available: boolean; selection_available: boolean }
type DatasetState = { supported: boolean; active: string | null; next: string | null; revision: string | null; active_directory: string | null }

type Leftover = { name: string; state: 'ready' | 'manual'; token: string | null; revision: string | null; bytes: number | null }
function BackupVerificationLeftovers({ disabled }: { disabled: boolean }) {
  const [items,setItems]=useState<Leftover[]|null>(null),[offset,setOffset]=useState(0),[next,setNext]=useState<number|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState('')
  async function check(page=0) {
    if(busy)return
    setBusy(true);setError('');setMessage('');setItems(null)
    try {
      const response=await apiRequest(`/api/v1/backups/verification/leftovers?offset=${page}`,{cache:'no-store'});const value:unknown=await response.json()
      if(!value||typeof value!=='object'||!('items' in value)||!Array.isArray(value.items)||value.items.length>20||!('offset' in value)||value.offset!==page||!('next_offset' in value)||!(value.next_offset===null||value.next_offset===page+20)||!value.items.every((item:unknown)=>{
        if(!item||typeof item!=='object')return false
        const row=item as Record<string,unknown>
        return typeof row.name==='string'&&/^\.newsrs-verify-[a-z0-9_]{8}$/.test(row.name)&&((row.state==='manual'&&row.token===null&&row.revision===null&&row.bytes===null)||(row.state==='ready'&&typeof row.token==='string'&&/^[a-f0-9]{32}$/.test(row.token)&&typeof row.revision==='string'&&/^[a-f0-9]{64}$/.test(row.revision)&&Number.isSafeInteger(row.bytes)&&Number(row.bytes)>=0))
      }))throw new Error('Přehled dočasných složek není platný.')
      setItems(value.items);setOffset(page);setNext(value.next_offset as number|null)
    } catch(err) { setError(err instanceof TypeError?'Backend není dostupný.':err instanceof Error?err.message:'Dočasné složky nelze zkontrolovat.') }
    finally {setBusy(false)}
  }
  async function remove(item: Leftover) {
    if(busy||item.state!=='ready'||!item.token||!item.revision||!window.confirm('Odstranit tuto dočasnou kopii po kontrole zálohy? Samotná záloha zůstane zachována.'))return
    setBusy(true);setError('');setMessage('');setItems(null)
    try {
      const response=await apiRequest('/api/v1/backups/verification/leftovers/remove',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:item.name,token:item.token,revision:item.revision,confirmed:true})})
      const value:unknown=await response.json()
      if(!value||typeof value!=='object'||!('removed' in value)||value.removed!==true)throw new Error('Odstranění nebylo potvrzeno.')
      setMessage('Dočasná kopie byla odstraněna. Zkontrolujte seznam znovu.')
    } catch(err) {setError(`${err instanceof TypeError?'Spojení se přerušilo.':err instanceof Error?err.message:'Dočasnou kopii nelze odstranit.'} Část obsahu už mohla být odstraněna; před opakováním zkontrolujte seznam.`)}
    finally {setBusy(false)}
  }
  return <div><h3>Dočasné kopie po přerušení kontroly</h3><p>Po pádu mohou ve složce záloh zůstat rozbalená soukromá data. Aplikace nabízí odstranění pouze u označených a ověřených dočasných kopií; nejasné složky je nutné prověřit ručně. Ve správci souborů může být nutné zapnout zobrazení skrytých složek. Během kontroly zálohy nelze seznam ani úklid spustit.</p>
    <button type="button" disabled={disabled||busy} onClick={()=>void check()}>Zkontrolovat dočasné kopie</button>
    {busy&&<p role="status">Kontroluji dočasné kopie…</p>}{error&&<p role="alert" className="error-message">{error}</p>}{message&&<p role="status">{message}</p>}
    {items&&(items.length?<ul className="article-list">{items.map(item=><li key={item.name}><strong>{item.name}</strong> · {item.state==='ready'?<>{bytes(item.bytes ?? 0)} <button type="button" disabled={disabled||busy} onClick={()=>void remove(item)}>Odstranit dočasnou kopii</button></>:'Nelze bezpečně určit původ nebo obsah; zkontrolujte ručně ve složce záloh.'}</li>)}</ul>:<p>Žádné možné dočasné kopie nebyly nalezeny.</p>)}
    {items&&<div className="article-pagination"><button type="button" disabled={disabled||busy||offset===0} onClick={()=>void check(Math.max(0,offset-20))}>Předchozí složky</button><span>Strana {Math.floor(offset/20)+1}</span><button type="button" disabled={disabled||busy||next===null} onClick={()=>{if(next!==null)void check(next)}}>Další složky</button></div>}
  </div>
}

function validDatasetState(value: unknown): value is DatasetState {
  if (!value || typeof value !== 'object') return false
  const state = value as DatasetState
  return typeof state.supported === 'boolean' && (state.active === null || typeof state.active === 'string') &&
    (state.next === null || typeof state.next === 'string') && (state.revision === null || typeof state.revision === 'string') &&
    (state.active_directory === null || typeof state.active_directory === 'string') &&
    (!state.supported || (state.active !== null && state.next !== null && !!state.active_directory))
}

function datasetName(relative: string | null) {
  return relative ? `Obnovená složka ${relative.split('/').at(-1)?.slice(0, 8)}` : 'Původní data'
}

function DatasetSelection({ restores, disabled, pagingDisabled, pageCurrent, restoreOffset, nextOffset, onPage }: { restores: BackupList['restores']; disabled: boolean; pagingDisabled: boolean; pageCurrent: boolean; restoreOffset: number; nextOffset: number | null; onPage: (offset: number) => void }) {
  const [state, setState] = useState<DatasetState | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const sequence = useRef(0)
  const active = useRef(false)

  const load = useCallback(async (signal?: AbortSignal) => {
    const request = ++sequence.current; setLoading(true)
    try {
      const response = await apiRequest('/api/v1/backups/selection', { signal, cache: 'no-store' })
      const value: unknown = await response.json()
      if (!validDatasetState(value)) throw new Error('Stav výběru není platný.')
      if (!signal?.aborted && request === sequence.current) { setState(value); setError('') }
    } catch (err) {
      if (!signal?.aborted && request === sequence.current) { setState(null); setError(err instanceof TypeError ? 'Spojení se nezdařilo.' : err instanceof Error ? err.message : 'Stav výběru nelze načíst.') }
    } finally { if (!signal?.aborted && request === sequence.current) setLoading(false) }
  }, [])
  useEffect(() => { const controller = new AbortController(); void load(controller.signal); return () => controller.abort() }, [load])

  async function choose(target: string) {
    if (!state?.supported || active.current || disabled) return
    if (!window.confirm('Změna se projeví až po ukončení NewsRS, hudebních procesů a dalším spuštění. Současná data zůstanou zachována, ale pozdější změny se do vybrané kopie nepřenesou. Pokračovat?')) return
    active.current = true; sequence.current++; setBusy(true); setError(''); setNotice('')
    try {
      const response = await apiRequest('/api/v1/backups/selection', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target, expected_revision: state.revision }) })
      const value: unknown = await response.json()
      if (!validDatasetState(value)) throw new Error('Odpověď není platná.')
      setState(value); setNotice(value.active === value.next ? 'Další spuštění použije současná data.' : 'Výběr je připraven pro další spuštění.')
    } catch (err) {
      setState(null)
      setError(`${err instanceof TypeError ? 'Spojení se přerušilo.' : err instanceof Error ? err.message : 'Výběr nelze potvrdit.'} Změna mohla být uložena; před dalším pokusem obnovte stav.`)
    } finally { active.current = false; setBusy(false) }
  }

  return <div>
    <h3>Obnovené složky</h3>
    {!pageCurrent ? <p role="status">Načítání obnovených složek…</p> : restores.length ? <ul>{restores.map(item => <li key={item.id}>{new Date(item.modified * 1000).toLocaleString('cs-CZ')} · <code className="dataset-path">{item.directory}</code>{state?.supported && <>{' '}<button type="button" className="subtle-button enabled-button" aria-label={`Použít obnovená data ${new Date(item.modified * 1000).toLocaleString('cs-CZ')} (${item.id.slice(0, 8)}) při dalším spuštění`} disabled={disabled || busy || loading} onClick={() => void choose(item.id)}>Použít při dalším spuštění</button></>}</li>)}</ul> : <p>Zatím nejsou žádné obnovené složky.</p>}
    <div className="article-pagination"><button type="button" aria-disabled={pagingDisabled || busy || !pageCurrent || restoreOffset === 0} onClick={() => { if (!pagingDisabled && !busy && pageCurrent && restoreOffset > 0) onPage(Math.max(0, restoreOffset - 200)) }}>Novější obnovené složky</button> <span>Strana {Math.floor(restoreOffset / 200) + 1}</span> <button type="button" aria-disabled={pagingDisabled || busy || !pageCurrent || nextOffset === null} onClick={() => { if (!pagingDisabled && !busy && pageCurrent && nextOffset !== null) onPage(nextOffset) }}>Starší obnovené složky</button></div>
    <p>Po spuštění obnovených dat se mohou znovu načítat uložené RSS zdroje. Externí hudební dohled je třeba znovu spustit pro právě používanou datovou složku.</p>
    {loading && <p role="status">Načítání výběru dat…</p>}
    {error && <><p role="alert" className="error-message">{error}</p><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => void load()}>Obnovit stav výběru</button></>}
    {state && !state.supported && <p>Výběr dat pro další spuštění není v tomto způsobu spuštění dostupný. Obnovenou složku lze spustit samostatně.</p>}
    {state?.supported && <><p>Právě používaná data: <strong>{datasetName(state.active)}</strong>.</p>
      <p>Složka právě používaných dat: <code className="dataset-path">{state.active_directory}</code>. Hudební proces pro Flatpak se při spuštěné aplikaci pokusí použít stejnou složku; pokud ji neověří, po změně dat ji vyberte ručně.</p>
      {state.active !== state.next && <p role="status">Při dalším spuštění: <strong>{datasetName(state.next)}</strong>. Nejprve ukončete NewsRS a hudební procesy.</p>}
      {state.active !== state.next && <button type="button" className="subtle-button enabled-button" disabled={disabled || busy || loading} onClick={() => void choose('current')}>Zrušit připravenou změnu</button>}
      {state.active !== '' && <button type="button" className="subtle-button enabled-button" disabled={disabled || busy || loading} onClick={() => void choose('original')}>Při dalším spuštění použít původní data</button>}
    </>}
    {notice && <p role="status">{notice}</p>}
  </div>
}
const maxUpload = 100 * 1024 ** 3
function bytes(size: number) { return size >= 1024 ** 3 ? `${(size / 1024 ** 3).toLocaleString('cs-CZ', { maximumFractionDigits: 2 })} GiB` : `${(size / 1024 ** 2).toLocaleString('cs-CZ', { maximumFractionDigits: 2 })} MiB` }

function ReviewGroup({title,description,forceOpen,children}:{title:string;description:string;forceOpen:boolean;children:ReactNode}) {
 const [open,setOpen]=useState(forceOpen),[visited,setVisited]=useState(forceOpen)
 useEffect(()=>{if(forceOpen){setVisited(true);setOpen(true)}},[forceOpen])
 return <details className="agent-review-group" open={open} onToggle={event=>{const value=event.currentTarget.open;setOpen(value);if(value)setVisited(true);else event.currentTarget.querySelectorAll('audio').forEach(audio => audio.pause())}}>
  <summary><span>{title}</span><span className="agent-review-group-description">{description}</span></summary>{(visited||forceOpen)&&<div className="agent-review-group-content">{children}</div>}
 </details>
}

type SettingsDestination = 'sources' | 'music' | 'models' | 'playlist' | 'stream' | 'statistics' | 'prompts'
type SettingsArea = 'presets' | 'feeds' | 'production' | 'playback' | 'stream' | 'access' | 'agents' | 'backups' | 'history'
type PresetView = 'sets' | 'styles'
export function SettingsPanel({ studio, presetRequest, openStyleCatalog, textStyleRequest, onReturnToTextStyle, onTextStyleSaved, openSection, onPrepareSet, reviewTargetOnOpen=null,onOpenActivity }:{
  studio: ReturnType<typeof useSongStudio>; presetRequest: number; openStyleCatalog: boolean; textStyleRequest: TextStyleRequest | null; onReturnToTextStyle: () => void; onTextStyleSaved: (saved: CreationSet) => void; openSection: (page:SettingsDestination,id?:string)=>void;
  onPrepareSet: (value:PreparedSet)=>void;
  reviewTargetOnOpen?:ReviewTarget|null; onOpenActivity?: (page: ActivityDestination, articleId?: string) => void
}) {
  const [area, setArea] = useState<SettingsArea>(reviewTargetOnOpen ? 'agents' : 'presets')
  const [presetView, setPresetView] = useState<PresetView>('sets')
  const [styleEditorVisited, setStyleEditorVisited] = useState(false)
  const [styleCatalogVersion, setStyleCatalogVersion] = useState(0)
  useEffect(() => { if (presetRequest) { setArea('presets'); setPresetView(openStyleCatalog ? 'styles' : 'sets'); if (openStyleCatalog) setStyleEditorVisited(true); studio.refreshPresets() } }, [presetRequest, openStyleCatalog, studio.refreshPresets])
  function showPresetView(view: PresetView) {
    setPresetView(view)
    if (view === 'styles') setStyleEditorVisited(true)
  }
  const pinnedIds = studio.preferences.pinned.filter(id => studio.presets.some(set => set.set_id === id))
  function togglePin(id: string) {
    studio.setPreferences(current => {
      const active = current.pinned.filter(pin => studio.presets.some(set => set.set_id === pin))
      return { ...current, pinned: active.includes(id) ? active.filter(pin => pin !== id) : [...active, id].slice(0, 3) }
    })
  }
  const settingsContent = useRef<HTMLDivElement>(null)
  const lastFocusedTarget = useRef<ReviewTarget | null>(null)
  useEffect(() => { if (reviewTargetOnOpen) setArea('agents') }, [reviewTargetOnOpen])
  useEffect(() => { settingsContent.current?.querySelectorAll<HTMLAudioElement>('[hidden] audio').forEach(audio => audio.pause()) }, [area])
  useEffect(() => {
    if (!reviewTargetOnOpen) {
      lastFocusedTarget.current = null
      return
    }
    if (lastFocusedTarget.current === reviewTargetOnOpen || area !== 'agents' || !settingsContent.current) return
    const root = settingsContent.current
    let done = false
    const focusTarget = () => {
      const target = document.getElementById(reviewTargetOnOpen)
      if (done || !target || !root.contains(target) || !target.getClientRects().length) return
      done = true
      lastFocusedTarget.current = reviewTargetOnOpen
      observer.disconnect()
      target.tabIndex = -1
      target.focus({ preventScroll: true })
      target.scrollIntoView({ block: 'start' })
    }
    const observer = new MutationObserver(focusTarget)
    observer.observe(root, { childList: true, subtree: true, attributes: true, attributeFilter: ['open', 'hidden'] })
    const frame = requestAnimationFrame(focusTarget)
    return () => { done = true; observer.disconnect(); cancelAnimationFrame(frame) }
  }, [area, reviewTargetOnOpen])
  const [data, setData] = useState<BackupList | null>(null)
  const [backupOffset, setBackupOffset] = useState(0)
  const [restoreOffset, setRestoreOffset] = useState(0)
  const [unsupported, setUnsupported] = useState(false)
  const [file, setFile] = useState<File | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [pollError, setPollError] = useState(false)
  const backupCheckedAt = useRef<number | null>(null)
  const [restoreNeedsReview, setRestoreNeedsReview] = useState(() => {
    try { return sessionStorage.getItem('newsrs-restore-needs-review') === '1' } catch { return false }
  })
  const [restoreReviewReady, setRestoreReviewReady] = useState(false)
  const restoreNeedsReviewRef = useRef(restoreNeedsReview)
  const rememberRestoreReview = useCallback((value: boolean) => {
    restoreNeedsReviewRef.current = value
    setRestoreNeedsReview(value)
    try {
      if (value) sessionStorage.setItem('newsrs-restore-needs-review', '1')
      else sessionStorage.removeItem('newsrs-restore-needs-review')
    } catch { /* Pokud není úložiště dostupné, ochrana zůstává v paměti stránky. */ }
  }, [])
  const backupBlocked = pollError || restoreNeedsReview
  const [message, setMessage] = useState('')
  const [restored, setRestored] = useState<RestoreResult | null>(null)
  const [restoreCandidate, setRestoreCandidate] = useState<string | null>(null)
  const restoreDialog = useRef<HTMLDialogElement>(null)
  const restoreClosing = useRef(false)
  const restoreCloseTimer = useRef<number | null>(null)
  const [isRestoreClosing, setRestoreClosing] = useState(false)
  useEffect(() => () => { if (restoreCloseTimer.current !== null) window.clearTimeout(restoreCloseTimer.current) }, [])
  const backupRefreshButton = useRef<HTMLButtonElement>(null)
  const restoreCancelButton = useRef<HTMLButtonElement>(null)
  const restoreTrigger = useRef<HTMLButtonElement | null>(null)
  const sequence = useRef(0)
  const active = useRef(false)
  const load = useCallback(async (signal?: AbortSignal, quiet = false) => {
    const request = ++sequence.current
    if (!quiet) setLoading(true)
    try {
      const requestSignal = signal ? AbortSignal.any([signal, AbortSignal.timeout(8000)]) : AbortSignal.timeout(8000)
      const response = await fetch(backupOffset || restoreOffset ? `/api/v1/backups?offset=${backupOffset}&restore_offset=${restoreOffset}` : '/api/v1/backups',  { signal: requestSignal, cache: 'no-store' })
      if (!response.ok) {
        const body: unknown = await response.json().catch(() => null)
        const detail = body && typeof body === 'object' && 'detail' in body ? body.detail : null
        if (response.status === 501 && detail && typeof detail === 'object' && 'code' in detail && detail.code === 'backups_unsupported') {
          if (!signal?.aborted && request === sequence.current) { setData(null); setUnsupported(true); setError(''); setPollError(false) }
          return
        }
        throw new Error(typeof detail === 'string' ? detail : 'Zálohy nelze načíst.')
      }
      const result: unknown = await response.json()
      if (!result || typeof result !== 'object' || !('backups' in result) || !Array.isArray(result.backups) || !('restores' in result) || !Array.isArray(result.restores) || !('status' in result) || !('verification' in result) || !result.verification || typeof result.verification!=='object' || !('state' in result.verification) || !['idle','running','complete','failed'].includes(String(result.verification.state)) || !('running' in result.verification) || typeof result.verification.running!=='boolean' || !('backup_id' in result.verification) || !(result.verification.backup_id===null || typeof result.verification.backup_id==='string') || !('error' in result.verification) || !(result.verification.error===null || typeof result.verification.error==='string')) throw new Error('Odpověď serveru není platná.')
      if (!('backup_offset' in result) || result.backup_offset !== backupOffset || !('next_backup_offset' in result) || !(result.next_backup_offset === null || result.next_backup_offset === backupOffset + 200) || result.backups.length > 200) throw new Error('Stránkování záloh není platné.')
      if (!('restore_offset' in result) || result.restore_offset !== restoreOffset || !('next_restore_offset' in result) || !(result.next_restore_offset === null || result.next_restore_offset === restoreOffset + 200) || result.restores.length > 200) throw new Error('Stránkování obnovených složek není platné.')
      if (!signal?.aborted && request === sequence.current) { setData(current => JSON.stringify(current) === JSON.stringify(result) ? current : result as BackupList); backupCheckedAt.current = Date.now(); setPollError(false); if (!quiet) { if (restoreNeedsReviewRef.current) setRestoreReviewReady(true); else setError('') } }
    } catch (err) {
      if (!signal?.aborted && request === sequence.current) {
        setPollError(true)
        if (!quiet) setError(err instanceof DOMException && err.name === 'TimeoutError' ? 'Načítání záloh trvalo příliš dlouho.' : err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Zálohy nelze načíst.')
      }
    } finally { if (!signal?.aborted && request === sequence.current) setLoading(false) }
  }, [backupOffset, restoreOffset])
  useEffect(() => {
    if (unsupported) return
    const controller = new AbortController()
    let timer: number | undefined
    let polling = false
    async function poll(quiet = false) {
      if (polling) return
      polling = true
      if (!document.hidden && !active.current) await load(controller.signal, quiet)
      polling = false
      if (!controller.signal.aborted) timer = window.setTimeout(() => void poll(true), 3000)
    }
    const onVisible = () => { if (!document.hidden && !polling) { window.clearTimeout(timer); void poll(true) } }
    document.addEventListener('visibilitychange', onVisible)
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer); document.removeEventListener('visibilitychange', onVisible) }
  }, [load, unsupported])
  async function create() {
    if (active.current || backupBlocked) return
    active.current = true; sequence.current++; setBusy(true); setError(''); setMessage('')
    try { await apiRequest('/api/v1/backups', { method: 'POST', signal: AbortSignal.timeout(10000) }); setMessage('Požadavek na vytvoření zálohy byl přijat.'); await load(undefined, true) }
    catch (err) { setPollError(true); setError(err instanceof TypeError || (err instanceof DOMException && err.name === 'TimeoutError') ? 'Výsledek požadavku není známý; před opakováním obnovte seznam.' : err instanceof Error ? err.message : 'Zálohu nelze vytvořit.') }
    finally { active.current = false; setBusy(false) }
  }
  async function restore(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file || active.current || backupBlocked) return
    if (file.size > maxUpload) { setError('Pro obnovu v rozhraní zvolte soubor do 100 GiB.'); return }
    active.current = true; rememberRestoreReview(true); setRestoreReviewReady(false); sequence.current++; setBusy(true); setError(''); setMessage('Probíhá nahrávání a obnova zálohy do nové složky…'); setRestored(null)
    try {
      const response = await apiRequest('/api/v1/backups/restore', { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: file })
      const result = parseRestoreResult(await response.json())
      rememberRestoreReview(false); setRestored(result); setMessage('Obnova do nové složky je dokončena.'); await load(undefined, true)
    } catch (err) { setRestoreReviewReady(false); setMessage(''); setPollError(true); setError(`${err instanceof TypeError ? 'Spojení se přerušilo.' : err instanceof Error ? err.message : 'Zálohu nelze obnovit.'} Výsledek může být nejistý; před opakováním zkontrolujte obnovené složky.`) }
    finally { active.current = false; setBusy(false) }
  }
  async function verify(id: string) {
    if (active.current || backupBlocked) return
    active.current=true;sequence.current++;setBusy(true);setError('');setMessage('')
    try { await apiRequest(`/api/v1/backups/${encodeURIComponent(id)}/verify`,{method:'POST',signal:AbortSignal.timeout(10000)});await load(undefined,true) }
    catch (err) { setPollError(true);setError(err instanceof TypeError || (err instanceof DOMException && err.name === 'TimeoutError') ? 'Spojení se přerušilo nebo vypršel čas; kontrola mohla začít. Obnovte seznam.' : err instanceof Error ? err.message : 'Kontrolu zálohy nelze spustit.') }
    finally {active.current=false;setBusy(false)}
  }
  async function restoreLocal(id: string) {
    if (active.current || backupBlocked) return
    active.current = true; rememberRestoreReview(true); setRestoreReviewReady(false); sequence.current++; setBusy(true); setError(''); setMessage('Probíhá obnova místní zálohy do nové složky…'); setRestored(null)
    try {
      const response = await apiRequest(`/api/v1/backups/${encodeURIComponent(id)}/restore-local`, { method: 'POST' })
      const result = parseRestoreResult(await response.json())
      rememberRestoreReview(false); setRestored(result); setMessage('Obnova do nové složky je dokončena.'); await load(undefined, true)
    } catch (err) {
      setRestoreReviewReady(false)
      setMessage(''); setPollError(true); setError(`${err instanceof TypeError ? 'Spojení se přerušilo.' : err instanceof Error ? err.message : 'Zálohu nelze obnovit.'} Výsledek může být nejistý; před opakováním zkontrolujte obnovené složky.`)
    } finally { active.current = false; setBusy(false) }
  }
  function closeRestoreConfirmation() {
    if (restoreCloseTimer.current !== null) { window.clearTimeout(restoreCloseTimer.current); restoreCloseTimer.current = null }
    restoreDialog.current?.close()
    restoreClosing.current = false
    setRestoreClosing(false)
    setRestoreCandidate(null)
    if (restoreTrigger.current?.isConnected) restoreTrigger.current.focus()
    restoreTrigger.current = null
  }
  function cancelRestoreConfirmation() {
    if (restoreClosing.current) return
    restoreClosing.current = true
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { closeRestoreConfirmation(); return }
    setRestoreClosing(true)
    restoreCloseTimer.current = window.setTimeout(closeRestoreConfirmation, 220)
  }
  return <>
    <div className="text-page-heading"><div className="page-heading"><h1>Nastavení</h1>
      {textStyleRequest && <button type="button" className="song-link" onClick={onReturnToTextStyle}>← Zpět k návrhu textu</button>}
    </div></div>
    <div className="settings-workspace">
    <nav className="settings-areas panel" aria-label="Oblasti nastavení">
      {([
        ['presets', 'Předvolby', SlidersHorizontal], ['feeds', 'Zdroje zpráv', Rss], ['production', 'Tvorba a modely', Box],
        ['playback', 'Přehrávání', Play], ['stream', 'Vysílání a zvuk', Radio], ['access', 'Přístup a služby', KeyRound],
        ['agents', 'Agenti', Bot], ['backups', 'Zálohy a obnova', Archive], ['history', 'Diagnostika', History],
      ] as const).map(([key, label, Icon]) => <button type="button" key={key} aria-pressed={area === key} onClick={() => setArea(key)}><Icon size={19}/>{label}</button>)}
    </nav>
    <div ref={settingsContent} className="settings-content">
      <div hidden={area !== 'presets'}>
        <nav className="workspace-tabs preset-workspace-tabs" aria-label="Předvolby a styly">
          {([['sets','Předvolby'], ['styles','Hudební styly']] as const).map(([view,label]) =>
            <button type="button" key={view} aria-current={presetView === view ? 'page' : undefined} onClick={() => showPresetView(view)}>{label}</button>)}
        </nav>
        <div hidden={presetView !== 'sets'}>
          <CreationSets textStyleRequest={area === 'presets' && presetView === 'sets' ? textStyleRequest : null} onUse={onPrepareSet} onChanged={saved => {
            studio.refreshPresets()
            if (saved && saved.set_id === textStyleRequest?.setId) onTextStyleSaved(saved)
          }} onDeleted={id => {
            studio.setPreferences(current => ({ ...current, pinned: current.pinned.filter(pin => pin !== id), preferred: current.preferred === id ? '' : current.preferred }))
            studio.refreshPresets()
          }} styleCatalogVersion={styleCatalogVersion} pinnedIds={pinnedIds} onTogglePin={togglePin} />
          <SongPresetPreferences studio={studio} />
          <button type="button" className="song-link" onClick={() => openSection('prompts','prompt-search-title')}>Otevřít knihovnu promptů</button>
        </div>
        <div hidden={presetView !== 'styles'}>
          {styleEditorVisited && <MusicStyles idSuffix="-settings" onChanged={() => setStyleCatalogVersion(version => version + 1)} />}
        </div>
      </div>
      {area === 'feeds' && <section className="panel settings-links"><h2>Zdroje zpráv</h2><button type="button" onClick={() => openSection('sources')}><Rss size={18}/> Spravovat RSS zdroje a pravidla výběru</button></section>}
      {area === 'production' && <section className="panel settings-links"><h2>Tvorba a modely</h2><button type="button" onClick={() => openSection('models')}><Box size={18}/> Modely a místní engine</button><button type="button" onClick={() => openSection('prompts','prompt-search-title')}><FileText size={18}/> Textové prompty</button><button type="button" onClick={() => openSection('music')}><Music2 size={18}/> Generování a hudební styly</button></section>}
      {area === 'playback' && <section className="panel settings-links"><h2>Přehrávání</h2><button type="button" onClick={() => openSection('playlist','playlist-rules-title')}><Play size={18}/> Pravidla přehrávání</button></section>}
      {area === 'stream' && <section className="panel settings-links"><h2>Vysílání a zvuk</h2><button type="button" onClick={() => openSection('stream','stream-area-scenes')}><Radio size={18}/> Otevřít scény a zvuk</button><button type="button" onClick={() => openSection('stream','stream-area-profiles')}>Profily kvality</button></section>}
      {area === 'history' && <section className="panel settings-links"><h2>Diagnostika</h2><button type="button" onClick={() => openSection('statistics')}><BarChart3 size={18}/> Statistiky</button></section>}
    <div hidden={area !== 'agents'} data-section-scope role="region" aria-labelledby="settings-agent-groups"><h2 id="settings-agent-groups">Agentní žádosti a pravidla</h2><p>Otevřete oblast, kterou chcete spravovat. Změny a potvrzení se načítají po otevření.</p><SectionJump />
    <ReviewGroup title="Zprávy a texty" description="Zdroje, import OPML, výběr zpráv a schvalování textů." forceOpen={!!reviewTargetOnOpen&&reviewGroups.content.includes(reviewTargetOnOpen)}>
      <AgentFeedUpdatesPanel />
      <AgentFeedRulesPanel />
      <AgentFeedDeletesPanel />
      <AgentFeedConflictsPanel />
      <AgentOpmlPanel />
      <AgentFeedRefreshPanel />
      <AgentArticleReviewPanel />
      <AgentLyricReviewPanel />
    </ReviewGroup>
    <ReviewGroup title="Playlist a místní přehrávání" description="Změny pořadí a pravidel, spuštění a ovládání přehrávače." forceOpen={!!reviewTargetOnOpen&&reviewGroups.playback.includes(reviewTargetOnOpen)}>
      <AgentPlaylistRulesPanel />
      <AgentPlaylistEntryPanel />
      <AgentLocalControlPanel />
      <AgentLocalStartPanel />
    </ReviewGroup>
    <ReviewGroup title="Skladby, modely a generování" description="Rozhodnutí o skladbách, výběr modelu a spuštění úlohy." forceOpen={!!reviewTargetOnOpen&&reviewGroups.music.includes(reviewTargetOnOpen)}>
      <AgentReviewPanel />
      <AgentWorkLinkCleanupPanel />
      <AgentModelRemovalPanel />
      <AgentModelSelectionPanel />
      <AgentAceSettingsPanel />
      <AgentMusicStartPanel />
    </ReviewGroup>
    <ReviewGroup title="Zpracování a náhledy VST3" description="Kontrola efektů, náhledy, zpracování a obnova uložení." forceOpen={!!reviewTargetOnOpen&&reviewGroups.vst3.includes(reviewTargetOnOpen)}>
      <AgentVst3ScanPanel />
      <AgentVst3RenderPanel />
      <AgentVst3PreviewPanel />
      <AgentVst3RecoveryPanel />
    </ReviewGroup>
    <ReviewGroup title="Vysílání a OBS" description="Přenos, obraz, synchronizace, scény a zvukový most." forceOpen={!!reviewTargetOnOpen&&reviewGroups.stream.includes(reviewTargetOnOpen)}>
      <AgentObsVideoReviewPanel />
      <AgentStreamControlPanel />
      <AgentHlsControlPanel />
      <AgentSceneControlPanel />
      <AgentObsVstPanel />
      <AgentObsSceneCreatePanel />
      <AgentObsSyncPanel />
    </ReviewGroup>
    <ReviewGroup title="Obrazová média a scény" description="Média, uložené scény a obrazový most." forceOpen={!!reviewTargetOnOpen&&reviewGroups.visual.includes(reviewTargetOnOpen)}>
      <AgentVisualDeletesPanel />
      <AgentVisualControlPanel />
      <AgentSceneLibraryPanel />
    </ReviewGroup>
    <ReviewGroup title="Zálohy, přístup a místní nastavení" description="Úklid záloh, relace, klíče, data a textové pluginy." forceOpen={!!reviewTargetOnOpen&&reviewGroups.system.includes(reviewTargetOnOpen)}>
      <AgentBackupCleanupPanel />
      <AgentSessionsPanel />
      <AgentProviderChangesPanel />
      <AgentDatasetSelectionPanel />
      <AgentPluginRegistryPanel />
    </ReviewGroup>
    </div>
    <div hidden={area !== 'access'}><LocalSession /><ProviderCredentials /><TextPlugins /></div>
    <div hidden={area !== 'history'}><AccessHistory /><ActivityPanel onOpen={onOpenActivity} /></div>
    <div hidden={area !== 'backups'}>
    <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><Archive size={20} aria-hidden /><h2>Záloha a obnova</h2></div>{!unsupported && <button type="button" className="subtle-button enabled-button" ref={backupRefreshButton} disabled={busy || loading} onClick={() => void load()}>Obnovit seznam</button>}</div>
      <div className="article-content">{unsupported ? <p role="status">Zálohování a obnova nejsou v tomto sestavení dostupné. Podpora pro Windows se připravuje.</p> : <>
        {error && <p role="alert" className="error-message">{error}</p>}{restoreNeedsReview && !busy && <div><p role="status">Předchozí obnova může ještě dobíhat. Obnovte seznam a zkontrolujte obnovené složky, než budete pokračovat.</p>{restoreReviewReady && !pollError && <button type="button" onClick={() => { rememberRestoreReview(false); setRestoreReviewReady(false); setError(''); requestAnimationFrame(() => backupRefreshButton.current?.focus()) }}>Zkontroloval(a) jsem obnovené složky</button>}</div>}{pollError && <p role="alert" className="error-message">Stav záloh se nyní nedaří aktualizovat. Vytvoření, kontrola a obnova záloh jsou pozastaveny do obnovení stavu.{backupCheckedAt.current !== null && ` Poslední úspěšná aktualizace ${new Date(backupCheckedAt.current).toLocaleTimeString('cs-CZ')}.`}</p>}{loading && !data && <LoadingPlaceholder label="Načítám zálohy…" />}
        {data && <><div className="backup-create-card"><h3>Vytvořit zálohu</h3><p>Záloha se uloží do datové složky aplikace. Není šifrovaná a může obsahovat soukromý obsah. Neobsahuje klíčenku, modely, engine ani rozpracované soubory.</p>
        {(!data.restore_available || !data.verification_available || !data.selection_available) && <p>{!data.restore_available && 'Obnova záloh není zatím dostupná. '} {!data.verification_available && 'Automatická kontrola záloh zatím není dostupná. '} {!data.selection_available && 'Přepnutí aplikace na obnovená data zatím není dostupné.'}</p>}
        <details><summary>Obsah a uložení zálohy</summary><p>Záloha obsahuje databázi, texty, zaznamenané skladby a importované obrázky a videa. Uložte ji na vhodné místo.</p><p>Záloha se nejdříve uloží do místní datové složky aplikace. Odtud si ji můžete stáhnout jinam; aplikace je zatím automaticky nemaže. {data.restore_available && 'Obnovení vytvoří novou složku a nepřepíše běžící data.'}</p></details>
        {message && <p role="status">{message}</p>}
        <button type="button" className="primary-button backup-action" aria-disabled={busy || loading || backupBlocked || Boolean(data?.status?.running)} onClick={() => { if (!busy && !loading && !backupBlocked && !data?.status?.running) void create() }}>Vytvořit zálohu</button>
        {data?.status?.running && <p role="status">Záloha se vytváří; při ukončení aplikace může být nutné ji spustit znovu.</p>}{!data?.status?.running && data?.status?.state === 'complete' && <p role="status">Poslední záloha byla vytvořena.</p>}{!data?.status?.running && data?.status?.state === 'failed' && <p role="alert" className="error-message">{data.status.error || 'Zálohu nelze vytvořit.'}</p>}
        </div><section className="backup-list-panel" aria-labelledby="backup-list-title"><h3 id="backup-list-title">Místní zálohy</h3>{data.verification_available && <p>Kontrola zkusí obnovu do dočasné složky a potom ji odstraní. Může trvat dlouho a potřebuje místo pro rozbalená data. Při pádu nebo násilném ukončení mohou soukromá data zůstat ve složce záloh. {!data.verification_cleanup_available && 'Případné zbytky je nutné zkontrolovat a odstranit ručně.'} Kontrola neověřuje klíčenku, modely ani kopie uložené jinde.</p>}
        {data?.verification?.running && <p role="status">Probíhá kontrola zálohy {data.verification.backup_id?.slice(0,8)}…</p>}
        {!data?.verification?.running && data?.verification?.state==='complete' && <p role="status">Zkušební obnova zálohy {data.verification.backup_id?.slice(0,8)} byla úspěšná. Výsledek platí pro soubor v době kontroly.</p>}
        {!data?.verification?.running && data?.verification?.state==='failed' && <p role="alert" className="error-message">Kontrola zálohy {data.verification.backup_id?.slice(0,8)} se nezdařila: {data.verification.error || 'Zálohu nelze ověřit.'}</p>}
        {data.backup_offset !== backupOffset ? <p role="status">{pollError ? 'Stránku záloh se nepodařilo načíst.' : 'Načítání stránky záloh…'}</p> : !data.backups.length ? <p className="backup-empty">{backupOffset ? 'Na této stránce nejsou žádné zálohy.' : 'Zatím nejsou žádné zálohy.'}</p> : <ul className="article-list">{data.backups.map(item => <li key={item.id}><strong>{new Date(item.modified * 1000).toLocaleString('cs-CZ')}</strong> · {bytes(item.size)} · {item.id.slice(0, 8)} <a href={`/api/v1/backups/${encodeURIComponent(item.id)}/download`} download>Stáhnout zálohu</a> {data.verification_available && <button type="button" className="backup-action" aria-disabled={busy || backupBlocked || Boolean(data.verification?.running)} onClick={() => { if (!busy && !backupBlocked && !data.verification?.running) void verify(item.id) }} aria-label={`Zkontrolovat zálohu ${item.id.slice(0,8)}`}>Zkontrolovat zálohu</button>} {data.restore_available && <button type="button" className="backup-action" aria-disabled={busy || backupBlocked} onClick={event => { if (busy || backupBlocked || active.current || !restoreDialog.current) return; restoreTrigger.current = event.currentTarget; setRestoreCandidate(item.id); restoreDialog.current.showModal(); restoreCancelButton.current?.focus() }} aria-label={`Obnovit místní zálohu ${item.id.slice(0,8)}`}>Obnovit do nové složky</button>}</li>)}</ul>}
        <dialog ref={restoreDialog} className={isRestoreClosing ? 'restore-dialog-closing' : undefined} aria-labelledby="restore-confirm-title" aria-describedby="restore-confirm-description"
          onCancel={event => { event.preventDefault(); cancelRestoreConfirmation() }}
          onKeyDownCapture={event => { if (restoreClosing.current) { event.preventDefault(); event.stopPropagation() } }}
          onAnimationEnd={event => { if (event.target === event.currentTarget && event.animationName === 'newsrs-dialog-exit' && restoreClosing.current) closeRestoreConfirmation() }}>
          <h3 id="restore-confirm-title">Obnovit místní zálohu?</h3>
          <p id="restore-confirm-description">Záloha {restoreCandidate?.slice(0, 8)} se obnoví do nové složky. Současná data zůstanou zachována.</p>
          <div className="feed-actions"><button ref={restoreCancelButton} type="button" onClick={cancelRestoreConfirmation}>Zrušit</button><button type="button" className="primary-button" aria-disabled={busy || backupBlocked || !restoreCandidate || !data.backups.some(item => item.id === restoreCandidate)} onClick={() => { const id = restoreCandidate; if (!id || restoreClosing.current || busy || backupBlocked || active.current || !data.backups.some(item => item.id === id)) return; closeRestoreConfirmation(); void restoreLocal(id) }}>Obnovit do nové složky</button></div>
        </dialog>
        <div><p>Strana {Math.floor(backupOffset / 200) + 1}; při přidání či odebrání záloh se pořadí mezi stránkami může změnit.</p>
          <button type="button" disabled={busy || loading || backupOffset === 0} onClick={() => setBackupOffset(Math.max(0, backupOffset - 200))}>Novější zálohy</button>{' '}
          <button type="button" disabled={busy || loading || backupBlocked || data.backup_offset !== backupOffset || data.next_backup_offset === null} onClick={() => { if (data.next_backup_offset !== null) setBackupOffset(data.next_backup_offset) }}>Starší zálohy</button></div></section>
        {data.restore_available && <>
        <AgentBackupUploadsPanel />
        {data.verification_cleanup_available && <BackupVerificationLeftovers disabled={busy || backupBlocked || Boolean(data?.verification?.running)} />}
        <h3>Obnovit zálohu</h3><p>Vyberte soubor ZIP do 100 GiB. Databáze, skladby a obrazová média se zkontrolují; načítání i obnova mohou trvat. Rozpracované úlohy budou v obnovených datech označeny jako přerušené. Klíče a modely je třeba připravit zvlášť.</p>
        <form className="feed-form" onSubmit={event => void restore(event)}><label htmlFor="restore-file">Soubor zálohy NewsRS</label><input id="restore-file" type="file" accept=".zip,application/zip" disabled={busy || backupBlocked} onChange={event => setFile(event.target.files?.[0] ?? null)} /><button type="submit" className="subtle-button enabled-button" disabled={busy || backupBlocked || !file}>Obnovit do nové složky</button></form>
        {busy && <p role="status">Probíhá načítání nebo ověřování, vyčkejte…</p>}{restored && <div><p>Obnovená data: <code className="dataset-path">{restored.directory}</code></p><p>Skladby: {restored.artifacts} · obrázky a videa: {restored.visual_assets} · přerušené hudební úlohy: {restored.music_jobs_interrupted} · přerušené textové požadavky: {restored.lyric_requests_interrupted}.</p></div>}
        {data.selection_available && <DatasetSelection restores={data.restores} disabled={busy || loading || backupBlocked} pagingDisabled={busy || loading || pollError} pageCurrent={data.restore_offset === restoreOffset} restoreOffset={restoreOffset} nextOffset={data.next_restore_offset} onPage={setRestoreOffset} />}
        {!data.selection_available && <><h3>Obnovené složky</h3>{data.restore_offset !== restoreOffset ? <p role="status">Načítání obnovených složek…</p> : data.restores.length ? <ul className="article-list">{data.restores.map(item => <li key={item.id}><code className="dataset-path">{item.directory}</code></li>)}</ul> : <p>Na této stránce nejsou žádné obnovené složky.</p>}<div className="article-pagination"><button type="button" aria-disabled={busy || loading || pollError || data.restore_offset !== restoreOffset || restoreOffset === 0} onClick={() => { if (!busy && !loading && !pollError && data.restore_offset === restoreOffset && restoreOffset > 0) setRestoreOffset(Math.max(0, restoreOffset - 200)) }}>Novější obnovené složky</button><span>Strana {Math.floor(restoreOffset / 200) + 1}</span><button type="button" aria-disabled={busy || loading || pollError || data.restore_offset !== restoreOffset || data.next_restore_offset === null} onClick={() => { if (!busy && !loading && !pollError && data.restore_offset === restoreOffset && data.next_restore_offset !== null) setRestoreOffset(data.next_restore_offset) }}>Starší obnovené složky</button></div></>}
        </>}
        <p>Další provozní nastavení se připravuje.</p>
        </>}
        </>}
      </div></section>
    </div>
    </div>
    </div>
  </>
}
