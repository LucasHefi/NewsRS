import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Filter = { name: string; enabled: boolean; index: number; plugin: string | null; settings_sha256: string }
type Source = { source_name: string; source_uuid: string; input_kind: string }
type SourceList = { sources: Source[]; truncated: boolean }
type Inspection = { source_name: string; source_uuid: string; input_kind: string; stream_active: boolean; recording_active: boolean; filters: Filter[] }

const messages: Record<string, string> = {
  changed: 'OBS potvrdilo přepnutí a nově načtený stav filtru odpovídá.',
  unchanged: 'Filtr už měl požadovaný stav; nic se neměnilo.',
  conflict: 'Zdroj, filtr nebo stav vysílání se mezitím změnil. Nový příkaz nebyl odeslán; načtěte zdroj znovu.',
  mismatch: 'OBS po změně hlásí jiný stav filtru. Zkontrolujte jej přímo v OBS.',
  unsupported: 'Filtr nemá vybraný plugin. Nastavte jej nejprve v OBS.',
  uncertain: 'Výsledek není známý. Zkontrolujte stav přímo v OBS před dalším pokusem.',
  requested: 'OBS potvrdilo požadavek na otevření filtrů. Zkontrolujte okno OBS; editor konkrétního pluginu je nutné otevřít tam.',
}

function validInspection(value: unknown): value is Inspection {
  if (!value || typeof value !== 'object') return false
  const v = value as Record<string, unknown>
  return typeof v.source_name === 'string' && typeof v.source_uuid === 'string' && typeof v.input_kind === 'string' &&
    typeof v.stream_active === 'boolean' && typeof v.recording_active === 'boolean' && Array.isArray(v.filters) && v.filters.length <= 100 &&
    v.filters.every((item: unknown) => {
      if (!item || typeof item !== 'object') return false
      const f = item as Record<string, unknown>
      return typeof f.name === 'string' && (f.plugin === null || typeof f.plugin === 'string') && typeof f.enabled === 'boolean' &&
        Number.isInteger(f.index) && Number(f.index) >= 0 && typeof f.settings_sha256 === 'string' && /^[a-f0-9]{64}$/.test(f.settings_sha256)
    })
}

function validSources(value: unknown): value is SourceList {
  if (!value || typeof value !== 'object' || !('sources' in value) || !Array.isArray(value.sources) ||
      value.sources.length > 500 || !('truncated' in value) || typeof value.truncated !== 'boolean') return false
  const names = new Set<string>(), ids = new Set<string>()
  return value.sources.every((item: unknown) => {
    if (!item || typeof item !== 'object') return false
    const row = item as Record<string, unknown>
    if (typeof row.source_name !== 'string' || !row.source_name || row.source_name.length > 500 || row.source_name.includes('\0') ||
        typeof row.source_uuid !== 'string' || !/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(row.source_uuid) ||
        typeof row.input_kind !== 'string' || !row.input_kind || row.input_kind.length > 500 || row.input_kind.includes('\0') ||
        names.has(row.source_name) || ids.has(row.source_uuid)) return false
    names.add(row.source_name); ids.add(row.source_uuid); return true
  })
}

