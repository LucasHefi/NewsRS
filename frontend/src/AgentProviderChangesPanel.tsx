import { storeReview } from './verifiedSessionTracking'
import {useCallback,useEffect,useRef,useState} from 'react'
import {apiRequest} from './api'

type Action='save'|'delete'
type Provider='openai'|'anthropic'
type Policy={revision:number;mode:'review'|'direct'}
type Proposal={request_id:string;provider:Provider;action:Action;expected_identity:string}
type Review={proposal:Proposal;policy_revision:number;status:string;created_at:number;expires_at:number}
type Context={provider:Provider;state:'present'|'absent';identity:string;observed_at:number}
const uuid=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/
const digest=/^[0-9a-f]{64}$/
const actions:Action[]=['save','delete']
function validPolicy(x:unknown):x is Policy {const p=x as Policy;return !!p&&Number.isSafeInteger(p.revision)&&p.revision>=0&&(p.mode==='review'||p.mode==='direct')}
function validItems(x:unknown):x is Review[] {return Array.isArray(x)&&x.length<=100&&new Set(x.map((r:Review|null)=>r?.proposal?.request_id)).size===x.length&&x.every((r:Review)=>r?.status==='pending'&&r.proposal&&
  uuid.test(r.proposal.request_id)&&['openai','anthropic'].includes(r.proposal.provider)&&actions.includes(r.proposal.action)&&digest.test(r.proposal.expected_identity)&&
  Number.isSafeInteger(r.policy_revision)&&r.policy_revision>=0&&Number.isFinite(r.created_at)&&Number.isFinite(r.expires_at)&&r.created_at>=0&&r.expires_at>r.created_at)}
function validContext(x:unknown,provider:Provider):x is Context {const c=x as Context;return !!c&&c.provider===provider&&['present','absent'].includes(c.state)&&digest.test(c.identity)&&Number.isFinite(c.observed_at)}

const trackingKey='newsrs-provider-change-review-v1'
type Tracking={item:Review;accept:boolean}
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const x:unknown=JSON.parse(raw);if(!x||typeof x!=='object')return {value:null,invalid:true};const t=x as Tracking;return typeof t.accept==='boolean'&&validItems([t.item])?{value:t,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
function resultStatus(value:unknown,item:Review):string|null{if(!value||typeof value!=='object'||Array.isArray(value))return null;const r=value as Record<string,unknown>,p=r.proposal as Proposal;if(!p||p.request_id!==item.proposal.request_id||p.provider!==item.proposal.provider||p.action!==item.proposal.action||p.expected_identity!==item.proposal.expected_identity||r.policy_revision!==item.policy_revision||r.created_at!==item.created_at||r.expires_at!==item.expires_at)return null
 const status=r.status;if(typeof status!=='string'||!['pending','approved','executing','applying','completed','uncertain','expired','rejected'].includes(status))return null;const time=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)&&v>=item.created_at
 if((r.started_at!==null)!==['executing','applying','completed','uncertain'].includes(status)||(r.resolved_at!==null)!==['completed','uncertain','expired','rejected'].includes(status)||(r.started_at!==null&&!time(r.started_at))||(r.resolved_at!==null&&(!time(r.resolved_at)||(typeof r.started_at==='number'&&Number(r.resolved_at)<r.started_at))))return null
 if(status==='completed'){if(!['saved','deleted','absent','stale'].includes(String(r.result))||(r.result==='saved'&&p.action!=='save')||(['deleted','absent'].includes(String(r.result))&&p.action!=='delete'))return null}else if(r.result!==null)return null;return status}
