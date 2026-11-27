import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { apiRequest } from './api'

type Entry = { path: string; plugin_id: string; version: string; manifest_sha256: string; available: boolean; enabled: boolean }
type Registry = { supported: boolean; revision: string | null; plugins: Entry[] }
type Inspection = { plugin_id: string; version: string; manifest_sha256: string; entrypoint_sha256: string; permissions: string[] }

function validRegistry(value: unknown): value is Registry {
  if (!value || typeof value !== 'object') return false
  const state = value as Registry
  return typeof state.supported === 'boolean' && (state.revision === null || typeof state.revision === 'string') &&
    Array.isArray(state.plugins) && state.plugins.length <= 8 && state.plugins.every(item => item && typeof item.path === 'string' &&
      typeof item.plugin_id === 'string' && typeof item.version === 'string' && /^[a-f0-9]{64}$/.test(item.manifest_sha256) && typeof item.available === 'boolean' && typeof item.enabled === 'boolean')
}

function validInspection(value: unknown): value is Inspection {
  if (!value || typeof value !== 'object') return false
  const item = value as Inspection
  return typeof item.plugin_id === 'string' && typeof item.version === 'string' && /^[a-f0-9]{64}$/.test(item.manifest_sha256) &&
    /^[a-f0-9]{64}$/.test(item.entrypoint_sha256) && Array.isArray(item.permissions) && item.permissions.length === 1 && item.permissions[0] === 'selected_text'
}

