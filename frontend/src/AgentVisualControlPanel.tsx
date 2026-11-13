import {storeReview} from './verifiedSessionTracking'
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Action = 'start' | 'stop'
type Policy = { revision:number; mode:'review'|'direct' }
type Proposal = { request_id:string; action:Action; epoch:string; scene_id:string|null; expected_scene_revision:number|null; allow_local_clients:boolean|null; allow_current:boolean|null }
type Review = { proposal:Proposal; policy_revision:number; status:'pending'; created_at:number; expires_at:number }
type StopContext = { epoch:string; scene_id:string; allow_current:boolean; observed_at:number }
const actions:Action[] = ['start','stop']
const labels:Record<Action,string> = {start:'Spuštění obrazového mostu', stop:'Zastavení obrazového mostu'}
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/
function validPolicy(value:unknown):value is Policy {
  if (!value || typeof value !== 'object') return false
  const x = value as Policy
  return Number.isSafeInteger(x.revision) && x.revision >= 0 && (x.mode === 'review' || x.mode === 'direct')
}
function validReviews(value:unknown):value is Review[] {
  return Array.isArray(value) && value.length <= 100 && value.every((item:Review) => {
    const p = item?.proposal
    if (!p || item.status !== 'pending' || !uuid.test(p.request_id) || !/^[0-9a-f]{32}$/.test(p.epoch) ||
        !actions.includes(p.action) || !Number.isSafeInteger(item.policy_revision) || item.policy_revision < 0 || !Number.isFinite(item.created_at) || item.created_at < 0 || !Number.isFinite(item.expires_at) || item.expires_at-item.created_at!==300) return false
    if (p.action === 'start') return typeof p.scene_id === 'string' && uuid.test(p.scene_id) && Number.isSafeInteger(p.expected_scene_revision) &&
      (p.expected_scene_revision ?? 0) >= 1 && p.allow_local_clients === true && typeof p.allow_current === 'boolean'
    return p.scene_id === null && p.expected_scene_revision === null && p.allow_local_clients === null && p.allow_current === null
  })
}

const trackingKey='newsrs-visual-control-review-v1'
type Tracking={item:Review;accept:boolean}
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const x=JSON.parse(raw) as Tracking;return x&&typeof x.accept==='boolean'&&validReviews([x.item])?{value:x,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
function resultStatus(value:unknown,item:Review):{status:string;result:string|null}|null {
 if(!value||typeof value!=='object'||Array.isArray(value))return null
 const r=value as Record<string,unknown>,p=r.proposal
 if(!p||typeof p!=='object'||Array.isArray(p))return null
 const proposal=p as Record<string,unknown>,keys=['request_id','action','epoch','scene_id','expected_scene_revision','allow_local_clients','allow_current'] as const
 if(keys.some(key=>proposal[key]!==item.proposal[key])||r.policy_revision!==item.policy_revision||r.created_at!==item.created_at||r.expires_at!==item.expires_at)return null
 const status=r.status;if(typeof status!=='string'||!['pending','approved','running','executing','completed','uncertain','expired','rejected'].includes(status))return null
 const validTime=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)&&v>=item.created_at
 if((r.started_at!==null)!==['running','executing','completed','uncertain'].includes(status)||(r.resolved_at!==null)!==['completed','uncertain','expired','rejected'].includes(status)||(r.started_at!==null&&!validTime(r.started_at))||(r.resolved_at!==null&&(!validTime(r.resolved_at)||(typeof r.started_at==='number'&&Number(r.resolved_at)<r.started_at))))return null
 if(status==='completed'){if(typeof r.result!=='string'||!['applied','changed','unavailable'].includes(r.result))return null;return {status,result:r.result}}
 return r.result===null?{status,result:null}:null
}
function SceneDetails({ id, revision }:{id:string;revision:number|null}) {
  const [value,setValue] = useState<{name:string;revision:number}|null>(null)
  const [unavailable,setUnavailable] = useState(false)
  useEffect(() => {
    const controller = new AbortController(); setValue(null); setUnavailable(false)
    apiRequest(`/api/v1/visual/scenes/${encodeURIComponent(id)}`, {cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(10000)])})
      .then(response => response.json()).then((data:unknown) => {
        if (!data || typeof data !== 'object' || !('id' in data) || data.id !== id || !('name' in data) || typeof data.name !== 'string' ||
            !('revision' in data) || !Number.isSafeInteger(data.revision) || (data.revision as number) < 1) throw new Error('invalid')
        if (!controller.signal.aborted) setValue({name:data.name,revision:data.revision as number})
      }).catch(() => { if (!controller.signal.aborted) setUnavailable(true) })
    return () => controller.abort()
  },[id,revision])
  if (unavailable) return <p role="status">Název a aktuální verzi scény se nepodařilo ověřit.</p>
  if (!value) return <p role="status">Ověřuji název a verzi scény…</p>
  return <p>{revision === null ? 'Naposledy načtená scéna' : 'Aktuální scéna'}: {value.name} · verze {value.revision}.{revision !== null && value.revision !== revision && ' Scéna se změnila; tento návrh nelze schválit bez nové žádosti.'}{revision === null && ' Její obsah se může za běhu změnit.'}</p>
}

