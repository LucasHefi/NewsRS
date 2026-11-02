import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { ImagePlus } from 'lucide-react'
import { apiRequest } from './api'

type Asset = { id: string; title: string; media_type: string; size_bytes: number; created_at: string }
type Item = { asset_id: string; title: string; media_type: string; duration_seconds: number; fit: 'contain' | 'cover'; caption: string }
type Scene = { id: string; revision: number; name: string; items: Item[]; created_at: string; updated_at: string }
type History = { sequence: number; name: string; created_at: string }
const maxFile = 1024 ** 3
const payloadItems = (items: Item[]) => items.map(({ asset_id, duration_seconds, fit, caption }) => ({ asset_id, duration_seconds, fit, caption }))

function Slideshow({ items, onStop }: { items: Item[]; onStop: () => void }) {
  const [index, setIndex] = useState(0)
  const [failed, setFailed] = useState(false)
  const item = items[index]
  useEffect(() => {
    if (!item) return
    setFailed(false)
    const timer = window.setTimeout(() => setIndex(current => (current + 1) % items.length), item.duration_seconds * 1000)
    return () => window.clearTimeout(timer)
  }, [index, item, items.length])
  if (!item) return <p role="status">Scéna neobsahuje žádné médium.</p>
  const url = `/api/v1/visual/assets/${encodeURIComponent(item.asset_id)}/content`
  return <div><p role="status">Místní náhled · {index + 1} z {items.length}. Video je v náhledu ztlumené; scéna se nikam nevysílá.</p>
    <div className="visual-preview" aria-label={`Náhled: ${item.title}`}>
      {failed ? <div className="visual-fallback" role="status">Médium nelze načíst nebo jej prohlížeč nepodporuje.</div> : item.media_type.startsWith('image/')
        ? <img src={url} alt={item.title} style={{ objectFit: item.fit }} onError={() => setFailed(true)} />
        : <video key={url} src={url} muted autoPlay loop playsInline style={{ objectFit: item.fit }} onError={() => setFailed(true)} />}
      {!failed && item.caption && <div className="visual-caption">{item.caption}</div>}
    </div><button type="button" className="subtle-button enabled-button" onClick={onStop}>Ukončit náhled</button>
  </div>
}

