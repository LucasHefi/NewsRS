import { storeReview } from './verifiedSessionTracking'
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Policy = { revision: number; mode: 'direct' | 'review' }
type Item = { id: string; article_id: string; expected_revision_id: string; expected_sequence: number; decision: 'selected' | 'rejected' | 'deferred'; policy_revision: number; status: 'pending'|'accepted'|'rejected'; result_sequence:number|null; changed:boolean|null; created_at:string; resolved_at:string|null }
type ArticleDetail = { title: string; summary: string | null; current: boolean; sequence: number }
const labels = { selected:'Vybrat zprávu', rejected:'Zamítnout zprávu', deferred:'Odložit zprávu' }
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/
function validPolicy(value: unknown): value is Policy { const p = value as Policy; return !!p && Number.isSafeInteger(p.revision) && p.revision >= 0 && (p.mode === 'direct' || p.mode === 'review') }
function validItem(value:unknown):value is Item {if(!value||typeof value!=='object'||Array.isArray(value))return false;const r=value as Item
 if(typeof r.id!=='string'||!uuid.test(r.id)||typeof r.article_id!=='string'||!uuid.test(r.article_id)||typeof r.expected_revision_id!=='string'||!uuid.test(r.expected_revision_id)||!Number.isSafeInteger(r.expected_sequence)||r.expected_sequence<0||r.expected_sequence>=2147483647||!Number.isSafeInteger(r.policy_revision)||r.policy_revision<1||r.policy_revision>2147483647||!Object.hasOwn(labels,r.decision)||typeof r.created_at!=='string'||!Number.isFinite(Date.parse(r.created_at)))return false
 if(r.status==='pending'||r.status==='rejected')return r.result_sequence===null&&r.changed===null&&(r.status==='pending'?r.resolved_at===null:typeof r.resolved_at==='string'&&Number.isFinite(Date.parse(r.resolved_at)))
 return r.status==='accepted'&&typeof r.changed==='boolean'&&r.result_sequence===r.expected_sequence+Number(r.changed)&&r.result_sequence>=1&&typeof r.resolved_at==='string'&&Number.isFinite(Date.parse(r.resolved_at))
}
function validItems(value: unknown): value is Item[] { return Array.isArray(value) && value.length <= 100 && new Set(value.map((r: Item | null) => r?.id)).size === value.length && value.every(r=>validItem(r)&&r.status==='pending') }
const key='newsrs-article-review-tracking-v1'
function same(a:Item,b:Item){return a.id===b.id&&a.article_id===b.article_id&&a.expected_revision_id===b.expected_revision_id&&a.expected_sequence===b.expected_sequence&&a.decision===b.decision&&a.policy_revision===b.policy_revision&&a.created_at===b.created_at}
function stored():{item:Item|null;invalid:boolean}{try{const raw=sessionStorage.getItem(key);if(raw===null)return {item:null,invalid:false};const x:unknown=JSON.parse(raw);return validItem(x)&&x.status==='pending'?{item:x,invalid:false}:{item:null,invalid:true}}catch{return {item:null,invalid:true}}}
function store(item:Item|null){return storeReview(key,item)}
function ReviewItem({item,policy,busy,current,resolve}:{item:Item;policy:Policy|null;busy:boolean;current:boolean;resolve:(item:Item,accept:boolean)=>void}) {
  const [detail,setDetail]=useState<ArticleDetail|null>(null)
  const [error,setError]=useState(false)
  useEffect(() => {
    const controller=new AbortController()
    void Promise.all([`/api/v1/articles?article_id=${item.article_id}`,`/api/v1/articles/${item.article_id}/history`].map(async path => (await apiRequest(path,{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(10000)])})).json())).then(([articles,history]:unknown[]) => {
      if (!Array.isArray(articles) || articles.length!==1 || !history || typeof history!=='object' || !('revisions' in history) || !('decisions' in history)) throw new Error()
      const a=articles[0], h=history as { revisions: {id:string;title:string;summary:string|null}[]; decisions:{sequence:number}[] }
      if (!a || a.id!==item.article_id || !Array.isArray(h.revisions) || !Array.isArray(h.decisions)) throw new Error()
      const version=h.revisions.find(x=>x.id===item.expected_revision_id)
      const last=h.decisions.at(-1)
      if (!version || typeof version.title!=='string' || !(version.summary===null || typeof version.summary==='string') || (last && (!Number.isSafeInteger(last.sequence) || last.sequence<1))) throw new Error()
      setDetail({title:version.title,summary:version.summary,current:a.current_revision_id===item.expected_revision_id,sequence:last?.sequence ?? 0})
    }).catch(() => {if (!controller.signal.aborted) setError(true)})
    return () => controller.abort()
  },[item.article_id,item.expected_revision_id])
  const stale=!!detail && (!detail.current || detail.sequence!==item.expected_sequence)
  return <li><strong>{labels[item.decision]}</strong>{detail && <><p><strong>{detail.title}</strong></p>{detail.summary && <p>{detail.summary}</p>}</>}{error && <p role="alert">Znění zprávy nelze načíst; před rozhodnutím obnovte stav.</p>}{!detail && !error && <p>Načítání znění zprávy…</p>}<p>Žádost: <code>{item.id}</code> · očekávaná verze rozhodnutí: {item.expected_sequence}</p>{(stale || policy?.mode!=='review' || policy?.revision!==item.policy_revision) && <p role="status">Zpráva, rozhodnutí nebo pravidlo se změnily; návrh nelze potvrdit.</p>}<button type="button" disabled={busy || !current || !detail || stale || policy?.mode!=='review' || policy?.revision!==item.policy_revision} onClick={()=>resolve(item,true)}>Provést návrh</button>{' '}<button type="button" disabled={busy || !current} onClick={()=>resolve(item,false)}>Zamítnout návrh</button></li>
}
export function AgentArticleReviewPanel() {
  const [initial]=useState(stored),[tracking,setTracking]=useState<Item|null>(initial.item),[invalid,setInvalid]=useState(initial.invalid),[saved,setSaved]=useState(!!initial.item)
  const [policy,setPolicy]=useState<Policy|null>(null), [mode,setMode]=useState<Policy['mode']>('direct')
  const [items,setItems]=useState<Item[]>([]), [busy,setBusy]=useState(false), [current,setCurrent]=useState(false)
  const [error,setError]=useState(''), [notice,setNotice]=useState('')
  const heading=useRef<HTMLHeadingElement>(null),restore=useRef(false)
  useEffect(()=>{if(!busy&&restore.current){restore.current=false;if(document.activeElement===document.body)heading.current?.focus()}},[busy])
  const load=useCallback(async()=>{
    setBusy(true);setCurrent(false);setError('');setItems([])
    try {
      const [p,r]:unknown[]=await Promise.all(['/api/v1/agent-article-reviews/settings','/api/v1/agent-article-reviews/requests?limit=100'].map(async url=>(await apiRequest(url,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()))
      if(!validPolicy(p)||!validItems(r)) throw new Error('Odpověď serveru není platná.')
      setPolicy(p);setMode(p.mode);setItems(r);setCurrent(true)
    } catch(e){setError(e instanceof Error?e.message:'Stav nelze načíst.')}
    finally{setBusy(false)}
  },[])
  useEffect(()=>{void load()},[load])
  async function save(){
    if(!policy||busy||!current||tracking||invalid)return
    setBusy(true);setCurrent(false);setError('');setNotice('')
    try{const p:unknown=await(await apiRequest('/api/v1/agent-article-reviews/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,expected_revision:policy.revision}),signal:AbortSignal.timeout(10000)})).json();if(!validPolicy(p)||p.mode!==mode||p.revision!==policy.revision+1)throw new Error('Odpověď serveru není platná.');setNotice('Pravidlo bylo uloženo.');await load()}
    catch(e){setError(`${e instanceof Error?e.message:'Nastavení nelze uložit.'} Výsledek ověřte obnovením stavu.`)}finally{setBusy(false)}
  }
  async function resolve(item:Item,accept:boolean){
    if(busy||!current||tracking||invalid)return
    if(!window.confirm(accept?`Provést návrh agenta: ${labels[item.decision].toLowerCase()}?`:'Zamítnout návrh bez změny rozhodnutí o zprávě?'))return
    restore.current=!!heading.current?.closest('section')?.contains(document.activeElement);if(!store(item)){setInvalid(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setSaved(true);setTracking(item);setBusy(true);setCurrent(false);setError('');setNotice('')
    try{const result:unknown=await(await apiRequest(`/api/v1/agent-article-reviews/requests/${item.id}/${accept?'accept':'reject'}`,{method:'POST',signal:AbortSignal.timeout(10000)})).json();if(!validItem(result)||!same(result,item)||result.status!==(accept?'accepted':'rejected'))throw Error('Výsledek rozhodnutí nelze ověřit.');if(!store(null))throw Error('Sledování nelze odstranit.');setTracking(null);setSaved(false);setNotice(`Žádost ${item.id}: ${accept?(result.changed?'návrh byl proveden':'rozhodnutí již odpovídalo návrhu'):'návrh byl zamítnut'}.`);await load()}
    catch(e){setError(`${e instanceof Error?e.message:'Žádost nelze vyřídit.'} Ověřte výsledek žádosti ${item.id}.`)}finally{setBusy(false)}
  }
  async function lookup(){if(!tracking||busy)return;restore.current=!!heading.current?.closest('section')?.contains(document.activeElement);setBusy(true);setError('');try{const result:unknown=await(await apiRequest(`/api/v1/agent-article-reviews/requests/${tracking.id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();if(!validItem(result)||!same(result,tracking))throw Error();if(result.status==='pending'){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}if(!store(null))throw Error();setTracking(null);setSaved(false);setNotice(`Žádost ${result.id}: ${result.status==='accepted'?(result.changed?'návrh byl proveden':'rozhodnutí již odpovídalo návrhu'):'návrh byl zamítnut'}.`);await load()}catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  return <section className="panel articles-panel" aria-labelledby="agent-article-heading"><div className="panel-heading"><h2 id="agent-article-heading" ref={heading} tabIndex={-1}>Agentní rozhodnutí o zprávách</h2><button type="button" disabled={busy} onClick={()=>void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Pravidlo platí pro agentní výběr, zamítnutí a odložení zprávy. Změna pravidla zneplatní čekající návrhy; lze je zamítnout a požádat agenta o nové.</p>
    {error&&<p role="alert" className="error-message">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {tracking&&<div><p>Výsledek žádosti <code>{tracking.id}</code> není ověřen. {saved?'Sledování zůstane po obnovení této karty.':'Sledování je dostupné jen v tomto okně.'} Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(store(null)){setTracking(null);setSaved(false)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
    {invalid&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(store(null))setInvalid(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policy&&<><label htmlFor="agent-article-policy">Rozhodnutí agenta o zprávách</label>{' '}<select id="agent-article-policy" disabled={busy||!current||!!tracking||invalid} value={mode} onChange={e=>setMode(e.target.value as Policy['mode'])}><option value="direct">Povolit přímo</option><option value="review">Vyžadovat moje potvrzení</option></select>{' '}<button type="button" disabled={busy||!current||!!tracking||invalid||mode===policy.mode} onClick={()=>void save()}>Uložit pravidlo</button></>}
    <h3>Čekající návrhy</h3>{current&&items.length===0&&<p>Žádné čekající návrhy.</p>}<ul className="article-list">{items.map(item=><ReviewItem key={item.id} item={item} policy={policy} busy={busy} current={current&&!tracking&&!invalid} resolve={(entry,accept)=>void resolve(entry,accept)}/>)}</ul>
  </div></section>
}
