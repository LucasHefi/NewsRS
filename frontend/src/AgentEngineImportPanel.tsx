import { storeReview } from './verifiedSessionTracking'
import {useCallback,useEffect,useRef,useState} from 'react'
import {apiRequest} from './api'

type Context={revision:string;source:'ready'|'missing'|'busy'|'unavailable'|'unsupported';source_identity:string|null;source_bytes:number|null;target:'absent'|'present'|'unsafe'|'unsupported';observed_at:number}
type Policy={revision:number;mode:'review'|'direct'}
type Review={proposal:{request_id:string;context:Context};policy_revision:number;status:string;created_at:number;expires_at:number}
const uuid=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/,digest=/^[0-9a-f]{64}$/
function validPolicy(x:unknown):x is Policy{const p=x as Policy;return !!p&&Number.isSafeInteger(p.revision)&&p.revision>=0&&(p.mode==='review'||p.mode==='direct')}
function validContext(x:unknown):x is Context{const c=x as Context;return !!c&&typeof c.revision==='string'&&c.revision.length>0&&c.revision.length<=128&&Number.isFinite(c.observed_at)&&
  ['ready','missing','busy','unavailable','unsupported'].includes(c.source)&&['absent','present','unsafe','unsupported'].includes(c.target)&&
  (c.source==='ready'?typeof c.source_identity==='string'&&digest.test(c.source_identity)&&Number.isSafeInteger(c.source_bytes)&&c.source_bytes!>0:c.source_identity===null&&c.source_bytes===null)}
function validItems(x:unknown):x is Review[]{return Array.isArray(x)&&x.length<=100&&new Set(x.map((r:Review|null)=>r?.proposal?.request_id)).size===x.length&&x.every((r:Review)=>r?.status==='pending'&&r.proposal&&uuid.test(r.proposal.request_id)&&validContext(r.proposal.context)&&r.proposal.context.source==='ready'&&r.proposal.context.target==='absent'&&Number.isSafeInteger(r.policy_revision)&&r.policy_revision>=0&&Number.isFinite(r.created_at)&&r.created_at>=0&&Number.isFinite(r.expires_at)&&r.expires_at>r.created_at)}
const trackingKey='newsrs-engine-import-review-v1'
type Tracking={item:Review;accept:boolean}
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const x:unknown=JSON.parse(raw);if(!x||typeof x!=='object')return {value:null,invalid:true};const t=x as Tracking;return typeof t.accept==='boolean'&&validItems([t.item])?{value:t,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
function resultStatus(value:unknown,item:Review):string|null{if(!value||typeof value!=='object'||Array.isArray(value))return null;const r=value as Record<string,unknown>,p=r.proposal as Review['proposal'],a=item.proposal.context,c=p?.context;if(!p||p.request_id!==item.proposal.request_id||!validContext(c)||c.revision!==a.revision||c.source!==a.source||c.source_identity!==a.source_identity||c.source_bytes!==a.source_bytes||c.target!==a.target||c.observed_at!==a.observed_at||r.policy_revision!==item.policy_revision||r.created_at!==item.created_at||r.expires_at!==item.expires_at)return null
 const status=r.status;if(typeof status!=='string'||!['pending','approved','executing','applying','completed','uncertain','expired','rejected'].includes(status))return null;const time=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)&&v>=item.created_at
 if((r.started_at!==null)!==['executing','applying','completed','uncertain'].includes(status)||(r.resolved_at!==null)!==['completed','uncertain','expired','rejected'].includes(status)||(r.started_at!==null&&!time(r.started_at))||(r.resolved_at!==null&&(!time(r.resolved_at)||(typeof r.started_at==='number'&&Number(r.resolved_at)<r.started_at))))return null
 if(status==='completed'?r.created!==true:r.created!==null)return null;return status}
const statusLabels:Record<string,string>={approved:'povolena; agent ji ještě musí předat',executing:'předává se',applying:'převzetí probíhá',completed:'engine byl převzat',uncertain:'výsledek převzetí není známý; zkontrolujte engine',expired:'vypršela',rejected:'zamítnuta'}
function sameSource(a:Context,b:Context){return a.source==='ready'&&b.source==='ready'&&a.target==='absent'&&b.target==='absent'&&a.revision===b.revision&&a.source_identity===b.source_identity&&a.source_bytes===b.source_bytes}

