import { storeReview } from './verifiedSessionTracking'
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Policy={revision:number;mode:'review'|'direct'}
type Media={asset_id:string;duration_seconds:number;fit:'contain'|'cover';caption:string}
type Overlay={asset_id:string;x_percent:number;y_percent:number;width_percent:number;opacity_percent:number}
type TextLayer={content:string;x_percent:number;y_percent:number;width_percent:number;size_percent:number;opacity_percent:number;color:string;background:'none'|'dark';alignment:'left'|'center'|'right'}
type Scene={name:string;transition:'cut'|'fade';items:Media[];overlays:Overlay[];text_layers:TextLayer[]}
type Item={id:string;scene_id:string;expected_revision:number;policy_revision:number;proposal:Scene;before:Scene|null;status:'pending';result_revision:null;created_at:string;resolved_at:null}
type MediaInfo={id:string;title:string|null;media_type:string|null;file_status:'present'|'missing'|'invalid'|'unknown'}
const uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
const integer=(x:unknown,min=0,max=2147483647)=>Number.isSafeInteger(x)&&Number(x)>=min&&Number(x)<=max
const object=(x:unknown):x is Record<string,unknown>=>!!x&&typeof x==='object'&&!Array.isArray(x)
function scene(value:unknown):value is Scene {
 if(!object(value)||typeof value.name!=='string'||!value.name||value.name.length>200||!['cut','fade'].includes(String(value.transition))||!Array.isArray(value.items)||value.items.length>100||!Array.isArray(value.overlays)||value.overlays.length>10||!Array.isArray(value.text_layers)||value.text_layers.length>10)return false
 return value.items.every(x=>object(x)&&typeof x.asset_id==='string'&&uuid.test(x.asset_id)&&integer(x.duration_seconds,2,600)&&['contain','cover'].includes(String(x.fit))&&typeof x.caption==='string'&&x.caption.length<=300)
  &&value.overlays.every(x=>object(x)&&typeof x.asset_id==='string'&&uuid.test(x.asset_id)&&integer(x.x_percent,0,100)&&integer(x.y_percent,0,100)&&integer(x.width_percent,1,100)&&integer(x.opacity_percent,1,100))
  &&value.text_layers.every(x=>object(x)&&typeof x.content==='string'&&x.content.length>0&&x.content.length<=300&&integer(x.x_percent,0,100)&&integer(x.y_percent,0,100)&&integer(x.width_percent,1,100)&&integer(x.size_percent,1,12)&&integer(x.opacity_percent,1,100)&&typeof x.color==='string'&&/^#[0-9A-F]{6}$/.test(x.color)&&['none','dark'].includes(String(x.background))&&['left','center','right'].includes(String(x.alignment)))
}
function policy(value:unknown):value is Policy{return object(value)&&integer(value.revision)&&['review','direct'].includes(String(value.mode))}
function items(value:unknown):value is Item[]{return Array.isArray(value)&&value.length<=100&&new Set(value.map(x=>object(x)?x.id:undefined)).size===value.length&&value.every(x=>object(x)&&typeof x.id==='string'&&uuid.test(x.id)&&typeof x.scene_id==='string'&&uuid.test(x.scene_id)&&integer(x.expected_revision,0,1000000)&&integer(x.policy_revision)&&x.status==='pending'&&x.result_revision===null&&x.resolved_at===null&&typeof x.created_at==='string'&&Number.isFinite(Date.parse(x.created_at))&&scene(x.proposal)&&(x.expected_revision===0?x.before===null:scene(x.before)))}
type Tracking={item:Item;accept:boolean}
const trackingKey='newsrs-scene-library-review-v1'
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const value:unknown=JSON.parse(raw);return object(value)&&typeof value.accept==='boolean'&&items([value.item])?{value:value as Tracking,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
function writeTracking(value:Tracking|null):boolean{return storeReview(trackingKey,value)}
function validResult(value:unknown,item:Item):value is Omit<Item,'status'|'result_revision'|'resolved_at'> & {status:'pending'|'accepted'|'rejected';result_revision:number|null;resolved_at:string|null}{
 if(!object(value)||value.id!==item.id||value.scene_id!==item.scene_id||value.expected_revision!==item.expected_revision||value.policy_revision!==item.policy_revision||value.created_at!==item.created_at||JSON.stringify(value.proposal)!==JSON.stringify(item.proposal)||JSON.stringify(value.before)!==JSON.stringify(item.before))return false
 return value.status==='pending'?value.result_revision===null&&value.resolved_at===null:(value.status==='accepted'||value.status==='rejected')&&typeof value.resolved_at==='string'&&Number.isFinite(Date.parse(value.resolved_at))&&value.result_revision===(value.status==='accepted'?item.expected_revision+1:null)
}
function mediaInfo(value:unknown,item:Item):value is MediaInfo[]{
 const expected=new Set([item.before,item.proposal].flatMap(x=>x?[...x.items,...x.overlays].map(y=>y.asset_id):[]))
 return Array.isArray(value)&&value.length===expected.size&&value.every(x=>object(x)&&typeof x.id==='string'&&expected.delete(x.id)&&['present','missing','invalid','unknown'].includes(String(x.file_status))&&((x.title===null&&x.media_type===null&&x.file_status==='unknown')||(typeof x.title==='string'&&x.title.length>0&&x.title.length<=200&&typeof x.media_type==='string'&&['image/png','image/jpeg','image/webp','video/mp4','video/webm'].includes(x.media_type))))&&expected.size===0
}
function Details({value,media}:{value:Scene;media:MediaInfo[]|null}){const label=(id:string)=>{const item=media?.find(x=>x.id===id);return `${item?.title || 'Název média není dostupný'} · ${item?.file_status==='present'?'soubor při kontrole nalezen':item?.file_status==='missing'?'soubor při kontrole chyběl':item?.file_status==='invalid'?'soubor při kontrole neodpovídal záznamu':'stav souboru není známý'}`};return <div><p><strong>{value.name}</strong> · přechod {value.transition==='cut'?'střih':'prolínání'}</p>
 <p>Pořadí médií: {value.items.length}</p><ol>{value.items.map((x,i)=><li key={i}>{label(x.asset_id)} · <code>{x.asset_id}</code> · {x.duration_seconds} s · {x.fit==='cover'?'vyplnit':'vměstnat'}{x.caption&&<> · popisek: {x.caption}</>}</li>)}</ol>
 <p>Obrazové vrstvy: {value.overlays.length}</p><ol>{value.overlays.map((x,i)=><li key={i}>{label(x.asset_id)} · <code>{x.asset_id}</code> · pozice {x.x_percent} %, {x.y_percent} % · šířka {x.width_percent} % · krytí {x.opacity_percent} %</li>)}</ol>
 <p>Textové vrstvy: {value.text_layers.length}</p><ol>{value.text_layers.map((x,i)=><li key={i}>„{x.content}“ · pozice {x.x_percent} %, {x.y_percent} % · šířka {x.width_percent} % · velikost {x.size_percent} % · krytí {x.opacity_percent} % · barva {x.color} · pozadí {x.background==='dark'?'tmavé':'žádné'} · zarovnání {x.alignment==='left'?'vlevo':x.alignment==='right'?'vpravo':'na střed'}</li>)}</ol></div>}

export function AgentSceneLibraryPanel(){
 const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid),[trackingSaved,setTrackingSaved]=useState(!!initial.value)
 const [setting,setSetting]=useState<Policy|null>(null),[mode,setMode]=useState<Policy['mode']>('review'),[list,setList]=useState<Item[]>([])
 const [revisions,setRevisions]=useState<Record<string,number|null>>({}),[media,setMedia]=useState<Record<string,MediaInfo[]|null>>({}),[busy,setBusy]=useState(false),[current,setCurrent]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
 const [mediaChecked,setMediaChecked]=useState<Record<string,number|null>>({})
 const [confirmation,setConfirmation]=useState<{id:string;accept:boolean}|null>(null),cancel=useRef<HTMLButtonElement>(null),heading=useRef<HTMLHeadingElement>(null),done=useRef(false),returnFocus=useRef<string|null>(null)
 useEffect(()=>{if(confirmation)cancel.current?.focus();else if(returnFocus.current){document.getElementById(returnFocus.current)?.focus();returnFocus.current=null}},[confirmation])
 useEffect(()=>{if(!busy&&done.current){done.current=false;if(document.activeElement===document.body)heading.current?.focus()}},[busy])
 const load=useCallback(async()=>{setBusy(true);setCurrent(false);setError('');try{
  const [p,rows]:unknown[]=await Promise.all(['/api/v1/agent-scene-library/settings','/api/v1/agent-scene-library/requests?limit=100'].map(async url=>(await apiRequest(url,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()))
  if(!policy(p)||!items(rows))throw Error('Odpověď žádostí není platná.')
  const contexts=await Promise.all(rows.filter(x=>x.expected_revision>0).map(async item=>{try{const value:unknown=await(await apiRequest(`/api/v1/visual/scenes/${item.scene_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();return [item.id,object(value)&&value.id===item.scene_id&&integer(value.revision,1,1000001)?Number(value.revision):null] as const}catch{return [item.id,null] as const}}))
  const mediaRows=await Promise.all(rows.map(async item=>{try{const value:unknown=await(await apiRequest(`/api/v1/agent-scene-library/requests/${item.id}/media`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();return [item.id,mediaInfo(value,item)?value:null,Date.now()] as const}catch{return [item.id,null,null] as const}}))
  setSetting(p);setMode(p.mode);setList(rows);setRevisions(Object.fromEntries(contexts));setMedia(Object.fromEntries(mediaRows.map(([id,value])=>[id,value])));setMediaChecked(Object.fromEntries(mediaRows.map(([id,value,time])=>[id,value?time:null])));setCurrent(true)
 }catch(e){setError(e instanceof Error?e.message:'Žádosti nelze načíst.')}finally{setBusy(false)}},[])
 useEffect(()=>{void load()},[load])
 async function save(){if(!setting||busy||!current||tracking||invalidTracking)return;setBusy(true);setCurrent(false);setError('');setNotice('');try{
  const result:unknown=await(await apiRequest('/api/v1/agent-scene-library/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,expected_revision:setting.revision}),signal:AbortSignal.timeout(10000)})).json()
  if(!policy(result)||result.mode!==mode)throw Error('Výsledek nastavení nelze ověřit.');setNotice('Pravidlo uloženo.');await load()
 }catch(e){setError(`${e instanceof Error?e.message:'Nastavení nelze uložit.'} Obnovte stav.`)}finally{setBusy(false)}}
 async function resolve(item:Item,accept:boolean){if(busy||!current||tracking||invalidTracking||confirmation?.id!==item.id||confirmation.accept!==accept)return;setBusy(true);setError('');setNotice('');let submitted=false;try{
  if(accept){
   const next:unknown=await(await apiRequest(`/api/v1/agent-scene-library/requests/${item.id}/media`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
   if(!mediaInfo(next,item))throw Error('Stav médií nelze ověřit.')
   const previous=media[item.id]
   setMedia(current=>({...current,[item.id]:next}));setMediaChecked(current=>({...current,[item.id]:Date.now()}))
   if(!previous||JSON.stringify(next)!==JSON.stringify(previous)){
    setConfirmation(null);done.current=true;setNotice('Stav médií se změnil. Zkontrolujte aktualizovaný návrh před dalším rozhodnutím.');return
   }
  }
  const pending={item,accept};if(!writeTracking(pending)){setInvalidTracking(true);throw Error('Sledování nelze uložit a ověřit.')}setTrackingSaved(true);setTracking(pending);setCurrent(false);submitted=true
  const value:unknown=await(await apiRequest(`/api/v1/agent-scene-library/requests/${item.id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json()
  if(!validResult(value,item)||value.status!==(accept?'accepted':'rejected'))throw Error('Výsledek žádosti nelze ověřit.')
  if(!writeTracking(null))throw Error('Sledování nelze odstranit; ověřte výsledek znovu.')
  setTracking(null);setTrackingSaved(false);done.current=true;setConfirmation(null);setNotice(`Žádost ${item.id} byla ${accept?'provedena':'zamítnuta'}.`);await load()
 }catch(e){setCurrent(false);setConfirmation(null);done.current=true;setError(submitted?`${e instanceof Error?e.message:'Žádost nelze vyřídit.'} Obnovte stav a ověřte výsledek žádosti ${item.id}.`:`${e instanceof Error?e.message:'Stav médií nelze ověřit.'} Rozhodnutí nebylo odesláno; obnovte stav.`)}finally{setBusy(false)}}
 async function lookup(){if(!tracking||busy)return;done.current=!!heading.current?.closest('section')?.contains(document.activeElement);setBusy(true);setError('');try{
  const value:unknown=await(await apiRequest(`/api/v1/agent-scene-library/requests/${tracking.item.id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
  if(!validResult(value,tracking.item))throw Error()
  if(value.status==='pending'){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}
  if(!writeTracking(null))throw Error()
  setTracking(null);setTrackingSaved(false);setNotice(`Žádost ${tracking.item.id}: ${value.status==='accepted'?'změna byla provedena':'návrh byl zamítnut'}.`);await load()
 }catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
 return <section className="panel articles-panel" aria-labelledby="agent-scene-library"><div className="panel-heading"><h2 id="agent-scene-library" ref={heading} tabIndex={-1}>Agentní změny uložených scén</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
  <p>Změna scény se může projevit v běžícím obrazovém zdroji a vysílání. Stav souborů je orientační kontrola metadat, bez kontroly obsahu a přehrání; může se změnit. Před odesláním potvrzení se znovu načte, při uložení se ověřuje záznam média, nikoli soubor. Změna verze scény nebo pravidla zneplatní čekající návrh.</p>
  {error&&<p role="alert" className="error-message">{error}</p>}{notice&&<p role="status">{notice}</p>}
  {tracking&&<div><p>Výsledek žádosti <code>{tracking.item.id}</code> není ověřen. {trackingSaved?'Sledování zůstane po obnovení této karty.':'Sledování je dostupné jen v tomto okně.'} Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(writeTracking(null)){setTracking(null);setTrackingSaved(false)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
  {invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(writeTracking(null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
  {setting&&<><label htmlFor="agent-scene-library-policy">Změny scén navržené agentem</label>{' '}<select id="agent-scene-library-policy" value={mode} disabled={busy||!current||!!tracking||invalidTracking} onChange={e=>setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat moje potvrzení</option><option value="direct">Povolit přímo</option></select>{' '}<button type="button" disabled={busy||!current||!!tracking||invalidTracking||mode===setting.mode} onClick={()=>void save()}>Uložit pravidlo</button></>}
  <h3>Čekající návrhy</h3>{current&&!list.length&&<p>Žádné čekající návrhy.</p>}<ul className="article-list">{list.map(item=>{const resolved=media[item.id],valid=setting?.mode==='review'&&setting.revision===item.policy_revision&&(item.expected_revision===0||revisions[item.id]===item.expected_revision)&&!!resolved&&resolved.every(x=>x.title!==null);return <li key={item.id}>
   <p>Žádost <code>{item.id}</code> · scéna <code>{item.scene_id}</code> · {item.expected_revision===0?'nová scéna':`očekávaná verze ${item.expected_revision}`}</p>
   {resolved&&resolved.length>0&&mediaChecked[item.id]&&<p>Kontrola souborů při načtení: {new Date(mediaChecked[item.id]!).toLocaleString('cs-CZ')}.</p>}
   {item.before&&<><h4>Původní scéna</h4><Details value={item.before} media={resolved??null}/></>}<h4>Navržená scéna</h4><Details value={item.proposal} media={resolved??null}/>
   {item.expected_revision===0&&<p>Dostupnost identifikátoru se ověří při potvrzení.</p>}{!valid&&<p role="status">Scénu nebo pravidlo nelze ověřit či se změnily; návrh nelze potvrdit.</p>}
   {confirmation?.id===item.id?<div className="delete-confirm" role="group" aria-label={confirmation.accept?'Potvrzení změny scény':'Potvrzení zamítnutí scény'}><p>{confirmation.accept?'Provést změnu? Může se projevit ve vysílání.':'Zamítnout návrh bez změny scény?'}</p><button ref={cancel} type="button" disabled={busy} onClick={()=>{returnFocus.current=`scene-library-${confirmation.accept?'accept':'reject'}-${item.id}`;setConfirmation(null)}}>Zpět k návrhu</button>{' '}<button type="button" disabled={busy||!current||!!tracking||invalidTracking||(confirmation.accept&&!valid)} onClick={()=>void resolve(item,confirmation.accept)}>{confirmation.accept?'Potvrdit změnu':'Potvrdit zamítnutí'}</button></div>:<><button id={`scene-library-accept-${item.id}`} type="button" disabled={busy||!current||!!tracking||invalidTracking||!valid} onClick={()=>setConfirmation({id:item.id,accept:true})}>Provést návrh</button>{' '}<button id={`scene-library-reject-${item.id}`} type="button" disabled={busy||!current||!!tracking||invalidTracking} onClick={()=>setConfirmation({id:item.id,accept:false})}>Zamítnout návrh</button></>}
  </li>})}</ul>
 </div></section>
}
