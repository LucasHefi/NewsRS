import {storeReview} from './verifiedSessionTracking'
import {useCallback,useEffect,useRef,useState} from 'react'
import {apiRequest} from './api'

type Policy={revision:number;mode:'review'|'direct'}
type Proposal={request_id:string;action:'observe'|'revoke';session_id:string|null;instance_id:string|null;revision:number|null}
type Review={proposal:Proposal;status:string;policy_revision:number;created_at:number;expires_at:number}
type Snapshot={instance_id:string;revision:number;sessions:{id:string;age_seconds:number;idle_seconds:number}[];observed_at:number}
const uuid=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/
const ref=/^[0-9a-f]{32}$/
function validPolicy(x:unknown):x is Policy {const p=x as Policy;return !!p&&Number.isSafeInteger(p.revision)&&p.revision>=0&&p.revision<=2147483647&&(p.mode==='review'||p.mode==='direct')}
function validReviews(x:unknown,status:string):x is Review[] {return Array.isArray(x)&&x.length<=100&&x.every((r:Review)=>r?.status===status&&
  r.proposal&&uuid.test(r.proposal.request_id)&&['observe','revoke'].includes(r.proposal.action)&&Number.isSafeInteger(r.policy_revision)&&r.policy_revision>=0&&r.policy_revision<=2147483647&&Number.isFinite(r.created_at)&&r.created_at>=0&&Number.isFinite(r.expires_at)&&r.expires_at-r.created_at===300&&
  (r.proposal.action==='observe'?r.proposal.session_id===null&&r.proposal.instance_id===null&&r.proposal.revision===null:
    typeof r.proposal.session_id==='string'&&ref.test(r.proposal.session_id)&&typeof r.proposal.instance_id==='string'&&ref.test(r.proposal.instance_id)&&Number.isSafeInteger(r.proposal.revision)&&r.proposal.revision!>=0))}
function validSnapshot(x:unknown):x is Snapshot {
  const s=x as Snapshot
  if(!s||typeof s.instance_id!=='string'||!ref.test(s.instance_id)||!Number.isSafeInteger(s.revision)||s.revision<0||typeof s.observed_at!=='number'||!Number.isFinite(s.observed_at)||s.observed_at<0||!Array.isArray(s.sessions)||s.sessions.length<1||s.sessions.length>20)return false
  const ids=new Set<string>()
  return s.sessions.every(v=>{if(!v||typeof v.id!=='string'||!ref.test(v.id)||ids.has(v.id)||!Number.isSafeInteger(v.age_seconds)||v.age_seconds<0||v.age_seconds>43200||!Number.isSafeInteger(v.idle_seconds)||v.idle_seconds<0||v.idle_seconds>1800)return false;ids.add(v.id);return true})
}

const trackingKey='newsrs-session-review-v1'
type Tracking={item:Review;accept:boolean}
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const x=JSON.parse(raw) as Tracking;return x&&typeof x.accept==='boolean'&&validReviews([x.item],'pending')&&x.item.proposal.action==='revoke'?{value:x,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
function resultStatus(value:unknown,item:Review):{status:string;revocation:string|null}|null{
 if(!value||typeof value!=='object'||Array.isArray(value))return null;const r=value as Record<string,unknown>,p=r.proposal
 if(!p||typeof p!=='object'||Array.isArray(p))return null;const proposal=p as Record<string,unknown>
 if((['request_id','action','session_id','instance_id','revision'] as const).some(key=>proposal[key]!==item.proposal[key])||r.policy_revision!==item.policy_revision||r.created_at!==item.created_at||r.expires_at!==item.expires_at)return null
 const status=r.status;if(typeof status!=='string'||!['pending','approved','executing','completed','uncertain','expired','rejected'].includes(status))return null
 const validTime=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)&&v>=item.created_at
 if((r.started_at!==null)!==['executing','completed','uncertain'].includes(status)||(r.resolved_at!==null)!==['completed','uncertain','expired','rejected'].includes(status)||(r.started_at!==null&&!validTime(r.started_at))||(r.resolved_at!==null&&(!validTime(r.resolved_at)||(typeof r.started_at==='number'&&Number(r.resolved_at)<r.started_at))))return null
 if(status==='completed'){if(!r.result||typeof r.result!=='object'||Array.isArray(r.result)||r.result_fresh!==null)return null;const result=r.result as Record<string,unknown>;if(result.snapshot!==null||typeof result.revocation!=='string'||!['revoked','stale','current','missing','unauthorized'].includes(result.revocation))return null;return {status,revocation:result.revocation}}
 return r.result===null&&r.result_fresh===null?{status,revocation:null}:null
}
// Polling does not extend the login's idle timeout. The server claims each request once.
export function AgentSessionRelay(){
  useEffect(()=>{let stopped=false,running=false;const controller=new AbortController()
    async function poll(){
      if(stopped||running||document.hidden)return
      running=true
      try{
        const auth=await fetch('/auth/status',{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(5000)])})
        if(!auth.ok||(await auth.json()).enabled!==true)return
        const response=await apiRequest('/api/v1/agent-sessions/requests?status=approved',{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(5000)])})
        const items:unknown=await response.json();if(!validReviews(items,'approved'))return
        for(const item of items){if(stopped||document.hidden)break
          await apiRequest(`/api/v1/agent-sessions/requests/${item.proposal.request_id}/dispatch`,{method:'POST',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(10000)])}).catch(()=>null)
        }
      }catch{/* No live observation is reported if the logged-in UI is unavailable. */}finally{running=false}
    }
    void poll();const timer=window.setInterval(()=>void poll(),5000)
    const visible=()=>{if(!document.hidden)void poll()};document.addEventListener('visibilitychange',visible)
    return()=>{stopped=true;controller.abort();window.clearInterval(timer);document.removeEventListener('visibilitychange',visible)}
  },[])
  return null
}