function RequestRow({item,policy,ready,busy,onResolve}:{item:Review;policy:Policy|null;ready:boolean;busy:boolean;onResolve:(item:Review,accept:boolean)=>void}){
  const [context,setContext]=useState<Context|null>(null),[now,setNow]=useState(Date.now()),[confirm,setConfirm]=useState<boolean|null>(null)
  const back=useRef<HTMLButtonElement>(null),permit=useRef<HTMLButtonElement>(null),reject=useRef<HTMLButtonElement>(null),restore=useRef<boolean|null>(null)
  const expected=item.proposal.context
  useEffect(()=>{const controller=new AbortController();let checking=false
    async function refresh(){if(checking||document.hidden)return;checking=true
      try{const value:unknown=await(await apiRequest('/api/v1/agent-engine-import/context',{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(5000)])})).json()
        if(!controller.signal.aborted){setContext(validContext(value)?value:null);setNow(Date.now())}}
      catch{if(!controller.signal.aborted){setContext(null);setNow(Date.now())}}finally{checking=false}}
    void refresh();const timer=window.setInterval(()=>void refresh(),5000),clock=window.setInterval(()=>setNow(Date.now()),1000)
    const visible=()=>{if(!document.hidden)void refresh()};document.addEventListener('visibilitychange',visible)
    return()=>{controller.abort();window.clearInterval(timer);window.clearInterval(clock);document.removeEventListener('visibilitychange',visible)}
  },[])
  useEffect(()=>{if(confirm!==null)back.current?.focus();else if(restore.current!==null){const choice=restore.current;restore.current=null;(choice?permit.current:reject.current)?.focus()}},[confirm])
  const age=context?Math.max(now,Date.now())/1000-context.observed_at:Infinity
  const current=!!context&&age>=0&&age<=9&&sameSource(expected,context)
  const canApprove=current&&!!policy&&policy.mode==='review'&&policy.revision===item.policy_revision&&item.expires_at>Math.max(now,Date.now())/1000
  return <li><p>Převzít místní engine YuE2 · žádost <code>{item.proposal.request_id}</code></p>
    <p>Revize <code style={{overflowWrap:'anywhere'}}>{expected.revision}</code> · {expected.source_bytes?.toLocaleString('cs-CZ')} B. Před uložením se kontrolují předepsané součty; shoda sama nedokazuje původ. Existující kopie se nepřepisuje.</p>
    <p role="status">{current?'Zdroj a prázdný cíl odpovídají návrhu; před uložením se znovu ověří.':'Zdroj nebo cíl se změnil či není dostupný. Návrh lze zamítnout.'}</p>
    {confirm!==null?<div role="group" aria-label="Potvrzení rozhodnutí o enginu"><p>{confirm?'Povolit převzetí tohoto enginu?':'Zamítnout návrh?'}</p><button ref={back} type="button" onClick={()=>setConfirm(null)}>Zpět</button>{' '}
      <button type="button" disabled={busy||!ready||(confirm&&!canApprove)} onClick={()=>void onResolve(item,confirm)}>{confirm?'Potvrdit povolení':'Potvrdit zamítnutí'}</button></div>:
      <><button ref={permit} type="button" disabled={busy||!ready||!canApprove} onClick={()=>{restore.current=true;setConfirm(true)}}>Povolit</button>{' '}
      <button ref={reject} type="button" disabled={busy||!ready} onClick={()=>{restore.current=false;setConfirm(false)}}>Zamítnout</button></>}
  </li>
}

