import { storeReview } from './verifiedSessionTracking'
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Policy = { revision: number; mode: 'review' | 'direct' }
type Proposal = { request_id: string; visual_scene_id: string; expected_scene_revision: number; show_current: boolean; include_playlist_audio: boolean; audio_kind: 'vlc' | 'hls' | 'live'; expected_playlist_revision: number | null }
type Observation = { profile: string; collection: string; current_scene: string | null; stream_active: boolean; recording_active: boolean; width: number; height: number }
type Item = { proposal: Proposal; snapshot: { scene_name: string; playlist_entries: number | null; page_port: number; audio_port: number | null; observation: Observation }; policy_revision: number; status: 'pending' | 'approved' | 'rejected' | 'expired' | 'running' | 'completed' | 'uncertain'; result: string | null; created_at: string; expires_at: string; started_at: string | null; resolved_at: string | null }
const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/
const key = 'newsrs-obs-scene-create-review-uncertain-v1'
const port = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) >= 1 && Number(v) <= 65535
const validPolicy = (v: unknown): v is Policy => { const p = v as Policy; return !!p && Number.isSafeInteger(p.revision) && p.revision >= 0 && (p.mode === 'review' || p.mode === 'direct') }
function validItem(value: unknown): value is Item {
 if (!value || typeof value !== 'object') return false
 const x = value as Item, p = x.proposal, s = x.snapshot, o = s?.observation
 return !!p && !!s && !!o && uuid.test(p.request_id) && uuid.test(p.visual_scene_id) && Number.isSafeInteger(p.expected_scene_revision) && p.expected_scene_revision > 0 &&
  typeof p.show_current === 'boolean' && typeof p.include_playlist_audio === 'boolean' && ['vlc','hls','live'].includes(p.audio_kind) &&
  (p.include_playlist_audio ? Number.isSafeInteger(p.expected_playlist_revision) && Number(p.expected_playlist_revision) >= 0 && Number.isSafeInteger(s.playlist_entries) && Number(s.playlist_entries) >= 0 && Number(s.playlist_entries) <= 1000 : p.expected_playlist_revision === null && s.playlist_entries === null && p.audio_kind === 'vlc' && s.audio_port === null) &&
  typeof s.scene_name === 'string' && s.scene_name.length > 0 && s.scene_name.length <= 500 && port(s.page_port) && (s.audio_port === null || port(s.audio_port)) &&
  (p.audio_kind === 'vlc' || port(s.audio_port)) && [o.profile,o.collection].every(v => typeof v === 'string' && v.length > 0 && v.length <= 500) &&
  (o.current_scene === null || typeof o.current_scene === 'string' && o.current_scene.length <= 500) && typeof o.stream_active === 'boolean' && typeof o.recording_active === 'boolean' &&
  Number.isSafeInteger(o.width) && o.width > 0 && o.width <= 8192 && Number.isSafeInteger(o.height) && o.height > 0 && o.height <= 8192 &&
  Number.isSafeInteger(x.policy_revision) && x.policy_revision > 0 && ['pending','approved','rejected','expired','running','completed','uncertain'].includes(x.status) &&
  ['created_at','expires_at'].every(k => typeof x[k as 'created_at'|'expires_at'] === 'string' && Number.isFinite(Date.parse(x[k as 'created_at'|'expires_at']))) && Date.parse(x.expires_at) > Date.parse(x.created_at) &&
  (x.result === null || ['created','already_exists','unsupported','audio_unsupported','scene_rejected','input_rejected','audio_rejected','conflict'].includes(x.result)) &&
  (x.status === 'completed') === (x.result !== null) && [x.started_at,x.resolved_at].every(v => v === null || typeof v === 'string' && Number.isFinite(Date.parse(v))) &&
  (x.started_at !== null) === ['running','completed','uncertain'].includes(x.status) && (x.resolved_at !== null) === ['rejected','expired','completed','uncertain'].includes(x.status)
}
function same(a: Item, b: Item) { return JSON.stringify(a.proposal) === JSON.stringify(b.proposal) && JSON.stringify(a.snapshot) === JSON.stringify(b.snapshot) && a.policy_revision === b.policy_revision && a.created_at === b.created_at && a.expires_at === b.expires_at }
function stored(): { item: Item | null; invalid: boolean } { try { const raw = sessionStorage.getItem(key); if (raw === null) return {item:null,invalid:false}; const value: unknown = JSON.parse(raw); return validItem(value) && value.status === 'pending' ? {item:value,invalid:false} : {item:null,invalid:true} } catch { return {item:null,invalid:true} } }
function store(value:Item|null){return storeReview(key,value)}
const labels: Record<Item['status'],string> = { pending:'čeká na rozhodnutí', approved:'schválena, agent ji ještě musí provést', rejected:'zamítnuta', expired:'vypršela', running:'provádí se', completed:'zpracována', uncertain:'výsledek není známý; zkontrolujte OBS' }
const results: Record<string,string> = { created:'OBS potvrdilo vytvoření', already_exists:'název scény nebo zdroje již existuje; ověřte jej v OBS', unsupported:'OBS nepodporuje obrazový zdroj', audio_unsupported:'OBS nepodporuje požadovaný zvukový zdroj', scene_rejected:'OBS odmítlo vytvoření scény', input_rejected:'OBS odmítlo obrazový zdroj; scéna již může existovat', audio_rejected:'OBS odmítlo zvukový zdroj; scéna a obraz již mohou existovat', conflict:'stav OBS se změnil; scéna nebyla vytvořena' }

