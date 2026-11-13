import {storeReview} from './verifiedSessionTracking'
import {localReviewStatus} from './localReviewReceipt'
import {useCallback,useEffect,useRef,useState} from 'react'
import {apiRequest} from './api'

type Context={active:string;next:string;revision:string|null;policy_revision:number;mode:'review'|'direct'}
type Item={request_id:string;target:string;expected_active:string;expected_next:string;expected_revision:string|null;expected_policy_revision:number;status:'pending'|'approved';created_at:number}
const uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
const relative=(s:unknown):s is string=>typeof s==='string'&&s.length<=1024&&(s===''||/^(?:restores\/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})(?:\/restores\/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}){0,7}$/.test(s))
const revision=(s:unknown):s is string|null=>s===null||(typeof s==='string'&&uuid.test(s))
const context=(v:unknown):v is Context=>{const x=v as Context;return !!x&&relative(x.active)&&relative(x.next)&&revision(x.revision)&&Number.isSafeInteger(x.policy_revision)&&x.policy_revision>=0&&['review','direct'].includes(x.mode)}
const item=(v:unknown):v is Item=>{const x=v as Item;return !!x&&uuid.test(x.request_id)&&(x.target==='original'||x.target==='current'||uuid.test(x.target))&&relative(x.expected_active)&&relative(x.expected_next)&&revision(x.expected_revision)&&Number.isSafeInteger(x.expected_policy_revision)&&x.expected_policy_revision>=0&&['pending','approved'].includes(x.status)&&typeof x.created_at==='number'&&Number.isFinite(x.created_at)&&x.created_at>=0}
const name=(s:string)=>s||'původní data'

