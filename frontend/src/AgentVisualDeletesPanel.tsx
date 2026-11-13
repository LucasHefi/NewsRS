import { storeReview } from './verifiedSessionTracking'
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Policy = { revision: number; mode: 'review' | 'direct' }
type Asset = { id: string; title: string; media_type: string; size_bytes: number; sha256: string; created_at: string }
type Request = { id: string; asset_id: string; snapshot: Asset; policy_revision: number; status: string; created_at: string }
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
const revision = (v: unknown) => Number.isSafeInteger(v) && Number(v) >= 0 && Number(v) <= 2147483647
const isPolicy = (v: unknown): v is Policy => { const p = v as Policy; return !!p && revision(p.revision) && (p.mode === 'review' || p.mode === 'direct') }
const isRequest = (v: unknown): v is Request => {
  const r = v as Request, s = r?.snapshot
  return !!r && uuid.test(r.id) && uuid.test(r.asset_id) && revision(r.policy_revision) && r.status === 'pending' && !!s && s.id === r.asset_id && typeof s.title === 'string' && typeof s.media_type === 'string' && Number.isSafeInteger(s.size_bytes) && s.size_bytes > 0 && /^[a-f0-9]{64}$/.test(s.sha256) && typeof s.created_at === 'string' && typeof r.created_at === 'string' && Number.isFinite(Date.parse(r.created_at))
}