export function AgentObsSceneCreatePanel() {
 const [initial] = useState(stored), [tracking,setTracking] = useState<Item|null>(initial.item), [invalid,setInvalid] = useState(initial.invalid), [saved,setSaved] = useState(!!initial.item)
 const [policy,setPolicy] = useState<Policy|null>(null), [items,setItems] = useState<Item[]>([]), [busy,setBusy] = useState(false), [ready,setReady] = useState(false), [error,setError] = useState(''), [notice,setNotice] = useState('')
 const heading = useRef<HTMLHeadingElement>(null), restoreFocus = useRef(false)
 useEffect(() => { if (!busy && restoreFocus.current) { restoreFocus.current = false; if (document.activeElement === document.body) heading.current?.focus() } }, [busy])
 const load = useCallback(async () => { setBusy(true); setReady(false); setError(''); try {
  const [p,r]: unknown[] = await Promise.all(['/api/v1/agent-obs-scene-create/settings','/api/v1/agent-obs-scene-create/requests'].map(path => apiRequest(path,{cache:'no-store',signal:AbortSignal.timeout(10000)}).then(x => x.json())))
  if (!validPolicy(p) || !Array.isArray(r) || r.length > 100 || !r.every(x => validItem(x) && x.status === 'pending')) throw Error()
  setPolicy(p); setItems(r); setReady(true)
 } catch { setError('Nastavení a žádosti o vytvoření OBS scény se nepodařilo načíst.') } finally { setBusy(false) } }, [])
 useEffect(() => { void load() }, [load])
 async function setMode(mode: Policy['mode']) { if (!ready || !policy || busy || tracking || invalid || mode === policy.mode) return; setBusy(true); setReady(false); setError(''); setNotice(''); try {
  const p: unknown = await (await apiRequest('/api/v1/agent-obs-scene-create/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,expected_revision:policy.revision}),signal:AbortSignal.timeout(10000)})).json()
  if (!validPolicy(p) || p.mode !== mode || p.revision !== policy.revision+1) throw Error(); setNotice('Pravidlo bylo uloženo.'); await load()
 } catch { setError('Výsledek změny pravidla není známý. Obnovte stav.') } finally { setBusy(false) } }
 async function resolve(item: Item, accept: boolean) { if (!ready || busy || tracking || invalid) return
  if (!window.confirm(accept ? 'Povolit agentovi jednou vytvořit tuto scénu v OBS?' : 'Zamítnout tuto žádost?')) return
  restoreFocus.current = !!heading.current?.closest('section')?.contains(document.activeElement); if(!store(item)){setInvalid(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setSaved(true);setTracking(item); setBusy(true); setReady(false); setError(''); setNotice('')
  try { const result: unknown = await (await apiRequest(`/api/v1/agent-obs-scene-create/requests/${item.proposal.request_id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json()
   if (!validItem(result) || !same(result,item) || result.status !== (accept?'approved':'rejected')) throw Error()
   if(!store(null))throw Error('Sledování nelze odstranit.');setSaved(false);setTracking(null); setNotice(accept?'Návrh byl schválen; agent jej ještě musí provést.':'Návrh byl zamítnut.'); await load()
  } catch { setError('Výsledek rozhodnutí není známý. Ověřte žádost podle identifikátoru.') } finally { setBusy(false) } }
 async function lookup() { if (!tracking || busy) return; setBusy(true); setError(''); try {
  const result: unknown = await (await apiRequest(`/api/v1/agent-obs-scene-create/requests/${tracking.proposal.request_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
  if (!validItem(result) || !same(result,tracking)) throw Error()
  if (result.status === 'pending') { setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.'); return }
  if(!store(null))throw Error('Sledování nelze odstranit.');setSaved(false);setTracking(null);setNotice(`Žádost ${result.proposal.request_id}: ${labels[result.status]}${result.result?` – ${results[result.result]}`:''}.`); await load()
 } catch { setError('Výsledek žádosti nelze ověřit; sledování pokračuje.') } finally { setBusy(false) } }
 return <section className="panel articles-panel" aria-labelledby="agent-obs-scene-create-title"><div className="panel-heading"><h2 id="agent-obs-scene-create-title" ref={heading} tabIndex={-1}>Agentní vytvoření scény v OBS</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
  <p>Agent připraví novou scénu a obrazový zdroj, případně vypnutý zvukový zdroj. Schválení samo OBS nemění. Zdroj zobrazuje aktuální verzi obrazové scény, takže její pozdější úpravy se mohou projevit. V prázdné kolekci může OBS novou scénu zvolit jako aktuální.</p>
  {error&&<p role="alert" className="error-message">{error}</p>}{notice&&<p role="status">{notice}</p>}
  {tracking&&<div><p>Výsledek žádosti <code>{tracking.proposal.request_id}</code> není ověřen. {saved?'Po obnovení karty zůstane k dohledání.':'Sledování je dostupné jen v tomto okně.'} Další rozhodování je pozastaveno.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit sledování?')){if(store(null)){setSaved(false);setTracking(null)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
  {invalid&&<div role="alert"><p>Uložené sledování žádosti nelze přečíst. Dřívější rozhodnutí může být neznámé.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější žádost mohla být schválena. Odstranit nečitelný záznam?')&&store(null))setInvalid(false)}}>Odstranit nečitelný záznam</button></div>}
  {policy&&<p><label htmlFor="agent-obs-scene-create-policy">Vytvoření OBS scény agentem</label>{' '}<select id="agent-obs-scene-create-policy" value={policy.mode} disabled={!ready||busy||!!tracking||invalid} onChange={e=>void setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat potvrzení</option><option value="direct">Povolit přímo</option></select></p>}
  <h3>Čekající návrhy</h3>{ready&&!items.length&&<p>Žádné čekající návrhy.</p>}<ul className="article-list">{items.map(item=>{const p=item.proposal,s=item.snapshot,o=s.observation,suffix=p.request_id.replaceAll('-','');return <li key={p.request_id}><strong>{s.scene_name}</strong><p>Obrazová scéna <code>{p.visual_scene_id}</code> · revize {p.expected_scene_revision} · {p.show_current?'se zobrazením právě hrané skladby':'bez zobrazení právě hrané skladby'}</p><p>Názvy v OBS: <code>NewsRS scéna {suffix}</code>, <code>NewsRS obraz {suffix}</code>{p.include_playlist_audio&&<>, <code>NewsRS zvuk {suffix}</code></>}.</p><p>Zvuk: {p.include_playlist_audio?`${p.audio_kind}, playlist revize ${p.expected_playlist_revision}, ${s.playlist_entries} položek; zdroj bude vypnutý`:'bez zvukového zdroje'}</p><p>OBS při kontrole: profil {o.profile}, kolekce {o.collection}, aktuální scéna {o.current_scene ?? 'nezjištěna'}, vysílání {o.stream_active?'aktivní':'neaktivní'}, nahrávání {o.recording_active?'aktivní':'neaktivní'}, obraz {o.width} × {o.height} px.</p><p>Port obrazu {s.page_port}{s.audio_port!==null?`, port zvuku ${s.audio_port}`:''} · žádost <code>{p.request_id}</code> · platí do {new Date(item.expires_at).toLocaleTimeString('cs-CZ')}</p><button type="button" disabled={!ready||busy||!!tracking||invalid||policy?.mode!=='review'||policy.revision!==item.policy_revision||Date.parse(item.expires_at)<=Date.now()} onClick={()=>void resolve(item,true)}>Povolit vytvoření scény</button>{' '}<button type="button" disabled={!ready||busy||!!tracking||invalid} onClick={()=>void resolve(item,false)}>Zamítnout návrh</button></li>})}</ul>
 </div></section>
}