export function TextPlugins() {
  const [state, setState] = useState<Registry | null>(null)
  const [path, setPath] = useState('')
  const [preview, setPreview] = useState<Inspection | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const active = useRef(false)
  const sequence = useRef(0)
  const load = useCallback(async (signal?: AbortSignal) => {
    const request = ++sequence.current
    try {
      const requestSignal = signal ? AbortSignal.any([signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000)
      const response = await apiRequest('/api/v1/text-plugin-registry', { signal: requestSignal, cache: 'no-store' })
      const value: unknown = await response.json()
      if (!validRegistry(value)) throw new Error('Odpověď není platná.')
      if (!signal?.aborted && request === sequence.current) { setState(value); setError('') }
    } catch (err) {
      if (!signal?.aborted && request === sequence.current) { setState(null); setError(err instanceof DOMException && err.name === 'TimeoutError' ? 'Načtení seznamu pluginů trvá příliš dlouho. Zkuste je znovu.' : err instanceof TypeError ? 'Spojení se nezdařilo.' : err instanceof Error ? err.message : 'Seznam pluginů nelze načíst.') }
    }
  }, [])
  useEffect(() => { const controller = new AbortController(); void load(controller.signal); return () => controller.abort() }, [load])

  async function inspect(event: FormEvent) {
    event.preventDefault()
    if (!state?.supported || active.current || !path.trim()) return
    active.current = true; setBusy(true); setError(''); setNotice(''); setPreview(null); setConfirmed(false)
    try {
      const response = await apiRequest('/api/v1/text-plugin-registry/inspect', { method: 'POST', signal: AbortSignal.timeout(30000), headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path }) })
      const value: unknown = await response.json()
      if (!validInspection(value)) throw new Error('Odpověď není platná.')
      setPreview(value)
    } catch (err) { setError(err instanceof DOMException && err.name === 'TimeoutError' ? 'Kontrola pluginu trvá příliš dlouho. Zkuste ji znovu.' : err instanceof TypeError ? 'Spojení se nezdařilo.' : err instanceof Error ? err.message : 'Plugin nelze zkontrolovat.') }
    finally { active.current = false; setBusy(false) }
  }

  async function mutate(action: 'add' | 'update' | 'remove' | 'set-enabled', pluginId?: string, enabled?: boolean) {
    if (!state?.supported || active.current) return
    if ((action === 'add' || action === 'update') && (!preview || !confirmed)) return
    if (action === 'remove' && (!pluginId || !window.confirm('Odebrat plugin ze seznamu? Již zahájené generování může doběhnout a soubory pluginu zůstanou na disku.'))) return
    if (action === 'set-enabled' && (!pluginId || typeof enabled !== 'boolean' || !window.confirm(enabled ? 'Znovu povolit tento plugin pro nová generování?' : 'Vypnout plugin pro nová generování? Již zahájené generování může doběhnout.'))) return
    active.current = true; sequence.current++; setBusy(true); setError(''); setNotice('')
    const body = (action === 'add' || action === 'update') && preview ? { path, plugin_id: preview.plugin_id, version: preview.version,
      manifest_sha256: preview.manifest_sha256, expected_revision: state.revision, confirmed: true } :
      { plugin_id: pluginId, expected_revision: state.revision, confirmed: true, ...(action === 'set-enabled' ? { enabled } : {}) }
    try {
      const response = await apiRequest(`/api/v1/text-plugin-registry/${action}`, { method: 'POST', signal: AbortSignal.timeout(15000), headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const value: unknown = await response.json()
      if (!validRegistry(value)) throw new Error('Odpověď není platná.')
      if (action === 'remove' ? value.plugins.some(item => item.plugin_id === pluginId) : action === 'set-enabled' ? !value.plugins.some(item => item.plugin_id === pluginId && item.enabled === enabled) :
        !value.plugins.some(item => item.plugin_id === preview?.plugin_id && item.path === path && item.version === preview?.version && item.manifest_sha256 === preview?.manifest_sha256)) throw new Error('Odpověď nepotvrzuje požadovanou změnu.')
      setState(value); setPreview(null); setConfirmed(false)
      if (action === 'add' || action === 'update') setPath('')
      setNotice(action === 'remove' ? 'Plugin byl odebrán ze seznamu.' : action === 'set-enabled' ? `Plugin byl ${enabled ? 'zapnut' : 'vypnut'}. Již zahájené generování může doběhnout.` : `Plugin byl ${action === 'add' ? 'přidán' : 'aktualizován'}. Před každým generováním bude potřeba souhlas s předáním podkladů.`)
    } catch (err) {
      setState(null); setPreview(null); setConfirmed(false)
      setError(`${err instanceof DOMException && err.name === 'TimeoutError' ? 'Čekání na potvrzení změny vypršelo.' : err instanceof TypeError ? 'Spojení se přerušilo.' : err instanceof Error ? err.message : 'Změnu nelze potvrdit.'} Změna mohla být uložena; před dalším pokusem obnovte seznam.`)
    } finally { active.current = false; setBusy(false) }
  }

  return <section className="panel articles-panel"><div className="panel-heading"><h2>Textové pluginy</h2>
    <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void load()}>Obnovit seznam pluginů</button></div>
    <p>Experimentální místní pluginy spouštějí cizí kód. Přidávejte pouze pluginy, kterým důvěřujete; otisk nepotvrzuje jejich bezpečnost. Předání vybraných zpráv a promptu se potvrzuje u každého generování.</p>
    <p>Seznam není součástí zálohy.</p><details><summary>Uložení a dostupnost pluginů</summary><p>Seznam je uložen v právě používané datové složce. Pluginy nastavené mimo rozhraní zde nelze odebrat. Samotné soubory se nekopírují ani nemažou; ve Flatpaku musí být pro aplikaci dostupné.</p></details>
    {error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}
    {!state && !error && <p role="status">Načítání pluginů…</p>}
    {state && !state.supported && <p>Správa místních pluginů je zatím dostupná pouze na Linuxu.</p>}
    {state?.supported && <>
      {state.plugins.length ? <ul>{state.plugins.map(item => <li key={item.plugin_id}><strong>{item.plugin_id}</strong> · verze {item.version} · {item.enabled ? 'Zapnutý' : 'Vypnutý'} · {item.available ? 'Soubory odpovídají registraci' : 'Soubory chybí nebo se změnily; plugin je nedostupný'}<br />
        <code className="dataset-path">{item.path}</code>{' '}<button type="button" className="subtle-button enabled-button" disabled={busy || (!item.enabled && !item.available)} aria-label={`${item.enabled ? 'Vypnout' : 'Zapnout'} plugin ${item.plugin_id}`} onClick={() => void mutate('set-enabled', item.plugin_id, !item.enabled)}>{item.enabled ? 'Vypnout' : 'Zapnout'}</button>{' '}<button type="button" className="subtle-button enabled-button" disabled={busy} aria-label={`Odebrat plugin ${item.plugin_id}`} onClick={() => void mutate('remove', item.plugin_id)}>Odebrat</button></li>)}</ul> : <p>Zatím nejsou ručně přidané žádné pluginy.</p>}
      <form className="feed-form" onSubmit={event => void inspect(event)}><label htmlFor="plugin-manifest-path">Úplná cesta k manifestu pluginu</label>
        <input id="plugin-manifest-path" value={path} autoComplete="off" disabled={busy} maxLength={4096} onChange={event => { setPath(event.target.value); setPreview(null); setConfirmed(false) }} />
        <button type="submit" className="subtle-button enabled-button" disabled={busy || !path.trim()}>Zkontrolovat plugin</button></form>
      {preview && <div><p>Plugin <strong>{preview.plugin_id}</strong> · verze {preview.version}. Požadované oprávnění: vybrané zprávy a prompt.</p>
        {state.plugins.filter(item => item.plugin_id === preview.plugin_id).map(item => <p key={item.plugin_id}>Dosud registrovaná verze: {item.version}, otisk manifestu: <code className="dataset-path">{item.manifest_sha256}</code>. Potvrzením nahradíte její registraci; již zahájené generování může doběhnout s původní verzí.</p>)}
        <p>Otisk manifestu: <code className="dataset-path">{preview.manifest_sha256}</code><br />Otisk kódu: <code className="dataset-path">{preview.entrypoint_sha256}</code></p>
        <label><input type="checkbox" checked={confirmed} disabled={busy} onChange={event => setConfirmed(event.target.checked)} /> Důvěřuji tomuto pluginu a rozumím požadovanému přístupu.</label>{' '}
        <button type="button" className="subtle-button enabled-button" disabled={busy || !confirmed} onClick={() => void mutate(state.plugins.some(item => item.plugin_id === preview.plugin_id) ? 'update' : 'add')}>{state.plugins.some(item => item.plugin_id === preview.plugin_id) ? 'Potvrdit změnu pluginu' : 'Přidat plugin'}</button></div>}
    </>}
  </section>
}
