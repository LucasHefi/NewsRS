import { SectionJump } from './SectionJump'
import { LoadingPlaceholder } from './LoadingPlaceholder'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Bot, Box, Sparkles } from 'lucide-react'
import { apiRequest } from './api'
import { AgentModelLicensePanel } from './AgentModelLicensePanel'
import { AgentModelTransferPanel } from './AgentModelTransferPanel'
import { AgentManualTransferCancelPanel } from './AgentManualTransferCancelPanel'
import { AgentModelPartialDiscardPanel } from './AgentModelPartialDiscardPanel'
import { AgentEngineImportPanel } from './AgentEngineImportPanel'

type SourceId = 'local_studio' | 'managed'
type ModelId = 'yue2-3b-q8_0' | 'yue2-3b-q5_k_m' | 'yue2-3b-q6_k'
type ModelFile = { name: string; variant: string; sha256: string; present: boolean; size_bytes: number | null; partial_bytes: number | null; expected_size_bytes: number; integrity: 'not_checked' }
type Source = { id: SourceId; detected: boolean; files: ModelFile[] }
type AceStatus = { detected: boolean; license_acknowledged: boolean; external_verifier_required: boolean; generation_available: boolean }
type Catalog = { repository: string; publisher: string; revision: string; model_url: string; upstream_url: string; license_id: string; license_url: string; engine_url: string; engine_revision: string; managed_engine_state: 'absent' | 'present' | 'unsafe' | 'unsupported'; download_supported?: boolean; removal_supported?: boolean; license_acknowledged: boolean; selected_source: SourceId; preference_revision: number; disk_free_bytes: number | null; disk_reserve_bytes: number; sources: Source[]; variants: { model: ModelId; variant: string; name: string; expected_size_bytes: number; sha256: string; sources: ({ id: SourceId; detected: boolean; removal_identity: string | null } & Omit<ModelFile, 'name' | 'variant' | 'sha256'>)[] }[]; alternatives: { name: string; variant: string; size_bytes: number; available: boolean }[]; download: { state: string; file: string | null; bytes: number; error: string | null; running: boolean; external: boolean; operation: 'download' | 'import' | null; model: ModelId | null } }
const sourceLabels: Record<SourceId, string> = { local_studio: 'Local Recording Studio', managed: 'Úložiště NewsRS' }
function bytes(size: number | null) {
  if (size === null) return 'není známo'
  const unit = size >= 1024 ** 3 ? 3 : size >= 1024 ** 2 ? 2 : size >= 1024 ? 1 : 0
  return `${(size / 1024 ** unit).toLocaleString('cs-CZ', { maximumFractionDigits: 2 })} ${['B', 'KiB', 'MiB', 'GiB'][unit]}`
}
function isCatalog(data: unknown): data is Catalog {
  if (!data || typeof data !== 'object') return false
  const value = data as Catalog
  const count = (n: unknown) => Number.isSafeInteger(n) && Number(n) >= 0
  const optionalCount = (n: unknown) => n === null || count(n)
  const text = (n: unknown) => typeof n === 'string' && n.length > 0
  const digest = (n: unknown) => typeof n === 'string' && /^[a-f0-9]{64}$/.test(n)
  const file = (f: Pick<ModelFile, 'present' | 'size_bytes' | 'partial_bytes' | 'expected_size_bytes' | 'integrity'>) => !!f && typeof f === 'object' && typeof f.present === 'boolean' &&
    optionalCount(f.size_bytes) && optionalCount(f.partial_bytes) && count(f.expected_size_bytes) &&
    f.expected_size_bytes > 0 && f.integrity === 'not_checked'
  const models = ['yue2-3b-q8_0', 'yue2-3b-q5_k_m', 'yue2-3b-q6_k']
  const download = value.download
  return [value.repository, value.publisher, value.revision, value.model_url, value.upstream_url, value.license_id, value.license_url, value.engine_url, value.engine_revision].every(text) &&
    ['local_studio', 'managed'].includes(value.selected_source) && count(value.preference_revision) &&
    optionalCount(value.disk_free_bytes) && count(value.disk_reserve_bytes) && typeof value.license_acknowledged === 'boolean' &&
    ['absent', 'present', 'unsafe', 'unsupported'].includes(value.managed_engine_state) &&
    (value.download_supported === undefined || typeof value.download_supported === 'boolean') &&
    (value.removal_supported === undefined || typeof value.removal_supported === 'boolean') &&
    Array.isArray(value.sources) && value.sources.length === 2 && value.sources.every((source, i) =>
      !!source && source.id === (i === 0 ? 'local_studio' : 'managed') && typeof source.detected === 'boolean' &&
      Array.isArray(source.files) && source.files.length === 2 && source.files.every(f => file(f) && text(f.name) && text(f.variant) && digest(f.sha256))) &&
    Array.isArray(value.variants) && value.variants.length === models.length &&
    new Set(value.variants.map(v => v?.model)).size === models.length && value.variants.every(v =>
      !!v && models.includes(v.model) && text(v.name) && text(v.variant) && digest(v.sha256) && count(v.expected_size_bytes) && v.expected_size_bytes > 0 &&
      Array.isArray(v.sources) && v.sources.length === 2 && v.sources.every((source, i) => !!source && source.id === value.sources[i].id &&
        typeof source.detected === 'boolean' && file(source) && (source.removal_identity === null || digest(source.removal_identity)))) &&
    Array.isArray(value.alternatives) && value.alternatives.every(v => !!v && text(v.name) && text(v.variant) && count(v.size_bytes) && typeof v.available === 'boolean') &&
    !!download && typeof download === 'object' && ['idle', 'starting', 'downloading', 'copying', 'retrying', 'verifying', 'complete', 'cancelled', 'failed', 'external', 'unknown'].includes(download.state) &&
    typeof download.running === 'boolean' && typeof download.external === 'boolean' && count(download.bytes) &&
    (download.file === null || text(download.file)) && (download.error === null || typeof download.error === 'string') &&
    (download.operation === null || download.operation === 'download' || download.operation === 'import') &&
    (download.model === null || models.includes(download.model))
}