const trackingKey='newsrs-dataset-review-v1'
type Tracking={item:Item;accept:boolean}
const fields=['request_id', 'target', 'expected_active', 'expected_next', 'expected_revision', 'expected_policy_revision'] as const
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const x=JSON.parse(raw) as Tracking;return x&&typeof x.accept==='boolean'&&item(x.item)?{value:x,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
const resultStatus=(value:unknown,x:Item)=>localReviewStatus(value,x as unknown as Record<string,unknown>,fields)
const labels:Record<string,string>={approved:'schválena; agent ji ještě musí předat',completed:'výběr byl uložen pro další spuštění',uncertain:'výsledek není známý; zkontrolujte výběr dat pro další spuštění',rejected:'zamítnuta'}
export function AgentDatasetSelectionPanel(){
 const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid)
 const [state,setState]=useState<Context|null>(null),[mode,setMode]=useState<'review'|'direct'>('review'),[items,setItems]=useState<Item[]>([])
 const [busy,setBusy]=useState(false),[current,setCurrent]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[confirm,setConfirm]=useState<{id:string;accept:boolean}|null>(null)
 const back=useRef<HTMLButtonElement>(null),heading=useRef<HTMLHeadingElement>(null),done=useRef(false),returnFocus=useRef<string|null>(null)
 useEffect(()=>{if(confirm)back.current?.focus();else if(done.current){done.current=false;heading.current?.focus()}else if(returnFocus.current){document.getElementById('dataset-action-'+returnFocus.current)?.focus();returnFocus.current=null}},[confirm,busy])
 const load=useCallback(async()=>{setBusy(true);setCurrent(false);setError('');try{
  const c:unknown=await(await apiRequest('/api/v1/agent-dataset-selection/context',{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
  const r:unknown=await(await apiRequest('/api/v1/agent-dataset-selection/requests',{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
  if(!context(c)||!Array.isArray(r)||r.length>25||!r.every(item)||new Set(r.map(x=>x.request_id)).size!==r.length)throw new Error('Odpověď není platná.')
  setState(c);setMode(c.mode);setItems(r);setCurrent(true)
 }catch(e){setError(e instanceof Error?e.message:'Stav nelze načíst.')}finally{setBusy(false)}},[])
 useEffect(()=>{void load()},[load])
 async function save(){if(!state||busy||!current||tracking||invalidTracking)return;setBusy(true);setCurrent(false);setError('');setNotice('');try{
  const result:unknown=await(await apiRequest('/api/v1/agent-dataset-selection/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,expected_revision:state.policy_revision})})).json()
  const r=result as {mode?:unknown;revision?:unknown};if(!r||r.mode!==mode||r.revision!==state.policy_revision+1)throw new Error('Výsledek nelze ověřit.')
  setNotice('Pravidlo bylo uloženo.');await load()
 }catch(e){setError(`${e instanceof Error?e.message:'Pravidlo nelze uložit.'} Obnovte stav.`)}finally{setBusy(false)}}
 async function resolve(x:Item,accept:boolean){if(busy||!current||tracking||invalidTracking||confirm?.id!==x.request_id||confirm.accept!==accept)return
  const next={item:x,accept};if(!storeReview(trackingKey,next)){setInvalidTracking(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setTracking(next)
  setBusy(true);setCurrent(false);setError('');setNotice('');try{const value:unknown=await(await apiRequest(`/api/v1/agent-dataset-selection/requests/${x.request_id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json();if(resultStatus(value,x)!==(accept?'approved':'rejected'))throw Error('Výsledek žádosti nelze ověřit.');if(!storeReview(trackingKey,null))throw Error('Sledování nelze odstranit.');setTracking(null);done.current=true;setConfirm(null);setNotice(accept?'Žádost byla schválena; agent ji musí ještě předat.':'Žádost byla zamítnuta.');await load()}catch(e){setError(`${e instanceof Error?e.message:'Žádost nelze vyřídit.'} Ověřte výsledek žádosti ${x.request_id}.`)}finally{setBusy(false)}}
 async function lookup(){if(!tracking||busy)return;setBusy(true);setError('');try{const value:unknown=await(await apiRequest(`/api/v1/agent-dataset-selection/requests/${tracking.item.request_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();const status=resultStatus(value,tracking.item);if(!status)throw Error();if(status==='pending'||status==='applying'||(status==='approved'&&!tracking.accept)){setNotice(status==='applying'?'Změna probíhá; výsledek zůstává sledovaný.':'Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}if(!storeReview(trackingKey,null))throw Error();setTracking(null);setConfirm(null);setNotice(`Žádost ${tracking.item.request_id}: ${labels[status]}.`);await load()}catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
 return <section className="panel articles-panel" aria-labelledby="agent-dataset-heading"><div className="panel-heading"><h2 id="agent-dataset-heading" ref={heading} tabIndex={-1}>Agentní výběr dat pro další spuštění</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
  <p>Výběr se projeví až při dalším spuštění. Schválení samo nic nemění; agent musí žádost ještě předat. Místní žádosti a pravidlo nejsou součástí zálohy.</p>
  {error&&<p role="alert" className="error-message">Stav není dostupný: {error}</p>}{notice&&<p role="status">{notice}</p>}{tracking&&<div><p>Výsledek žádosti <code>{tracking.item.request_id}</code> není ověřen. Sledování zůstane po obnovení této karty. Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(storeReview(trackingKey,null)){setTracking(null);setConfirm(null)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}{invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(storeReview(trackingKey,null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
  {state&&<><p>Aktuální data: <code>{name(state.active)}</code> · příští spuštění: <code>{name(state.next)}</code></p><label htmlFor="dataset-agent-policy">Změny výběru agentem</label>{' '}<select id="dataset-agent-policy" value={mode} disabled={busy||!current||!!tracking||invalidTracking} onChange={e=>setMode(e.target.value as 'review'|'direct')}><option value="review">Vyžadovat moje potvrzení</option><option value="direct">Povolit přímo</option></select>{' '}<button type="button" disabled={busy||!current||!!tracking||invalidTracking||mode===state.mode} onClick={()=>void save()}>Uložit pravidlo</button></>}
  <h3>Čekající a schválené žádosti</h3>{current&&!items.length&&<p>Žádné čekající ani schválené žádosti.</p>}<ul className="article-list">{items.map(x=>{
   const fresh=state?.policy_revision===x.expected_policy_revision&&state.active===x.expected_active&&state.next===x.expected_next&&state.revision===x.expected_revision
   const valid=fresh&&state?.mode==='review';const target=x.target==='original'?'původní data':x.target==='current'?'současná data':`obnovená sada ${x.target}`
   return <li key={x.request_id}><p>Žádost <code>{x.request_id}</code> · {x.status==='pending'?'čeká na potvrzení':'schválena'}</p><p>Pro další spuštění: <strong>{target}</strong></p>{!fresh&&<p role="status">Pravidlo nebo výběr dat se změnily. Návrh nelze potvrdit.</p>}
    {confirm?.id===x.request_id?<div className="delete-confirm" role="group" aria-label="Potvrzení výběru dat"><p>{confirm.accept?'Povolit agentovi jednou změnit výběr dat pro další spuštění?':'Zamítnout tuto žádost?'}</p><button ref={back} type="button" disabled={busy} onClick={()=>{returnFocus.current=x.request_id;setConfirm(null)}}>Zpět k žádosti</button>{' '}<button type="button" disabled={busy||!current||!!tracking||invalidTracking||(confirm.accept&&!valid)} onClick={()=>void resolve(x,confirm.accept)}>{confirm.accept?'Potvrdit žádost':'Potvrdit zamítnutí'}</button></div>:<>{x.status==='pending'&&<button id={`dataset-action-${x.request_id}`} type="button" disabled={busy||!current||!!tracking||invalidTracking||!valid} onClick={()=>setConfirm({id:x.request_id,accept:true})}>Povolit změnu</button>}{' '}<button type="button" disabled={busy||!current||!!tracking||invalidTracking} onClick={()=>setConfirm({id:x.request_id,accept:false})}>Zamítnout žádost</button></>}
   </li>})}</ul>
 </div></section>
}
