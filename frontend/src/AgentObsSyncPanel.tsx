import { storeReview } from './verifiedSessionTracking'
import {useCallback,useEffect,useRef,useState} from 'react'
import {apiRequest} from './api'
type Policy={revision:number;mode:'direct'|'review'}
type Status='pending'|'approved'|'rejected'|'expired'|'running'|'completed'|'uncertain'
type Result='applied'|'not_found'|'unsupported'|'changed'|'unrecognized_settings'|'active'|'rejected'|'unknown'
type Item={id:string;snapshot:{input_name:string;input_uuid:string;audio_port:number;playlist_revision:number;previous_count:number;new_count:number};policy_revision:number;status:Status;result:Result|null;created_at:string;expires_at:string;started_at:string|null;resolved_at:string|null}
const uuid=/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/
const key='newsrs-obs-sync-review-v1'
const object=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v)
const int=(v:unknown,min:number,max:number)=>Number.isSafeInteger(v)&&Number(v)>=min&&Number(v)<=max
const stamp=(v:unknown):v is string=>typeof v==='string'&&Number.isFinite(Date.parse(v))
function validPolicy(v:unknown):v is Policy{return object(v)&&int(v.revision,0,2147483647)&&(v.mode==='direct'||v.mode==='review')}
function validItem(v:unknown):v is Item{
 if(!object(v)||typeof v.id!=='string'||!uuid.test(v.id)||!object(v.snapshot))return false
 const s=v.snapshot
 if(typeof s.input_name!=='string'||!/^NewsRS zvuk [0-9a-f]{32}$/.test(s.input_name)||typeof s.input_uuid!=='string'||!uuid.test(s.input_uuid)||!int(s.audio_port,1,65535)||!int(s.playlist_revision,0,2147483647)||!int(s.previous_count,1,1000)||!int(s.new_count,1,1000)||!int(v.policy_revision,1,2147483647)||!stamp(v.created_at)||!stamp(v.expires_at)||Date.parse(v.expires_at)<=Date.parse(v.created_at)||Date.parse(v.expires_at)-Date.parse(v.created_at)>60000)return false
 if(!['pending','approved','rejected','expired','running','completed','uncertain'].includes(String(v.status)))return false
 if(!(v.started_at===null||stamp(v.started_at))||!(v.resolved_at===null||stamp(v.resolved_at)))return false
 if((v.started_at!==null)!==['running','completed','uncertain'].includes(String(v.status)))return false
 if(['pending','approved','running'].includes(String(v.status)))return v.result===null&&v.resolved_at===null
 if(['rejected','expired','uncertain'].includes(String(v.status)))return v.result===null&&v.resolved_at!==null
 return v.resolved_at!==null&&['applied','not_found','unsupported','changed','unrecognized_settings','active','rejected','unknown'].includes(String(v.result))
}
function same(a:Item,b:Item){return a.id===b.id&&a.policy_revision===b.policy_revision&&a.created_at===b.created_at&&a.expires_at===b.expires_at&&JSON.stringify(a.snapshot)===JSON.stringify(b.snapshot)}
function stored():{item:Item|null;invalid:boolean}{try{const raw=sessionStorage.getItem(key);if(raw===null)return {item:null,invalid:false};const value:unknown=JSON.parse(raw);return validItem(value)&&value.status==='pending'?{item:value,invalid:false}:{item:null,invalid:true}}catch{return {item:null,invalid:true}}}
function store(value:Item|null){return storeReview(key,value)}
const labels:Record<Status,string>={pending:'čeká na rozhodnutí',approved:'schválena, agent ji ještě musí provést',rejected:'zamítnuta',expired:'vypršela',running:'provádí se',completed:'zpracována',uncertain:'výsledek není známý; zkontrolujte OBS'}
const results:Record<Result,string>={applied:'OBS potvrdilo změnu playlistu',not_found:'zdroj nebyl nalezen',unsupported:'zdroj není podporovaný',changed:'playlist nebo zdroj se změnil',unrecognized_settings:'nastavení zdroje není rozpoznáno',active:'zdroj byl aktivní',rejected:'OBS zápis odmítlo',unknown:'výsledek zápisu není známý; zkontrolujte OBS'}
export function AgentObsSyncPanel(){
 const [initial]=useState(stored),[tracking,setTracking]=useState<Item|null>(initial.item),[invalid,setInvalid]=useState(initial.invalid),[saved,setSaved]=useState(!!initial.item)
 const [policy,setPolicy]=useState<Policy|null>(null),[mode,setMode]=useState<Policy['mode']>('review'),[items,setItems]=useState<Item[]>([])
 const [busy,setBusy]=useState(false),[current,setCurrent]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
 const heading=useRef<HTMLHeadingElement>(null),restore=useRef(false)
 useEffect(()=>{if(!busy&&restore.current){restore.current=false;if(document.activeElement===document.body)heading.current?.focus()}},[busy])
 const load=useCallback(async()=>{setBusy(true);setCurrent(false);setError('');setItems([]);try{const [p,r]:unknown[]=await Promise.all(['/api/v1/agent-obs-sync/settings','/api/v1/agent-obs-sync/requests?limit=100'].map(async path=>(await apiRequest(path,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()));if(!validPolicy(p)||!Array.isArray(r)||r.length>100||new Set(r.map(x=>object(x)?x.id:undefined)).size!==r.length||!r.every(x=>validItem(x)&&x.status==='pending'))throw Error('Neplatná odpověď serveru.');setPolicy(p);setMode(p.mode);setItems(r);setCurrent(true)}catch(e){setError(e instanceof Error?e.message:'Stav nelze načíst.')}finally{setBusy(false)}},[])
 useEffect(()=>{void load()},[load])
 async function save(){if(!policy||busy||!current||tracking||invalid)return;setBusy(true);setCurrent(false);setError('');setNotice('');try{const p:unknown=await(await apiRequest('/api/v1/agent-obs-sync/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,expected_revision:policy.revision}),signal:AbortSignal.timeout(10000)})).json();if(!validPolicy(p)||p.mode!==mode||p.revision!==policy.revision+1)throw Error('Neplatná odpověď serveru.');setNotice('Pravidlo bylo uloženo.');await load()}catch(e){setError(`${e instanceof Error?e.message:'Nastavení nelze uložit.'} Výsledek ověřte obnovením stavu.`)}finally{setBusy(false)}}
 async function resolve(item:Item,accept:boolean){if(busy||!current||tracking||invalid)return;if(!window.confirm(accept?'Povolit agentovi jednou synchronizovat playlist do tohoto zdroje OBS?':'Zamítnout tento návrh?'))return;restore.current=!!heading.current?.closest('section')?.contains(document.activeElement);if(!store(item)){setInvalid(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setSaved(true);setTracking(item);setBusy(true);setCurrent(false);setError('');setNotice('');try{
  const result:unknown=await(await apiRequest(`/api/v1/agent-obs-sync/requests/${item.id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json()
  if(!validItem(result)||!same(result,item)||result.status!==(accept?'approved':'rejected'))throw Error('Výsledek rozhodnutí nelze ověřit.')
  if(!store(null))throw Error('Sledování nelze odstranit.')
  setTracking(null);setSaved(false);setNotice(accept?'Návrh byl potvrzen. Agent jej musí ještě provést před vypršením náhledu.':'Návrh byl zamítnut.');await load()
 }catch(e){setError(`${e instanceof Error?e.message:'Žádost nelze vyřídit.'} Ověřte výsledek podle identifikátoru.`)}finally{setBusy(false)}}
 async function lookup(){if(!tracking||busy)return;restore.current=!!heading.current?.closest('section')?.contains(document.activeElement);setBusy(true);setError('');try{
  const result:unknown=await(await apiRequest(`/api/v1/agent-obs-sync/requests/${tracking.id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
  if(!validItem(result)||!same(result,tracking))throw Error()
  if(result.status==='pending'){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}
  if(!store(null))throw Error()
  setTracking(null);setSaved(false);setNotice(`Žádost ${result.id}: ${labels[result.status]}${result.result?` – ${results[result.result]}`:''}.`);await load()
 }catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
 return <section className="panel articles-panel" aria-labelledby="agent-obs-sync-heading"><div className="panel-heading"><h2 id="agent-obs-sync-heading" ref={heading} tabIndex={-1}>Agentní synchronizace playlistu do OBS</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content"><p>Potvrzení povolí jeden pokus a samo OBS nemění. Před zápisem se znovu ověřuje zastavený zdroj a aktuální playlist. Změna pravidla zneplatní čekající návrhy.</p>{error&&<p role="alert" className="error-message">{error}</p>}{notice&&<p role="status">{notice}</p>}
 {tracking&&<div><p>Výsledek žádosti <code>{tracking.id}</code> není ověřen. {saved?'Sledování zůstane po obnovení této karty.':'Sledování je dostupné jen v tomto okně.'} Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(store(null)){setTracking(null);setSaved(false)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
 {invalid&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(store(null))setInvalid(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
 {policy&&<><label htmlFor="agent-obs-sync-policy">Synchronizace playlistu agentem</label>{' '}<select id="agent-obs-sync-policy" disabled={busy||!current||!!tracking||invalid} value={mode} onChange={e=>setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat moje potvrzení</option><option value="direct">Povolit přímo</option></select>{' '}<button type="button" disabled={busy||!current||!!tracking||invalid||mode===policy.mode} onClick={()=>void save()}>Uložit pravidlo</button></>}
 <h3>Čekající návrhy</h3>{current&&items.length===0&&<p>Žádné čekající návrhy.</p>}<ul className="article-list">{items.map(item=><li key={item.id}><strong>Synchronizovat playlist</strong><p>Zdroj OBS: {item.snapshot.input_name} · místní port audia: {item.snapshot.audio_port}</p><p>Položek ve zdroji: {item.snapshot.previous_count} · nových položek: {item.snapshot.new_count} · verze playlistu: {item.snapshot.playlist_revision}</p><p>Žádost: <code>{item.id}</code> · platí do {new Date(item.expires_at).toLocaleTimeString('cs-CZ')}</p>{(policy?.mode!=='review'||policy.revision!==item.policy_revision)&&<p role="status">Pravidlo se změnilo; návrh nelze potvrdit.</p>}<button type="button" disabled={busy||!current||!!tracking||invalid||policy?.mode!=='review'||policy.revision!==item.policy_revision||Date.parse(item.expires_at)<=Date.now()} onClick={()=>void resolve(item,true)}>Povolit synchronizaci</button>{' '}<button type="button" disabled={busy||!current||!!tracking||invalid} onClick={()=>void resolve(item,false)}>Zamítnout návrh</button></li>)}</ul></div></section>
}