function remainingBytes(files: ModelFile[]): number | null {
  let total = 0
  for (const file of files) {
    if (!Number.isSafeInteger(file.expected_size_bytes) || file.expected_size_bytes <= 0) return null
    if (file.present) {
      if (file.size_bytes !== file.expected_size_bytes) return null
    } else {
      const partial = file.partial_bytes ?? 0
      if (!Number.isSafeInteger(partial) || partial < 0 || partial > file.expected_size_bytes) return null
      total += file.expected_size_bytes - partial
    }
  }
  return Number.isSafeInteger(total) ? total : null
}

function validActionResult(path: string, payload: object | null, value: unknown): boolean {
  if (!value || typeof value !== 'object') return false
  const v = value as Record<string, unknown>, p = payload as Record<string, unknown> | null
  const count = (n: unknown) => Number.isSafeInteger(n) && Number(n) >= 0
  if (path === '/api/v1/models/acknowledgment') return v.acknowledged === true && typeof v.revision === 'string'
  if (path === '/api/v1/models/engine/import-local') return typeof v.created === 'boolean'
  if (path.startsWith('/api/v1/models/verify/')) { const parsed = new URL(path, window.location.origin); return v.source === parsed.pathname.split('/').at(-1) && v.model === parsed.searchParams.get('model') && typeof v.verified_at === 'string' && Number.isFinite(Date.parse(v.verified_at)) }
  if (path === '/api/v1/models/select') return v.source === p?.source && count(v.preference_revision)
  if (path === '/api/v1/models/download' || path === '/api/v1/models/import-local') return v.started === true
  if (path === '/api/v1/models/download/cancel') return v.cancel_requested === true
  if (path === '/api/v1/models/download/reset') return count(v.removed_bytes)
  if (path === '/api/v1/models/managed/remove') return v.model === p?.model && count(v.removed_bytes)
  return false
}

