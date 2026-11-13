import { storeReview } from './verifiedSessionTracking'
import {useCallback,useEffect,useRef,useState} from 'react'
import {apiRequest} from './api'

type Model = 'yue2-3b-q8_0'|'yue2-3b-q5_k_m'|'yue2-3b-q6_k'
type Policy = {revision:number;mode:'review'|'direct'}
type Proposal = {request_id:string;model:Model;expected_identity:string;expected_size_bytes:number}
type Review = {proposal:Proposal;policy_revision:number;status:'pending';created_at:number;expires_at:number}
type Context = {model:Model;state:'present'|'absent'|'unsafe'|'unavailable'|'unsupported';identity:string|null;size_bytes:number|null;active_jobs:boolean;observed_at:number}
const models:Model[]=['yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k']
const uuid=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/
const digest=/^[0-9a-f]{64}$/
function validPolicy(x:unknown):x is Policy {
  if(!x||typeof x!=='object')return false
  const p=x as Policy;return Number.isSafeInteger(p.revision)&&p.revision>=0&&(p.mode==='review'||p.mode==='direct')
}
function validReviews(x:unknown):x is Review[] {
  return Array.isArray(x)&&x.length<=100&&new Set(x.map((r:Review|null)=>r?.proposal?.request_id)).size===x.length&&x.every((r:Review)=>r?.status==='pending'&&r.proposal&&uuid.test(r.proposal.request_id)&&
    models.includes(r.proposal.model)&&digest.test(r.proposal.expected_identity)&&Number.isSafeInteger(r.proposal.expected_size_bytes)&&
    r.proposal.expected_size_bytes>=0&&Number.isSafeInteger(r.policy_revision)&&r.policy_revision>=0&&Number.isFinite(r.created_at)&&r.created_at>=0&&Number.isFinite(r.expires_at)&&r.expires_at>r.created_at)
}
const trackingKey='newsrs-model-removal-review-v1'
type Tracking={item:Review;accept:boolean}
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const x:unknown=JSON.parse(raw);if(!x||typeof x!=='object')return {value:null,invalid:true};const t=x as Tracking;return typeof t.accept==='boolean'&&validReviews([t.item])?{value:t,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
function resultStatus(value:unknown,item:Review):string|null{if(!value||typeof value!=='object'||Array.isArray(value))return null;const r=value as Record<string,unknown>,p=r.proposal as Proposal;if(!p||p.request_id!==item.proposal.request_id||p.model!==item.proposal.model||p.expected_identity!==item.proposal.expected_identity||p.expected_size_bytes!==item.proposal.expected_size_bytes||r.policy_revision!==item.policy_revision||r.created_at!==item.created_at||r.expires_at!==item.expires_at)return null
 const status=r.status;if(typeof status!=='string'||!['pending','approved','running','executing','completed','uncertain','expired','rejected'].includes(status))return null;const time=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)&&v>=item.created_at
 if((r.started_at!==null)!==['running','executing','completed','uncertain'].includes(status)||(r.resolved_at!==null)!==['completed','uncertain','expired','rejected'].includes(status)||(r.started_at!==null&&!time(r.started_at))||(r.resolved_at!==null&&(!time(r.resolved_at)||(typeof r.started_at==='number'&&Number(r.resolved_at)<r.started_at))))return null
 if(status==='completed'?r.removed_bytes!==item.proposal.expected_size_bytes:r.removed_bytes!==null)return null;return status}
const statusLabels:Record<string,string>={approved:'schválena; agent ji musí ještě předat',running:'předává se',executing:'odstraňování probíhá',completed:'odstranění bylo dokončeno',uncertain:'výsledek odstranění není známý; zkontrolujte model',expired:'vypršela',rejected:'zamítnuta'}
function validContext(value:unknown,model:Model):value is Context {
  if(!value||typeof value!=='object')return false
  const x=value as Context
  return x.model===model&&['present','absent','unsafe','unavailable','unsupported'].includes(x.state)&&typeof x.active_jobs==='boolean'&&
    Number.isFinite(x.observed_at)&&(x.state==='present' ? typeof x.identity==='string'&&digest.test(x.identity)&&Number.isSafeInteger(x.size_bytes)&&
    (x.size_bytes??-1)>=0 : x.identity===null&&x.size_bytes===null)
}

