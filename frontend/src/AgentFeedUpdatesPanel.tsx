import { storeReview } from './verifiedSessionTracking'
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'
import { matchesFeedUpdateResolution } from './feedUpdateResolution'

type Policy = { revision:number; mode:'review'|'direct' }
type Values = { title:string; url:string; enabled:boolean; refresh_interval_minutes:number|null }
type Context = Values & { feed_id:string; version:number; rule_revision:number; rule_enabled:boolean }
type Item = Values & { id:string; feed_id:string; expected_version:number; expected_rule_revision:number; policy_revision:number; status:'pending' }
const uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
const number=(value:unknown) => Number.isSafeInteger(value) && Number(value)>=0 && Number(value)<=2147483647
const values=(x:Values) => !!x && typeof x.title==='string' && x.title.length>0 && x.title.length<=300 && typeof x.url==='string' && x.url.length>0 && x.url.length<=2048 && typeof x.enabled==='boolean' && (x.refresh_interval_minutes===null || (Number.isInteger(x.refresh_interval_minutes) && x.refresh_interval_minutes>=5 && x.refresh_interval_minutes<=1440))
function isPolicy(v:unknown):v is Policy { const x=v as Policy; return !!x && number(x.revision) && (x.mode==='review'||x.mode==='direct') }
function isContext(v:unknown):v is Context { const x=v as Context; return values(x) && typeof x.feed_id==='string' && uuid.test(x.feed_id) && number(x.version) && number(x.rule_revision) && typeof x.rule_enabled==='boolean' }
function isItems(v:unknown):v is Item[] { return Array.isArray(v) && v.length<=100 && new Set(v.map((x:Item|null)=>x?.id)).size===v.length && v.every((x:Item) => values(x) && typeof x.id==='string' && uuid.test(x.id) && typeof x.feed_id==='string' && uuid.test(x.feed_id) && x.status==='pending' && number(x.expected_version) && number(x.expected_rule_revision) && number(x.policy_revision)) }
const trackingKey='newsrs-feed-update-review-v1'
type Tracking={item:Item;accept:boolean}
function readTracking():{value:Tracking|null;invalid:boolean}{try{const raw=sessionStorage.getItem(trackingKey);if(raw===null)return {value:null,invalid:false};const x:unknown=JSON.parse(raw);if(!x||typeof x!=='object')return {value:null,invalid:true};const t=x as Tracking;return typeof t.accept==='boolean'&&isItems([t.item])?{value:t,invalid:false}:{value:null,invalid:true}}catch{return {value:null,invalid:true}}}
function samePending(value:unknown,item:Item):boolean{if(!isItems([value]))return false;const v=value as Item;return v.id===item.id&&v.feed_id===item.feed_id&&v.expected_version===item.expected_version&&v.expected_rule_revision===item.expected_rule_revision&&v.policy_revision===item.policy_revision&&v.title===item.title&&v.url===item.url&&v.enabled===item.enabled&&v.refresh_interval_minutes===item.refresh_interval_minutes}
function Details({value}:{value:Values}) { return <ul><li>Název: {value.title}</li><li>Adresa: {value.url}</li><li>Zdroj: {value.enabled?'zapnutý':'pozastavený'}</li><li>Automatická obnova: {value.refresh_interval_minutes===null?'vypnutá':`každých ${value.refresh_interval_minutes} minut`}</li></ul> }
export function AgentFeedUpdatesPanel() {
  const [initial]=useState(readTracking),[tracking,setTracking]=useState<Tracking|null>(initial.value),[invalidTracking,setInvalidTracking]=useState(initial.invalid)
  const [policy,setPolicy]=useState<Policy|null>(null);const [mode,setMode]=useState<Policy['mode']>('review')
  const [items,setItems]=useState<Item[]>([]);const [contexts,setContexts]=useState<Record<string,Context>>({})
  const [confirmation,setConfirmation]=useState<{id:string;accept:boolean}|null>(null)
  const cancelButton=useRef<HTMLButtonElement>(null);const heading=useRef<HTMLHeadingElement>(null);const returnFocus=useRef<string|null>(null);const completed=useRef(false)
  useEffect(()=>{
    if(confirmation) cancelButton.current?.focus()
    else if(returnFocus.current){document.getElementById(`feed-update-action-${returnFocus.current}`)?.focus();returnFocus.current=null}
  },[confirmation])
  const [busy,setBusy]=useState(false);const [current,setCurrent]=useState(false);const [error,setError]=useState('');const [notice,setNotice]=useState('')
  useEffect(()=>{if(!busy&&completed.current){completed.current=false;heading.current?.focus()}},[busy])
  const load=useCallback(async()=>{
    setBusy(true);setCurrent(false);setError('')
    try {
      const [p,list]:unknown[]=await Promise.all(['/api/v1/agent-feed-updates/settings','/api/v1/agent-feed-updates/requests?limit=100'].map(async url=>(await apiRequest(url,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()))
      if(!isPolicy(p)||!isItems(list))throw new Error('Odpověď serveru není platná.')
      const entries=await Promise.all(list.map(async item=>{
        try { const value:unknown=await (await apiRequest(`/api/v1/agent-feed-updates/sources/${item.feed_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();return isContext(value)&&value.feed_id===item.feed_id?[item.id,value] as const:null } catch { return null }
      }))
      setPolicy(p);setMode(p.mode);setItems(list);setContexts(Object.fromEntries(entries.filter(x=>x!==null)));setCurrent(true)
    } catch(e) { setError(e instanceof Error?e.message:'Stav žádostí nelze načíst.') }
    finally {setBusy(false)}
  },[])
  useEffect(()=>{void load()},[load])
  async function save(){
    if(!policy||busy||!current||tracking||invalidTracking)return
    setBusy(true);setCurrent(false);setError('');setNotice('')
    try { const result:unknown=await (await apiRequest('/api/v1/agent-feed-updates/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,expected_revision:policy.revision}),signal:AbortSignal.timeout(10000)})).json();if(!isPolicy(result)||result.mode!==mode||result.revision!==policy.revision+1)throw new Error('Výsledek nastavení nelze ověřit.');setNotice('Nastavení uloženo.');await load() }
    catch(e){setError(`${e instanceof Error?e.message:'Nastavení nelze uložit.'} Obnovte stav.`)}finally{setBusy(false)}
  }
  async function resolve(item:Item,accept:boolean){
    if(busy||!current||tracking||invalidTracking)return
    if(confirmation?.id!==item.id||confirmation.accept!==accept)return
    const next={item,accept};if(!storeReview(trackingKey,next)){setInvalidTracking(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setTracking(next)
    setBusy(true);setCurrent(false);setError('');setNotice('')
    try{const result:unknown=await (await apiRequest(`/api/v1/agent-feed-updates/requests/${item.id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json();if(!matchesFeedUpdateResolution(result,item,accept))throw new Error('Výsledek žádosti nelze ověřit.');if(!storeReview(trackingKey,null))throw new Error('Sledování nelze odstranit.');setTracking(null);completed.current=true;setConfirmation(null);setNotice(`Žádost ${item.id} byla ${accept?'provedena':'zamítnuta'}.`);await load()}
    catch(e){setError(`${e instanceof Error?e.message:'Žádost nelze vyřídit.'} Ověřte výsledek podle identifikátoru. Žádost: ${item.id}.`)}finally{setBusy(false)}
  }
  async function lookup(){if(!tracking||busy)return;setBusy(true);setError('');try{const result:unknown=await(await apiRequest(`/api/v1/agent-feed-updates/requests/${tracking.item.id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
    if(samePending(result,tracking.item)){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}
    const accepted=matchesFeedUpdateResolution(result,tracking.item,true),rejected=matchesFeedUpdateResolution(result,tracking.item,false)
    if(!accepted&&!rejected)throw new Error('Výsledek žádosti nelze ověřit.')
    if(!storeReview(trackingKey,null))throw new Error('Sledování nelze odstranit.')
    setTracking(null);setConfirmation(null);setNotice(`Žádost ${tracking.item.id} byla ${accepted?'provedena':'zamítnuta'}.`);await load()
  }catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  return <section className="panel articles-panel" aria-labelledby="agent-feed-updates"><div className="panel-heading"><h2 ref={heading} tabIndex={-1} id="agent-feed-updates">Agentní změny zdrojů</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Změna zdroje může ovlivnit budoucí načítání a automatický výběr zpráv. Změna režimu nebo podkladů zneplatní čekající návrhy.</p>
    {error&&<p role="alert" className="error-message">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {tracking&&<div><p>Výsledek žádosti <code>{tracking.item.id}</code> není ověřen. Sledování zůstane po obnovení této karty. Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(storeReview(trackingKey,null)){setTracking(null);setConfirmation(null)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
    {invalidTracking&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(storeReview(trackingKey,null))setInvalidTracking(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policy&&<><label htmlFor="agent-feed-policy">Změny zdrojů navržené agentem</label>{' '}<select id="agent-feed-policy" value={mode} disabled={busy||!current||!!tracking||invalidTracking} onChange={e=>setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat moje potvrzení</option><option value="direct">Povolit přímo</option></select>{' '}<button type="button" disabled={busy||!current||!!tracking||invalidTracking||mode===policy.mode} onClick={()=>void save()}>Uložit pravidlo</button></>}
    <h3>Čekající návrhy</h3>{current&&!items.length&&<p>Žádné čekající návrhy.</p>}
    <ul className="article-list">{items.map(item=>{const context=contexts[item.id];const valid=!!context&&context.version===item.expected_version&&context.rule_revision===item.expected_rule_revision&&policy?.revision===item.policy_revision&&policy.mode==='review';return <li key={item.id}><p>Žádost: <code>{item.id}</code> · zdroj <code>{item.feed_id}</code></p>{context?<><h4>Aktuální nastavení · verze {context.version}</h4><Details value={context}/><p>Automatický výběr: {context.rule_enabled?'zapnutý':'vypnutý'} · verze {context.rule_revision}</p></>:<p>Aktuální nastavení zdroje nelze ověřit.</p>}<h4>Navržené nastavení</h4><Details value={item}/>{!valid&&<p role="status">Zdroj, pravidlo nebo režim nelze ověřit či se změnily; návrh nelze potvrdit.</p>}{confirmation?.id===item.id?<div className="delete-confirm" role="group" aria-label={confirmation.accept?'Potvrzení změny zdroje':'Potvrzení zamítnutí návrhu'}><p>{confirmation.accept?'Provést navrženou změnu? Může ovlivnit budoucí načítání a automatický výběr zpráv.':'Zamítnout návrh bez změny zdroje?'}</p><div className="feed-actions"><button ref={cancelButton} type="button" disabled={busy} onClick={()=>{returnFocus.current=item.id;setConfirmation(null)}}>Zpět k návrhu</button><button type="button" disabled={busy||!current||!!tracking||invalidTracking||(confirmation.accept&&!valid)} onClick={()=>void resolve(item,confirmation.accept)}>{confirmation.accept?'Potvrdit změnu':'Potvrdit zamítnutí'}</button></div></div>:<><button id={`feed-update-action-${item.id}`} type="button" disabled={busy||!current||!!tracking||invalidTracking||!valid} onClick={()=>setConfirmation({id:item.id,accept:true})}>Provést návrh</button>{' '}<button type="button" disabled={busy||!current||!!tracking||invalidTracking} onClick={()=>setConfirmation({id:item.id,accept:false})}>Zamítnout návrh</button></>}</li>})}</ul>
  </div></section>
}