export function ModelsPanel({ initialModel, onOpenAce }: { initialModel?: string; onOpenAce: () => void }) {
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [model, setModel] = useState<ModelId>(initialModel === 'yue2-3b-q5_k_m' || initialModel === 'yue2-3b-q6_k' ? initialModel : 'yue2-3b-q8_0')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [busyLabel, setBusyLabel] = useState('')
  const [accepted, setAccepted] = useState(false)
  const [resetConfirmed, setResetConfirmed] = useState(false)
  const [removeIdentity, setRemoveIdentity] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [loadError, setLoadError] = useState('')
  const [pollError, setPollError] = useState(false)
  const checkedAt = useRef<number | null>(null)
  const [needsReview, setNeedsReview] = useState(false)
  const [notice, setNotice] = useState('')
  const [ace, setAce] = useState<AceStatus | null>(null)
  const [aceError, setAceError] = useState(false)
  const [aceRefresh, setAceRefresh] = useState(0)
  const sequence = useRef(0)
  const inFlight = useRef(false)
  const load = useCallback(async (signal?: AbortSignal, quiet = false, confirmReview = false) => {
    const request = ++sequence.current
    if (!quiet) setLoading(true)
    const requestSignal = signal ? AbortSignal.any([signal, AbortSignal.timeout(2000)]) : AbortSignal.timeout(2000)
    try {
      const response = await apiRequest('/api/v1/models', { signal: requestSignal, cache: 'no-store' })
      const data: unknown = await response.json()
      requestSignal.throwIfAborted()
      if (!isCatalog(data)) throw new Error('Odpověď serveru není platná.')
      if (!signal?.aborted && request === sequence.current) { setCatalog(current => JSON.stringify(current) === JSON.stringify(data) ? current : data); checkedAt.current = Date.now(); setPollError(false); setLoadError(''); if (confirmReview) { setNeedsReview(false); setError('') } }
    } catch (err) {
      if (!signal?.aborted && request === sequence.current) {
        setPollError(true)
        if (!quiet) setLoadError(err instanceof DOMException && err.name === 'TimeoutError' ? 'Načítání modelů trvalo příliš dlouho. Zkuste to znovu.' : err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Modely nelze načíst.')
      }
    }
    finally { if (!signal?.aborted && request === sequence.current) setLoading(false) }
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    const refresh = () => { if (!document.hidden && !inFlight.current) void load(controller.signal, true) }
    const timer = window.setInterval(refresh, 2500)
    document.addEventListener('visibilitychange', refresh)
    return () => { controller.abort(); window.clearInterval(timer); document.removeEventListener('visibilitychange', refresh) }
  }, [load])
  useEffect(() => {
    const controller = new AbortController()
    setAce(null); setAceError(false)
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])
    void (async () => {
      try {
        const response = await apiRequest('/api/v1/music/runtime', { cache:'no-store', signal })
        const data: unknown = await response.json()
        if (!data || typeof data !== 'object' || !('generation_available' in data) || typeof data.generation_available !== 'boolean' ||
            !('acestep' in data) || !data.acestep || typeof data.acestep !== 'object' ||
            !('detected' in data.acestep) || typeof data.acestep.detected !== 'boolean' ||
            !('license_acknowledged' in data.acestep) || typeof data.acestep.license_acknowledged !== 'boolean' ||
            !('external_verifier_required' in data.acestep) || typeof data.acestep.external_verifier_required !== 'boolean') throw new Error('invalid runtime')
        signal.throwIfAborted()
        setAce({ detected:data.acestep.detected, license_acknowledged:data.acestep.license_acknowledged,
          external_verifier_required:data.acestep.external_verifier_required, generation_available:data.generation_available })
      } catch { if (!controller.signal.aborted) setAceError(true) }
    })()
    return () => controller.abort()
  }, [aceRefresh])
  async function action(path: string, payload: object | null, message: string) {
    if (inFlight.current || needsReview || pollError) return
    const label = path.includes('/verify/') ? 'Ověřuji soubory modelu…'
      : path.endsWith('/engine/import-local') ? 'Ověřuji a přebírám místní engine…'
      : path.endsWith('/select') ? 'Ukládám výběr zdroje…'
      : path.endsWith('/acknowledgment') ? 'Ukládám potvrzení…'
      : path.endsWith('/download/cancel') ? 'Odesílám žádost o zastavení…'
      : path.endsWith('/download/reset') ? 'Odstraňuji rozpracované soubory…'
      : path.endsWith('/managed/remove') ? 'Odstraňuji vybranou variantu…'
      : path.endsWith('/import-local') ? 'Zahajuji převzetí modelu…'
      : 'Zahajuji stahování modelu…'
    inFlight.current = true; sequence.current++; setBusyLabel(label); setBusy(true); setError(''); setNotice('')
    try {
      const longCheck = path.includes('/verify/') || path.endsWith('/engine/import-local') || path.endsWith('/select')
      const response = await fetch(path, { method: 'POST', signal: AbortSignal.timeout(longCheck ? 120000 : 10000), ...(payload === null ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }) })
      if (!response.ok) {
        const value: unknown = await response.json().catch(() => null)
        throw new Error(value && typeof value === 'object' && 'detail' in value && typeof value.detail === 'string' ? value.detail : 'Požadavek se nepodařilo potvrdit.')
      }
      const value: unknown = await response.json()
      if (!validActionResult(path, payload, value)) throw new Error('Odpověď není platná.')
      setNotice(message); await load(undefined, true)
    } catch (err) {
      setNeedsReview(true)
      setError(`${err instanceof Error && !(err instanceof TypeError) && !(err instanceof DOMException) && !(err instanceof SyntaxError) ? err.message : 'Odpověď chybí, je nečitelná nebo vypršel časový limit.'} Výsledek nemusí být známý; před dalším pokusem obnovte stav modelů. Operace může ještě dobíhat.`)
    } finally { inFlight.current = false; setBusy(false); setBusyLabel('') }
  }
  const blocked = busy || pollError || needsReview
  const download = catalog?.download
  const downloadSupported = catalog?.download_supported ?? (catalog?.managed_engine_state !== 'unsupported')
  const variant = catalog?.variants.find(item => item.model === model)
  const modelSources = catalog && variant ? catalog.sources.map((source, i) => ({ ...source, detected: variant.sources[i].detected, files: [{ ...variant.sources[i], name: variant.name, variant: variant.variant, sha256: variant.sha256 }, source.files[1]] })) : []
  const remaining = modelSources[1] ? remainingBytes(modelSources[1].files) : null
  const activeVariant = catalog?.variants.find(item => item.model === download?.model)
  const activeFileSize = download?.file === activeVariant?.name ? activeVariant?.expected_size_bytes
    : catalog?.sources[1]?.files.find(file => file.name === download?.file)?.expected_size_bytes
  const progress = download && ['downloading', 'copying'].includes(download.state) && Number.isSafeInteger(download.bytes) && download.bytes >= 0 &&
    typeof activeFileSize === 'number' && Number.isSafeInteger(activeFileSize) && activeFileSize > 0 && download.bytes <= activeFileSize
    ? { value: download.bytes, max: activeFileSize } : null
  const phaseText = download?.running ? `${download.state === 'unknown' ? 'Stav přípravy modelů nelze ověřit; zkuste jej znovu načíst.' : download.external ? 'Příprava modelů probíhá v jiné instanci aplikace.' : download.state === 'verifying' ? 'Ověřuji soubor' : download.state === 'starting' ? 'Připravuji soubory' : download.state === 'retrying' ? 'Spojení se přerušilo, zkouším navázat' : download.state === 'copying' ? 'Kopíruji místní soubor' : 'Stahuji'}${download.file ? `: ${download.file}` : ''}` : ''
  const phaseAnnouncement = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const target = phaseAnnouncement.current
    if (!target) return
    target.textContent = ''
    if (!phaseText) return
    // Let the live region enter the accessibility tree before announcing.
    const announce = window.setTimeout(() => { target.textContent = phaseText }, 100)
    const clear = window.setTimeout(() => { target.textContent = '' }, 2000)
    return () => { window.clearTimeout(announce); window.clearTimeout(clear) }
  }, [phaseText])
  return <>
    <div className="text-page-heading"><div className="page-heading"><h1>Modely</h1><p>Ověřte dostupnost hudebních modelů a připravte soubory pro generování.</p></div><SectionJump /></div>
    <div className="model-workspace">
    <nav className="model-index panel" aria-label="Modely a jejich správa"><h2>Modely a správa</h2><a href="#model-yue"><Box size={18} aria-hidden />YuE2 3B</a><a href="#model-ace"><Sparkles size={18} aria-hidden />ACE-Step 1.5 Turbo</a><a href="#agent-model-license"><Bot size={18} aria-hidden />Agentní správa modelů</a></nav>
    <div className="model-content">
    <section className="panel articles-panel" aria-labelledby="model-yue"><div className="panel-heading model-main-heading"><div className="heading-icon"><Box size={20} aria-hidden /><h2 id="model-yue" tabIndex={-1}>YuE2 3B</h2></div><div className="model-heading-actions">{catalog && <label>Varianta vah <select value={model} disabled={blocked || download?.running} onChange={event => { setModel(event.target.value as ModelId); setResetConfirmed(false); setRemoveIdentity(null) }}>{catalog.variants.map(item => <option key={item.model} value={item.model}>{item.variant}{item.model !== 'yue2-3b-q8_0' ? ' · experimentální' : ''}</option>)}</select></label>}<button type="button" className="subtle-button enabled-button" aria-disabled={busy || loading} onClick={() => { if (!busy && !loading) void load(undefined, false, true) }}>Obnovit</button></div></div><div className="article-content">
      {loading && !catalog && <LoadingPlaceholder label="Načítám modely…" />}{busy && <p role="status">{busyLabel}</p>}{pollError && <p role="alert" className="error-message">Stav se nyní nedaří aktualizovat; zobrazené údaje mohou být zastaralé.{checkedAt.current !== null && ` Poslední úspěšná aktualizace ${new Date(checkedAt.current).toLocaleTimeString('cs-CZ')}.`}</p>}{loadError && <p role="alert" className="error-message">{loadError}</p>}{error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}
      <div ref={phaseAnnouncement} className="sr-only" role="log" aria-live="polite" aria-atomic="true" />
      <p className="model-phase-status" role="group" aria-label={phaseText || undefined} tabIndex={phaseText ? 0 : -1}><span aria-hidden="true">{phaseText}</span></p>
      {catalog && <>
        {model !== 'yue2-3b-q8_0' ? <p>Varianta se volí také u jednotlivého generování. Q5_K_M a Q6_K prošly jednou krátkou zkouškou na Linuxu s RTX 3070; kvalita zpěvu a delší běh zatím ověřené nejsou.</p> : <details className="model-variant-note"><summary>Informace o variantách</summary><p>Varianta se volí také u jednotlivého generování. Q5_K_M a Q6_K prošly jednou krátkou zkouškou na Linuxu s RTX 3070; kvalita zpěvu a delší běh zatím ověřené nejsou.</p></details>}
        <div className="model-info-grid"><section className="model-info-card model-storage-card" aria-labelledby="model-storage-info">
        <h3 id="model-storage-info">Úložiště a dostupné zdroje</h3>
        <ul className="article-list model-source-list">{modelSources.map(source => <li key={source.id}><div className="feed-row-title"><strong>{sourceLabels[source.id]}</strong><span className="tag">{catalog.selected_source === source.id ? 'Vybráno' : 'Nevybráno'}</span></div>
          <p>{source.detected ? 'Hlavní soubory a engine nalezeny; knihovny a integritu ověřte.' : 'Některé soubory nebo engine chybí.'}</p>
          <div className="model-source-actions"><details><summary>Podrobnosti o souborech</summary><ul>{source.files.map(file => <li key={file.name}>{file.name} · {bytes(file.expected_size_bytes)} · {file.present ? 'soubor nalezen, aktuální stav integrity není znám' : file.partial_bytes !== null ? `rozpracováno ${bytes(file.partial_bytes)}` : 'chybí'}</li>)}</ul></details>
          <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={blocked || !source.detected} onClick={() => void action(`/api/v1/models/verify/${source.id}?model=${encodeURIComponent(model)}`, null, `Kontrola ${sourceLabels[source.id]} prošla. Před generováním se soubory ověří znovu.`)}>Ověřit soubory</button>{catalog.selected_source !== source.id && <button type="button" className="subtle-button enabled-button" disabled={blocked || !source.detected || !catalog.license_acknowledged} onClick={() => void action('/api/v1/models/select', { source: source.id, model, expected_revision: catalog.preference_revision }, `Vybráno: ${sourceLabels[source.id]}.`)}>Použít tento zdroj</button>}</div></div>
        </li>)}</ul>
        <details className="model-disk-details"><summary>Odhad úložiště: volné {bytes(catalog.disk_free_bytes)} · zbývá {bytes(remaining)} · rezerva {bytes(catalog.disk_reserve_bytes)}</summary><p>Potřebné soubory celkem: {bytes(modelSources[0]?.files.reduce((sum, file) => sum + file.expected_size_bytes, 0) ?? null)}. Místo včetně rezervy se znovu ověří při zahájení přípravy. Odhad předpokládá, že nalezené a rozpracované soubory jsou platné; jejich integrita se ověřuje při přípravě.</p></details>
        {!pollError && remaining !== null && catalog.disk_free_bytes !== null && catalog.disk_free_bytes < remaining + catalog.disk_reserve_bytes && <p role="status" className="error-message">Podle poslední kontroly nemusí být v cílovém úložišti dost místa pro zbývající soubory a rezervu.</p>}
        </section><section className="model-info-card" aria-labelledby="model-license-info"><h3 id="model-license-info">Licenční podmínky</h3>
        <p>Vydavatel převedených vah uvádí <a href={catalog.license_url} target="_blank" rel="noopener noreferrer">{catalog.license_id}</a>. Před použitím zkontrolujte všechny podmínky modelu, zdrojů a zamýšleného použití. Potvrzení níže samo nezakládá oprávnění ke komerčnímu využití ani nedokládá původ místní kopie.</p>
        {catalog.license_acknowledged ? <p>Seznámení s podmínkami této konkrétní revize je zaznamenáno.</p> : <div><label><input type="checkbox" checked={accepted} disabled={blocked} onChange={event => setAccepted(event.target.checked)} /> Seznámil/a jsem se s podmínkami této konkrétní verze modelu.</label> <button type="button" className="subtle-button enabled-button" disabled={blocked || !accepted} onClick={() => void action('/api/v1/models/acknowledgment', { acknowledge: true }, 'Potvrzení bylo uloženo pro tuto revizi modelu.')}>Uložit potvrzení</button></div>}
        </section>
        {modelSources.filter(source => source.id === catalog.selected_source).map(source => <section key={source.id} className="model-file-overview" aria-labelledby="model-files-title"><h3 id="model-files-title">Soubory vybraného zdroje</h3><p>{sourceLabels[source.id]} · samotná přítomnost souboru nepotvrzuje jeho integritu.</p><ul>{source.files.map(file => <li key={file.name}><span>{file.name}</span><span>Očekáváno {bytes(file.expected_size_bytes)}</span><span>{file.present ? 'Nalezen · integrita neověřena' : file.partial_bytes !== null ? `Rozpracováno ${bytes(file.partial_bytes)}` : 'Chybí'}</span></li>)}</ul></section>)}
        </div>
        <section className="model-info-card" aria-labelledby="model-source-info"><h3 id="model-source-info">Zdroj modelu a engine</h3>
        <p>Model: <a href={catalog.upstream_url} target="_blank" rel="noopener noreferrer">Multimodal Art Projection (MAP)</a> · GGUF: <a href={catalog.model_url} target="_blank" rel="noopener noreferrer">{catalog.publisher}, konkrétní revize</a>.</p>
        <p>Engine: <a href={catalog.engine_url} target="_blank" rel="noopener noreferrer">yue2.cpp</a> · místní zdrojový checkout {catalog.engine_revision.slice(0, 12)} · Vulkan. Binární soubory se ověřují podle uložených součtů, jejich sestavení z uvedené revize nebylo nezávisle prokázáno. Zkoušeno na Linuxu s NVIDIA RTX 3070; nejde o záruku kompatibility jiného zařízení.</p>
        <p>{catalog.managed_engine_state === 'present' ? 'Kopie enginu v úložišti NewsRS je nalezena; před generováním se znovu kontrolují součty.' : catalog.managed_engine_state === 'unsafe' ? 'Kopii enginu v úložišti NewsRS nelze bezpečně použít. Nebude automaticky přepsána.' : catalog.managed_engine_state === 'unsupported' ? 'Převzetí enginu není v tomto systému zatím dostupné.' : 'Engine se zatím používá z Local Recording Studio; vlastní kopie v NewsRS chybí.'}</p>
        <button type="button" className="subtle-button enabled-button" disabled={blocked || ['unsafe', 'unsupported'].includes(catalog.managed_engine_state)} onClick={() => void action('/api/v1/models/engine/import-local', null, 'Kopie enginu je ověřená a připravená v úložišti NewsRS.')}>{catalog.managed_engine_state === 'present' ? 'Zkontrolovat kopii enginu' : 'Převzít ověřený místní engine'}</button>
        </section>
        <h3>Příprava souborů</h3>
        {catalog.managed_engine_state === 'unsupported' ? <p role="status">{downloadSupported ? 'Soubory modelu a VAE lze připravit stažením, ale generování a převzetí místního enginu zde zatím nejsou dostupné.' : 'Stahování, převzetí a odstraňování spravovaných modelů nejsou v tomto systému zatím dostupné.'}</p> : <p>Zvolenou variantu a společný VAE lze stáhnout ze sítě nebo převzít z Local Recording Studio, pokud je tam máte. Obojí lze po přerušení opakovat; hotové soubory se nepřepisují. Pro provoz bez Local Recording Studio je nutné samostatně převzít i engine a vybrat úložiště NewsRS.</p>}
        {download?.running ? <>{!progress && ['downloading', 'copying', 'retrying'].includes(download.state) && <p>Poslední hlášené množství: {bytes(download.bytes)}.</p>}{!download.external && <button type="button" className="subtle-button enabled-button" disabled={blocked} onClick={() => void action('/api/v1/models/download/cancel', null, 'Požádáno o zastavení. Rozpracovaný soubor zůstane pro pokračování.')}>Zastavit přípravu</button>}</> : <div className="feed-actions"><button type="button" className="primary-button" disabled={blocked || !catalog.license_acknowledged || !downloadSupported} onClick={() => void action('/api/v1/models/download', { model }, 'Stahování se připravuje.')}>Stáhnout nebo pokračovat</button><button type="button" className="subtle-button enabled-button" disabled={blocked || !catalog.license_acknowledged || catalog.managed_engine_state === 'unsupported'} onClick={() => void action('/api/v1/models/import-local', { model }, 'Převzetí místních modelových souborů se připravuje.')}>Převzít místní modely</button></div>}
        {progress && <div><span>Průběh aktuálního souboru</span> <progress key={`${download?.model}:${download?.file}:${download?.state}`} className="model-file-progress" id="model-file-progress" value={progress.value} max={progress.max} aria-hidden="true" /> <span className="model-progress-value" tabIndex={0} aria-label={`Průběh aktuálního souboru: ${bytes(progress.value)} z ${bytes(progress.max)}`}>{Math.floor(100 * progress.value / progress.max)} % · {bytes(progress.value)} z {bytes(progress.max)}</span><p>Po dokončení přenosu se soubor ještě ověří.</p></div>}
        {!download?.running && download?.state === 'complete' && download?.model === model && variant?.sources[1]?.present && <p role="status">Soubory v úložišti NewsRS byly zkontrolovány. {catalog.selected_source === 'managed' ? 'Tento zdroj je vybraný.' : 'Pro použití zvolte tento zdroj.'}</p>}{!download?.running && download?.state === 'cancelled' && download?.model === model && <p>Příprava souborů byla zastavena; lze v ní pokračovat.</p>}{download?.error && download.model === model && <p className="error-message" role="alert">{download.error}</p>}
        {downloadSupported && !download?.running && modelSources[1]?.files.some(file => file.partial_bytes !== null) && <details><summary>Začít přípravu souborů znovu</summary><p>Odstraní se rozpracovaná část vybrané varianty a společného VAE v úložišti NewsRS. Hotové soubory zůstanou zachovány.</p><label><input type="checkbox" checked={resetConfirmed} disabled={blocked} onChange={event => setResetConfirmed(event.target.checked)} /> Chci odstranit rozpracované části.</label> <button type="button" className="subtle-button enabled-button" disabled={blocked || !resetConfirmed} onClick={() => { setResetConfirmed(false); void action('/api/v1/models/download/reset', { confirm: true, model }, 'Rozpracované části byly odstraněny.') }}>Odstranit rozpracované části</button></details>}
        {(catalog.removal_supported ?? catalog.managed_engine_state !== 'unsupported') && !download?.running && variant?.sources[1]?.removal_identity && <details><summary>Odstranit tuto variantu z NewsRS</summary><p>Odstraní se pouze soubor {variant.name} ({bytes(variant.sources[1].size_bytes)}) z úložiště NewsRS. Společný VAE, engine, soubory Local Recording Studio a hotové skladby zůstanou. Pro opětovné použití bude nutné variantu znovu připravit. Nejprve ukončete hudební dohled a dokončete nebo zrušte čekající úlohy této varianty.</p>
          <label><input type="checkbox" checked={removeIdentity === variant.sources[1].removal_identity} disabled={blocked} onChange={event => setRemoveIdentity(event.target.checked ? variant.sources[1].removal_identity : null)} /> Chci odstranit uvedenou variantu.</label>{removeIdentity && removeIdentity !== variant.sources[1].removal_identity && <p role="alert">Soubor se změnil; zkontrolujte jej a potvrďte znovu.</p>}
          <button type="button" className="subtle-button enabled-button" disabled={blocked || !removeIdentity || removeIdentity !== variant.sources[1].removal_identity} onClick={() => { const identity = removeIdentity; setRemoveIdentity(null); void action('/api/v1/models/managed/remove', { confirm: true, model, expected_identity: identity }, 'Varianta byla odstraněna z úložiště NewsRS.') }}>Odstranit variantu</button></details>}
      </>}
    </div></section>
    <section className="panel articles-panel" aria-labelledby="model-ace"><div className="panel-heading"><div className="heading-icon"><Box size={20} aria-hidden /><h2 id="model-ace" tabIndex={-1}>ACE-Step 1.5 Turbo · experimentální</h2></div></div><div className="article-content">
      <p>Prostředí ACE-Step se zatím připravuje samostatně; NewsRS je automaticky nestahuje ani neinstaluje. Připojení a potvrzení podmínek nastavíte v Generování.</p>
      {aceError ? <p role="alert" className="error-message">Stav ACE-Step se nepodařilo načíst.</p> : !ace ? <p role="status">Ověřuji dostupnost ACE-Step…</p> : <>
        <p>{!ace.generation_available ? 'Generování hudby není v tomto systému zatím dostupné.' : ace.detected ? 'Prostředí prošlo základní kontrolou dostupnosti. Přesné soubory a jejich integrita se ověřují před použitím.' : ace.external_verifier_required ? 'Prostředí se nepodařilo potvrdit; může chybět cesta nebo běžící externí hudební dohled.' : 'Připravené prostředí nebylo nalezeno.'}</p>
        <p>{ace.license_acknowledged ? 'Seznámení s podmínkami této revize modelu je zaznamenáno.' : 'Seznámení s podmínkami této revize modelu zatím není zaznamenáno.'}</p>
      </>}
      <div className="feed-actions"><button type="button" className="subtle-button enabled-button" onClick={() => setAceRefresh(value => value + 1)}>Znovu ověřit ACE-Step</button><button type="button" className="primary-button" onClick={onOpenAce}>Nastavit ACE-Step v Generování</button></div>
    </div></section>
    <div id="model-agent"><AgentModelLicensePanel />
    <AgentModelTransferPanel />
    <AgentManualTransferCancelPanel />
    <AgentModelPartialDiscardPanel />
    <AgentEngineImportPanel /></div>
    </div></div>
  </>
}