const statusLabels:Record<string,string>={approved:'povolena; agent ji ještě musí předat',executing:'předává se',applying:'provádí se',completed:'zpracována; ověřte stav klíčenky',uncertain:'výsledek změny klíčenky není známý',expired:'vypršela',rejected:'zamítnuta'}
function RequestRow({item,policy,ready,busy,onResolve}:{item:Review;policy:Policy|null;ready:boolean;busy:boolean;onResolve:(item:Review,accept:boolean)=>void}){
  const [context,setContext]=useState<Context|null>(null),[checking,setChecking]=useState(false),[error,setError]=useState(''),[confirm,setConfirm]=useState<boolean|null>(null),[now,setNow]=useState(Date.now())
  const back=useRef<HTMLButtonElement>(null),permit=useRef<HTMLButtonElement>(null),reject=useRef<HTMLButtonElement>(null),restore=useRef<boolean|null>(null)
  useEffect(()=>{const timer=window.setInterval(()=>setNow(Date.now()),1000);return()=>window.clearInterval(timer)},[])
  useEffect(()=>{if(confirm!==null)back.current?.focus();else if(restore.current!==null){const choice=restore.current;restore.current=null;(choice?permit.current:reject.current)?.focus()}},[confirm])
  async function check(){setChecking(true);setContext(null);setError('')
    try{const result:unknown=await(await apiRequest(`/api/v1/agent-provider-changes/context/${item.proposal.provider}`,{cache:'no-store',signal:AbortSignal.timeout(65000)})).json()
      if(!validContext(result,item.proposal.provider))throw new Error('invalid');setContext(result);setNow(Date.now())
    }catch{setError('Stav klíčenky nelze ověřit. Systémový dialog může ještě probíhat.')}
    finally{setChecking(false)}
  }
  const age=context?Math.max(now,Date.now())/1000-context.observed_at:Infinity
  const current=!!context&&age>=0&&age<=30&&context.identity===item.proposal.expected_identity
  const canApprove=current&&!!policy&&policy.mode==='review'&&policy.revision===item.policy_revision&&item.expires_at>Math.max(now,Date.now())/1000
  return <li><p>{item.proposal.action==='save'?'Uložit nový klíč':'Odstranit uložený klíč'} pro {item.proposal.provider} · žádost <code>{item.proposal.request_id}</code></p>
    {item.proposal.action==='save'&&<p>Agent dodá hodnotu až při předání po schválení. Hodnotu klíče zde nelze předem zkontrolovat.</p>}
    <button type="button" disabled={busy||checking} onClick={()=>void check()}>{checking?'Ověřuji…':'Ověřit stav klíčenky'}</button>{' '}
    {context&&<span role="status">{current?`Stav odpovídá; klíč je ${context.state==='present'?'uložen':'nepřítomen'}.`:'Stav se změnil nebo zestárl; ověřte jej znovu.'}</span>}{error&&<p role="status">{error}</p>}
    {confirm!==null?<div role="group" aria-label="Potvrzení rozhodnutí o klíči"><p>{confirm?'Povolit tuto změnu?':'Zamítnout návrh?'}</p><button ref={back} type="button" onClick={()=>setConfirm(null)}>Zpět</button>{' '}
      <button type="button" disabled={busy||!ready||(confirm&&!canApprove)} onClick={()=>void onResolve(item,confirm)}>{confirm?'Potvrdit povolení':'Potvrdit zamítnutí'}</button></div>:
      <><p><button ref={permit} type="button" disabled={busy||!ready||!canApprove} onClick={()=>{restore.current=true;setConfirm(true)}}>Povolit</button>{' '}
      <button ref={reject} type="button" disabled={busy||!ready} onClick={()=>{restore.current=false;setConfirm(false)}}>Zamítnout</button></p></>}
  </li>
}