function RequestRow({item,policy,busy,ready,onResolve}:{item:Review;policy:Policy|null;busy:boolean;ready:boolean;onResolve:(item:Review,accept:boolean)=>void}) {
  const [context,setContext]=useState<Context|null>(null);const [now,setNow]=useState(Date.now());const [confirm,setConfirm]=useState<boolean|null>(null)
  const cancel=useRef<HTMLButtonElement>(null),permit=useRef<HTMLButtonElement>(null),reject=useRef<HTMLButtonElement>(null)
  const restore=useRef<boolean|null>(null)
  useEffect(()=>{
    const controller=new AbortController();let checking=false
    async function refresh(){
      if(checking||document.hidden)return
      checking=true
      try {
        const data:unknown=await(await apiRequest(`/api/v1/agent-model-removal/context/${item.proposal.model}`,
          {cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(5000)])})).json()
        if(!controller.signal.aborted){setContext(validContext(data,item.proposal.model)?data:null);setNow(Date.now())}
      }catch{if(!controller.signal.aborted){setContext(null);setNow(Date.now())}}finally{checking=false}
    }
    void refresh();const poll=window.setInterval(()=>void refresh(),5000),clock=window.setInterval(()=>setNow(Date.now()),1000)
    const visible=()=>{if(!document.hidden)void refresh()};document.addEventListener('visibilitychange',visible)
    return()=>{controller.abort();window.clearInterval(poll);window.clearInterval(clock);document.removeEventListener('visibilitychange',visible)}
  },[item.proposal.model])
  useEffect(()=>{
    if(confirm!==null)cancel.current?.focus()
    else if(restore.current!==null){const target=restore.current;restore.current=null;(target?permit.current:reject.current)?.focus()}
  },[confirm])
  const age=context?Math.max(now,Date.now())/1000-context.observed_at:Infinity
  const valid=context?.state==='present'&&context.identity===item.proposal.expected_identity&&context.size_bytes===item.proposal.expected_size_bytes&&
    !context.active_jobs&&age>=0&&age<=9
  const canApprove=!!policy&&policy.mode==='review'&&policy.revision===item.policy_revision&&item.expires_at*1000>Math.max(now,Date.now())&&valid
  return <li><strong>Odstranění {item.proposal.model}</strong><p>Žádost <code>{item.proposal.request_id}</code> · {item.proposal.expected_size_bytes.toLocaleString('cs-CZ')} B · platí do {new Date(item.expires_at*1000).toLocaleTimeString('cs-CZ')}</p>
    <p>Identita souboru z metadat: <code style={{overflowWrap:'anywhere'}}>{item.proposal.expected_identity}</code>. Odstraní se pouze uvedená varianta z úložiště NewsRS; společný VAE, engine a hotové skladby zůstanou. Pro další použití bude třeba variantu znovu připravit.</p>
    {valid?<p role="status">Soubor odpovídá žádosti a není evidována čekající ani běžící úloha této varianty. Stav se může změnit.</p>:<p role="status">Soubor, úlohy nebo aktuálnost stavu nelze potvrdit. Povolení bude dostupné po ověření odpovídajícího souboru bez aktivních úloh.</p>}
    {confirm!==null?<div role="group" aria-label="Potvrzení rozhodnutí o modelu"><p>{confirm?'Povolit odstranění této varianty?':'Zamítnout tento návrh?'}</p>
      <button ref={cancel} type="button" onClick={()=>setConfirm(null)}>Zpět</button>{' '}
      <button type="button" disabled={busy||!ready||(confirm&&!canApprove)} onClick={()=>{if(!confirm||canApprove)onResolve(item,confirm)}}>{confirm?'Potvrdit povolení':'Potvrdit zamítnutí'}</button></div>:
      <><button ref={permit} type="button" disabled={busy||!ready||!canApprove} onClick={()=>{restore.current=true;setConfirm(true)}}>Povolit</button>{' '}
        <button ref={reject} type="button" disabled={busy||!ready} onClick={()=>{restore.current=false;setConfirm(false)}}>Zamítnout</button></>}
  </li>
}

