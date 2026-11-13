import { storeReview } from './verifiedSessionTracking'
import {useCallback,useEffect,useRef,useState} from 'react'
import {apiRequest} from './api'

type Model='yue2-3b-q8_0'|'yue2-3b-q5_k_m'|'yue2-3b-q6_k'
type Policy={revision:number;mode:'review'|'direct'}
type Proposal={request_id:string;transfer_id:string;operation:'download'|'import';model:Model}
type Review={proposal:Proposal;status:string;policy_revision:number;created_at:number;expires_at:number}
type Context={state:'running'|'idle'|'agent_managed'|'external'|'unsupported';transfer_id:string|null;operation:'download'|'import'|null;model:Model|null;cancel_requested:boolean|null;observed_at:number}
const uuid=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/,token=/^[0-9a-f]{32}$/
const models:Model[]=['yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k']
function validPolicy(x:unknown):x is Policy{const p=x as Policy;return !!p&&Number.isSafeInteger(p.revision)&&p.revision>=0&&(p.mode==='review'||p.mode==='direct')}
function validItems(x:unknown):x is Review[]{return Array.isArray(x)&&x.length<=100&&new Set(x.map((r:Review|null)=>r?.proposal?.request_id)).size===x.length&&x.every((r:Review)=>r?.status==='pending'&&r.proposal&&uuid.test(r.proposal.request_id)&&token.test(r.proposal.transfer_id)&&['download','import'].includes(r.proposal.operation)&&models.includes(r.proposal.model)&&Number.isSafeInteger(r.policy_revision)&&r.policy_revision>=0&&Number.isFinite(r.created_at)&&r.created_at>=0&&Number.isFinite(r.expires_at)&&r.expires_at>r.created_at)}
const trackingKey='newsrs-manual-transfer-cancel-review-v1'
type Tracking={item:Review;accept:boolean}
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const x:unknown=JSON.parse(raw);if(!x||typeof x!=='object')return {value:null,invalid:true};const t=x as Tracking;return typeof t.accept==='boolean'&&validItems([t.item])?{value:t,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
function resultStatus(value:unknown,item:Review):{status:string;result:string|null}|null{if(!value||typeof value!=='object'||Array.isArray(value))return null;const r=value as Record<string,unknown>,p=r.proposal as Proposal,a=item.proposal;if(!p||p.request_id!==a.request_id||p.transfer_id!==a.transfer_id||p.operation!==a.operation||p.model!==a.model||r.policy_revision!==item.policy_revision||r.created_at!==item.created_at||r.expires_at!==item.expires_at)return null
 const status=r.status;if(typeof status!=='string'||!['pending','approved','executing','applying','completed','uncertain','expired','rejected'].includes(status))return null;const time=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)&&v>=item.created_at
 if((r.started_at!==null)!==['executing','applying','completed','uncertain'].includes(status)||(r.resolved_at!==null)!==['completed','uncertain','expired','rejected'].includes(status)||(r.started_at!==null&&!time(r.started_at))||(r.resolved_at!==null&&(!time(r.resolved_at)||(typeof r.started_at==='number'&&Number(r.resolved_at)<r.started_at))))return null
 if(status==='completed'?!['requested','already_requested','stale','unsupported'].includes(String(r.result)):r.result!==null)return null;return {status,result:r.result as string|null}}
const labels:Record<string,string>={approved:'povolena; agent ji ještě musí předat',executing:'předává se',applying:'zpracovává se',uncertain:'výsledek není známý; ověřte stav přenosu',expired:'vypršela',rejected:'zamítnuta'}
const results:Record<string,string>={requested:'požadavek na zastavení byl předán; přenos ještě může běžet',already_requested:'požadavek na zastavení už byl předán; přenos ještě může běžet',stale:'přenos se změnil nebo skončil',unsupported:'zastavení není podporováno'}
function validContext(x:unknown):x is Context{const c=x as Context;return !!c&&Number.isFinite(c.observed_at)&&['running','idle','agent_managed','external','unsupported'].includes(c.state)&&
  (c.state==='running'?typeof c.transfer_id==='string'&&token.test(c.transfer_id)&&!!c.operation&&['download','import'].includes(c.operation)&&!!c.model&&models.includes(c.model)&&typeof c.cancel_requested==='boolean':c.transfer_id===null&&c.operation===null&&c.model===null&&c.cancel_requested===null)}