export function AgentEngineImportPanel(){
  const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid)
  const [policy,setPolicy]=useState<Policy|null>(null),[items,setItems]=useState<Review[]>([]),[busy,setBusy]=useState(false),[ready,setReady]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const heading=useRef<HTMLHeadingElement>(null)
  const load=useCallback(async()=>{setBusy(true);setReady(false);setError('')
    try{const [p,r]:unknown[]=await Promise.all(['/api/v1/agent-engine-import/settings','/api/v1/agent-engine-import/requests'].map(path=>apiRequest(path,{cache:'no-store',signal:AbortSignal.timeout(10000)}).then(x=>x.json())))
      if(!validPolicy(p)||!validItems(r))throw new Error('invalid');setPolicy(p);setItems(r);setReady(true)
    }catch{setError('Žádosti o převzetí enginu nelze načíst.')}
    finally{setBusy(false)}
  },[])
  useEffect(()=>{void load()},[load])
  async function setMode(mode:Policy['mode']){if(!policy||!ready||busy||tracking||invalidTracking||mode===policy.mode)return
    setBusy(true);setReady(false);setError('');setNotice('')
    try{const value:unknown=await(await apiRequest('/api/v1/agent-engine-import/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,expected_revision:policy.revision}),signal:AbortSignal.timeout(10000)})).json()
      if(!validPolicy(value)||value.mode!==mode||value.revision!==policy.revision+1)throw new Error('invalid');setNotice('Pravidlo bylo uloženo.');await load()
    }catch{setError('Výsledek změny pravidla není známý. Obnovte stav.')}finally{setBusy(false)}
  }
  async function resolve(item:Review,accept:boolean){if(!ready||busy||tracking||invalidTracking)return
    const next={item,accept};if(!storeReview(trackingKey,next)){setInvalidTracking(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setTracking(next)
    setBusy(true);setReady(false);setError('');setNotice('')
    try{const value:unknown=await(await apiRequest(`/api/v1/agent-engine-import/requests/${item.proposal.request_id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json();if(resultStatus(value,item)!==(accept?'approved':'rejected'))throw Error();if(!storeReview(trackingKey,null))throw Error();setTracking(null);setNotice(accept?'Návrh byl povolen. Agent jej musí ještě předat.':'Návrh byl zamítnut.');await load()}
    catch{setError('Výsledek rozhodnutí není známý. Ověřte žádost podle identifikátoru.')}
    finally{setBusy(false);heading.current?.focus()}
  }
  async function lookup(){if(!tracking||busy)return;setBusy(true);setError('');try{const value:unknown=await(await apiRequest(`/api/v1/agent-engine-import/requests/${tracking.item.proposal.request_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();const result=resultStatus(value,tracking.item);if(!result)throw Error();if(result==='pending'||(result==='approved'&&!tracking.accept)){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}if(!storeReview(trackingKey,null))throw Error();setTracking(null);setNotice(`Žádost ${tracking.item.proposal.request_id}: ${statusLabels[result]}.`);await load()}catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  return <section className="panel articles-panel" aria-labelledby="agent-engine-import-title"><div className="panel-heading"><h2 id="agent-engine-import-title" ref={heading} tabIndex={-1}>Agentní převzetí místního enginu</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Engine se kopíruje z místní instalace a před zveřejněním ověřuje. Po nejistém výsledku ověřte stav před dalším pokusem.</p>
    {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {tracking&&<div><p>Výsledek žádosti <code>{tracking.item.proposal.request_id}</code> není ověřen. Sledování zůstane po obnovení této karty. Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(storeReview(trackingKey,null))setTracking(null);else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
    {invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(storeReview(trackingKey,null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policy&&<p><label htmlFor="engine-import-policy">Převzetí enginu agentem</label>{' '}<select id="engine-import-policy" value={policy.mode} disabled={!ready||busy||!!tracking||invalidTracking} onChange={e=>void setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat potvrzení</option><option value="direct">Povolit přímo</option></select></p>}
    <h3>Čekající návrhy</h3>{ready&&!items.length&&<p>Žádné čekající návrhy.</p>}<ul>{items.map(item=><RequestRow key={`${item.proposal.request_id}-${tracking?'tracking':'ready'}-${invalidTracking?'invalid':'valid'}`} item={item} policy={policy} ready={ready&&!tracking&&!invalidTracking} busy={busy} onResolve={resolve}/>)}</ul>
  </div></section>
}
