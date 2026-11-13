import { storeReview } from './verifiedSessionTracking'
import {useCallback,useEffect,useRef,useState} from 'react'
import {apiRequest} from './api'

type Model='yue2-3b-q8_0'|'yue2-3b-q5_k_m'|'yue2-3b-q6_k'
type Partial={kind:'model'|'shared_vae';present:boolean;identity:string|null;size_bytes:number|null;expected_size_bytes:number}
type Context={model:Model;state:'available'|'unsafe'|'unavailable'|'unsupported';files:Partial[]|null;observed_at:number}
type Policy={revision:number;mode:'review'|'direct'}
type Review={proposal:{request_id:string;context:Context};policy_revision:number;status:string;created_at:number;expires_at:number}
const uuid=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/,digest=/^[0-9a-f]{64}$/
const models:Model[]=['yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k']
function validPolicy(x:unknown):x is Policy{const p=x as Policy;return !!p&&Number.isSafeInteger(p.revision)&&p.revision>=0&&(p.mode==='review'||p.mode==='direct')}
function validContext(x:unknown):x is Context{const c=x as Context
  if(!c||!models.includes(c.model)||!['available','unsafe','unavailable','unsupported'].includes(c.state)||!Number.isFinite(c.observed_at))return false
  if(c.state!=='available')return c.files===null
  return Array.isArray(c.files)&&c.files.length===2&&c.files.every((f,i)=>!!f&&f.kind===(i===0?'model':'shared_vae')&&typeof f.present==='boolean'&&
    Number.isSafeInteger(f.expected_size_bytes)&&f.expected_size_bytes>0&&(f.present?typeof f.identity==='string'&&digest.test(f.identity)&&Number.isSafeInteger(f.size_bytes)&&f.size_bytes!>=0&&f.size_bytes!<=f.expected_size_bytes:f.identity===null&&f.size_bytes===null))
}
function validItems(x:unknown):x is Review[]{return Array.isArray(x)&&x.length<=100&&new Set(x.map((r:Review|null)=>r?.proposal?.request_id)).size===x.length&&x.every((r:Review)=>r?.status==='pending'&&r.proposal&&uuid.test(r.proposal.request_id)&&validContext(r.proposal.context)&&r.proposal.context.state==='available'&&Number.isSafeInteger(r.policy_revision)&&r.policy_revision>=0&&Number.isFinite(r.created_at)&&r.created_at>=0&&Number.isFinite(r.expires_at)&&r.expires_at>r.created_at)}
const trackingKey='newsrs-partial-discard-review-v1'
type Tracking={item:Review;accept:boolean}
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const x:unknown=JSON.parse(raw);if(!x||typeof x!=='object')return {value:null,invalid:true};const t=x as Tracking;return typeof t.accept==='boolean'&&validItems([t.item])?{value:t,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
function resultStatus(value:unknown,item:Review):string|null{if(!value||typeof value!=='object'||Array.isArray(value))return null;const r=value as Record<string,unknown>,p=r.proposal as Review['proposal'],a=item.proposal.context,c=p?.context;if(!p||p.request_id!==item.proposal.request_id||!validContext(c)||c.model!==a.model||c.state!==a.state||c.observed_at!==a.observed_at||!c.files||!a.files||!c.files.every((f,i)=>{const x=a.files![i];return f.kind===x.kind&&f.present===x.present&&f.identity===x.identity&&f.size_bytes===x.size_bytes&&f.expected_size_bytes===x.expected_size_bytes})||r.policy_revision!==item.policy_revision||r.created_at!==item.created_at||r.expires_at!==item.expires_at)return null
 const status=r.status;if(typeof status!=='string'||!['pending','approved','executing','applying','completed','uncertain','expired','rejected'].includes(status))return null;const time=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)&&v>=item.created_at
 if((r.started_at!==null)!==['executing','applying','completed','uncertain'].includes(status)||(r.resolved_at!==null)!==['completed','uncertain','expired','rejected'].includes(status)||(r.started_at!==null&&!time(r.started_at))||(r.resolved_at!==null&&(!time(r.resolved_at)||(typeof r.started_at==='number'&&Number(r.resolved_at)<r.started_at))))return null
 const total=a.files.reduce((sum,f)=>sum+(f.size_bytes??0),0);if(!Number.isSafeInteger(total)||(status==='completed'?r.removed_bytes!==total:r.removed_bytes!==null))return null;return status}