export function ObsVstPanel() {
  const [port, setPort] = useState('4455')
  const [password, setPassword] = useState('')
  const [source, setSource] = useState('')
  const [sources, setSources] = useState<SourceList | null>(null)
  const [sourceUuid, setSourceUuid] = useState<string | null>(null)
  const [inspection, setInspection] = useState<Inspection | null>(null)
  const [selected, setSelected] = useState<Filter | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const lock = useRef(false)
  const sequence = useRef(0)
  const validPort = Number.isInteger(Number(port)) && Number(port) >= 1 && Number(port) <= 65535
  useEffect(() => () => { sequence.current++ }, [])
  function reset() { sequence.current++; setInspection(null); setSelected(null); setConfirmed(false); setMessage('') }

  function clearSources() { setSources(null); setSourceUuid(null) }
  async function listSources() {
    if (lock.current || !password || !validPort) return
    lock.current = true; setBusy(true); reset(); clearSources()
    const request = ++sequence.current
    try {
      const response = await apiRequest('/api/v1/obs/vst/sources', { method:'POST', cache:'no-store',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({port:Number(port),password}) })
      const value: unknown = await response.json()
      if (request !== sequence.current) return
      if (!validSources(value)) throw new Error('Seznam zdrojů OBS není platný.')
      setSources(value); setSource('')
    } catch (error) { if (request === sequence.current) setMessage(error instanceof Error ? error.message : 'Zdroje nelze načíst.') }
    finally { lock.current = false; setBusy(false) }
  }

  async function inspect() {
    if (lock.current || !password || !source || !validPort) return
    lock.current = true; setBusy(true); setMessage(''); setInspection(null); setSelected(null); setConfirmed(false)
    const request = ++sequence.current
    try {
      const response = await apiRequest('/api/v1/obs/vst/inspect', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({port:Number(port),password,source_name:source,...(sourceUuid ? {expected_source_uuid:sourceUuid} : {})}) })
      const value: unknown = await response.json()
      if (request !== sequence.current) return
      if (!validInspection(value) || value.source_name !== source || (sourceUuid !== null && value.source_uuid !== sourceUuid)) throw new Error('Odpověď OBS není platná.')
      setInspection(value)
    } catch (error) { if (request === sequence.current) { clearSources(); setMessage(error instanceof Error ? error.message : 'Zdroj nelze načíst.') } }
    finally { lock.current = false; setBusy(false) }
  }

  async function toggle() {
    if (lock.current || !inspection || !selected || !confirmed || !password) return
    lock.current = true; setBusy(true); setMessage('')
    try {
      const response = await apiRequest('/api/v1/obs/vst/toggle', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
        port:Number(port),password,source_name:inspection.source_name,source_uuid:inspection.source_uuid,filter_name:selected.name,
        expected_settings_sha256:selected.settings_sha256,expected_index:selected.index,expected_enabled:selected.enabled,
        expected_stream_active:inspection.stream_active,expected_recording_active:inspection.recording_active,
        enabled:!selected.enabled,confirmed:true,
      })})
      const result: unknown = await response.json()
      if (!result || typeof result !== 'object' || !('outcome' in result) || typeof result.outcome !== 'string') throw new Error('unknown')
      setMessage(messages[result.outcome] ?? messages.uncertain)
    } catch { setMessage(messages.uncertain) }
    finally { setInspection(null); setSelected(null); setConfirmed(false); setPassword(''); clearSources(); setSource(''); lock.current = false; setBusy(false) }
  }

  async function openFilters() {
    if (lock.current || !inspection || !password) return
    lock.current = true; setBusy(true); setMessage('')
    try {
      const response = await apiRequest('/api/v1/obs/vst/open-filters', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
        port:Number(port),password,source_name:inspection.source_name,source_uuid:inspection.source_uuid,confirmed:true,
      })})
      const result: unknown = await response.json()
      if (!result || typeof result !== 'object' || !('outcome' in result) || typeof result.outcome !== 'string') throw new Error('unknown')
      setMessage(messages[result.outcome] ?? messages.uncertain)
    } catch { setMessage(messages.uncertain) }
    finally { setInspection(null); setSelected(null); setConfirmed(false); setPassword(''); clearSources(); setSource(''); lock.current = false; setBusy(false) }
  }

  return <section className="panel articles-panel"><div className="panel-heading"><h2>VST2 efekty v OBS</h2></div><div className="feed-form">
    <p>Experimentální ovládání existujících VST2 filtrů. Zdroj i plugin nejprve nastavte v OBS; zdroj vyberte ze seznamu nebo zadejte jeho přesný název. Přepnutí ovlivní stejný zdroj ve všech scénách, včetně probíhajícího vysílání či nahrávání.</p>
    <p>Pokud plugin nabízí editor nebo presety, otevřete je v OBS. Kontrola nastavení filtru nemusí zachytit všechny změny provedené v editoru pluginu; před přepnutím ověřte hodnoty přímo v OBS.</p>
    <p>Heslo se při kontrole a změně přechodně předá místnímu backendu a do dokončení nebo zrušení zůstává v paměti této obrazovky. Aplikace jej trvale neukládá. Ověřte, že port patří vašemu OBS.</p>
    <label htmlFor="vst-port">Port OBS pro efekty</label><input id="vst-port" type="number" min={1} max={65535} value={port} disabled={busy} onChange={e=>{reset();clearSources();setPort(e.target.value)}} />
    <label htmlFor="vst-password">Heslo OBS pro efekty</label><input id="vst-password" type="password" autoComplete="off" maxLength={1024} value={password} disabled={busy} onChange={e=>{reset();clearSources();setPassword(e.target.value)}} />
    <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy || !password || !validPort} onClick={()=>void listSources()}>Načíst zdroje OBS</button>
      {sources && !inspection && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={()=>{reset();clearSources();setSource('');setPassword('')}}>Zrušit výběr zdroje</button>}</div>
    {sources && <><label htmlFor="vst-source-list">Vybrat zdroj z OBS</label><select id="vst-source-list" disabled={busy} value={sourceUuid ?? ''} onChange={event=>{ reset(); const selectedSource = sources.sources.find(item=>item.source_uuid === event.target.value); setSourceUuid(selectedSource?.source_uuid ?? null); setSource(selectedSource?.source_name ?? '') }}><option value="">Vyberte zdroj</option>{sources.sources.map(item=><option key={item.source_uuid} value={item.source_uuid}>{item.source_name}</option>)}</select>
      <p>Seznam zahrnuje všechny vstupy OBS; dostupnost VST2 filtrů zjistíte až po načtení vybraného zdroje. Seznam se může mezitím změnit.</p>{sources.truncated && <p>Zobrazeno je prvních 500 zdrojů. Jiný zdroj můžete zadat jeho přesným názvem.</p>}{!sources.sources.length && <p>OBS nevrátilo žádné vstupní zdroje.</p>}</>}
    <label htmlFor="vst-source">Přesný název zdroje v OBS</label><input id="vst-source" maxLength={500} value={source} disabled={busy} onChange={e=>{reset();setSourceUuid(null);setSource(e.target.value)}} />
    {!validPort && <p>Zadejte platné číslo portu OBS.</p>}
    <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy || !password || !source || !validPort} onClick={()=>void inspect()}>Načíst efekty zdroje</button>
      {inspection && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={()=>{reset();clearSources();setSource('');setPassword('')}}>Zrušit</button>}</div>
    {inspection && <div><p>Zdroj: {inspection.source_name} · typ {inspection.input_kind}. Vysílání: {inspection.stream_active ? 'aktivní' : 'neaktivní'}; nahrávání: {inspection.recording_active ? 'aktivní' : 'neaktivní'}.</p>
      <p>Okno obsahuje všechny filtry tohoto zdroje; změny v OBS mohou ovlivnit i živé vysílání a nahrávání.</p><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={()=>void openFilters()}>Otevřít filtry zdroje v OBS</button>
      {inspection.filters.length ? <ul>{inspection.filters.map(f=><li key={f.name}>{f.name} · {f.plugin ?? 'plugin není vybrán'} · {f.enabled ? 'zapnutý' : 'vypnutý'} <button type="button" className="subtle-button enabled-button" disabled={busy || !f.plugin} onClick={()=>{setSelected(f);setConfirmed(false);setMessage('')}}>{f.enabled ? 'Připravit vypnutí' : 'Připravit zapnutí'}</button></li>)}</ul> : <p>OBS pro tento zdroj nevrátilo žádný VST2 filtr.</p>}
      {selected && <div><p>Požadavek: {selected.enabled ? 'vypnout' : 'zapnout'} filtr {selected.name} ({selected.plugin}) na zdroji {inspection.source_name}.</p>
        <label><input type="checkbox" checked={confirmed} disabled={busy} onChange={e=>setConfirmed(e.target.checked)} /> Potvrzuji přepnutí filtru na tomto zdroji.</label>
        <button type="button" className="primary-button" disabled={busy || !confirmed} onClick={()=>void toggle()}>Přepnout efekt</button></div>}</div>}
    {busy && <p role="status">Ověřuji OBS…</p>}{message && <p role="status">{message}</p>}
  </div></section>
}
