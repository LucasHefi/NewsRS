import { useEffect, useRef, useState, type FormEvent } from 'react'
import { AudioLines } from 'lucide-react'
import { apiRequest } from './api'
import { Vst3ParameterSettings } from './Vst3ParameterSettings'

type VstClass = { class_id: string; name: string; vendor: string; version: string }
type VstParameter = { id: number; steps: number; flags: number; default: number; current: number; title: string; unit: string; editable: boolean }
type ScanResult = { classes: VstClass[]; compatibility_verified: boolean; snapshot_signature: string }
type PreviewTrack = { id: string; title: string; status: 'draft' | 'approved' | 'rejected'; decision_sequence: number; file_present: boolean; source_current: boolean; lyric_current: boolean; vst3_derivation?: object | null; vst3_chain?: object[] | null }
type Preview = { url: string; trackId: string; sequence: number; title: string; clipped: number; latency: number }
const saveKey = 'newsrs-last-vst3-render'
function lastSavedRequest() { try { return sessionStorage.getItem(saveKey) || '' } catch { return '' } }

function eligible(track: PreviewTrack): boolean {
  return track.status === 'approved' && track.decision_sequence > 0 && track.file_present && track.source_current && track.lyric_current
}
function canAppend(track: PreviewTrack): boolean {
  return !track.vst3_derivation || (Array.isArray(track.vst3_chain) && track.vst3_chain.length < 4)
}

