import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { ImagePlus } from 'lucide-react'
import { apiRequest } from './api'
import { SceneSlideshow, type SceneItem as Item, type SceneTransition } from './SceneSlideshow'
import { SceneOverlays, type SceneOverlay } from './SceneOverlays'
import { SceneTextLayers, type SceneTextLayer } from './SceneTextLayers'
import { ObsSceneCreate } from './ObsSceneCreate'
import { ObsPlaylistSync } from './ObsPlaylistSync'
import { ObsSceneControl, type ObsSceneTarget } from './ObsSceneControl'

type Asset = { id: string; title: string; media_type: string; size_bytes: number; created_at: string }
type Scene = { id: string; revision: number; name: string; transition: SceneTransition; items: Item[]; overlays: SceneOverlay[]; text_layers?: SceneTextLayer[]; created_at: string; updated_at: string }
type History = { sequence: number; name: string; created_at: string; origin?: 'agent' | 'unknown' }
const isScene = (value: unknown): value is Scene => !!value && typeof value === 'object' && 'id' in value && typeof value.id === 'string' && 'revision' in value && Number.isInteger(value.revision) && 'name' in value && typeof value.name === 'string' && 'transition' in value && (value.transition === 'cut' || value.transition === 'fade') && 'items' in value && Array.isArray(value.items) && 'overlays' in value && Array.isArray(value.overlays) && (!('text_layers' in value) || Array.isArray(value.text_layers))
const maxFile = 1024 ** 3
const payloadItems = (items: Item[]) => items.map(({ asset_id, duration_seconds, fit, caption }) => ({ asset_id, duration_seconds, fit, caption }))
const payloadOverlays = (overlays: SceneOverlay[]) => overlays.map(({ asset_id, x_percent, y_percent, width_percent, opacity_percent }) => ({ asset_id, x_percent, y_percent, width_percent, opacity_percent }))

