import { storeReview } from './verifiedSessionTracking'
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Policy={revision:number;mode:'review'|'direct'}
type Common={request_id:string;source_name:string;source_uuid:string;expected_stream_active:boolean;expected_recording_active:boolean}
type Toggle=Common&{filter_name:string;expected_settings_sha256:string;expected_index:number;expected_enabled:boolean;enabled:boolean}
type Dialog=Common&{action:'open_dialog'}
type Proposal=Toggle|Dialog
type Item={proposal:Proposal;snapshot:{input_kind:string;plugin:string|null;observed_at:string};policy_revision:number;status:'pending'|'approved'|'rejected'|'expired'|'running'|'completed'|'uncertain';result:string|null;created_at:string;expires_at:string;started_at:string|null;resolved_at:string|null}
const isDialog=(p:Proposal):p is Dialog=>'action' in p&&p.action==='open_dialog'
const key='newsrs-obs-vst-review-uncertain-v1',uuid=/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/
const validPolicy=(v:unknown):v is Policy=>{const p=v as Policy;return !!p&&Number.isSafeInteger(p.revision)&&p.revision>=0&&(p.mode==='review'||p.mode==='direct')}
function validItem(value:unknown):value is Item{
 if(!value||typeof value!=='object')return false
 const x=value as Item,p=x.proposal,s=x.snapshot
 return !!p&&!!s&&uuid.test(p.request_id)&&uuid.test(p.source_uuid)&&[p.source_name,s.input_kind].every(v=>typeof v==='string'&&v.length>0&&v.length<=500)&&
  (isDialog(p)?s.plugin===null:!('action' in p)&&typeof p.filter_name==='string'&&p.filter_name.length>0&&p.filter_name.length<=500&&typeof s.plugin==='string'&&s.plugin.length>0&&s.plugin.length<=500&&
  /^[a-f0-9]{64}$/.test(p.expected_settings_sha256)&&Number.isSafeInteger(p.expected_index)&&p.expected_index>=0&&p.expected_index<=10000&&typeof p.expected_enabled==='boolean'&&typeof p.enabled==='boolean')&&
  [p.expected_stream_active,p.expected_recording_active].every(v=>typeof v==='boolean')&&Number.isSafeInteger(x.policy_revision)&&x.policy_revision>0&&
  ['pending','approved','rejected','expired','running','completed','uncertain'].includes(x.status)&&
  ['created_at','expires_at'].every(k=>typeof x[k as 'created_at'|'expires_at']==='string'&&Number.isFinite(Date.parse(x[k as 'created_at'|'expires_at'])))&&
  typeof s.observed_at==='string'&&Number.isFinite(Date.parse(s.observed_at))&&Date.parse(x.expires_at)>Date.parse(x.created_at)&&
  (x.result===null||(isDialog(p)?['requested','conflict']:['changed','unchanged','conflict','unsupported','mismatch']).includes(x.result))&&
  (x.status==='completed')===(x.result!==null)&&
  ([x.started_at,x.resolved_at].every(v=>v===null||typeof v==='string'&&Number.isFinite(Date.parse(v))))&&
  (x.started_at!==null)===['running','completed','uncertain'].includes(x.status)&&
  (x.resolved_at!==null)===['rejected','expired','completed','uncertain'].includes(x.status)
}
function same(a:Item,b:Item){return Object.keys(b.proposal).every(k=>(a.proposal as unknown as Record<string,unknown>)[k]===(b.proposal as unknown as Record<string,unknown>)[k])&&a.snapshot.input_kind===b.snapshot.input_kind&&a.snapshot.plugin===b.snapshot.plugin&&a.snapshot.observed_at===b.snapshot.observed_at&&a.policy_revision===b.policy_revision&&a.created_at===b.created_at&&a.expires_at===b.expires_at}
function stored():{item:Item|null;invalid:boolean}{try{const raw=sessionStorage.getItem(key);if(raw===null)return {item:null,invalid:false};try{const value:unknown=JSON.parse(raw);return validItem(value)&&value.status==='pending'?{item:value,invalid:false}:{item:null,invalid:true}}catch{return {item:null,invalid:true}}}catch{return {item:null,invalid:true}}}
function store(value:Item|null){return storeReview(key,value)}
const statusLabels:Record<Item['status'],string>={pending:'čeká na rozhodnutí',approved:'schválena, agent ji ještě musí provést',rejected:'zamítnuta',expired:'vypršela',running:'provádí se, výsledek zatím není známý',completed:'zpracována',uncertain:'výsledek provedení není známý'}
const resultLabels:Record<string,string>={changed:'OBS potvrdilo změnu',unchanged:'filtr již měl požadovaný stav',conflict:'stav se změnil nebo probíhala jiná operace; příkaz nebyl odeslán',unsupported:'filtr nemá podporovaný plugin',mismatch:'OBS po změně hlásí jiný stav; zkontrolujte jej v OBS',requested:'OBS přijalo požadavek; zobrazení okna ověřte přímo v OBS'}
export function AgentObsVstPanel(){
 const [initial]=useState(stored),[tracking,setTracking]=useState<Item|null>(initial.item),[invalid,setInvalid]=useState(initial.invalid),[saved,setSaved]=useState(!!initial.item)
 const [policy,setPolicy]=useState<Policy|null>(null),[dialogPolicy,setDialogPolicy]=useState<Policy|null>(null),[items,setItems]=useState<Item[]>([]),[busy,setBusy]=useState(false),[ready,setReady]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
 const heading=useRef<HTMLHeadingElement>(null),restoreFocus=useRef(false)
 useEffect(()=>{if(!busy&&restoreFocus.current){restoreFocus.current=false;if(document.activeElement===document.body)heading.current?.focus()}},[busy])
 const load=useCallback(async()=>{setBusy(true);setReady(false);setError('');try{
  const [p,d,r]:unknown[]=await Promise.all(['/api/v1/agent-obs-vst/settings','/api/v1/agent-obs-vst/settings/dialog','/api/v1/agent-obs-vst/requests'].map(path=>apiRequest(path,{cache:'no-store',signal:AbortSignal.timeout(10000)}).then(x=>x.json())))
  if(!validPolicy(p)||!validPolicy(d)||!Array.isArray(r)||r.length>100||!r.every(x=>validItem(x)&&x.status==='pending'))throw Error('Stav nelze ověřit.')
  setPolicy(p);setDialogPolicy(d);setItems(r);setReady(true)
 }catch{setError('Nastavení a žádosti VST2 se nepodařilo načíst.')}finally{setBusy(false)}},[])
 useEffect(()=>{void load()},[load])
 async function setMode(mode:Policy['mode'],dialog=false){const selected=dialog?dialogPolicy:policy;if(!ready||!selected||busy||tracking||invalid||mode===selected.mode)return;setBusy(true);setReady(false);setError('');setNotice('');try{
  const p:unknown=await(await apiRequest(`/api/v1/agent-obs-vst/settings${dialog?'/dialog':''}`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,expected_revision:selected.revision}),signal:AbortSignal.timeout(10000)})).json()
  if(!validPolicy(p)||p.mode!==mode||p.revision!==selected.revision+1)throw Error();setNotice('Pravidlo bylo uloženo.');await load()
 }catch{setError('Výsledek změny pravidla není známý. Obnovte stav.')}finally{setBusy(false)}}
 async function resolve(item:Item,accept:boolean){if(!ready||busy||tracking||invalid)return
  if(!window.confirm(accept?(isDialog(item.proposal)?'Povolit agentovi jednou otevřít dialog filtrů v OBS?':'Povolit agentovi jednorázově přepnout tento VST2 filtr v OBS?'):'Zamítnout tuto žádost?'))return
  restoreFocus.current=!!heading.current?.closest('section')?.contains(document.activeElement);if(!store(item)){setInvalid(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setSaved(true);setTracking(item);setBusy(true);setReady(false);setError('');setNotice('')
  try{const result:unknown=await(await apiRequest(`/api/v1/agent-obs-vst/requests/${item.proposal.request_id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json()
   if(!validItem(result)||!same(result,item)||result.status!==(accept?'approved':'rejected'))throw Error()
   if(!store(null))throw Error('Sledování nelze odstranit.');setSaved(false);setTracking(null);setNotice(accept?'Návrh byl schválen; agent jej ještě musí provést.':'Návrh byl zamítnut.');await load()
  }catch{setError('Výsledek rozhodnutí není známý. Ověřte žádost podle identifikátoru.')}finally{setBusy(false)}}
 async function lookup(){if(!tracking||busy)return;setBusy(true);setError('');try{
  const result:unknown=await(await apiRequest(`/api/v1/agent-obs-vst/requests/${tracking.proposal.request_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
  if(!validItem(result)||!same(result,tracking))throw Error()
  if(result.status==='pending'){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}
  if(!store(null))throw Error('Sledování nelze odstranit.');setSaved(false);setTracking(null);setNotice(`Žádost ${result.proposal.request_id}: ${statusLabels[result.status]}${result.result?` – ${resultLabels[result.result]}`:''}.`);await load()
 }catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
 return <section className="panel articles-panel" aria-labelledby="agent-obs-vst-title"><div className="panel-heading"><h2 id="agent-obs-vst-title" ref={heading} tabIndex={-1}>Agentní VST2 filtry v OBS</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
  <p>Přepnutí ovlivní zdroj ve všech scénách, také při vysílání nebo nahrávání. Stav a nastavení filtru se před provedením znovu kontrolují; změny uvnitř editoru pluginu nemusí být v otisku vidět. Schválení samo OBS nemění.</p>
  {error&&<p role="alert" className="error-message">{error}</p>}{notice&&<p role="status">{notice}</p>}
  {tracking&&<div><p>Výsledek žádosti <code>{tracking.proposal.request_id}</code> není ověřen. {saved?'Po obnovení karty zůstane k dohledání.':'Sledování je dostupné jen v tomto okně.'} Další rozhodování je pozastaveno.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit sledování?')){if(store(null)){setSaved(false);setTracking(null)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
  {invalid&&<div role="alert"><p>Uložené sledování žádosti nelze přečíst. Dřívější rozhodnutí může být neznámé.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější žádost mohla být schválena. Odstranit nečitelný záznam?')&&store(null))setInvalid(false)}}>Odstranit nečitelný záznam</button></div>}
  {policy&&<><label htmlFor="agent-obs-vst-policy">Přepnutí VST2 agentem</label>{' '}<select id="agent-obs-vst-policy" value={policy.mode} disabled={!ready||busy||!!tracking||invalid} onChange={e=>void setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat potvrzení</option><option value="direct">Povolit přímo</option></select></>}
  {dialogPolicy&&<p><label htmlFor="agent-obs-vst-dialog-policy">Otevření dialogu filtrů agentem</label>{' '}<select id="agent-obs-vst-dialog-policy" value={dialogPolicy.mode} disabled={!ready||busy||!!tracking||invalid} onChange={e=>void setMode(e.target.value as Policy['mode'],true)}><option value="review">Vyžadovat potvrzení</option><option value="direct">Povolit přímo</option></select></p>}
  <h3>Čekající návrhy</h3>{ready&&!items.length&&<p>Žádné čekající návrhy.</p>}<ul className="article-list">{items.map(item=>{const p=item.proposal,dialog=isDialog(p),selected=dialog?dialogPolicy:policy;return <li key={p.request_id}><strong>{dialog?'Otevřít dialog filtrů':`${p.enabled?'Zapnout':'Vypnout'} filtr ${p.filter_name}`}</strong><p>Zdroj: {p.source_name} · {item.snapshot.input_kind} · <code>{p.source_uuid}</code></p>{!dialog&&<p>Plugin: {item.snapshot.plugin} · pozice {p.expected_index} · původně {p.expected_enabled?'zapnutý':'vypnutý'}</p>}<p>OBS při kontrole: vysílání {p.expected_stream_active?'aktivní':'neaktivní'}, nahrávání {p.expected_recording_active?'aktivní':'neaktivní'} · {new Date(item.snapshot.observed_at).toLocaleString('cs-CZ')}</p><p>{!dialog&&<>Otisk nastavení: <code>{p.expected_settings_sha256}</code> · </>}žádost <code>{p.request_id}</code> · platí do {new Date(item.expires_at).toLocaleTimeString('cs-CZ')}</p>{dialog&&<p>OBS potvrdí požadavek, zobrazení okna je nutné ověřit přímo v OBS.</p>}<button type="button" disabled={!ready||busy||!!tracking||invalid||selected?.mode!=='review'||selected.revision!==item.policy_revision||Date.parse(item.expires_at)<=Date.now()} onClick={()=>void resolve(item,true)}>{dialog?'Povolit otevření filtrů':'Povolit přepnutí filtru'}</button>{' '}<button type="button" disabled={!ready||busy||!!tracking||invalid} onClick={()=>void resolve(item,false)}>Zamítnout návrh</button></li>})}</ul>
 </div></section>
}
