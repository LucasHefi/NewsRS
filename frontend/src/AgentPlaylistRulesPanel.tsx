import { storeReview } from './verifiedSessionTracking'
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Policy = { revision: number; mode: 'direct' | 'review' }
type Rules = { revision: number; repeat: boolean; skip_invalid: boolean; auto_add_approved: boolean }
type Item = Omit<Rules,'revision'> & { id: string; expected_revision: number; policy_revision: number; status: 'pending'|'accepted'|'rejected'; result_revision:number|null; created_at:string; resolved_at:string|null }
const idPattern = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/
function isPolicy(v: unknown): v is Policy { const x = v as Policy; return !!x && Number.isSafeInteger(x.revision) && x.revision >= 0 && (x.mode === 'direct' || x.mode === 'review') }
function isRules(v: unknown): v is Rules { const x = v as Rules; return !!x && Number.isSafeInteger(x.revision) && x.revision >= 0 && typeof x.repeat === 'boolean' && typeof x.skip_invalid === 'boolean' && typeof x.auto_add_approved === 'boolean' }
function isItem(v:unknown):v is Item {if(!v||typeof v!=='object'||Array.isArray(v))return false;const x=v as Item
 if(typeof x.id!=='string'||!idPattern.test(x.id)||!Number.isSafeInteger(x.expected_revision)||x.expected_revision<0||x.expected_revision>=2147483647||!Number.isSafeInteger(x.policy_revision)||x.policy_revision<0||x.policy_revision>2147483647||typeof x.repeat!=='boolean'||typeof x.skip_invalid!=='boolean'||typeof x.auto_add_approved!=='boolean'||typeof x.created_at!=='string'||!Number.isFinite(Date.parse(x.created_at)))return false
 if(x.status==='pending'||x.status==='rejected')return x.result_revision===null&&(x.status==='pending'?x.resolved_at===null:typeof x.resolved_at==='string'&&Number.isFinite(Date.parse(x.resolved_at)))
 return x.status==='accepted'&&x.result_revision===x.expected_revision+1&&typeof x.resolved_at==='string'&&Number.isFinite(Date.parse(x.resolved_at))
}
function isItems(v: unknown): v is Item[] { return Array.isArray(v) && v.length <= 100 && new Set(v.map((x:Item|null)=>x?.id)).size===v.length && v.every(x=>isItem(x)&&x.status==='pending') }
const key='newsrs-playlist-rules-review-v1'
function same(a:Item,b:Item){return a.id===b.id&&a.expected_revision===b.expected_revision&&a.policy_revision===b.policy_revision&&a.repeat===b.repeat&&a.skip_invalid===b.skip_invalid&&a.auto_add_approved===b.auto_add_approved&&a.created_at===b.created_at}
function stored():{item:Item|null;invalid:boolean}{try{const raw=sessionStorage.getItem(key);if(raw===null)return {item:null,invalid:false};const x:unknown=JSON.parse(raw);return isItem(x)&&x.status==='pending'?{item:x,invalid:false}:{item:null,invalid:true}}catch{return {item:null,invalid:true}}}
function store(item:Item|null){return storeReview(key,item)}
const yesNo = (value: boolean) => value ? 'zapnuto' : 'vypnuto'
function RuleDetails({ value }: { value: Pick<Rules, 'repeat' | 'skip_invalid' | 'auto_add_approved'> }) {
  return <ul><li>Opakování: {yesNo(value.repeat)}</li><li>Přeskakování neplatných položek: {yesNo(value.skip_invalid)}</li><li>Automatické přidávání schválených skladeb: {yesNo(value.auto_add_approved)}</li></ul>
}
export function AgentPlaylistRulesPanel() {
  const [initial]=useState(stored),[tracking,setTracking]=useState<Item|null>(initial.item),[invalid,setInvalid]=useState(initial.invalid),[saved,setSaved]=useState(!!initial.item)
  const [policy, setPolicy] = useState<Policy | null>(null)
  const [rules, setRules] = useState<Rules | null>(null)
  const [mode, setMode] = useState<Policy['mode']>('review')
  const [items, setItems] = useState<Item[]>([])
  const [busy, setBusy] = useState(false)
  const [current, setCurrent] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const heading=useRef<HTMLHeadingElement>(null),restore=useRef(false)
  useEffect(()=>{if(!busy&&restore.current){restore.current=false;if(document.activeElement===document.body)heading.current?.focus()}},[busy])
  const load = useCallback(async () => {
    setBusy(true); setCurrent(false); setError('')
    try {
      const [p, r, pending]: unknown[] = await Promise.all(['/api/v1/agent-playlist-rules/settings','/api/v1/playlist/rules','/api/v1/agent-playlist-rules/requests?limit=100'].map(async url => (await apiRequest(url, { cache:'no-store', signal:AbortSignal.timeout(10000) })).json()))
      if (!isPolicy(p) || !isRules(r) || !isItems(pending)) throw new Error('Odpověď serveru není platná.')
      setPolicy(p); setMode(p.mode); setRules(r); setItems(pending); setCurrent(true)
    } catch (e) { setError(e instanceof Error ? e.message : 'Stav nelze načíst.') }
    finally { setBusy(false) }
  }, [])
  useEffect(() => { void load() }, [load])
  async function save() {
    if (!policy || busy || !current || tracking || invalid) return
    setBusy(true); setCurrent(false); setError(''); setNotice('')
    try {
      const value: unknown = await (await apiRequest('/api/v1/agent-playlist-rules/settings', { method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({mode, expected_revision:policy.revision}), signal:AbortSignal.timeout(10000) })).json()
      if (!isPolicy(value) || value.mode!==mode || value.revision!==policy.revision+1) throw new Error('Odpověď serveru není platná.')
      setNotice('Pravidlo pro agenta bylo uloženo.'); await load()
    } catch (e) { setError(`${e instanceof Error ? e.message : 'Nastavení nelze uložit.'} Výsledek ověřte obnovením stavu.`) }
    finally { setBusy(false) }
  }
  async function resolve(item: Item, accept: boolean) {
    if (busy || !current || tracking || invalid) return
    if (!window.confirm(accept ? 'Provést navrženou změnu pravidel playlistu? Může změnit pokračování přehrávání a automatické zařazování schválených skladeb.' : 'Zamítnout návrh bez změny pravidel playlistu?')) return
    restore.current=!!heading.current?.closest('section')?.contains(document.activeElement);if(!store(item)){setInvalid(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setSaved(true);setTracking(item);setBusy(true); setCurrent(false); setError(''); setNotice('')
    try {
      const result:unknown=await(await apiRequest(`/api/v1/agent-playlist-rules/requests/${item.id}/${accept ? 'accept' : 'reject'}`, {method:'POST', signal:AbortSignal.timeout(10000)})).json()
      if(!isItem(result)||!same(result,item)||result.status!==(accept?'accepted':'rejected'))throw Error('Výsledek rozhodnutí nelze ověřit.')
      if(!store(null))throw Error('Sledování nelze odstranit.');setTracking(null);setSaved(false);setNotice(`Žádost ${item.id} byla ${accept ? 'provedena' : 'zamítnuta'}.`); await load()
    } catch (e) { setError(`${e instanceof Error ? e.message : 'Žádost nelze vyřídit.'} Ověřte výsledek žádosti ${item.id}.`) }
    finally { setBusy(false) }
  }
  async function lookup(){if(!tracking||busy)return;restore.current=!!heading.current?.closest('section')?.contains(document.activeElement);setBusy(true);setError('');try{const result:unknown=await(await apiRequest(`/api/v1/agent-playlist-rules/requests/${tracking.id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();if(!isItem(result)||!same(result,tracking))throw Error();if(result.status==='pending'){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}if(!store(null))throw Error();setTracking(null);setSaved(false);setNotice(`Žádost ${result.id}: ${result.status==='accepted'?'návrh byl proveden':'návrh byl zamítnut'}.`);await load()}catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  return <section className="panel articles-panel" aria-labelledby="agent-playlist-heading"><div className="panel-heading"><h2 id="agent-playlist-heading" ref={heading} tabIndex={-1}>Agentní změny pravidel playlistu</h2><button type="button" disabled={busy} onClick={() => void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Pravidla mohou ovlivnit pokračující přehrávání i automatické přidávání schválených skladeb. Změna režimu zneplatní čekající návrhy; lze je zamítnout a požádat agenta o nové.</p>
    {error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}
    {tracking&&<div><p>Výsledek žádosti <code>{tracking.id}</code> není ověřen. {saved?'Sledování zůstane po obnovení této karty.':'Sledování je dostupné jen v tomto okně.'} Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(store(null)){setTracking(null);setSaved(false)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
    {invalid&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(store(null))setInvalid(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policy && <><label htmlFor="agent-playlist-policy">Změny pravidel navržené agentem</label>{' '}<select id="agent-playlist-policy" value={mode} disabled={busy || !current || !!tracking || invalid} onChange={e => setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat moje potvrzení</option><option value="direct">Povolit přímo</option></select>{' '}<button type="button" disabled={busy || !current || !!tracking || invalid || mode === policy.mode} onClick={() => void save()}>Uložit pravidlo</button></>}
    {rules && <><h3>Aktuální pravidla · verze {rules.revision}</h3><RuleDetails value={rules} /></>}
    <h3>Čekající návrhy</h3>{current && items.length === 0 && <p>Žádné čekající návrhy.</p>}
    <ul className="article-list">{items.map(item => <li key={item.id}><p>Žádost: <code>{item.id}</code> · očekávaná verze pravidel: {item.expected_revision}</p><RuleDetails value={item} />{(rules?.revision !== item.expected_revision || policy?.revision !== item.policy_revision || policy?.mode !== 'review') && <p role="status">Pravidla nebo režim se změnily; návrh nelze potvrdit.</p>}<button type="button" disabled={busy || !current || !!tracking || invalid || rules?.revision !== item.expected_revision || policy?.revision !== item.policy_revision || policy?.mode !== 'review'} onClick={() => void resolve(item,true)}>Provést návrh</button>{' '}<button type="button" disabled={busy || !current || !!tracking || invalid} onClick={() => void resolve(item,false)}>Zamítnout návrh</button></li>)}</ul>
  </div></section>
}