function RequestRow({item,policy,ready,busy,onResolve}:{item:Review;policy:Policy|null;ready:boolean;busy:boolean;onResolve:(item:Review,accept:boolean)=>void}){
  const [context,setContext]=useState<Context|null>(null),[now,setNow]=useState(Date.now()),[confirm,setConfirm]=useState<boolean|null>(null)
  const back=useRef<HTMLButtonElement>(null),permit=useRef<HTMLButtonElement>(null),reject=useRef<HTMLButtonElement>(null),restore=useRef<boolean|null>(null)
  useEffect(()=>{const controller=new AbortController();let checking=false
    async function refresh(){if(checking||document.hidden)return;checking=true
      try{const value:unknown=await(await apiRequest('/api/v1/agent-manual-transfer-cancel/context',{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(5000)])})).json()
        if(!controller.signal.aborted){setContext(validContext(value)?value:null);setNow(Date.now())}}
      catch{if(!controller.signal.aborted){setContext(null);setNow(Date.now())}}finally{checking=false}}
    void refresh();const timer=window.setInterval(()=>void refresh(),5000),clock=window.setInterval(()=>setNow(Date.now()),1000)
    const visible=()=>{if(!document.hidden)void refresh()};document.addEventListener('visibilitychange',visible)
    return()=>{controller.abort();window.clearInterval(timer);window.clearInterval(clock);document.removeEventListener('visibilitychange',visible)}
  },[])
  useEffect(()=>{if(confirm!==null)back.current?.focus();else if(restore.current!==null){const choice=restore.current;restore.current=null;(choice?permit.current:reject.current)?.focus()}},[confirm])
  const age=context?Math.max(now,Date.now())/1000-context.observed_at:Infinity,p=item.proposal
  const current=context?.state==='running'&&age>=0&&age<=9&&context.transfer_id===p.transfer_id&&context.operation===p.operation&&context.model===p.model
  const canApprove=current&&!!policy&&policy.mode==='review'&&policy.revision===item.policy_revision&&item.expires_at>Math.max(now,Date.now())/1000
  return <li><p>Požadavek na zastavení {p.operation==='download'?'stahování':'místního importu'} {p.model} · <code>{p.request_id}</code></p>
    <p role="status">{current?'Běžící ruční přenos odpovídá návrhu; před předáním se znovu ověří.':'Přenos se změnil, skončil nebo jej nelze ověřit. Návrh lze zamítnout.'}</p>
    {confirm!==null?<div role="group" aria-label="Potvrzení rozhodnutí o přenosu"><p>{confirm?'Povolit požadavek na zastavení tohoto přenosu?':'Zamítnout návrh?'}</p>
      <button ref={back} type="button" onClick={()=>setConfirm(null)}>Zpět</button>{' '}<button type="button" disabled={busy||!ready||(confirm&&!canApprove)} onClick={()=>void onResolve(item,confirm)}>{confirm?'Potvrdit povolení':'Potvrdit zamítnutí'}</button></div>:
      <><button ref={permit} type="button" disabled={busy||!ready||!canApprove} onClick={()=>{restore.current=true;setConfirm(true)}}>Povolit</button>{' '}
      <button ref={reject} type="button" disabled={busy||!ready} onClick={()=>{restore.current=false;setConfirm(false)}}>Zamítnout</button></>}
  </li>
}