export function AgentProviderChangesPanel(){
  const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid)
  const [policies,setPolicies]=useState<Record<Action,Policy>|null>(null),[items,setItems]=useState<Review[]>([]),[busy,setBusy]=useState(false),[ready,setReady]=useState(false)
  const [error,setError]=useState(''),[notice,setNotice]=useState('');const heading=useRef<HTMLHeadingElement>(null)
  const load=useCallback(async()=>{setBusy(true);setReady(false);setError('')
    try{const [save,del,requests]:unknown[]=await Promise.all(['/api/v1/agent-provider-changes/settings/save','/api/v1/agent-provider-changes/settings/delete','/api/v1/agent-provider-changes/requests']
      .map(path=>apiRequest(path,{cache:'no-store',signal:AbortSignal.timeout(10000)}).then(r=>r.json())))
      if(!validPolicy(save)||!validPolicy(del)||!validItems(requests))throw new Error('invalid')
      setPolicies({save,delete:del});setItems(requests);setReady(true)
    }catch{setError('Žádosti o změny klíčů nelze načíst. Obnovte stav.')}
    finally{setBusy(false)}
  },[])
  useEffect(()=>{void load()},[load])
  async function setMode(action:Action,mode:Policy['mode']){
    if(!policies||!ready||busy||tracking||invalidTracking||mode===policies[action].mode)return
    const old=policies[action];setBusy(true);setReady(false);setError('');setNotice('')
    try{const result:unknown=await(await apiRequest(`/api/v1/agent-provider-changes/settings/${action}`,{method:'PUT',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({mode,expected_revision:old.revision}),signal:AbortSignal.timeout(10000)})).json()
      if(!validPolicy(result)||result.mode!==mode||result.revision!==old.revision+1)throw new Error('invalid')
      setNotice('Pravidlo bylo uloženo; starší neprovedené návrhy byly zneplatněny.');await load()
    }catch{setError('Výsledek změny pravidla není známý. Obnovte stav.')}
    finally{setBusy(false)}
  }
  async function resolve(item:Review,accept:boolean){if(!ready||busy||tracking||invalidTracking)return
    const next={item,accept};if(!storeReview(trackingKey,next)){setInvalidTracking(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setTracking(next)
    setBusy(true);setReady(false);setError('');setNotice('')
    try{const value:unknown=await(await apiRequest(`/api/v1/agent-provider-changes/requests/${item.proposal.request_id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(65000)})).json();if(resultStatus(value,item)!==(accept?'approved':'rejected'))throw Error();if(!storeReview(trackingKey,null))throw Error();setTracking(null);setNotice(accept?'Návrh byl povolen. Agent jej musí ještě předat.':'Návrh byl zamítnut.');await load()}
    catch{setError('Výsledek rozhodnutí není známý. Ověřte žádost podle identifikátoru.')}
    finally{setBusy(false);heading.current?.focus()}
  }
  async function lookup(){if(!tracking||busy)return;setBusy(true);setError('');try{const value:unknown=await(await apiRequest(`/api/v1/agent-provider-changes/requests/${tracking.item.proposal.request_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();const result=resultStatus(value,tracking.item);if(!result)throw Error();if(result==='pending'||(result==='approved'&&!tracking.accept)){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}if(!storeReview(trackingKey,null))throw Error();setTracking(null);setNotice(`Žádost ${tracking.item.proposal.request_id}: ${statusLabels[result]}.`);await load()}catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  return <section className="panel articles-panel" aria-labelledby="agent-provider-changes-title"><div className="panel-heading"><h2 id="agent-provider-changes-title" ref={heading} tabIndex={-1}>Agentní změny klíčů</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Ověření a změna mohou vyvolat systémový dialog klíčenky. Po přerušení může změna stále probíhat; před dalším pokusem zkontrolujte stav. Klíč se v žádosti neukládá, ale je vstupem MCP klienta a ten jej může zaznamenat. Přímé předání vyžaduje místní rozhraní bez zvláštního přihlášení a stejné zabezpečení předání v obou službách.</p>
    {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {tracking&&<div><p>Výsledek žádosti <code>{tracking.item.proposal.request_id}</code> není ověřen. Sledování zůstane po obnovení této karty. Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(storeReview(trackingKey,null))setTracking(null);else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
    {invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(storeReview(trackingKey,null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policies&&actions.map(action=><p key={action}><label htmlFor={`provider-change-${action}`}>{action==='save'?'Uložení klíče agentem':'Odstranění klíče agentem'}</label>{' '}
      <select id={`provider-change-${action}`} value={policies[action].mode} disabled={!ready||busy||!!tracking||invalidTracking} onChange={e=>void setMode(action,e.target.value as Policy['mode'])}><option value="review">Vyžadovat potvrzení</option><option value="direct">Povolit přímo</option></select></p>)}
    <h3>Čekající návrhy</h3>{ready&&!items.length&&<p>Žádné čekající návrhy.</p>}
    <ul>{items.map(item=><RequestRow key={`${item.proposal.request_id}-${tracking?'tracking':'ready'}-${invalidTracking?'invalid':'valid'}`} item={item} policy={policies?.[item.proposal.action]??null} ready={ready&&!tracking&&!invalidTracking} busy={busy} onResolve={resolve}/>)}</ul>
  </div></section>
}
