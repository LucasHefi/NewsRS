import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

export type LiveVst3Config = { host_path: string; plugin_path: string; class_id: string; snapshot_signature: string; parameters: { id: number; value: number }[]; on_failure: 'stop' | 'dry'; confirmed: true }
export type LiveVst3Choice = { enabled: boolean; config: LiveVst3Config | null }
type Effect = { class_id: string; name: string; vendor: string; version: string }
type Parameter = { id: number; title: string; unit: string; steps: number; editable: boolean; current: number }

/** The explicit choice applies only to a newly started local live bridge. */
export function LiveVst3Choice({ disabled, onChange, onBusyChange }: { disabled: boolean; onChange: (choice: LiveVst3Choice) => void; onBusyChange: (busy: boolean) => void }) {
  const [enabled, setEnabled] = useState(false)
  const [host, setHost] = useState('')
  const [plugin, setPlugin] = useState('')
  const [effects, setEffects] = useState<Effect[]>([])
  const [signature, setSignature] = useState('')
  const [selected, setSelected] = useState('')
  const [parameters, setParameters] = useState<Parameter[] | null>(null)
  const [values, setValues] = useState<Record<number, number>>({})
  const [onFailure, setOnFailure] = useState<'stop' | 'dry'>('stop')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [liveCheck, setLiveCheck] = useState<{ key: string; message: string; ok: boolean } | null>(null)
  const activeRequest = useRef<AbortController | null>(null)
  const changes = (parameters ?? []).filter(item => item.editable && values[item.id] !== item.current).map(item => ({ id: item.id, value: values[item.id] }))
  const checkKey = JSON.stringify([host, plugin, selected, signature, changes])
  const liveCheckFailed = liveCheck !== null && !liveCheck.ok

  useEffect(() => () => { activeRequest.current?.abort(); activeRequest.current = null; onBusyChange(false) }, [onBusyChange])

  useEffect(() => {
    const config = enabled && !busy && !error && !liveCheckFailed && selected && signature && changes.length <= 128
      ? { host_path: host, plugin_path: plugin, class_id: selected, snapshot_signature: signature, parameters: changes, on_failure: onFailure, confirmed: true as const }
      : null
    onChange({ enabled, config })
  }, [enabled, busy, error, liveCheckFailed, host, plugin, selected, signature, parameters, values, onFailure, onChange])

  function clear() { onChange({ enabled, config: null }); setEffects([]); setSignature(''); setSelected(''); setParameters(null); setValues({}); setError('') }
  async function scan() {
    if (busy || !host || !plugin) return
    clear(); onBusyChange(true); setBusy(true)
    const controller = new AbortController(); activeRequest.current = controller
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(90000)])
    try {
      const response = await apiRequest('/api/v1/vst3/scan', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ host_path: host, plugin_path: plugin, confirmed: true }), signal })
      const value: unknown = await response.json()
      signal.throwIfAborted()
      if (!value || typeof value !== 'object' || !('classes' in value) || !Array.isArray(value.classes) || value.classes.length > 1024 ||
          !('snapshot_signature' in value) || typeof value.snapshot_signature !== 'string' || !/^[0-9a-f]{64}$/.test(value.snapshot_signature)) throw new Error('Seznam efektů není platný.')
      const rows = value.classes as Effect[]
      if (rows.some(row => !row || !/^[0-9A-F]{32}$/.test(row.class_id) || typeof row.name !== 'string' || !row.name || row.name.length > 1024 ||
          typeof row.vendor !== 'string' || row.vendor.length > 1024 || typeof row.version !== 'string' || row.version.length > 1024)) throw new Error('Seznam efektů není platný.')
      setEffects(rows); setSignature(value.snapshot_signature)
    } catch (reason) { if (!controller.signal.aborted) setError(reason instanceof DOMException && reason.name === 'TimeoutError' ? 'Načítání efektu trvalo příliš dlouho.' : reason instanceof Error ? reason.message : 'Efekty se nepodařilo načíst.') }
    finally { if (activeRequest.current === controller) { activeRequest.current = null; setBusy(false); onBusyChange(false) } }
  }
  async function loadParameters() {
    if (busy || !selected || !signature) return
    onChange({ enabled, config: null }); onBusyChange(true); setBusy(true); setError(''); setParameters(null); setValues({})
    const controller = new AbortController(); activeRequest.current = controller
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(90000)])
    try {
      const response = await apiRequest('/api/v1/vst3/parameters', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ host_path: host, plugin_path: plugin, class_id: selected, snapshot_signature: signature, confirmed: true }), signal })
      const value: unknown = await response.json()
      signal.throwIfAborted()
      if (!value || typeof value !== 'object' || !('class_id' in value) || value.class_id !== selected || !('snapshot_signature' in value) || value.snapshot_signature !== signature ||
          !('parameters' in value) || !Array.isArray(value.parameters) || value.parameters.length > 1024) throw new Error('Parametry nejsou platné.')
      const rows = value.parameters as Parameter[]; const seen = new Set<number>()
      for (const row of rows) {
        if (!row || !Number.isSafeInteger(row.id) || row.id < 0 || row.id > 0xffffffff || seen.has(row.id) ||
            typeof row.title !== 'string' || !row.title || row.title.length > 1024 || typeof row.unit !== 'string' || row.unit.length > 1024 ||
            !Number.isSafeInteger(row.steps) || row.steps < 0 || row.steps > 1000000 || typeof row.editable !== 'boolean' ||
            !Number.isFinite(row.current) || row.current < 0 || row.current > 1) throw new Error('Parametry nejsou platné.')
        seen.add(row.id)
      }
      setParameters(rows); setValues(Object.fromEntries(rows.map(row => [row.id, row.current])))
    } catch (reason) { if (!controller.signal.aborted) setError(reason instanceof DOMException && reason.name === 'TimeoutError' ? 'Načítání parametrů trvalo příliš dlouho.' : reason instanceof Error ? reason.message : 'Parametry se nepodařilo načíst.') }
    finally { if (activeRequest.current === controller) { activeRequest.current = null; setBusy(false); onBusyChange(false) } }
  }

  async function checkLive() {
    if (busy || error || !selected || !signature || changes.length > 128) return
    const key = checkKey
    onBusyChange(true); setBusy(true)
    const controller = new AbortController(); activeRequest.current = controller
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(90000)])
    try {
      const response = await apiRequest('/api/v1/vst3/live-check', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ host_path: host, plugin_path: plugin, class_id: selected, snapshot_signature: signature, parameters: changes, on_failure: onFailure, confirmed: true }), signal })
      const value: unknown = await response.json(); signal.throwIfAborted()
      if (!value || typeof value !== 'object' || !('checked' in value) || value.checked !== true || !('frames' in value) || value.frames !== 512 || !('sample_rate' in value) || value.sample_rate !== 48000 || !('latency_frames' in value) || !Number.isSafeInteger(value.latency_frames) || (value.latency_frames as number) < 0 || (value.latency_frames as number) > 480000) throw new Error('Výsledek zkoušky není platný.')
      setLiveCheck({ key, ok: true, message: `Zkouška jednoho tichého bloku prošla. Efekt hlásí zpoždění ${value.latency_frames} vzorků.` })
    } catch (reason) {
      if (!controller.signal.aborted) setLiveCheck({ key, ok: false, message: reason instanceof DOMException && reason.name === 'TimeoutError' ? 'Zkouška trvala příliš dlouho.' : reason instanceof Error ? reason.message : 'Zkouška se nezdařila.' })
    } finally { if (activeRequest.current === controller) { activeRequest.current = null; setBusy(false); onBusyChange(false) } }
  }

  return <div>
    <label><input type="checkbox" checked={enabled} disabled={disabled || busy} onChange={event => { setEnabled(event.target.checked); onChange({ enabled: event.target.checked, config: null }) }} /> Použít VST3 efekt v průběžném toku</label>
    {enabled && <div>
      <p>Experimentální funkce: efekt se použije před převodem zvuku pro OBS. Před vysíláním proveďte poslechovou kontrolu; efekt může přidat zpoždění nebo zvuk přebudit.</p>
      <label><input type="checkbox" checked={onFailure === 'dry'} disabled={disabled || busy} onChange={event => { onChange({ enabled, config: null }); setOnFailure(event.target.checked ? 'dry' : 'stop') }} /> Při selhání běžícího efektu pokračovat bez jeho účinku</label>
      <p>{onFailure === 'dry' ? 'Při pádu nebo neodpovídání již běžícího efektu se tok pokusí pokračovat přímým zvukem. Hlasitost se může změnit a může vzniknout výpadek; efekt se v tomto připojení automaticky neobnoví. Chyba při jeho přípravě tok zastaví.' : 'Při selhání efektu se tok zastaví.'}</p>
      <label htmlFor="live-vst3-host">Úplná cesta k VST3 hostiteli</label>
      <input id="live-vst3-host" value={host} maxLength={4096} disabled={disabled || busy} onChange={event => { setHost(event.target.value); clear() }} />
      <label htmlFor="live-vst3-plugin">Úplná cesta k VST3 balíku</label>
      <input id="live-vst3-plugin" value={plugin} maxLength={4096} disabled={disabled || busy} onChange={event => { setPlugin(event.target.value); clear() }} />
      <button type="button" className="subtle-button enabled-button" disabled={disabled || busy || !host || !plugin} onClick={() => void scan()}>Načíst vybraný efekt</button>
      {signature && <><label htmlFor="live-vst3-class">Třída efektu</label><select id="live-vst3-class" value={selected} disabled={disabled || busy} onChange={event => { onChange({ enabled, config: null }); setSelected(event.target.value); setParameters(null); setValues({}) }}>
        <option value="">Vyberte efekt</option>{effects.map(item => <option key={item.class_id} value={item.class_id}>{item.name} · {item.vendor}</option>)}
      </select>{effects.length === 0 && <p>V balíku nebyl nalezen podporovaný efekt.</p>}</>}
      {selected && <><button type="button" className="subtle-button enabled-button" disabled={disabled || busy} onClick={() => void loadParameters()}>Načíst parametry</button>
        <p>Bez změn se použije výchozí nastavení efektu. Nastavení platí pro celý průběžný tok.</p></>}
      {parameters && <div>{parameters.filter(item => item.editable).map(item => <div key={item.id}>
        <label htmlFor={'live-vst3-param-' + item.id}>{item.title} · {Math.round((values[item.id] ?? item.current) * 1000) / 10} %</label>
        <input id={'live-vst3-param-' + item.id} type="range" min={0} max={1} step={item.steps ? 1 / item.steps : 0.001} value={values[item.id] ?? item.current} disabled={disabled || busy} onChange={event => setValues(current => ({ ...current, [item.id]: Number(event.target.value) }))} />
      </div>)}{parameters.every(item => !item.editable) && <p>Efekt neposkytl upravitelné parametry.</p>}</div>}
      {selected && <><button type="button" className="subtle-button enabled-button" disabled={disabled || busy || !!error || changes.length > 128} onClick={() => void checkLive()}>Vyzkoušet průběžný efekt</button><p>Zkouška zpracuje krátké ticho bez připojení k OBS. Nenahrazuje poslech ani delší provoz.</p></>}
      {liveCheck && liveCheck.key === checkKey && <p role={liveCheck.ok ? 'status' : 'alert'} className={liveCheck.ok ? undefined : 'error-message'}>{liveCheck.message}{!liveCheck.ok && ' Před spuštěním toku zkoušku úspěšně zopakujte.'}</p>}
      {liveCheckFailed && liveCheck?.key !== checkKey && <p role="alert" className="error-message">Poslední zkouška neprošla. Před spuštěním toku zkoušku s novým nastavením úspěšně zopakujte.</p>}
      {(parameters ?? []).filter(item => item.editable && values[item.id] !== item.current).length > 128 && <p role="alert">Změňte nejvýše 128 parametrů.</p>}
      {busy && <p role="status">Načítám efekt…</p>}{error && <p role="alert" className="error-message">{error} Před spuštěním toku načtěte údaje znovu.</p>}
    </div>}
  </div>
}