const statusLabels:Record<string,string>={approved:'povolena; agent ji ještě musí předat',executing:'předává se',applying:'odstraňování probíhá',completed:'rozpracované části byly odstraněny',uncertain:'výsledek odstranění není známý; zkontrolujte soubory',expired:'vypršela',rejected:'zamítnuta'}
function sameFiles(a:Context,b:Context){return a.state==='available'&&b.state==='available'&&a.model===b.model&&JSON.stringify(a.files)===JSON.stringify(b.files)}

function RequestRow({item,policy,ready,busy,onResolve}:{item:Review;policy:Policy|null;ready:boolean;busy:boolean;onResolve:(item:Review,accept:boolean)=>void}){
  const [context,setContext]=useState<Context|null>(null),[now,setNow]=useState(Date.now()),[confirm,setConfirm]=useState<boolean|null>(null)
  const back=useRef<HTMLButtonElement>(null),permit=useRef<HTMLButtonElement>(null),reject=useRef<HTMLButtonElement>(null),restore=useRef<boolean|null>(null)
  const expected=item.proposal.context
  useEffect(()=>{const controller=new AbortController();let checking=false
    async function refresh(){if(checking||document.hidden)return;checking=true
      try{const value:unknown=await(await apiRequest(`/api/v1/agent-model-partial-discard/context/${expected.model}`,{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(5000)])})).json()
        if(!controller.signal.aborted){setContext(validContext(value)?value:null);setNow(Date.now())}}
      catch{if(!controller.signal.aborted){setContext(null);setNow(Date.now())}}finally{checking=false}}
    void refresh();const timer=window.setInterval(()=>void refresh(),5000),clock=window.setInterval(()=>setNow(Date.now()),1000)
    const visible=()=>{if(!document.hidden)void refresh()};document.addEventListener('visibilitychange',visible)
    return()=>{controller.abort();window.clearInterval(timer);window.clearInterval(clock);document.removeEventListener('visibilitychange',visible)}
  },[expected.model])
  useEffect(()=>{if(confirm!==null)back.current?.focus();else if(restore.current!==null){const choice=restore.current;restore.current=null;(choice?permit.current:reject.current)?.focus()}},[confirm])
  const age=context?Math.max(now,Date.now())/1000-context.observed_at:Infinity
  const current=!!context&&age>=0&&age<=9&&sameFiles(expected,context)
  const canApprove=current&&!!policy&&policy.mode==='review'&&policy.revision===item.policy_revision&&item.expires_at>Math.max(now,Date.now())/1000
  return <li><p>Odstranit rozpracované části {expected.model} · žádost <code>{item.proposal.request_id}</code></p>
    <ul>{expected.files?.map(file=><li key={file.kind}>{file.kind==='model'?'Varianta modelu':'Sdílený VAE pro všechny varianty'}: {file.present?`${file.size_bytes?.toLocaleString('cs-CZ')} B`:'soubor není přítomen'}</li>)}</ul>
    <p>Odstraňují se uvedené rozpracované části včetně případného sdíleného VAE; dokončené modely zůstávají. Částečná chyba může vyžadovat ruční kontrolu.</p>
    <p role="status">{current?'Soubory odpovídají návrhu; před odstraněním se znovu ověří.':'Soubory se změnily nebo je nelze ověřit. Návrh lze zamítnout.'}</p>
    {confirm!==null?<div role="group" aria-label="Potvrzení rozhodnutí o rozpracovaných souborech"><p>{confirm?'Povolit odstranění uvedených částí?':'Zamítnout návrh?'}</p>
      <button ref={back} type="button" onClick={()=>setConfirm(null)}>Zpět</button>{' '}<button type="button" disabled={busy||!ready||(confirm&&!canApprove)} onClick={()=>void onResolve(item,confirm)}>{confirm?'Potvrdit povolení':'Potvrdit zamítnutí'}</button></div>:
      <><button ref={permit} type="button" disabled={busy||!ready||!canApprove} onClick={()=>{restore.current=true;setConfirm(true)}}>Povolit</button>{' '}
      <button ref={reject} type="button" disabled={busy||!ready} onClick={()=>{restore.current=false;setConfirm(false)}}>Zamítnout</button></>}
  </li>
}