export function AgentModelRemovalPanel(){
  const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid)
  const [policy,setPolicy]=useState<Policy|null>(null),[items,setItems]=useState<Review[]>([]),[busy,setBusy]=useState(false),[ready,setReady]=useState(false)
  const [error,setError]=useState(''),[notice,setNotice]=useState('');const heading=useRef<HTMLHeadingElement>(null)
  const load=useCallback(async()=>{
    setBusy(true);setReady(false);setError('')
    try{
      const [setting,requests]:unknown[]=await Promise.all(['/api/v1/agent-model-removal/settings','/api/v1/agent-model-removal/requests']
        .map(path=>apiRequest(path,{cache:'no-store',signal:AbortSignal.timeout(10000)}).then(response=>response.json())))
      if(!validPolicy(setting)||!validReviews(requests))throw new Error('invalid')
      setPolicy(setting);setItems(requests);setReady(true)
    }catch{setError('Stav agentních žádostí o odstranění modelu nelze načíst. Zkuste jej obnovit.')}
    finally{setBusy(false)}
  },[])
  useEffect(()=>{void load()},[load])
  async function setMode(mode:Policy['mode']){
    if(!policy||!ready||busy||tracking||invalidTracking||mode===policy.mode)return
    setBusy(true);setReady(false);setError('');setNotice('')
    try{
      const result:unknown=await(await apiRequest('/api/v1/agent-model-removal/settings',{method:'PUT',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({mode,expected_revision:policy.revision}),signal:AbortSignal.timeout(10000)})).json()
      if(!validPolicy(result)||result.mode!==mode||result.revision!==policy.revision+1)throw new Error('invalid')
      setNotice('Pravidlo bylo uloženo.');await load()
    }catch{setError('Výsledek změny pravidla není známý. Obnovte stav a ověřte jej.')}
    finally{setBusy(false)}
  }
  async function resolve(item:Review,accept:boolean){if(!ready||busy||tracking||invalidTracking)return
    const next={item,accept};if(!storeReview(trackingKey,next)){setInvalidTracking(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setTracking(next)
    setBusy(true);setReady(false);setError('');setNotice('')
    try{const value:unknown=await(await apiRequest(`/api/v1/agent-model-removal/requests/${item.proposal.request_id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(15000)})).json();if(resultStatus(value,item)!==(accept?'approved':'rejected'))throw Error();if(!storeReview(trackingKey,null))throw Error();setTracking(null);setNotice(accept?'Návrh byl schválen. Agent jej musí ještě provést.':'Návrh byl zamítnut.');await load()}
    catch{setError('Výsledek vyřízení není známý. Ověřte žádost podle identifikátoru.')}
    finally{setBusy(false);heading.current?.focus()}
  }
  async function lookup(){if(!tracking||busy)return;const restore=!!heading.current?.closest('section')?.contains(document.activeElement);setBusy(true);setError('');try{const value:unknown=await(await apiRequest(`/api/v1/agent-model-removal/requests/${tracking.item.proposal.request_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();const result=resultStatus(value,tracking.item);if(!result)throw Error();if(result==='pending'||(result==='approved'&&!tracking.accept)){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}if(!storeReview(trackingKey,null))throw Error();setTracking(null);setNotice(`Žádost ${tracking.item.proposal.request_id}: ${statusLabels[result]}.`);await load()}catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false);if(restore&&document.activeElement===document.body)heading.current?.focus()}}
  return <section className="panel articles-panel" aria-labelledby="agent-model-removal-title"><div className="panel-heading"><h2 ref={heading} tabIndex={-1} id="agent-model-removal-title">Agentní odstranění modelu</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Uživatel může vyžadovat potvrzení každé žádosti. Schválení samo soubor neodstraní; agent musí žádost ještě předat. Před odstraněním je nutné ukončit hudební dohled NewsRS. Po nejistém výsledku ověřte stav před dalším rozhodnutím.</p>
    {error&&<p role="alert" className="error-message">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {tracking&&<div><p>Výsledek žádosti <code>{tracking.item.proposal.request_id}</code> není ověřen. Sledování zůstane po obnovení této karty. Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(storeReview(trackingKey,null))setTracking(null);else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
    {invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(storeReview(trackingKey,null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policy&&<p><label htmlFor="model-removal-policy">Odstranění spravovaného modelu</label>{' '}<select id="model-removal-policy" value={policy.mode} disabled={busy||!ready||!!tracking||invalidTracking} onChange={e=>void setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat potvrzení</option><option value="direct">Povolit přímo</option></select></p>}
    <h3>Čekající návrhy</h3>{ready&&!items.length&&<p>Žádné čekající návrhy.</p>}
    <ul className="article-list">{items.map(item=><RequestRow key={`${item.proposal.request_id}-${tracking?'tracking':'ready'}-${invalidTracking?'invalid':'valid'}`} item={item} policy={policy} busy={busy} ready={ready&&!tracking&&!invalidTracking} onResolve={(request,accept)=>void resolve(request,accept)}/>)}</ul>
  </div></section>
}