export function AgentSessionsPanel(){
  const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid)
  const [policy,setPolicy]=useState<Policy|null>(null),[items,setItems]=useState<Review[]>([]),[snapshot,setSnapshot]=useState<Snapshot|null>(null)
  const [busy,setBusy]=useState(false),[ready,setReady]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const [now,setNow]=useState(Date.now())
  const [confirmation,setConfirmation]=useState<{item:Review;accept:boolean}|null>(null)
  const cancel=useRef<HTMLButtonElement>(null),heading=useRef<HTMLHeadingElement>(null)
  const load=useCallback(async()=>{
    setBusy(true);setReady(false);setError('')
    try{
      const [p,r,s]:unknown[]=await Promise.all(['/api/v1/agent-sessions/settings','/api/v1/agent-sessions/requests?status=pending','/api/v1/agent-sessions/current']
        .map(path=>apiRequest(path,{cache:'no-store',signal:AbortSignal.timeout(10000)}).then(res=>res.json())))
      if(!validPolicy(p)||!validReviews(r,'pending')||r.some(item=>item.proposal.action!=='revoke')||new Set(r.map(item=>item.proposal.request_id)).size!==r.length||!validSnapshot(s))throw new Error('invalid')
      setPolicy(p);setItems(r);setSnapshot(s);setReady(true)
    }catch{setPolicy(null);setSnapshot(null);setItems([]);setError('Agentní správu relací lze použít pouze v otevřeném přihlášeném místním rozhraní.')}
    finally{setBusy(false)}
  },[])
  useEffect(()=>{void load()},[load])
  useEffect(()=>{const controller=new AbortController();let running=false
    async function refresh(){if(running||document.hidden)return;running=true
      try{const value:unknown=await(await apiRequest('/api/v1/agent-sessions/current',{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(5000)])})).json()
        if(!controller.signal.aborted)setSnapshot(validSnapshot(value)?value:null)
      }catch{if(!controller.signal.aborted)setSnapshot(null)}finally{running=false}}
    const clock=window.setInterval(()=>setNow(Date.now()),1000),poll=window.setInterval(()=>void refresh(),5000)
    const visible=()=>{setNow(Date.now());if(!document.hidden)void refresh()};document.addEventListener('visibilitychange',visible)
    return()=>{controller.abort();window.clearInterval(clock);window.clearInterval(poll);document.removeEventListener('visibilitychange',visible)}
  },[])
  useEffect(()=>{if(confirmation)cancel.current?.focus()},[confirmation])
  async function setMode(mode:Policy['mode']){
    if(!policy||!ready||busy||tracking||invalidTracking||mode===policy.mode)return
    setBusy(true);setReady(false);setNotice('');setError('')
    try{const value:unknown=await(await apiRequest('/api/v1/agent-sessions/settings',{method:'PUT',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({mode,expected_revision:policy.revision}),signal:AbortSignal.timeout(10000)})).json()
      if(!validPolicy(value)||value.mode!==mode||value.revision!==policy.revision+1)throw new Error('invalid')
      setNotice('Pravidlo bylo uloženo. Starší neprovedené návrhy byly zneplatněny.');await load()
    }catch{setError('Výsledek změny pravidla není známý. Obnovte stav.')}
    finally{setBusy(false)}
  }
  async function resolve(item:Review,accept:boolean){
    if(!ready||busy||tracking||invalidTracking||confirmation?.item.proposal.request_id!==item.proposal.request_id||confirmation.accept!==accept)return
    const next={item,accept};if(!storeReview(trackingKey,next)){setInvalidTracking(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setTracking(next)
    setBusy(true);setReady(false);setError('');setNotice('')
    try{const value:unknown=await(await apiRequest(`/api/v1/agent-sessions/requests/${item.proposal.request_id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json()
      if(resultStatus(value,item)?.status!==(accept?'approved':'rejected'))throw Error('Výsledek rozhodnutí nelze ověřit.')
      if(!storeReview(trackingKey,null))throw Error('Sledování nelze odstranit.');setTracking(null);setConfirmation(null);setNotice(accept?'Návrh byl povolen; otevřené přihlášené rozhraní jej může předat k provedení.':'Návrh byl zamítnut.');await load()
    }catch(e){setError(`${e instanceof Error?e.message:'Výsledek rozhodnutí není známý.'} Ověřte žádost ${item.proposal.request_id}.`)}finally{setBusy(false);heading.current?.focus()}
  }
  async function lookup(){if(!tracking||busy)return;setBusy(true);setError('');try{const value:unknown=await(await apiRequest(`/api/v1/agent-sessions/requests/${tracking.item.proposal.request_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();const result=resultStatus(value,tracking.item);if(!result)throw Error()
    if(result.status==='pending'||result.status==='executing'||(result.status==='approved'&&!tracking.accept)){setNotice(result.status==='executing'?'Předání probíhá; výsledek zůstává sledovaný.':'Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}
    if(!storeReview(trackingKey,null))throw Error();setTracking(null);setConfirmation(null)
    const outcomes:Record<string,string>={revoked:'relace byla odvolána',stale:'stav se změnil; ověřte relace',current:'vlastní předávající relaci nelze odvolat',missing:'relace nebyla nalezena',unauthorized:'přihlášení nebylo k dispozici'}
    const label=result.status==='completed'?outcomes[result.revocation!]:result.status==='approved'?'schválena; předání může být zahájeno':result.status==='uncertain'?'výsledek není známý; ověřte relace':result.status==='expired'?'vypršela':'zamítnuta'
    setNotice(`Žádost ${tracking.item.proposal.request_id}: ${label}.`);await load()
  }catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  return <section className="panel articles-panel" aria-labelledby="agent-session-title"><div className="panel-heading"><h2 ref={heading} tabIndex={-1} id="agent-session-title">Agentní správa přihlášení</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Otevřené přihlášené rozhraní předává agentovi požadované krátkodobé snímky relací bez přihlašovacích údajů. Odvolání vlastní předávající relace není možné. Přímý režim dovolí agentovi odvolávat jiné relace bez dalšího potvrzení.</p>
    {error&&<p role="status">{error}</p>}{notice&&<p role="status">{notice}</p>}{tracking&&<div><p>Výsledek žádosti <code>{tracking.item.proposal.request_id}</code> není ověřen. Sledování zůstane po obnovení této karty. Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(storeReview(trackingKey,null)){setTracking(null);setConfirmation(null)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}{invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(storeReview(trackingKey,null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policy&&<p><label htmlFor="agent-session-policy">Odvolání jiné relace</label>{' '}<select id="agent-session-policy" value={policy.mode} disabled={!ready||busy||!!tracking||invalidTracking} onChange={e=>void setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat potvrzení</option><option value="direct">Povolit přímo</option></select></p>}
    <h3>Čekající návrhy</h3>{ready&&!items.length&&<p>Žádné čekající návrhy.</p>}
    <ul>{items.map(item=>{const p=item.proposal,age=snapshot?Math.max(now,Date.now())/1000-snapshot.observed_at:Infinity
      const current=!!snapshot&&age>=0&&age<=15&&snapshot.instance_id===p.instance_id&&snapshot.revision===p.revision&&snapshot.sessions.some(s=>s.id===p.session_id)
      const permit=current&&!!policy&&policy.mode==='review'&&policy.revision===item.policy_revision&&item.expires_at>Math.max(now,Date.now())/1000
      const selecting=confirmation?.item.proposal.request_id===p.request_id
      return <li key={p.request_id}><p>Odvolat relaci <code>{p.session_id}</code> · žádost <code>{p.request_id}</code></p>
        <p>{current?'Relace a verze při kontrole odpovídají; před provedením se znovu ověří.':'Stav se změnil nebo zastaral. Obnovte seznam; návrh lze zamítnout.'}</p>
        {selecting?<div role="group" aria-label="Potvrzení rozhodnutí o relaci"><p>{confirmation.accept?'Povolit odvolání této relace?':'Zamítnout návrh?'}</p><button ref={cancel} type="button" onClick={()=>setConfirmation(null)}>Zpět</button>{' '}<button type="button" disabled={busy||!ready||!!tracking||invalidTracking||(confirmation.accept&&!permit)} onClick={()=>void resolve(item,confirmation.accept)}>Potvrdit</button></div>:
          <><button type="button" disabled={busy||!ready||!!tracking||invalidTracking||!permit} onClick={()=>setConfirmation({item,accept:true})}>Povolit</button>{' '}<button type="button" disabled={busy||!ready||!!tracking||invalidTracking} onClick={()=>setConfirmation({item,accept:false})}>Zamítnout</button></>}
      </li>})}</ul>
  </div></section>
}