export function AgentModelPartialDiscardPanel(){
  const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid)
  const [policy,setPolicy]=useState<Policy|null>(null),[items,setItems]=useState<Review[]>([]),[busy,setBusy]=useState(false),[ready,setReady]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const heading=useRef<HTMLHeadingElement>(null)
  const load=useCallback(async()=>{setBusy(true);setReady(false);setError('')
    try{const [p,r]:unknown[]=await Promise.all(['/api/v1/agent-model-partial-discard/settings','/api/v1/agent-model-partial-discard/requests'].map(path=>apiRequest(path,{cache:'no-store',signal:AbortSignal.timeout(10000)}).then(x=>x.json())))
      if(!validPolicy(p)||!validItems(r))throw new Error('invalid');setPolicy(p);setItems(r);setReady(true)
    }catch{setError('Žádosti o odstranění rozpracovaných souborů nelze načíst.')}
    finally{setBusy(false)}
  },[])
  useEffect(()=>{void load()},[load])
  async function setMode(mode:Policy['mode']){if(!policy||!ready||busy||tracking||invalidTracking||mode===policy.mode)return
    setBusy(true);setReady(false);setError('');setNotice('')
    try{const value:unknown=await(await apiRequest('/api/v1/agent-model-partial-discard/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,expected_revision:policy.revision}),signal:AbortSignal.timeout(10000)})).json()
      if(!validPolicy(value)||value.mode!==mode||value.revision!==policy.revision+1)throw new Error('invalid');setNotice('Pravidlo bylo uloženo.');await load()
    }catch{setError('Výsledek změny pravidla není známý. Obnovte stav.')}finally{setBusy(false)}
  }
  async function resolve(item:Review,accept:boolean){if(!ready||busy||tracking||invalidTracking)return
    const next={item,accept};if(!storeReview(trackingKey,next)){setInvalidTracking(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setTracking(next)
    setBusy(true);setReady(false);setError('');setNotice('')
    try{const value:unknown=await(await apiRequest(`/api/v1/agent-model-partial-discard/requests/${item.proposal.request_id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json();if(resultStatus(value,item)!==(accept?'approved':'rejected'))throw Error();if(!storeReview(trackingKey,null))throw Error();setTracking(null);setNotice(accept?'Návrh byl povolen. Agent jej musí ještě předat.':'Návrh byl zamítnut.');await load()}
    catch{setError('Výsledek rozhodnutí není známý. Ověřte žádost podle identifikátoru.')}
    finally{setBusy(false);heading.current?.focus()}
  }
  async function lookup(){if(!tracking||busy)return;setBusy(true);setError('');try{const value:unknown=await(await apiRequest(`/api/v1/agent-model-partial-discard/requests/${tracking.item.proposal.request_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();const result=resultStatus(value,tracking.item);if(!result)throw Error();if(result==='pending'||(result==='approved'&&!tracking.accept)){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}if(!storeReview(trackingKey,null))throw Error();setTracking(null);setNotice(`Žádost ${tracking.item.proposal.request_id}: ${statusLabels[result]}.`);await load()}catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  return <section className="panel articles-panel" aria-labelledby="agent-partial-discard-title"><div className="panel-heading"><h2 id="agent-partial-discard-title" ref={heading} tabIndex={-1}>Agentní odstranění rozpracovaných částí</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Odstraňují se pouze konkrétně zkontrolované rozpracované soubory. Po nejistém výsledku ověřte stav před dalším pokusem.</p>
    {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {tracking&&<div><p>Výsledek žádosti <code>{tracking.item.proposal.request_id}</code> není ověřen. Sledování zůstane po obnovení této karty. Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(storeReview(trackingKey,null))setTracking(null);else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
    {invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(storeReview(trackingKey,null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policy&&<p><label htmlFor="partial-discard-policy">Odstranění rozpracovaných částí agentem</label>{' '}<select id="partial-discard-policy" value={policy.mode} disabled={!ready||busy||!!tracking||invalidTracking} onChange={e=>void setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat potvrzení</option><option value="direct">Povolit přímo</option></select></p>}
    <h3>Čekající návrhy</h3>{ready&&!items.length&&<p>Žádné čekající návrhy.</p>}<ul>{items.map(item=><RequestRow key={`${item.proposal.request_id}-${tracking?'tracking':'ready'}-${invalidTracking?'invalid':'valid'}`} item={item} policy={policy} ready={ready&&!tracking&&!invalidTracking} busy={busy} onResolve={resolve}/>)}</ul>
  </div></section>
}