const trackingKey='newsrs-visual-delete-review-v1'
type Tracking={item:Request;accept:boolean}
type Outcome={status:'pending'|'removing'|'completed'|'uncertain'|'rejected';file_removed:boolean|null;directory_synced:boolean|null}
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const x:unknown=JSON.parse(raw);if(!x||typeof x!=='object')return {value:null,invalid:true};const t=x as Tracking;return typeof t.accept==='boolean'&&isRequest(t.item)?{value:t,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
function outcome(value:unknown,item:Request):Outcome|null{if(!value||typeof value!=='object'||Array.isArray(value))return null;const r=value as Record<string,unknown>,s=r.snapshot as Asset,a=item.snapshot;if(!s||r.id!==item.id||r.asset_id!==item.asset_id||r.policy_revision!==item.policy_revision||r.created_at!==item.created_at||s.id!==a.id||s.title!==a.title||s.media_type!==a.media_type||s.size_bytes!==a.size_bytes||s.sha256!==a.sha256||s.created_at!==a.created_at)return null
 const status=r.status;if(typeof status!=='string'||!['pending','removing','completed','uncertain','rejected'].includes(status))return null;const stamp=(v:unknown)=>typeof v==='string'&&Number.isFinite(Date.parse(v));if((r.started_at!==null)!==['removing','completed','uncertain'].includes(status)||(r.started_at!==null&&!stamp(r.started_at)))return null
 if(['pending','removing'].includes(status)){if(r.resolved_at!==null||r.file_removed!==null||r.directory_synced!==null)return null}
 else if(!stamp(r.resolved_at))return null
 else if(status==='completed'){if(typeof r.file_removed!=='boolean'||typeof r.directory_synced!=='boolean'||(!r.file_removed&&r.directory_synced))return null}
 else if(r.file_removed!==null||r.directory_synced!==null)return null
 return r as Outcome}
function describe(out:Outcome):string{if(out.status==='rejected')return 'Návrh byl zamítnut.';if(out.status==='uncertain')return 'Výsledek odstranění není známý; ověřte médium a jeho soubor.';if(out.status==='completed')return out.file_removed&&out.directory_synced?'Médium a jeho soubor byly odstraněny.':'Záznam média byl odstraněn, ale úklid souboru nebo jeho potvrzení nebyly dokončeny.';return 'Rozhodnutí dosud nebylo dokončeno.'}
export function AgentVisualDeletesPanel() {
  const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid)
  const [policy, setPolicy] = useState<Policy | null>(null), [mode, setMode] = useState<Policy['mode']>('review'), [items, setItems] = useState<Request[]>([])
  const [busy, setBusy] = useState(false), [current, setCurrent] = useState(false), [error, setError] = useState(''), [notice, setNotice] = useState('')
  const [confirmation, setConfirmation] = useState<{id: string; accept: boolean} | null>(null)
  const cancel = useRef<HTMLButtonElement>(null), heading = useRef<HTMLHeadingElement>(null), returnFocus = useRef<string | null>(null), completed = useRef(false)
  useEffect(() => { if (confirmation) cancel.current?.focus(); else if (returnFocus.current) { document.getElementById(`visual-delete-action-${returnFocus.current}`)?.focus(); returnFocus.current = null } }, [confirmation])
  useEffect(() => { if (!busy && completed.current) { completed.current = false; heading.current?.focus() } }, [busy])
  const load = useCallback(async () => {
    setBusy(true); setCurrent(false); setError('')
    try {
      const [p, list]: unknown[] = await Promise.all(['/api/v1/agent-visual-deletes/settings', '/api/v1/agent-visual-deletes/requests?limit=100'].map(async url => (await apiRequest(url, { cache: 'no-store', signal: AbortSignal.timeout(10000) })).json()))
      if (!isPolicy(p) || !Array.isArray(list) || list.length > 100 || new Set(list.map((x:Request|null)=>x?.id)).size !== list.length || !list.every(isRequest)) throw new Error('Odpověď serveru není platná.')
      setPolicy(p); setMode(p.mode); setItems(list); setCurrent(true)
    } catch (e) { setError(e instanceof Error ? e.message : 'Stav žádostí nelze načíst.') } finally { setBusy(false) }
  }, [])
  useEffect(() => { void load() }, [load])
  async function save() {
    if (!policy || busy || !current || tracking || invalidTracking) return
    setBusy(true); setCurrent(false); setError(''); setNotice('')
    try {
      const result: unknown = await (await apiRequest('/api/v1/agent-visual-deletes/settings', { method: 'PUT', headers: {'Content-Type':'application/json'}, body: JSON.stringify({mode, expected_revision: policy.revision}), signal: AbortSignal.timeout(10000) })).json()
      if (!isPolicy(result) || result.mode !== mode || result.revision !== policy.revision+1) throw new Error('Výsledek nastavení nelze ověřit.')
      setNotice('Nastavení uloženo.'); await load()
    } catch (e) { setError(`${e instanceof Error ? e.message : 'Nastavení nelze uložit.'} Obnovte stav.`) } finally { setBusy(false) }
  }
  async function resolve(item: Request, accept: boolean) {
    if (busy || !current || tracking || invalidTracking || confirmation?.id !== item.id || confirmation.accept !== accept) return
    const next={item,accept};if(!storeReview(trackingKey,next)){setInvalidTracking(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setTracking(next)
    setBusy(true);setCurrent(false);setError('');setNotice('')
    try{const value:unknown=await(await apiRequest(`/api/v1/agent-visual-deletes/requests/${item.id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json();const result=outcome(value,item);if(!result||(!accept&&result.status!=='rejected')||(accept&&!['removing','completed','uncertain'].includes(result.status)))throw Error('Výsledek žádosti nelze ověřit.')
      if(result.status==='removing'){setNotice('Odstraňování probíhá; výsledek zůstává sledovaný.');return}if(!storeReview(trackingKey,null))throw Error('Sledování nelze odstranit.');setTracking(null);completed.current=true;setConfirmation(null);setNotice(describe(result));await load()
    }catch(e){setError(`${e instanceof Error?e.message:'Žádost nelze vyřídit.'} Ověřte výsledek podle identifikátoru: ${item.id}.`)}finally{setBusy(false)}
  }
  async function lookup(){if(!tracking||busy)return;setBusy(true);setError('');try{const value:unknown=await(await apiRequest(`/api/v1/agent-visual-deletes/requests/${tracking.item.id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();const result=outcome(value,tracking.item);if(!result)throw Error();if(result.status==='pending'||result.status==='removing'){setNotice(result.status==='pending'?'Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.':'Odstraňování probíhá; výsledek zůstává sledovaný.');return}if(!storeReview(trackingKey,null))throw Error();setTracking(null);setConfirmation(null);setNotice(describe(result));await load()}catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  return <section className="panel articles-panel" aria-labelledby="agent-visual-deletes"><div className="panel-heading"><h2 ref={heading} tabIndex={-1} id="agent-visual-deletes">Agentní odstranění médií</h2><button type="button" disabled={busy} onClick={() => void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Médium použité v uložené scéně nebo její historii odstranit nelze. Při potvrzení se znovu ověří jeho identita; odstranění nelze vrátit.</p>
    {error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}
    {tracking&&<div><p>Výsledek žádosti <code>{tracking.item.id}</code> není ověřen. Sledování zůstane po obnovení této karty. Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(storeReview(trackingKey,null)){setTracking(null);setConfirmation(null)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
    {invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(storeReview(trackingKey,null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policy && <><label htmlFor="agent-visual-delete-policy">Odstraňování médií navržené agentem</label>{' '}<select id="agent-visual-delete-policy" value={mode} disabled={busy || !current || !!tracking || invalidTracking} onChange={e => setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat moje potvrzení</option><option value="direct">Povolit přímo</option></select>{' '}<button type="button" disabled={busy || !current || !!tracking || invalidTracking || mode === policy.mode} onClick={() => void save()}>Uložit pravidlo</button></>}
    <h3>Čekající návrhy</h3>{current && !items.length && <p>Žádné čekající návrhy.</p>}<ul className="article-list">{items.map(item => { const s=item.snapshot, valid=policy?.revision===item.policy_revision && policy.mode==='review'; return <li key={item.id}><p>Žádost: <code>{item.id}</code></p><p>Médium: {s.title} · {s.media_type} · {s.size_bytes} bajtů · vytvořeno {s.created_at}</p><p>SHA-256: <code>{s.sha256}</code></p>{!valid && <p role="status">Pravidlo se změnilo; návrh nelze potvrdit.</p>}
      {confirmation?.id===item.id ? <div className="delete-confirm" role="group" aria-label={confirmation.accept?'Potvrzení odstranění média':'Potvrzení zamítnutí návrhu'}><p>{confirmation.accept?'Opravdu odstranit toto médium?':'Zamítnout návrh bez odstranění média?'}</p><div className="feed-actions"><button ref={cancel} type="button" disabled={busy} onClick={() => {returnFocus.current=item.id;setConfirmation(null)}}>Zpět k návrhu</button><button type="button" disabled={busy || !current || !!tracking || invalidTracking || (confirmation.accept && !valid)} onClick={() => void resolve(item,confirmation.accept)}>{confirmation.accept?'Potvrdit odstranění':'Potvrdit zamítnutí'}</button></div></div> : <><button id={`visual-delete-action-${item.id}`} type="button" disabled={busy || !current || !!tracking || invalidTracking || !valid} onClick={() => setConfirmation({id:item.id,accept:true})}>Odstranit médium</button>{' '}<button type="button" disabled={busy || !current || !!tracking || invalidTracking} onClick={() => setConfirmation({id:item.id,accept:false})}>Zamítnout návrh</button></>}
    </li> })}</ul></div></section>
}