export function AgentManualTransferCancelPanel(){
  const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid)
  const [policy,setPolicy]=useState<Policy|null>(null),[items,setItems]=useState<Review[]>([]),[busy,setBusy]=useState(false),[ready,setReady]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const heading=useRef<HTMLHeadingElement>(null)
  const load=useCallback(async()=>{setBusy(true);setReady(false);setError('')
    try{const [p,r]:unknown[]=await Promise.all(['/api/v1/agent-manual-transfer-cancel/settings','/api/v1/agent-manual-transfer-cancel/requests'].map(path=>apiRequest(path,{cache:'no-store',signal:AbortSignal.timeout(10000)}).then(x=>x.json())))
      if(!validPolicy(p)||!validItems(r))throw new Error('invalid');setPolicy(p);setItems(r);setReady(true)
    }catch{setError('Žádosti o zastavení přenosu nelze načíst. Obnovte stav.')}
    finally{setBusy(false)}
  },[])
  useEffect(()=>{void load()},[load])
  async function setMode(mode:Policy['mode']){if(!policy||!ready||busy||tracking||invalidTracking||mode===policy.mode)return
    setBusy(true);setReady(false);setError('');setNotice('')
    try{const value:unknown=await(await apiRequest('/api/v1/agent-manual-transfer-cancel/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,expected_revision:policy.revision}),signal:AbortSignal.timeout(10000)})).json()
      if(!validPolicy(value)||value.mode!==mode||value.revision!==policy.revision+1)throw new Error('invalid');setNotice('Pravidlo bylo uloženo.');await load()
    }catch{setError('Výsledek změny pravidla není známý. Obnovte stav.')}finally{setBusy(false)}
  }
  async function resolve(item:Review,accept:boolean){if(!ready||busy||tracking||invalidTracking)return
    const next={item,accept};if(!storeReview(trackingKey,next)){setInvalidTracking(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setTracking(next)
    setBusy(true);setReady(false);setError('');setNotice('')
    try{const value:unknown=await(await apiRequest(`/api/v1/agent-manual-transfer-cancel/requests/${item.proposal.request_id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json();if(resultStatus(value,item)?.status!==(accept?'approved':'rejected'))throw Error();if(!storeReview(trackingKey,null))throw Error();setTracking(null);setNotice(accept?'Návrh byl povolen. Agent jej musí ještě předat.':'Návrh byl zamítnut.');await load()}
    catch{setError('Výsledek rozhodnutí není známý. Ověřte žádost podle identifikátoru.')}
    finally{setBusy(false);heading.current?.focus()}
  }
  async function lookup(){if(!tracking||busy)return;setBusy(true);setError('');try{const value:unknown=await(await apiRequest(`/api/v1/agent-manual-transfer-cancel/requests/${tracking.item.proposal.request_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();const found=resultStatus(value,tracking.item);if(!found)throw Error();if(found.status==='pending'||(found.status==='approved'&&!tracking.accept)){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}if(!storeReview(trackingKey,null))throw Error();setTracking(null);setNotice(`Žádost ${tracking.item.proposal.request_id}: ${found.status==='completed'?results[found.result!]:labels[found.status]}.`);await load()}catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  return <section className="panel articles-panel" aria-labelledby="agent-manual-transfer-title"><div className="panel-heading"><h2 id="agent-manual-transfer-title" ref={heading} tabIndex={-1}>Agentní zastavení ruční přípravy</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Žádost se vztahuje jen na konkrétní ručně zahájený přenos v této instanci. Přijetí signálu nepotvrzuje, že se již přenos zastavil. Po nejistém výsledku ověřte jeho stav.</p>
    {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {tracking&&<div><p>Výsledek žádosti <code>{tracking.item.proposal.request_id}</code> není ověřen. Sledování zůstane po obnovení této karty. Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(storeReview(trackingKey,null))setTracking(null);else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
    {invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(storeReview(trackingKey,null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policy&&<p><label htmlFor="manual-transfer-policy">Zastavení ruční přípravy agentem</label>{' '}<select id="manual-transfer-policy" value={policy.mode} disabled={!ready||busy||!!tracking||invalidTracking} onChange={e=>void setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat potvrzení</option><option value="direct">Povolit přímo</option></select></p>}
    <h3>Čekající návrhy</h3>{ready&&!items.length&&<p>Žádné čekající návrhy.</p>}<ul>{items.map(item=><RequestRow key={`${item.proposal.request_id}-${tracking?'tracking':'ready'}-${invalidTracking?'invalid':'valid'}`} item={item} policy={policy} ready={ready&&!tracking&&!invalidTracking} busy={busy} onResolve={resolve}/>)}</ul>
  </div></section>
}