export function VisualScenes({ onDirtyChange }: { onDirtyChange: (dirty: boolean) => void }) {
  const [assets, setAssets] = useState<Asset[]>([])
  const [assetPage, setAssetPage] = useState(0)
  const [scenes, setScenes] = useState<Scene[]>([])
  const [scenePage, setScenePage] = useState(0)
  const [sceneSearchInput, setSceneSearchInput] = useState('')
  const [sceneSearch, setSceneSearch] = useState('')
  const [assetId, setAssetId] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [fileKey, setFileKey] = useState(0)
  const [name, setName] = useState('')
  const [items, setItems] = useState<Item[]>([])
  const [overlays, setOverlays] = useState<SceneOverlay[]>([])
  const [textLayers, setTextLayers] = useState<SceneTextLayer[]>([])
  const [transition, setTransition] = useState<SceneTransition>('cut')
  const [baseline, setBaseline] = useState('{"name":"","items":[],"overlays":[],"text_layers":[],"transition":"cut"}')
  const [selected, setSelected] = useState<Scene | null>(null)
  const [history, setHistory] = useState<History[] | null>(null)
  const [historyPage, setHistoryPage] = useState(0)
  const [stagedHistory, setStagedHistory] = useState<number | null>(null)
  const [preview, setPreview] = useState(false)
  const [showCurrent, setShowCurrent] = useState(false)
  const [obsAudio, setObsAudio] = useState<{ name: string; audioPort: number } | null>(null)
  const [obsTarget, setObsTarget] = useState<ObsSceneTarget | null>(null)
  const [loading, setLoading] = useState(true)
  const [mediaAvailable, setMediaAvailable] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)
  const [uncertain, setUncertain] = useState<{ id: string; name: string; creating: boolean } | null>(null)
  const [review, setReview] = useState<Scene[] | null>(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const active = useRef(false)
  const requestNumber = useRef(0)
  const fingerprint = useMemo(() => JSON.stringify({ name, items: payloadItems(items), overlays: payloadOverlays(overlays), text_layers: textLayers, transition }), [name, items, overlays, textLayers, transition])
  const dirty = fingerprint !== baseline || file !== null || uncertain !== null
  const invalidOverlays = overlays.some(layer => ![layer.x_percent, layer.y_percent, layer.width_percent, layer.opacity_percent].every(Number.isInteger) || layer.x_percent < 0 || layer.x_percent > 100 || layer.y_percent < 0 || layer.y_percent > 100 || layer.width_percent < 1 || layer.width_percent > 100 || layer.opacity_percent < 1 || layer.opacity_percent > 100)
  const invalidTextLayers = textLayers.some(layer => !layer.content.trim() || Array.from(layer.content).length > 300 || layer.content.includes('\0') || !/^#[0-9a-f]{6}$/i.test(layer.color) || ![layer.x_percent, layer.y_percent, layer.width_percent, layer.size_percent, layer.opacity_percent].every(Number.isInteger) || layer.x_percent < 0 || layer.x_percent > 100 || layer.y_percent < 0 || layer.y_percent > 100 || layer.width_percent < 1 || layer.width_percent > 100 || layer.size_percent < 1 || layer.size_percent > 12 || layer.opacity_percent < 1 || layer.opacity_percent > 100)
  useEffect(() => { onDirtyChange(dirty) }, [dirty, onDirtyChange])
  useEffect(() => {
    if (!dirty) return
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [dirty])

  const load = useCallback(async (assetOffset: number, sceneOffset: number, signal?: AbortSignal) => {
    const sequence = ++requestNumber.current
    try {
      const [assetsResponse, scenesResponse] = await Promise.all([
        apiRequest(`/api/v1/visual/assets?limit=100&offset=${assetOffset * 100}`, { signal, cache: 'no-store' }),
        apiRequest(`/api/v1/visual/scenes?limit=100&offset=${sceneOffset * 100}&q=${encodeURIComponent(sceneSearch)}`, { signal, cache: 'no-store' }),
      ])
      const [loadedAssets, loadedScenes]: [unknown, unknown] = await Promise.all([assetsResponse.json(), scenesResponse.json()])
      if (!Array.isArray(loadedAssets) || !Array.isArray(loadedScenes)) throw new Error('Seznam médií nebo scén není platný.')
      if (!signal?.aborted && sequence === requestNumber.current) { setAssets(loadedAssets as Asset[]); setScenes(loadedScenes as Scene[]); setError('') }
    } catch (err) { if (!signal?.aborted && sequence === requestNumber.current) setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Data nelze načíst.') }
    finally { if (!signal?.aborted && sequence === requestNumber.current) setLoading(false) }
  }, [sceneSearch])
  useEffect(() => { const controller = new AbortController(); setLoading(true); setAssets([]); setScenes([]); void load(assetPage, scenePage, controller.signal); return () => controller.abort() }, [assetPage, scenePage, load])
  useEffect(() => {
    const controller = new AbortController()
    void apiRequest('/api/v1/visual/capabilities', { signal: controller.signal, cache: 'no-store' })
      .then(response => response.json()).then((value: unknown) => {
        if (!controller.signal.aborted && value && typeof value === 'object' && 'media_files_available' in value && typeof value.media_files_available === 'boolean') setMediaAvailable(value.media_files_available)
      }).catch(() => { if (!controller.signal.aborted) setMediaAvailable(null) })
    return () => controller.abort()
  }, [])

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file || active.current || mediaAvailable !== true) return
    if (file.size > maxFile) { setError('Soubor je větší než 1 GiB.'); return }
    active.current = true; setBusy(true); setMessage(''); setError('')
    try {
      const response = await apiRequest('/api/v1/visual/assets', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream', 'X-NewsRS-Title': encodeURIComponent(title) }, body: file })
      const asset = await response.json() as Asset
      setFile(null); setTitle(''); setFileKey(current => current + 1); setAssetId(asset.id); setMessage('Médium je uložené v knihovně. Správné přehrání závisí na prohlížeči a kodeku.')
      if (assetPage !== 0) setAssetPage(0); else await load(0, scenePage)
    } catch (err) { setError(err instanceof TypeError ? 'Spojení se přerušilo. Před opakováním obnovte seznam; import mohl skončit.' : err instanceof Error ? err.message : 'Soubor nelze importovat.') }
    finally { active.current = false; setBusy(false) }
  }
  async function removeAsset() {
    const asset = assets.find(item => item.id === assetId)
    if (!asset || active.current || mediaAvailable !== true || items.some(item => item.asset_id === asset.id) || overlays.some(layer => layer.asset_id === asset.id)) return
    if (!window.confirm(`Opravdu odstranit médium „${asset.title}“ z knihovny a jeho místní soubor? Odstranění nelze vrátit.`)) return
    active.current = true; setBusy(true); setError(''); setMessage('')
    try {
      const response = await apiRequest(`/api/v1/visual/assets/${encodeURIComponent(asset.id)}`, { method: 'DELETE' })
      const result: unknown = await response.json()
      if (!result || typeof result !== 'object' || !('id' in result) || result.id !== asset.id || !('file_removed' in result) || typeof result.file_removed !== 'boolean' || !('directory_synced' in result) || typeof result.directory_synced !== 'boolean') throw new Error('Výsledek odstranění nelze ověřit. Obnovte seznam.')
      setAssetId('')
      if (!result.file_removed) setMessage(`Záznam byl odstraněn, ale soubor ${asset.id}.bin mohl zůstat ve složce visual-assets. Zkontrolujte jej ručně.`)
      else if (!result.directory_synced) setMessage('Médium bylo odstraněno, ale změnu složky se nepodařilo potvrdit na disku.')
      else setMessage('Médium bylo odstraněno z knihovny i z místní složky.')
      await load(assetPage, scenePage)
    } catch (err) { setError(err instanceof TypeError ? 'Spojení se přerušilo. Obnovte seznam; odstranění mohlo proběhnout.' : err instanceof Error ? err.message : 'Médium nelze odstranit.') }
    finally { active.current = false; setBusy(false) }
  }
  function switchScene(scene: Scene | null) {
    if (dirty && !window.confirm('Máte neuložené změny scény nebo vybraný soubor. Chcete je zahodit?')) return false
    const nextName = scene?.name ?? ''; const nextItems = scene?.items.map(item => ({ ...item })) ?? []; const nextOverlays = scene?.overlays.map(layer => ({ ...layer })) ?? []; const nextTextLayers = scene?.text_layers?.map(layer => ({ ...layer })) ?? []
    const nextTransition = scene?.transition ?? 'cut'
    setSelected(scene); setName(nextName); setItems(nextItems); setOverlays(nextOverlays); setTextLayers(nextTextLayers); setTransition(nextTransition); setBaseline(JSON.stringify({ name: nextName, items: payloadItems(nextItems), overlays: payloadOverlays(nextOverlays), text_layers: nextTextLayers, transition: nextTransition }))
    setFile(null); setTitle(''); setFileKey(current => current + 1); setPreview(false); setHistory(null); setStagedHistory(null); setObsAudio(null); setObsTarget(null); setError(''); setMessage('')
    return true
  }
  function editItem(index: number, patch: Partial<Item>) { setPreview(false); setItems(current => current.map((item, position) => position === index ? { ...item, ...patch } : item)); setMessage('') }
  function move(index: number, direction: number) {
    setPreview(false); setItems(current => { const next = [...current]; const target = index + direction; if (target < 0 || target >= next.length) return current; [next[index], next[target]] = [next[target], next[index]]; return next })
  }
  function addAsset() {
    const asset = assets.find(item => item.id === assetId)
    if (!asset || items.length >= 100) return
    setPreview(false); setItems(current => [...current, { asset_id: asset.id, title: asset.title, media_type: asset.media_type, duration_seconds: 10, fit: 'contain', caption: '' }])
  }
  function addOverlay() {
    const asset = assets.find(item => item.id === assetId)
    if (!asset || overlays.length >= 10) return
    setPreview(false); setOverlays(current => [...current, { asset_id: asset.id, title: asset.title, media_type: asset.media_type, x_percent: 75, y_percent: 5, width_percent: 20, opacity_percent: 100 }])
  }
  function editOverlay(index: number, patch: Partial<SceneOverlay>) {
    setPreview(false); setOverlays(current => current.map((layer, position) => position === index ? { ...layer, ...patch } : layer)); setMessage('')
  }
  function moveOverlay(index: number, direction: number) {
    setPreview(false); setOverlays(current => { const next = [...current]; const target = index + direction; if (target < 0 || target >= next.length) return current; [next[index], next[target]] = [next[target], next[index]]; return next })
  }
  function editTextLayer(index: number, patch: Partial<SceneTextLayer>) {
    setPreview(false); setTextLayers(current => current.map((layer, position) => position === index ? { ...layer, ...patch } : layer)); setMessage('')
  }
  function moveTextLayer(index: number, direction: number) {
    setPreview(false); setTextLayers(current => { const next = [...current]; const target = index + direction; if (target < 0 || target >= next.length) return current; [next[index], next[target]] = [next[target], next[index]]; return next }); setMessage('')
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (active.current || uncertain) return
    if (stagedHistory !== null && !window.confirm('Uložit obsah starší verze jako novou verzi? Pokud se tato scéna právě používá, změna se může projevit ve vysílání.')) return
    active.current = true; setBusy(true); setError(''); setMessage('')
    let intendedId: string | null = selected?.id ?? null
    try {
      intendedId ??= crypto.randomUUID()
      const body = { name, items: payloadItems(items), overlays: payloadOverlays(overlays), text_layers: textLayers, transition, ...(selected ? { expected_revision: selected.revision } : {}) }
      const response = await fetch(selected ? `/api/v1/visual/scenes/${encodeURIComponent(intendedId)}` : `/api/v1/visual/scenes?scene_id=${encodeURIComponent(intendedId)}`, { method: selected ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: AbortSignal.timeout(10000) }).catch(() => { throw new Error('unknown-save') })
      if (response.status === 408 || response.status >= 500) throw new Error('unknown-save')
      if (!response.ok) {
        const errorBody: unknown = await response.json().catch(() => null)
        throw new Error(errorBody && typeof errorBody === 'object' && 'detail' in errorBody && typeof errorBody.detail === 'string' ? errorBody.detail : 'Scénu nelze uložit.')
      }
      const value: unknown = await response.json().catch(() => { throw new Error('unknown-save') })
      if (!isScene(value) || value.id !== intendedId || value.revision !== (selected ? selected.revision + 1 : 1)) throw new Error('unknown-save')
      const saved = value
      const savedTextLayers = saved.text_layers ?? []
      setSelected(saved); setName(saved.name); setItems(saved.items); setOverlays(saved.overlays); setTextLayers(savedTextLayers); setTransition(saved.transition); setBaseline(JSON.stringify({ name: saved.name, items: payloadItems(saved.items), overlays: payloadOverlays(saved.overlays), text_layers: savedTextLayers, transition: saved.transition })); setHistory(null); setStagedHistory(null)
      setMessage('Scéna je uložená v aplikaci. Do OBS se nic nezapsalo.')
      if (scenePage !== 0) setScenePage(0); else await load(assetPage, 0)
    } catch (err) { if (err instanceof Error && err.message === 'unknown-save' && intendedId) { setUncertain({ id: intendedId, name, creating: !selected }); setReview(null); setError('Výsledek uložení není známý. Před dalším uložením ověřte stav; vaše úpravy zůstaly zachovány.') } else setError(err instanceof Error ? err.message : 'Scénu nelze uložit.') }
    finally { active.current = false; setBusy(false) }
  }
  async function checkSave() {
    if (!uncertain || active.current) return
    active.current = true; setBusy(true); setError(''); setReview(null)
    try {
      const response = await apiRequest(`/api/v1/visual/scenes/${encodeURIComponent(uncertain.id)}`, { cache: 'no-store', signal: AbortSignal.timeout(10000) })
      const data: unknown = await response.json()
      const result = [data]
      if (!result.every(isScene) || result[0].id !== uncertain.id) throw new Error('Odpověď není platná.')
      setReview(result)
      setScenes(current => current.map(scene => scene.id === uncertain.id ? result[0] : scene))
    } catch { setError('Scénu se nepodařilo načíst. Zkuste kontrolu znovu; její nepřítomnost zatím nepotvrzuje, že se uložení nedokončí.') }
    finally { active.current = false; setBusy(false) }
  }
  async function showHistory(page = 0) {
    if (!selected || active.current) return
    active.current = true; setBusy(true); setError('')
    try {
      const response = await apiRequest(`/api/v1/visual/scenes/${encodeURIComponent(selected.id)}/history?limit=26&offset=${page * 25}`, { cache: 'no-store', signal: AbortSignal.timeout(10000) })
      const value: unknown = await response.json()
      if (!Array.isArray(value) || value.length > 26 || !value.every(row => row && Number.isSafeInteger(row.sequence) && row.sequence > 0 && typeof row.name === 'string' && typeof row.created_at === 'string' && (row.origin === 'agent' || row.origin === 'unknown'))) throw new Error('Přehled historie není platný.')
      setHistory(value as History[]); setHistoryPage(page)
    }
    catch (err) { setError(err instanceof Error ? err.message : 'Historii nelze načíst.') }
    finally { active.current = false; setBusy(false) }
  }
  async function stageHistory(revision: number) {
    if (!selected || active.current || uncertain || !Number.isSafeInteger(revision) || revision < 1) return
    if (fingerprint !== baseline && !window.confirm('Nahradit rozepsané změny scény obsahem starší verze?')) return
    active.current = true; setBusy(true); setError(''); setMessage('')
    try {
      const response = await apiRequest(`/api/v1/visual/scenes/${encodeURIComponent(selected.id)}/revisions/${revision}`, { cache: 'no-store', signal: AbortSignal.timeout(10000) })
      const value: unknown = await response.json()
      if (!isScene(value) || value.id !== selected.id || value.revision !== revision) throw new Error('Odpověď verze není platná.')
      setName(value.name); setItems(value.items); setOverlays(value.overlays); setTextLayers(value.text_layers ?? []); setTransition(value.transition)
      setPreview(false); setObsAudio(null); setObsTarget(null); setStagedHistory(revision)
      setMessage(`Obsah verze ${revision} je načtený jako neuložený návrh. Uložení vytvoří novou verzi scény.`)
    } catch (err) { setError(err instanceof Error ? err.message : 'Starší verzi nelze načíst.') }
    finally { active.current = false; setBusy(false) }
  }

  return <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><ImagePlus size={20} aria-hidden /><h2>Obrázky, videa a návrhy scén</h2></div></div>
    <div className="article-content"><p>Místní knihovna a obrazový výstup jsou experimentální. Vytvoření scény ve skutečném OBS bylo ověřeno pouze v izolovaném testovacím prostředí. Importujte pouze soubory, k nimž máte právo; aplikace kontroluje typ podle hlavičky, nikoli úplnou platnost nebo bezpečnost souboru.</p>
      <p>PNG, JPEG, WebP, MP4 a WebM do 1 GiB. Prohlížeč nemusí podporovat všechny kodeky; video se v náhledu přehrává bez zvuku. Při chybě nebo načítání delším než 15 sekund se zobrazí náhradní obrazovka. Pokud je médium stále na řadě, aplikace ho po 30 sekundách zkusí znovu načíst.</p>
      {mediaAvailable === false && <p role="status">Práce se soubory obrazových médií zatím není ve Windows dostupná. Scény bez těchto médií lze nadále upravovat.</p>}
      {mediaAvailable === null && <p role="status">Dostupnost obrazových médií se nepodařilo ověřit; import a odstranění jsou dočasně vypnuté.</p>}
      {error && <p role="alert" className="error-message">{error}</p>}{message && <p role="status">{message}</p>}{busy && <p role="status">Pracuji s médii…</p>}
    </div>
    <form className="feed-form" onSubmit={event => void upload(event)}>
      <h3>Import média</h3><label htmlFor="visual-file">Obrázek nebo video</label><input key={fileKey} id="visual-file" type="file" accept="image/png,image/jpeg,image/webp,video/mp4,video/webm" disabled={busy || mediaAvailable !== true} onChange={event => { const next = event.target.files?.[0] ?? null; setFile(next); setTitle(next?.name.slice(0, 200) ?? ''); setError(''); setMessage('') }} />
      <label htmlFor="visual-title">Název média</label><input id="visual-title" required maxLength={200} value={title} disabled={!file || busy} onChange={event => setTitle(event.target.value)} />
      <button type="submit" className="subtle-button enabled-button" disabled={!file || !title.trim() || busy || mediaAvailable !== true}>Importovat médium</button>
    </form>
    <div className="article-content"><h3>Uložené scény</h3><button type="button" className="subtle-button enabled-button" disabled={busy || !!uncertain} onClick={() => switchScene(null)}>Nová scéna</button>
      <form onSubmit={event => { event.preventDefault(); setScenePage(0); setSceneSearch(sceneSearchInput.trim()) }}><label htmlFor="visual-scene-search">Hledat v názvu scény (rozlišuje velká písmena a diakritiku)</label><input id="visual-scene-search" maxLength={200} value={sceneSearchInput} disabled={busy} onChange={event => setSceneSearchInput(event.target.value)} /><button type="submit" disabled={busy}>Hledat</button></form>
      {loading ? <p>Načítání…</p> : !scenes.length ? <p>Na této stránce nejsou uložené scény.</p> : <ul className="article-list">{scenes.map(scene => <li key={scene.id}><strong>{scene.name}</strong> · verze {scene.revision} · médií {scene.items.length} <button type="button" className="subtle-button enabled-button" disabled={busy || !!uncertain} onClick={() => switchScene(scene)}>Načíst scénu</button></li>)}</ul>}
      <div className="feed-actions"><button type="button" disabled={busy || loading || scenePage === 0} onClick={() => setScenePage(page => page - 1)}>Předchozí scény</button><span>Strana {scenePage + 1}</span><button type="button" disabled={busy || loading || scenes.length < 100} onClick={() => setScenePage(page => page + 1)}>Další scény</button></div>
    </div>
    {uncertain && <div className="article-content" role="status"><p>Uložení scény „{uncertain.name}“ mohlo proběhnout. Nejprve zkontrolujte aktuální stav.</p>
      <p>Identifikátor pokusu: {uncertain.id}</p>
      <button type="button" disabled={busy} onClick={() => void checkSave()}>Ověřit stav uložení</button>
      {!review && <button type="button" disabled={busy} onClick={() => { if (window.confirm('Uložení se může ještě dokončit. Pokud budete pokračovat bez ověření, opakované vytvoření může založit druhou scénu. Chcete ukončit ověřování?')) { setUncertain(null); setError(''); setMessage(`Ověření jste ukončili. Identifikátor původního pokusu: ${uncertain.id}`) } }}>Ukončit ověřování</button>}
      {review && <><p>Aktuální uložená verze{uncertain.creating ? ' vytvořené scény' : ''}:</p>
        {review.length ? <ul>{review.map(scene => <li key={scene.id}>{scene.name} · verze {scene.revision} · {scene.id}</li>)}</ul> : <p>V seznamu nejsou žádné scény.</p>}
        <button type="button" disabled={busy} onClick={() => { if (switchScene(review[0])) { setUncertain(null); setReview(null); setMessage('Načetli jste aktuální uloženou scénu.') } }}>Načíst ověřenou scénu</button>
        <button type="button" disabled={busy} onClick={() => { setUncertain(null); setReview(null); setError(''); setMessage('Stav jste zkontrolovali. Před dalším uložením případně načtěte aktuální scénu; tím zahodíte neuložené úpravy až po potvrzení.') }}>Stav jsem zkontroloval(a)</button></>}
    </div>}
    <form className="feed-form" onSubmit={event => void save(event)}><h3>{selected ? `Upravit scénu · verze ${selected.revision}` : 'Nová scéna'}</h3>
      <label htmlFor="visual-scene-name">Název scény</label><input id="visual-scene-name" required maxLength={200} value={name} disabled={busy} onChange={event => { setName(event.target.value); setMessage('') }} />
      <label htmlFor="visual-asset-select">Médium v knihovně</label><select id="visual-asset-select" value={assetId} disabled={busy} onChange={event => setAssetId(event.target.value)}><option value="">Vyberte médium</option>{assets.map(asset => <option key={asset.id} value={asset.id}>{asset.title} · {asset.media_type}</option>)}</select>
      <div className="feed-actions"><button type="button" disabled={busy || loading || assetPage === 0} onClick={() => { setAssetPage(page => page - 1); setAssetId('') }}>Předchozí média</button><span>Strana {assetPage + 1}</span><button type="button" disabled={busy || loading || assets.length < 100} onClick={() => { setAssetPage(page => page + 1); setAssetId('') }}>Další média</button><button type="button" className="subtle-button enabled-button" disabled={busy || !assetId || !assets.some(asset => asset.id === assetId) || items.length >= 100} onClick={addAsset}>Přidat do scény</button></div>
      <p>Odstranit lze pouze médium, které není v žádné uložené scéně ani její historii a není součástí právě upravované scény. Odstraní se i jeho místní soubor.</p>
      <button type="button" disabled={busy || loading || mediaAvailable !== true || !assets.some(asset => asset.id === assetId) || items.some(item => item.asset_id === assetId) || overlays.some(layer => layer.asset_id === assetId)} onClick={() => void removeAsset()}>Odstranit vybrané médium z knihovny</button>
      {!items.length ? <p>Scéna zatím nemá střídající se média.</p> : <ol className="article-list">{items.map((item, index) => <li key={`${index}-${item.asset_id}`}><strong>{item.title}</strong> · {item.media_type}
        <label htmlFor={`visual-duration-${index}`}>Délka v sekundách</label><input id={`visual-duration-${index}`} type="number" required min={2} max={600} value={item.duration_seconds} disabled={busy} onChange={event => editItem(index, { duration_seconds: Number(event.target.value) })} />
        <label htmlFor={`visual-fit-${index}`}>Umístění média</label><select id={`visual-fit-${index}`} value={item.fit} disabled={busy} onChange={event => editItem(index, { fit: event.target.value as Item['fit'] })}><option value="contain">Celé médium s okraji</option><option value="cover">Vyplnit obraz s ořezem</option></select>
        <label htmlFor={`visual-caption-${index}`}>Text přes médium (volitelně)</label><input id={`visual-caption-${index}`} maxLength={300} value={item.caption} disabled={busy} onChange={event => editItem(index, { caption: event.target.value })} />
        <div className="feed-actions"><button type="button" disabled={busy || index === 0} onClick={() => move(index, -1)}>Posunout výše</button><button type="button" disabled={busy || index === items.length - 1} onClick={() => move(index, 1)}>Posunout níže</button><button type="button" disabled={busy} onClick={() => { setPreview(false); setItems(current => current.filter((_, position) => position !== index)) }}>Odebrat ze scény</button></div>
      </li>)}</ol>}
      <h3>Textové vrstvy</h3><p>Text se zobrazuje nad obrázky a videem; další textová vrstva překrývá předchozí. Poloha a šířka jsou v procentech plochy, velikost písma v procentech šířky obrazu. Část mimo obraz se ořízne.</p>
      <button type="button" className="subtle-button enabled-button" disabled={busy || textLayers.length >= 10} onClick={() => { setPreview(false); setTextLayers(current => [...current, { content: 'Nový text', x_percent: 5, y_percent: 10, width_percent: 60, size_percent: 4, opacity_percent: 100, color: '#FFFFFF', background: 'dark', alignment: 'left' }]); setMessage('') }}>Přidat textovou vrstvu</button>
      {!textLayers.length ? <p>Scéna zatím nemá textové vrstvy.</p> : <ol className="article-list">{textLayers.map((layer, index) => <li key={index}><fieldset><legend>Textová vrstva {index + 1}</legend>
        <label htmlFor={`visual-text-${index}`}>Text</label><textarea id={`visual-text-${index}`} required maxLength={300} rows={3} value={layer.content} disabled={busy} onChange={event => editTextLayer(index, { content: event.target.value })} />
        {([['x_percent', 'Vzdálenost zleva (%)', 0, 100], ['y_percent', 'Vzdálenost shora (%)', 0, 100], ['width_percent', 'Šířka (%)', 1, 100], ['size_percent', 'Velikost písma (% šířky obrazu)', 1, 12], ['opacity_percent', 'Krytí (%)', 1, 100]] as const).map(([field, label, minimum, maximum]) => <div key={field}><label htmlFor={`visual-text-${index}-${field}`}>{label}</label><input id={`visual-text-${index}-${field}`} type="number" required min={minimum} max={maximum} value={layer[field]} disabled={busy} onChange={event => editTextLayer(index, { [field]: Number(event.target.value) })} /></div>)}
        <label htmlFor={`visual-text-${index}-color`}>Barva písma</label><input id={`visual-text-${index}-color`} type="color" value={layer.color} disabled={busy} onChange={event => editTextLayer(index, { color: event.target.value })} />
        <label htmlFor={`visual-text-${index}-background`}>Podklad</label><select id={`visual-text-${index}-background`} value={layer.background} disabled={busy} onChange={event => editTextLayer(index, { background: event.target.value as SceneTextLayer['background'] })}><option value="dark">Tmavý průsvitný</option><option value="none">Bez podkladu</option></select>
        <label htmlFor={`visual-text-${index}-alignment`}>Zarovnání</label><select id={`visual-text-${index}-alignment`} value={layer.alignment} disabled={busy} onChange={event => editTextLayer(index, { alignment: event.target.value as SceneTextLayer['alignment'] })}><option value="left">Vlevo</option><option value="center">Na střed</option><option value="right">Vpravo</option></select>
        <div className="feed-actions"><button type="button" disabled={busy || index === 0} onClick={() => moveTextLayer(index, -1)}>Posunout níže</button><button type="button" disabled={busy || index === textLayers.length - 1} onClick={() => moveTextLayer(index, 1)}>Posunout výše</button><button type="button" disabled={busy} onClick={() => { setPreview(false); setTextLayers(current => current.filter((_, position) => position !== index)); setMessage('') }}>Odebrat textovou vrstvu</button></div>
      </fieldset></li>)}</ol>}
      <h3>Obrazové vrstvy</h3><p>Vybraný obrázek nebo video můžete přidat nad střídající se média. Video se přehrává opakovaně bez zvuku. Další vrstva se zobrazí nad předchozí; průhledné části PNG a WebP zůstávají průhledné. Poloha a šířka jsou v procentech plochy; část mimo obraz se ořízne.</p>
      <button type="button" className="subtle-button enabled-button" disabled={busy || overlays.length >= 10 || !assets.some(asset => asset.id === assetId)} onClick={addOverlay}>Přidat vybrané médium jako vrstvu</button>
      {!overlays.length ? <p>Scéna zatím nemá obrazové vrstvy.</p> : <ol className="article-list">{overlays.map((layer, index) => <li key={`${index}-${layer.asset_id}`}><strong>{layer.title}</strong>
        {([['x_percent', 'Vzdálenost zleva (%)', 0], ['y_percent', 'Vzdálenost shora (%)', 0], ['width_percent', 'Šířka (%)', 1], ['opacity_percent', 'Krytí (%)', 1]] as const).map(([field, label, minimum]) => <div key={field}><label htmlFor={`visual-layer-${index}-${field}`}>{label}</label><input id={`visual-layer-${index}-${field}`} type="number" required min={minimum} max={100} value={layer[field]} disabled={busy} onChange={event => editOverlay(index, { [field]: Number(event.target.value) })} /></div>)}
        <div className="feed-actions"><button type="button" disabled={busy || index === 0} onClick={() => moveOverlay(index, -1)}>Posunout níže</button><button type="button" disabled={busy || index === overlays.length - 1} onClick={() => moveOverlay(index, 1)}>Posunout výše</button><button type="button" disabled={busy} onClick={() => { setPreview(false); setOverlays(current => current.filter((_, position) => position !== index)) }}>Odebrat vrstvu</button></div>
      </li>)}</ol>}
      <label htmlFor="visual-transition">Přechod mezi médii</label><select id="visual-transition" value={transition} disabled={busy} onChange={event => { setTransition(event.target.value as SceneTransition); setPreview(false); setMessage('') }}><option value="cut">Střih</option><option value="fade">Postupné rozjasnění z tmavé (0,5 s)</option></select>
      <p>Změny včetně odebrání se uloží jako nová verze scény; původní soubor zůstane v knihovně. Délka zobrazení začíná po načtení média nebo zobrazení náhrady a zahrnuje přechod; pomalé načítání může scénu prodloužit.</p>
      {selected && <div><h3>Obrazový výstup uložené scény</h3><p>Adresa zobrazuje poslední uloženou verzi bez ovládacích prvků. Neuložené změny neuvidíte; video je ztlumené. Výstup vyžaduje běžící místní aplikaci; v OBS prošel zatím jen v oddělené testovací instanci.</p>
        <label className="visual-output-option"><input type="checkbox" checked={showCurrent} onChange={event => setShowCurrent(event.target.checked)} /> Zobrazit skladbu hlášenou NewsRS</label>
        <p>Údaj pochází z přehrávače v aplikaci nebo spravovaného průběžného toku. Může se zobrazit či zmizet se zpožděním a nemusí přesně odpovídat zvuku v OBS. Nezahrnuje VLC, HLS ani jiné externí přehrávače.</p>
        <label htmlFor="visual-output-url">Místní adresa výstupu</label><input id="visual-output-url" readOnly value={`${window.location.origin}/?newsrs_visual_scene=${encodeURIComponent(selected.id)}${showCurrent ? '&now_playing=1' : ''}`} onFocus={event => event.currentTarget.select()} />
        <a href={`/?newsrs_visual_scene=${encodeURIComponent(selected.id)}${showCurrent ? '&now_playing=1' : ''}`} target="_blank" rel="noopener noreferrer">Otevřít obrazový výstup</a>
      </div>}
      <div className="feed-actions"><button type="submit" className="primary-button" disabled={busy || !!uncertain || invalidTextLayers}>Uložit scénu</button><button type="button" className="subtle-button enabled-button" disabled={busy || (!items.length && !overlays.length && !textLayers.length) || preview || items.some(item => !Number.isInteger(item.duration_seconds) || item.duration_seconds < 2 || item.duration_seconds > 600) || invalidOverlays || invalidTextLayers} onClick={() => setPreview(true)}>Spustit místní náhled</button>{selected && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void showHistory()}>Historie scény</button>}</div>
      {history && <div><h3>Historie scény</h3><ul>{history.slice(0, 25).map(row => <li key={row.sequence}>Verze {row.sequence} · {row.name} · {new Date(row.created_at).toLocaleString('cs-CZ')}{row.origin === 'agent' ? ' · agentní API' : ' · původ nezaznamenán'}{' '}<button type="button" disabled={busy || !!uncertain} onClick={() => void stageHistory(row.sequence)} aria-label={`Načíst verzi ${row.sequence} jako návrh`}>Načíst jako návrh</button></li>)}</ul><div className="article-pagination"><button type="button" disabled={busy || historyPage === 0} onClick={() => void showHistory(historyPage - 1)}>Novější verze</button><span>Strana {historyPage + 1}</span><button type="button" disabled={busy || history.length <= 25 || (historyPage + 1) * 25 > 1000000} onClick={() => void showHistory(historyPage + 1)}>Starší verze</button></div><p>Při souběžné změně scény se položky mohou mezi stránkami posunout. Načtení nemění uloženou scénu; uložením vznikne nová verze a změna se může projevit ve vysílání. Označení agentního API neurčuje konkrétní osobu ani klienta.</p></div>}
      {preview && <div><p role="status">Místní náhled. Video je ztlumené; scéna se nikam nevysílá.</p><div className="visual-preview" aria-label="Náhled scény">{(items.length > 0 || (!overlays.length && !textLayers.length)) && <SceneSlideshow items={items} transition={transition} />}<SceneOverlays overlays={overlays} /><SceneTextLayers layers={textLayers} /></div><button type="button" className="subtle-button enabled-button" onClick={() => setPreview(false)}>Ukončit náhled</button></div>}
    </form>
    {selected && <><ObsSceneCreate key={selected.id} sceneId={selected.id} showCurrent={showCurrent} onCreatedScene={setObsTarget} onCreatedAudio={(name, audioPort) => setObsAudio(name && audioPort ? { name, audioPort } : null)} /><ObsSceneControl key={`${selected.id}-scene-control`} target={obsTarget} /><ObsPlaylistSync key={`${selected.id}-audio-sync-${obsAudio?.name ?? 'none'}`} prefill={obsAudio} /></>}
  </section>
}