function validStopContext(value:unknown):value is StopContext {
  if (!value || typeof value !== 'object') return false
  const x = value as Record<string,unknown>
  return x.status === 'running' && typeof x.epoch === 'string' && /^[0-9a-f]{32}$/.test(x.epoch) &&
    typeof x.scene_id === 'string' && uuid.test(x.scene_id) && typeof x.allow_current === 'boolean' &&
    typeof x.port === 'number' && Number.isSafeInteger(x.port) && x.port >= 1 && x.port <= 65535 &&
    typeof x.observed_at === 'number' && Number.isFinite(x.observed_at)
}

export function AgentVisualControlPanel() {
  const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid)
  const [policies,setPolicies] = useState<Record<Action,Policy>|null>(null)
  const [items,setItems] = useState<Review[]>([])
  const [busy,setBusy] = useState(false); const [ready,setReady] = useState(false)
  const [error,setError] = useState(''); const [notice,setNotice] = useState('')
  const [confirmation,setConfirmation] = useState<{id:string; accept:boolean}|null>(null)
  const [stopContext,setStopContext] = useState<StopContext|null>(null); const [now,setNow] = useState(Date.now())
  const sectionRef = useRef<HTMLElement>(null); const headingRef = useRef<HTMLHeadingElement>(null)
  const returnFocus = useRef<{id:string;accept:boolean}|null>(null); const cancelRef = useRef<HTMLButtonElement>(null)
  const load = useCallback(async () => {
    setBusy(true); setReady(false); setError('')
    try {
      const values:unknown[] = await Promise.all([...actions.map(action => `/api/v1/agent-visual-control/settings/${action}`), '/api/v1/agent-visual-control/requests']
        .map(path => apiRequest(path,{cache:'no-store',signal:AbortSignal.timeout(10000)}).then(response => response.json())))
      if (!validPolicy(values[0]) || !validPolicy(values[1]) || !validReviews(values[2]) || new Set(values[2].map(item=>item.proposal.request_id)).size!==values[2].length) throw new Error('Odpověď nelze ověřit.')
      let observed:StopContext|null = null
      if (values[2].some(item => item.proposal.action === 'stop')) {
        try {
          const raw:unknown = await (await apiRequest('/api/v1/obs/visual-bridge/agent-context',{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
          if (validStopContext(raw)) observed = raw
        } catch { /* The proposal remains visible but cannot be approved without a current observation. */ }
      }
      setStopContext(observed); setNow(Date.now()); setPolicies({start:values[0],stop:values[1]}); setItems(values[2]); setReady(true)
    } catch { setError('Stav agentního ovládání se nepodařilo načíst. Zkuste jej obnovit.') }
    finally { setBusy(false) }
  },[])
  useEffect(() => { void load() },[load])
  useEffect(() => {
    if (!items.length) return
    const timer = window.setInterval(() => setNow(Date.now()),1000)
    return () => window.clearInterval(timer)
  },[items])
  useEffect(() => {
    if (!items.some(item => item.proposal.action === 'stop')) return
    const controller = new AbortController(); let checking = false
    async function refreshStop() {
      if (checking || document.hidden) return
      checking = true
      try {
        const raw:unknown = await (await apiRequest('/api/v1/obs/visual-bridge/agent-context',
          {cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(5000)])})).json()
        if (!controller.signal.aborted) {setStopContext(validStopContext(raw) ? raw : null); setNow(Date.now())}
      } catch { if (!controller.signal.aborted) {setStopContext(null); setNow(Date.now())} }
      finally { checking = false }
    }
    const timer = window.setInterval(() => void refreshStop(),5000)
    const onVisibility = () => { if (!document.hidden) void refreshStop() }
    document.addEventListener('visibilitychange',onVisibility)
    return () => {controller.abort(); window.clearInterval(timer); document.removeEventListener('visibilitychange',onVisibility)}
  },[items])
  useEffect(() => {
    if (confirmation) cancelRef.current?.focus()
    else if (returnFocus.current) {
      const target = returnFocus.current; returnFocus.current = null
      sectionRef.current?.querySelector<HTMLButtonElement>(`button[data-request="${target.id}"][data-accept="${target.accept}"]`)?.focus()
    }
  },[confirmation])
  async function setMode(action:Action, mode:Policy['mode']) {
    if (!ready || busy || !policies || tracking || invalidTracking || mode === policies[action].mode) return
    setBusy(true); setReady(false); setNotice(''); setError('')
    try {
      const result:unknown = await (await apiRequest(`/api/v1/agent-visual-control/settings/${action}`,{method:'PUT',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({mode,expected_revision:policies[action].revision}),signal:AbortSignal.timeout(10000)})).json()
      if (!validPolicy(result) || result.mode !== mode || result.revision !== policies[action].revision + 1) throw new Error('invalid')
      setNotice('Pravidlo bylo uloženo.'); await load()
    } catch { setError('Výsledek změny pravidla není známý. Obnovte stav a ověřte jej.') }
    finally { setBusy(false) }
  }
  async function resolve(item:Review, accept:boolean) {
    if (busy || !ready || tracking || invalidTracking || confirmation?.id!==item.proposal.request_id || confirmation.accept!==accept || (accept && !canAccept(item))) return
    const next={item,accept};if(!storeReview(trackingKey,next)){setInvalidTracking(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setTracking(next)
    returnFocus.current=null;setBusy(true);setReady(false);setNotice('');setError('')
    try{const value:unknown=await(await apiRequest(`/api/v1/agent-visual-control/requests/${encodeURIComponent(item.proposal.request_id)}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(15000)})).json()
      if(resultStatus(value,item)?.status!==(accept?'approved':'rejected'))throw Error('Výsledek žádosti nelze ověřit.')
      if(!storeReview(trackingKey,null))throw Error('Sledování nelze odstranit.');setTracking(null);setConfirmation(null)
      setNotice(accept?'Návrh byl schválen. Agent jej musí ještě provést.':'Návrh byl zamítnut.');await load()
    }catch(e){setError(`${e instanceof Error?e.message:'Výsledek vyřízení není známý.'} Ověřte žádost ${item.proposal.request_id}.`)}
    finally{setBusy(false);headingRef.current?.focus()}
  }
  async function lookup(){if(!tracking||busy)return;setBusy(true);setError('');try{const value:unknown=await(await apiRequest(`/api/v1/agent-visual-control/requests/${encodeURIComponent(tracking.item.proposal.request_id)}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();const result=resultStatus(value,tracking.item);if(!result)throw Error()
    if(result.status==='pending'||result.status==='running'||result.status==='executing'||(result.status==='approved'&&!tracking.accept)){setNotice(result.status==='running'||result.status==='executing'?'Předání probíhá; výsledek zůstává sledovaný.':'Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}
    if(!storeReview(trackingKey,null))throw Error();setTracking(null);setConfirmation(null)
    const label=result.status==='completed'?(result.result==='applied'?'provedena; ověřte aktuální stav mostu':result.result==='changed'?'služba hlásí změněný stav; ověřte most':'služba hlásí nedostupný stav; ověřte most'):result.status==='approved'?'schválena; agent ji ještě musí provést':result.status==='uncertain'?'výsledek není známý; ověřte aktuální stav mostu':result.status==='expired'?'vypršela':'zamítnuta'
    setNotice(`Žádost ${tracking.item.proposal.request_id}: ${label}. Stav mostu nepotvrzuje zobrazení v OBS ani doručení.`);await load()
  }catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  function matchingStop(item:Review) {
    if (!stopContext || stopContext.epoch !== item.proposal.epoch) return false
    const age = Math.max(now,Date.now())/1000 - stopContext.observed_at
    return age >= 0 && age <= 9
  }
  function canAccept(item:Review) {
    return !!policies && policies[item.proposal.action].mode === 'review' && policies[item.proposal.action].revision === item.policy_revision &&
      item.expires_at*1000 > Math.max(now,Date.now()) && (item.proposal.action !== 'stop' || matchingStop(item))
  }
  return <section ref={sectionRef} className="panel articles-panel" aria-labelledby="agent-visual-title"><div className="panel-heading"><h2 ref={headingRef} tabIndex={-1} id="agent-visual-title">Agentní ovládání obrazového mostu</h2><button type="button" disabled={busy} onClick={() => void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Pro spuštění a zastavení lze nastavit potvrzení zvlášť. Schválení samo most neovládá; agent musí žádost ještě předat. Spuštění zpřístupní vybranou scénu a její média místním klientům. Stav mostu nepotvrzuje zobrazení v OBS ani doručení.</p>
    {error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}{tracking&&<div><p>Výsledek žádosti <code>{tracking.item.proposal.request_id}</code> není ověřen. Sledování zůstane po obnovení této karty. Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(storeReview(trackingKey,null)){setTracking(null);setConfirmation(null)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}{invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(storeReview(trackingKey,null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policies && actions.map(action => <p key={action}><label htmlFor={`visual-control-policy-${action}`}>{labels[action]}</label>{' '}
      <select id={`visual-control-policy-${action}`} value={policies[action].mode} disabled={busy || !ready || !!tracking || invalidTracking || confirmation !== null} onChange={event => void setMode(action,event.target.value as Policy['mode'])}>
        <option value="review">Vyžadovat potvrzení</option><option value="direct">Povolit přímo</option></select></p>)}
    <h3>Čekající návrhy</h3>{ready && !items.length && <p>Žádné čekající návrhy.</p>}
    <ul className="article-list">{items.map(item => <li key={item.proposal.request_id}>
      <strong>{labels[item.proposal.action]}</strong><p>Žádost: <code>{item.proposal.request_id}</code> · instance: <code>{item.proposal.epoch}</code> · platí do {new Date(item.expires_at*1000).toLocaleTimeString('cs-CZ')}</p>
      {item.proposal.action === 'start' && <p>Scéna: <code>{item.proposal.scene_id}</code> · verze {item.proposal.expected_scene_revision} · informace o aktuální skladbě: {item.proposal.allow_current?'povoleny':'zakázány'}. Scénu a její obsah lze zkontrolovat v knihovně scén.</p>}
      {item.proposal.action === 'start' && item.proposal.scene_id && item.proposal.expected_scene_revision !== null && <SceneDetails id={item.proposal.scene_id} revision={item.proposal.expected_scene_revision} />}
      {item.proposal.action === 'stop' && (matchingStop(item) && stopContext ? <><p>Most nyní nabízí scénu <code>{stopContext.scene_id}</code>; informace o aktuální skladbě jsou {stopContext.allow_current?'povoleny':'zakázány'}. Stav je ověřen pouze pro tuto chvíli.</p><SceneDetails id={stopContext.scene_id} revision={null} /></> : <p role="status">Aktuální instanci a scénu mostu nelze ověřit nebo se změnila. Před povolením obnovte stav.</p>)}
      {confirmation?.id === item.proposal.request_id ? <div role="group" aria-label="Potvrzení rozhodnutí"><p>{confirmation.accept?'Povolit tento návrh?':'Zamítnout tento návrh?'}</p>
        <button ref={cancelRef} type="button" onClick={() => setConfirmation(null)}>Zpět</button>{' '}
        <button type="button" disabled={busy || !ready || !!tracking || invalidTracking || (confirmation.accept && !canAccept(item))} onClick={() => void resolve(item,confirmation.accept)}>{confirmation.accept?'Potvrdit povolení':'Potvrdit zamítnutí'}</button></div> : <>
        <button type="button" data-request={item.proposal.request_id} data-accept="true" disabled={busy || !ready || !!tracking || invalidTracking || confirmation !== null || !canAccept(item)}
          onClick={() => {returnFocus.current={id:item.proposal.request_id,accept:true}; setConfirmation({id:item.proposal.request_id,accept:true})}}>Povolit</button>{' '}
        <button type="button" data-request={item.proposal.request_id} data-accept="false" disabled={busy || !ready || !!tracking || invalidTracking || confirmation !== null} onClick={() => {returnFocus.current={id:item.proposal.request_id,accept:false}; setConfirmation({id:item.proposal.request_id,accept:false})}}>Zamítnout</button></>}
    </li>)}</ul>
  </div></section>
}