export function Vst3Scan({ tracks, onSaved }: { tracks: PreviewTrack[]; onSaved: () => void }) {
  const [host, setHost] = useState('')
  const [plugin, setPlugin] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [classes, setClasses] = useState<VstClass[] | null>(null)
  const [signature, setSignature] = useState('')
  const [selected, setSelected] = useState('')
  const [parameters, setParameters] = useState<VstParameter[] | null>(null)
  const [parameterValues, setParameterValues] = useState<Record<number, number>>({})
  const [parameterQuery, setParameterQuery] = useState('')
  const [parameterPage, setParameterPage] = useState(0)
  const [trackId, setTrackId] = useState('')
  const [selectedTrack, setSelectedTrack] = useState<PreviewTrack | null>(null)
  const [trackCheck, setTrackCheck] = useState<'idle' | 'checking' | 'ready' | 'changed' | 'unavailable'>('idle')
  const [tailSeconds, setTailSeconds] = useState(0)
  const [previewConfirmed, setPreviewConfirmed] = useState(false)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [phase, setPhase] = useState<'scanning' | 'parameters' | 'rendering' | 'saving' | 'checking' | null>(null)
  const [saveConfirmed, setSaveConfirmed] = useState(false)
  const [savedMessage, setSavedMessage] = useState('')
  const [lastSaveId, setLastSaveId] = useState(lastSavedRequest)
  const saveRequest = useRef<string | null>(null)
  const [error, setError] = useState('')
  const [availability, setAvailability] = useState<'checking' | 'available' | 'unavailable' | 'unknown'>('checking')
  const controller = useRef<AbortController | null>(null)
  const previewUrl = useRef<string | null>(null)
  useEffect(() => {
    const status = new AbortController()
    void apiRequest('/api/v1/vst3/status', { signal: status.signal, cache: 'no-store' })
      .then(response => response.json())
      .then((data: unknown) => {
        if (typeof data !== 'object' || data === null || typeof (data as { available?: unknown }).available !== 'boolean')
          throw new Error('invalid status')
        setAvailability((data as { available: boolean }).available ? 'available' : 'unavailable')
      })
      .catch(() => { if (!status.signal.aborted) setAvailability('unknown') })
    return () => { status.abort(); controller.current?.abort(); if (previewUrl.current) URL.revokeObjectURL(previewUrl.current) }
  }, [])
  useEffect(() => {
    if (!trackId) { setSelectedTrack(null); setTrackCheck('idle'); return }
    const controller = new AbortController()
    let timer: number | undefined
    let waiting = false
    let generation = 0
    setSelectedTrack(null); setTrackCheck('checking')
    async function poll() {
      if (controller.signal.aborted || waiting) return
      waiting = true
      const requestGeneration = generation
      const requestedAt = performance.now()
      try {
        const response = await apiRequest('/api/v1/tracks?' + new URLSearchParams({ artifact_id: trackId, limit: '1' }),
          { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(7000)]), cache: 'no-store' })
        const rows: unknown = await response.json()
        if (requestGeneration !== generation) return
        if (performance.now() - requestedAt > 7000) throw new Error('stale track response')
        if (!Array.isArray(rows) || rows.length > 1) throw new Error('invalid track')
        if (!rows.length) { if (!controller.signal.aborted) { setSelectedTrack(null); setTrackCheck('changed') }; return }
        const track = rows[0] as PreviewTrack
        if (!track || track.id !== trackId || typeof track.title !== 'string' || !['draft','approved','rejected'].includes(track.status)
            || !Number.isSafeInteger(track.decision_sequence) || track.decision_sequence < 0
            || typeof track.file_present !== 'boolean' || typeof track.source_current !== 'boolean' || typeof track.lyric_current !== 'boolean') throw new Error('invalid track')
        if (!controller.signal.aborted) {
          if (eligible(track) && canAppend(track)) { setSelectedTrack(track); setTrackCheck('ready') }
          else { setSelectedTrack(null); setTrackCheck('changed') }
        }
      } catch {
        if (!controller.signal.aborted && requestGeneration === generation) { setSelectedTrack(null); setTrackCheck('unavailable') }
      } finally {
        waiting = false
        if (!controller.signal.aborted) {
          if (requestGeneration !== generation) void poll()
          else timer = window.setTimeout(poll, 5000)
        }
      }
    }
    const visible = () => {
      if (document.visibilityState !== 'visible') return
      generation++; setTrackCheck('checking'); window.clearTimeout(timer)
      if (!waiting) void poll()
    }
    document.addEventListener('visibilitychange', visible)
    void poll()
    return () => { controller.abort(); window.clearTimeout(timer); document.removeEventListener('visibilitychange', visible) }
  }, [trackId])
  useEffect(() => {
    if (preview && (!selectedTrack || selectedTrack.id !== preview.trackId || selectedTrack.decision_sequence !== preview.sequence || !eligible(selectedTrack) || !canAppend(selectedTrack))) {
      if (previewUrl.current) URL.revokeObjectURL(previewUrl.current)
      previewUrl.current = null; setPreview(null); setPreviewConfirmed(false)
    }
  }, [selectedTrack, preview])

  function clearPreview() {
    if (previewUrl.current) URL.revokeObjectURL(previewUrl.current)
    previewUrl.current = null; setPreview(null); setPreviewConfirmed(false); setSaveConfirmed(false); setSavedMessage(''); saveRequest.current = null
  }
  function clear() { clearPreview(); setClasses(null); setSignature(''); setSelected(''); setTrackId(''); setSelectedTrack(null); setTrackCheck('idle'); setParameters(null); setParameterValues({}); setParameterQuery(''); setParameterPage(0); setError(''); setConfirmed(false) }
  async function scan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (phase || !confirmed) return
    const request = new AbortController()
    controller.current = request
    clearPreview(); setPhase('scanning'); setError(''); setClasses(null); setSignature(''); setSelected(''); setTrackId(''); setSelectedTrack(null); setTrackCheck('idle'); setParameters(null); setParameterValues({}); setParameterQuery(''); setParameterPage(0)
    try {
      const response = await apiRequest('/api/v1/vst3/scan', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: request.signal,
        body: JSON.stringify({ host_path: host, plugin_path: plugin, confirmed: true }),
      })
      const result = await response.json() as ScanResult
      if (!Array.isArray(result.classes) || !/^[0-9a-f]{64}$/.test(result.snapshot_signature)) throw new Error('Seznam efektů nelze načíst.')
      setClasses(result.classes); setSignature(result.snapshot_signature)
    } catch (reason) {
      if (!request.signal.aborted) setError(reason instanceof Error ? reason.message : 'Efekty se nepodařilo načíst.')
    } finally {
      if (!request.signal.aborted) setPhase(null)
      if (controller.current === request) controller.current = null
    }
  }
  async function loadParameters() {
    if (phase || !confirmed || !selected || !signature) return
    const request = new AbortController(); controller.current = request
    clearPreview(); setPhase('parameters'); setError(''); setParameters(null); setParameterValues({}); setParameterQuery(''); setParameterPage(0)
    try {
      const response = await apiRequest('/api/v1/vst3/parameters', { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: request.signal,
        body: JSON.stringify({ host_path: host, plugin_path: plugin, confirmed: true, class_id: selected, snapshot_signature: signature }) })
      const result: unknown = await response.json()
      if (!result || typeof result !== 'object' || !('class_id' in result) || result.class_id !== selected || !('snapshot_signature' in result) || result.snapshot_signature !== signature || !('parameters' in result) || !Array.isArray(result.parameters) || result.parameters.length > 1024) throw new Error('Parametry nelze ověřit.')
      const seen = new Set<number>()
      const loaded = result.parameters as VstParameter[]
      for (const item of loaded) {
        if (!item || !Number.isSafeInteger(item.id) || item.id < 0 || item.id > 0xffffffff || seen.has(item.id) || !Number.isSafeInteger(item.steps) || item.steps < 0 || item.steps > 1000000 || !Number.isSafeInteger(item.flags) || item.flags < 0 || typeof item.title !== 'string' || !item.title || item.title.length > 1024 || typeof item.unit !== 'string' || item.unit.length > 1024 || typeof item.editable !== 'boolean' || !Number.isFinite(item.current) || item.current < 0 || item.current > 1 || !Number.isFinite(item.default) || item.default < 0 || item.default > 1) throw new Error('Parametry nelze ověřit.')
        seen.add(item.id)
      }
      setParameters(loaded); setParameterValues(Object.fromEntries(loaded.map(item => [item.id, item.current])))
    } catch (reason) { if (!request.signal.aborted) setError(reason instanceof Error ? reason.message : 'Parametry se nepodařilo načíst.') }
    finally { if (!request.signal.aborted) setPhase(null); if (controller.current === request) controller.current = null }
  }
  const changedParameters = (parameters ?? []).filter(item => item.editable && parameterValues[item.id] !== item.current).map(item => ({ id: item.id, value: parameterValues[item.id] }))
  const editableParameters = (parameters ?? []).filter(item => item.editable)
  const query = parameterQuery.trim().toLocaleLowerCase('cs-CZ')
  const matchingParameters = editableParameters.filter(item => !query || item.title.toLocaleLowerCase('cs-CZ').includes(query) || String(item.id).includes(query))
  const parameterPageSize = 25
  const visibleParameters = matchingParameters.slice(parameterPage * parameterPageSize, (parameterPage + 1) * parameterPageSize)
  async function renderPreview() {
    const track = selectedTrack?.id === trackId && eligible(selectedTrack) && canAppend(selectedTrack) ? selectedTrack : null
    if (phase || trackCheck !== 'ready' || !previewConfirmed || !track || !selected || !signature) return
    const request = new AbortController()
    controller.current = request
    clearPreview(); setPhase('rendering'); setError('')
    try {
      const response = await apiRequest('/api/v1/vst3/preview', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: request.signal,
        body: JSON.stringify({ host_path: host, plugin_path: plugin, confirmed: true, class_id: selected,
          snapshot_signature: signature, artifact_id: track.id, expected_decision_sequence: track.decision_sequence, parameters: changedParameters, tail_seconds: tailSeconds }),
      })
      const count = response.headers.get('X-NewsRS-Clipped-Samples')
      const clipped = count === null ? NaN : Number(count)
      const delay = response.headers.get('X-NewsRS-Latency-Samples')
      const latency = delay === null ? NaN : Number(delay)
      if (response.headers.get('X-NewsRS-Source-Artifact') !== track.id || response.headers.get('X-NewsRS-Effect-Class') !== selected || response.headers.get('X-NewsRS-Tail-Seconds') !== String(tailSeconds) ||
          !Number.isSafeInteger(clipped) || clipped < 0 || !Number.isSafeInteger(latency) || latency < 0 || latency > 480000 || !response.headers.get('content-type')?.startsWith('audio/wav'))
        throw new Error('Odpověď náhledu nelze ověřit.')
      const audio = await response.blob()
      if (!audio.size || audio.size > 48_000 * 600 * 4 + 1024 * 1024) throw new Error('Zvukový náhled má neplatnou velikost.')
      if (request.signal.aborted) return
      const url = URL.createObjectURL(audio); previewUrl.current = url
      setPreview({ url, trackId: track.id, sequence: track.decision_sequence, title: track.title, clipped, latency })
    } catch (reason) {
      if (!request.signal.aborted) setError(reason instanceof Error ? reason.message : 'Náhled se nepodařilo vytvořit.')
    } finally {
      if (!request.signal.aborted) setPhase(null)
      if (controller.current === request) controller.current = null
    }
  }
  async function saveCopy() {
    if (!preview) return
    const track = selectedTrack?.id === preview.trackId && selectedTrack.decision_sequence === preview.sequence && eligible(selectedTrack) && canAppend(selectedTrack) ? selectedTrack : null
    if (phase || trackCheck !== 'ready' || !saveConfirmed || !track || !selected || !signature) return
    if (!globalThis.crypto?.randomUUID) { setError('Prohlížeč nedokáže vytvořit identifikátor pokusu.'); return }
    const id = saveRequest.current ?? globalThis.crypto.randomUUID()
    saveRequest.current = id; setLastSaveId(id); setPhase('saving'); setError(''); setSavedMessage('')
    try { sessionStorage.setItem(saveKey, id) } catch { /* The ID remains visible in this window. */ }
    try {
      const response = await apiRequest('/api/v1/vst3/render', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ host_path: host, plugin_path: plugin, confirmed: true, class_id: selected,
          snapshot_signature: signature, artifact_id: track.id, expected_decision_sequence: track.decision_sequence, parameters: changedParameters, tail_seconds: tailSeconds, request_id: id }) })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('artifact_id' in value) || typeof value.artifact_id !== 'string' ||
          !('request_id' in value) || value.request_id !== id || !('tail_seconds' in value) || value.tail_seconds !== tailSeconds ||
          !('status' in value) || !['draft','approved','rejected'].includes(String(value.status))) throw new Error('Výsledek uložení nelze ověřit.')
      setSavedMessage(value.status === 'draft' ? 'Kopie je uložená v knihovně. Před zařazením ji samostatně zkontrolujte a schvalte.' : 'Tento pokus už má uloženou kopii. Její aktuální stav ověřte v knihovně.')
      setSaveConfirmed(false); onSaved()
    } catch (reason) {
      setError(reason instanceof Error ? `${reason.message} Stav pokusu můžete ověřit níže.` : 'Uložení nelze ověřit.')
    } finally { setPhase(null) }
  }
  async function checkSaved() {
    if (!lastSaveId || phase) return
    setPhase('checking'); setError(''); setSavedMessage('')
    try {
      const response = await apiRequest(`/api/v1/vst3/render/${encodeURIComponent(lastSaveId)}`, { cache: 'no-store' })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('request_id' in value) || value.request_id !== lastSaveId || !('state' in value)) throw new Error('Stav nelze ověřit.')
      if (value.state === 'pending') {
        setSavedMessage('Uložení čeká na kontrolu. Otevřete přerušená VST3 uložení níže.'); return
      }
      if (value.state !== 'saved' || !('artifact_id' in value) || typeof value.artifact_id !== 'string') throw new Error('Stav nelze ověřit.')
      setSavedMessage('Kopie byla uložena. Její aktuální stav ověřte v knihovně.'); onSaved()
    } catch { setError('Uložení se zatím nepodařilo potvrdit. Zpracování může ještě probíhat; zkuste stav ověřit později.') }
    finally { setPhase(null) }
  }
  const current = classes?.find(item => item.class_id === selected)
  const availableTracks = tracks.filter(track => eligible(track) && canAppend(track))
  const currentTrack = trackCheck === 'ready' && selectedTrack?.id === trackId ? selectedTrack : null
  if (currentTrack && !availableTracks.some(track => track.id === currentTrack.id)) availableTracks.unshift(currentTrack)
  return <section className="panel articles-panel">
    <div className="panel-heading"><div className="heading-icon"><AudioLines size={20} aria-hidden /><h2>VST3 efekty · experiment</h2></div></div>
    {availability === 'checking' && <p className="article-content" role="status">Ověřuji dostupnost…</p>}
    {availability === 'unknown' && <p className="article-content" role="status">Dostupnost se nepodařilo ověřit.</p>}
    {availability === 'unavailable' && <p className="article-content" role="status">Na tomto systému není načítání VST3 dostupné. Ve Flatpaku vyžaduje funkční portál a dostupné soubory efektu; Windows se ještě připravují.</p>}
    {availability === 'available' && <form className="feed-form" onSubmit={scan}>
      <p>Na Linuxu můžete načíst seznam tříd ze zvoleného VST3 balíku. Načtení spustí nativní kód efektu v odděleném procesu; použijte důvěryhodný balík a předem sestavený hostitel.</p>
      <label htmlFor="vst3-host">Úplná cesta k hostiteli</label>
        <p>Ve Flatpaku musí být hostitel i balík efektu aplikaci dostupné pro čtení, například ve výchozí datové složce <code>~/.var/app/io.github.LucasHefi.NewsRS/data/newsrs/</code>. Souborové cesty zadávejte úplné.</p>
      <input id="vst3-host" value={host} disabled={!!phase} required onChange={event => { setHost(event.target.value); clear() }} />
      <label htmlFor="vst3-plugin">Úplná cesta k VST3 balíku</label>
      <input id="vst3-plugin" value={plugin} disabled={!!phase} required onChange={event => { setPlugin(event.target.value); clear() }} />
      <label className="form-checkbox"><input type="checkbox" checked={confirmed} disabled={!!phase} onChange={event => setConfirmed(event.target.checked)} /> Souhlasím s načtením vybraného nativního efektu.</label>
      <button className="subtle-button enabled-button" type="submit" disabled={!!phase || !confirmed || !host || !plugin}>Načíst efekty</button>
      {phase === 'scanning' && <p role="status">Načítám seznam v odděleném procesu…</p>}
      {error && <p role="alert" className="error-message">{error}</p>}
      {classes && classes.length === 0 && <p role="status">Balík neobsahuje žádnou rozpoznanou zvukovou třídu.</p>}
      {classes && classes.length > 0 && <>
        <label htmlFor="vst3-class">Nalezená třída</label>
        <select id="vst3-class" value={selected} disabled={!!phase} onChange={event => { setSelected(event.target.value); setParameters(null); setParameterValues({}); setParameterQuery(''); setParameterPage(0); clearPreview() }}>
          <option value="">Vyberte efekt</option>
          {classes.map(item => <option key={item.class_id} value={item.class_id}>{item.name}{item.vendor ? ` · ${item.vendor}` : ''}</option>)}
        </select>
        {current && <p>Identifikátor: <code>{current.class_id}</code>{current.version && <> · verze {current.version}</>}</p>}
        <p>Seznam sám neověřuje kompatibilitu. Vybraný stereo efekt lze použít na schválenou skladbu nebo schválenou upravenou kopii ze zobrazené stránky knihovny. Zvolená skladba zůstává vybraná i při změně stránky nebo filtru, dokud ji lze ověřit. Její stav se kontroluje přibližně po pěti sekundách; při samotném zpracování se schválení a soubor ověřují znovu. Postupně lze použít nejvýše čtyři efekty; každý krok vytvoří samostatnou kopii ke kontrole a schválení.</p>
        <button type="button" className="subtle-button enabled-button" disabled={!!phase || !current || !confirmed} onClick={() => void loadParameters()}>Načíst parametry efektu</button>
        {phase === 'parameters' && <p role="status">Načítám parametry v odděleném procesu…</p>}
        {parameters && <details><summary>Parametry efektu ({editableParameters.length} upravitelných)</summary>
          <p>Hodnoty jsou normalizované od 0 do 100 % podle efektu; neodpovídají přímo jednotkám jako dB. Ukládají se pouze změněné hodnoty. Změna některých parametrů může být efektem odmítnuta nebo změnit latenci.</p>
          {editableParameters.length === 0 ? <p>Efekt neposkytl upravitelné parametry.</p> : <><label htmlFor="vst3-parameter-search">Hledat parametr podle názvu nebo ID</label>
          <input id="vst3-parameter-search" type="search" maxLength={120} value={parameterQuery} disabled={!!phase} onKeyDown={event => { if (event.key === 'Enter') event.preventDefault() }} onChange={event => { setParameterQuery(event.target.value); setParameterPage(0) }} />
          <p role="status">Nalezeno: {matchingParameters.length} · změněno celkem: {changedParameters.length}</p>
          {!matchingParameters.length ? <p>Žádný parametr neodpovídá hledání.</p> : <><ul className="article-list">{visibleParameters.map(item => <li key={item.id}>
            <label htmlFor={`vst3-param-${item.id}`}>{item.title} · {Math.round((parameterValues[item.id] ?? item.current) * 1000) / 10} %</label>
            <input id={`vst3-param-${item.id}`} type="range" min={0} max={1} step={item.steps ? 1 / item.steps : 0.001} value={parameterValues[item.id] ?? item.current} disabled={!!phase} onChange={event => { const value = Number(event.target.value); setParameterValues(values => ({ ...values, [item.id]: value })); clearPreview(); setError('') }} />
            <button type="button" disabled={!!phase || parameterValues[item.id] === item.current} onClick={() => { setParameterValues(values => ({ ...values, [item.id]: item.current })); clearPreview(); setError('') }}>Vrátit hodnotu</button>
          </li>)}</ul><div className="feed-actions"><button type="button" disabled={!!phase || parameterPage === 0} onClick={() => setParameterPage(page => page - 1)}>Předchozí parametry</button><span>Strana {parameterPage + 1} z {Math.ceil(matchingParameters.length / parameterPageSize)}</span><button type="button" disabled={!!phase || (parameterPage + 1) * parameterPageSize >= matchingParameters.length} onClick={() => setParameterPage(page => page + 1)}>Další parametry</button></div></>}</>}
          {changedParameters.length > 128 && <p role="alert" className="error-message">Najednou lze změnit nejvýše 128 parametrů.</p>}
        </details>}
        {parameters && current && <Vst3ParameterSettings key={`${signature}:${selected}`} signature={signature} classId={selected}
          parameters={parameters} overrides={changedParameters} tailSeconds={tailSeconds} disabled={!!phase}
          onApply={(values, tail) => { setParameterValues(values); setTailSeconds(tail); clearPreview(); setError('') }} />}
        <label htmlFor="vst3-track">Skladba pro náhled</label>
        <select id="vst3-track" value={trackId} disabled={!!phase} onChange={event => { setSelectedTrack(null); setTrackCheck(event.target.value ? 'checking' : 'idle'); setTrackId(event.target.value); clearPreview() }}>
          <option value="">Vyberte skladbu</option>
          {trackId && !availableTracks.some(track => track.id === trackId) && <option value={trackId} disabled>Vybraná skladba se ověřuje nebo není dostupná</option>}
          {availableTracks.map(track => <option key={track.id} value={track.id}>{track.title} · {track.vst3_derivation ? 'VST3 kopie' : 'původní skladba'} · {track.id.slice(0, 8)}</option>)}
        </select>
        {!availableTracks.length && <p>Na této stránce knihovny není schválená skladba s aktuálním textem a zdrojem.</p>}
        {trackCheck === 'checking' && <p role="status">Ověřuji vybranou skladbu…</p>}
        {trackCheck === 'unavailable' && <p role="status">Vybranou skladbu se nepodařilo ověřit; náhled a další zpracování jsou pozastavené.</p>}
        {trackCheck === 'changed' && <p role="status">Vybraná skladba už není dostupná nebo schválená, případně se změnil její zdroj. Vyberte jinou skladbu.</p>}
        <label htmlFor="vst3-tail">Délka dozvuku za koncem skladby</label>
        <select id="vst3-tail" value={tailSeconds} disabled={!!phase} onChange={event => { setTailSeconds(Number(event.target.value)); clearPreview(); setError('') }}>
          <option value={0}>Bez dozvuku navíc</option>
          {Array.from({ length: 10 }, (_, index) => index + 1).map(value => <option key={value} value={value}>{value} s</option>)}
        </select>
        <label className="form-checkbox"><input type="checkbox" checked={previewConfirmed} disabled={!!phase || !currentTrack || !current} onChange={event => setPreviewConfirmed(event.target.checked)} /> Souhlasím se zpracováním kopie vybrané skladby tímto efektem.</label>
        <p>Náhled vyrovná zpoždění nahlášené efektem. Volitelný dozvuk přidá na vstup efektu ticho; jeho délku zvolte podle efektu a zkontrolujte poslechem. Výsledek včetně dozvuku může mít nejvýše 10 minut. Údaj o zpoždění závisí na správném hlášení efektu a jeho změna během zpracování se odmítne. Starší hostitel je nutné znovu sestavit. Náhled se sám neukládá do knihovny ani do playlistu. Po zavření stránky zmizí z přehrávače; pokud jej uložíte jako soubor, zůstane vám. Zpracování může po zavření stránky pokračovat ještě několik minut.</p>
        <button className="subtle-button enabled-button" type="button" disabled={!!phase || !previewConfirmed || !currentTrack || !current || changedParameters.length > 128} onClick={() => void renderPreview()}>Vytvořit náhled</button>
        {phase === 'rendering' && <p role="status">Připravuji náhled v odděleném procesu…</p>}
        {preview && trackCheck === 'ready' && <div><p role="status">Náhled: {preview.title} · vyrovnané zpoždění: {preview.latency.toLocaleString('cs-CZ')} vzorků · oříznutých vzorků: {preview.clipped.toLocaleString('cs-CZ')}</p>
          {preview.clipped > 0 && <p role="alert" className="error-message">Výstup efektu překročil povolený rozsah a část vzorků byla omezena. Zvuk může být zkreslený; upravte úroveň nebo nastavení efektu, vytvořte nový náhled a zkontrolujte jej poslechem.</p>}
          <audio controls preload="none" aria-label={`Náhled efektu: ${preview.title}`} src={preview.url} />
          <p><a className="subtle-button enabled-button" href={preview.url} download="NewsRS-VST3-nahled.wav">Uložit náhled WAV</a></p>
          <p>Pro uložení do knihovny se skladba znovu zpracuje stejným efektem; výsledek se proto může od náhledu lišit. Vznikne nový návrh s vazbou na původní skladbu; po odvolání jejího schválení nebude kopie připravená k přehrání v playlistu. Nejde o efekt v reálném čase.</p>
          <label className="form-checkbox"><input type="checkbox" checked={saveConfirmed} disabled={!!phase} onChange={event => setSaveConfirmed(event.target.checked)} /> Souhlasím s novým zpracováním a uložením kopie do knihovny.</label>
          <button className="subtle-button enabled-button" type="button" disabled={!!phase || !saveConfirmed || !!savedMessage} onClick={() => void saveCopy()}>Uložit upravenou kopii do knihovny</button>
        </div>}
      </>}
      {phase === 'saving' && <p role="status">Zpracovávám a ukládám novou kopii…</p>}
      {savedMessage && <p role="status">{savedMessage}</p>}
      {lastSaveId && <div><p>Identifikátor posledního pokusu: {lastSaveId}</p><button className="subtle-button enabled-button" type="button" disabled={!!phase} onClick={() => void checkSaved()}>Ověřit uložení kopie</button></div>}
    </form>}
  </section>
}