export function VisualScenes({ onDirtyChange }: { onDirtyChange: (dirty: boolean) => void }) {
  const [assets, setAssets] = useState<Asset[]>([])
  const [assetPage, setAssetPage] = useState(0)
  const [scenes, setScenes] = useState<Scene[]>([])
  const [scenePage, setScenePage] = useState(0)
  const [assetId, setAssetId] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [fileKey, setFileKey] = useState(0)
  const [name, setName] = useState('')
  const [items, setItems] = useState<Item[]>([])
  const [baseline, setBaseline] = useState('{"name":"","items":[]}')
  const [selected, setSelected] = useState<Scene | null>(null)
  const [history, setHistory] = useState<History[] | null>(null)
  const [preview, setPreview] = useState(false)
  const [showCurrent, setShowCurrent] = useState(false)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const active = useRef(false)
  const requestNumber = useRef(0)
  const fingerprint = useMemo(() => JSON.stringify({ name, items: payloadItems(items) }), [name, items])
  const dirty = fingerprint !== baseline || file !== null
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
        apiRequest(`/api/v1/visual/scenes?limit=100&offset=${sceneOffset * 100}`, { signal, cache: 'no-store' }),
      ])
      const [loadedAssets, loadedScenes]: [unknown, unknown] = await Promise.all([assetsResponse.json(), scenesResponse.json()])
      if (!Array.isArray(loadedAssets) || !Array.isArray(loadedScenes)) throw new Error('Seznam médií nebo scén není platný.')
      if (!signal?.aborted && sequence === requestNumber.current) { setAssets(loadedAssets as Asset[]); setScenes(loadedScenes as Scene[]); setError('') }
    } catch (err) { if (!signal?.aborted && sequence === requestNumber.current) setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Data nelze načíst.') }
    finally { if (!signal?.aborted && sequence === requestNumber.current) setLoading(false) }
  }, [])
  useEffect(() => { const controller = new AbortController(); setLoading(true); void load(assetPage, scenePage, controller.signal); return () => controller.abort() }, [assetPage, scenePage, load])

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file || active.current) return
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
  function switchScene(scene: Scene | null) {
    if (dirty && !window.confirm('Máte neuložené změny scény nebo vybraný soubor. Chcete je zahodit?')) return
    const nextName = scene?.name ?? ''; const nextItems = scene?.items.map(item => ({ ...item })) ?? []
    setSelected(scene); setName(nextName); setItems(nextItems); setBaseline(JSON.stringify({ name: nextName, items: payloadItems(nextItems) }))
    setFile(null); setTitle(''); setFileKey(current => current + 1); setPreview(false); setHistory(null); setError(''); setMessage('')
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
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (active.current) return
    active.current = true; setBusy(true); setError(''); setMessage('')
    try {
      const body = { name, items: payloadItems(items), ...(selected ? { expected_revision: selected.revision } : {}) }
      const response = await apiRequest(selected ? `/api/v1/visual/scenes/${encodeURIComponent(selected.id)}` : '/api/v1/visual/scenes', { method: selected ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const saved = await response.json() as Scene
      setSelected(saved); setName(saved.name); setItems(saved.items); setBaseline(JSON.stringify({ name: saved.name, items: payloadItems(saved.items) })); setHistory(null)
      setMessage('Scéna je uložená v aplikaci. Do OBS se nic nezapsalo.')
      if (scenePage !== 0) setScenePage(0); else await load(assetPage, 0)
    } catch (err) { setError(err instanceof TypeError ? 'Spojení se přerušilo. Před opakováním obnovte seznam; uložení mohlo proběhnout.' : err instanceof Error ? err.message : 'Scénu nelze uložit.') }
    finally { active.current = false; setBusy(false) }
  }
  async function showHistory() {
    if (!selected || active.current) return
    active.current = true; setBusy(true); setError('')
    try { const response = await apiRequest(`/api/v1/visual/scenes/${encodeURIComponent(selected.id)}/history`, { cache: 'no-store' }); setHistory(await response.json() as History[]) }
    catch (err) { setError(err instanceof Error ? err.message : 'Historii nelze načíst.') }
    finally { active.current = false; setBusy(false) }
  }

  return <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><ImagePlus size={20} aria-hidden /><h2>Obrázky, videa a návrhy scén</h2></div></div>
    <div className="article-content"><p>Místní knihovna a obrazový výstup jsou experimentální. Automatické přidání do OBS, další vrstvy a přechody se připravují; použití výstupu v OBS dosud nebylo ověřeno. Importujte pouze soubory, k nimž máte právo; aplikace kontroluje typ podle hlavičky, nikoli úplnou platnost nebo bezpečnost souboru.</p>
      <p>PNG, JPEG, WebP, MP4 a WebM do 1 GiB. Prohlížeč nemusí podporovat všechny kodeky; video se v náhledu přehrává bez zvuku. Při chybě souboru se zobrazí náhradní obrazovka.</p>
      {error && <p role="alert" className="error-message">{error}</p>}{message && <p role="status">{message}</p>}{busy && <p role="status">Pracuji s médii…</p>}
    </div>
    <form className="feed-form" onSubmit={event => void upload(event)}>
      <h3>Import média</h3><label htmlFor="visual-file">Obrázek nebo video</label><input key={fileKey} id="visual-file" type="file" accept="image/png,image/jpeg,image/webp,video/mp4,video/webm" disabled={busy} onChange={event => { const next = event.target.files?.[0] ?? null; setFile(next); setTitle(next?.name.slice(0, 200) ?? ''); setError(''); setMessage('') }} />
      <label htmlFor="visual-title">Název média</label><input id="visual-title" required maxLength={200} value={title} disabled={!file || busy} onChange={event => setTitle(event.target.value)} />
      <button type="submit" className="subtle-button enabled-button" disabled={!file || !title.trim() || busy}>Importovat médium</button>
    </form>
    <div className="article-content"><h3>Uložené scény</h3><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => switchScene(null)}>Nová scéna</button>
      {loading ? <p>Načítání…</p> : !scenes.length ? <p>Na této stránce nejsou uložené scény.</p> : <ul className="article-list">{scenes.map(scene => <li key={scene.id}><strong>{scene.name}</strong> · verze {scene.revision} · médií {scene.items.length} <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => switchScene(scene)}>Načíst scénu</button></li>)}</ul>}
      <div className="feed-actions"><button type="button" disabled={busy || loading || scenePage === 0} onClick={() => setScenePage(page => page - 1)}>Předchozí scény</button><span>Strana {scenePage + 1}</span><button type="button" disabled={busy || loading || scenes.length < 100} onClick={() => setScenePage(page => page + 1)}>Další scény</button></div>
    </div>
    <form className="feed-form" onSubmit={event => void save(event)}><h3>{selected ? `Upravit scénu · verze ${selected.revision}` : 'Nová scéna'}</h3>
      <label htmlFor="visual-scene-name">Název scény</label><input id="visual-scene-name" required maxLength={200} value={name} disabled={busy} onChange={event => { setName(event.target.value); setMessage('') }} />
      <label htmlFor="visual-asset-select">Médium v knihovně</label><select id="visual-asset-select" value={assetId} disabled={busy} onChange={event => setAssetId(event.target.value)}><option value="">Vyberte médium</option>{assets.map(asset => <option key={asset.id} value={asset.id}>{asset.title} · {asset.media_type}</option>)}</select>
      <div className="feed-actions"><button type="button" disabled={busy || loading || assetPage === 0} onClick={() => { setAssetPage(page => page - 1); setAssetId('') }}>Předchozí média</button><span>Strana {assetPage + 1}</span><button type="button" disabled={busy || loading || assets.length < 100} onClick={() => { setAssetPage(page => page + 1); setAssetId('') }}>Další média</button><button type="button" className="subtle-button enabled-button" disabled={busy || !assetId || !assets.some(asset => asset.id === assetId) || items.length >= 100} onClick={addAsset}>Přidat do scény</button></div>
      {!items.length ? <p>Prázdná scéna nemá co zobrazit.</p> : <ol className="article-list">{items.map((item, index) => <li key={`${index}-${item.asset_id}`}><strong>{item.title}</strong> · {item.media_type}
        <label htmlFor={`visual-duration-${index}`}>Délka v sekundách</label><input id={`visual-duration-${index}`} type="number" required min={2} max={600} value={item.duration_seconds} disabled={busy} onChange={event => editItem(index, { duration_seconds: Number(event.target.value) })} />
        <label htmlFor={`visual-fit-${index}`}>Umístění média</label><select id={`visual-fit-${index}`} value={item.fit} disabled={busy} onChange={event => editItem(index, { fit: event.target.value as Item['fit'] })}><option value="contain">Celé médium s okraji</option><option value="cover">Vyplnit obraz s ořezem</option></select>
        <label htmlFor={`visual-caption-${index}`}>Text přes médium (volitelně)</label><input id={`visual-caption-${index}`} maxLength={300} value={item.caption} disabled={busy} onChange={event => editItem(index, { caption: event.target.value })} />
        <div className="feed-actions"><button type="button" disabled={busy || index === 0} onClick={() => move(index, -1)}>Posunout výše</button><button type="button" disabled={busy || index === items.length - 1} onClick={() => move(index, 1)}>Posunout níže</button><button type="button" disabled={busy} onClick={() => { setPreview(false); setItems(current => current.filter((_, position) => position !== index)) }}>Odebrat ze scény</button></div>
      </li>)}</ol>}
      <p>Změny včetně odebrání se uloží jako nová verze scény; původní soubor zůstane v knihovně. Přechod je zatím jednoduchý střih.</p>
      {selected && <div><h3>Obrazový výstup uložené scény</h3><p>Adresa zobrazuje poslední uloženou verzi bez ovládacích prvků. Neuložené změny neuvidíte; video je ztlumené. Výstup vyžaduje běžící místní aplikaci a není zatím ověřený v OBS.</p>
        <label className="visual-output-option"><input type="checkbox" checked={showCurrent} onChange={event => setShowCurrent(event.target.checked)} /> Zobrazit skladbu hlášenou přehrávačem NewsRS</label>
        <p>Údaj se může zobrazit nebo zmizet se zpožděním; nezahrnuje externí přehrávače.</p>
        <label htmlFor="visual-output-url">Místní adresa výstupu</label><input id="visual-output-url" readOnly value={`${window.location.origin}/?newsrs_visual_scene=${encodeURIComponent(selected.id)}${showCurrent ? '&now_playing=1' : ''}`} onFocus={event => event.currentTarget.select()} />
        <a href={`/?newsrs_visual_scene=${encodeURIComponent(selected.id)}${showCurrent ? '&now_playing=1' : ''}`} target="_blank" rel="noopener noreferrer">Otevřít obrazový výstup</a>
      </div>}
      <div className="feed-actions"><button type="submit" className="primary-button" disabled={busy}>Uložit scénu</button><button type="button" className="subtle-button enabled-button" disabled={busy || !items.length || preview || items.some(item => !Number.isInteger(item.duration_seconds) || item.duration_seconds < 2 || item.duration_seconds > 600)} onClick={() => setPreview(true)}>Spustit místní náhled</button>{selected && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void showHistory()}>Historie scény</button>}</div>
      {history && <div><h3>Historie scény</h3><ul>{history.map(row => <li key={row.sequence}>Verze {row.sequence} · {row.name} · {new Date(row.created_at).toLocaleString('cs-CZ')}</li>)}</ul><p>Zobrazuje se nejvýše 200 posledních verzí.</p></div>}
      {preview && <Slideshow items={items} onStop={() => setPreview(false)} />}
    </form>
  </section>
}
