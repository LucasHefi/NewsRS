import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'
import { storeReview } from './verifiedSessionTracking'

type Policy = { revision: number; mode: 'review' | 'direct' }
type Request = { id:string; candidate_id:string; job_id:string; revision:string; size_bytes:number; policy_revision:number; status:string; created_at:string; started_at:string|null; resolved_at:string|null }
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
const revision = (v: unknown) => Number.isSafeInteger(v) && Number(v) >= 0 && Number(v) <= 2147483647
const isPolicy = (v: unknown): v is Policy => { const p = v as Policy; return !!p && revision(p.revision) && (p.mode === 'review' || p.mode === 'direct') }
const isRequest = (v: unknown): v is Request => {
  const r=v as Request
  if (!r || typeof r.id!=='string' || !uuid.test(r.id) || typeof r.candidate_id!=='string' || !/^[a-f0-9]{64}$/.test(r.candidate_id) || typeof r.job_id!=='string' || !uuid.test(r.job_id) || typeof r.revision!=='string' || !/^[a-f0-9]{64}$/.test(r.revision) || !Number.isSafeInteger(r.size_bytes) || r.size_bytes<44 || r.size_bytes>512*1024**2 || !revision(r.policy_revision) || typeof r.created_at!=='string' || !Number.isFinite(Date.parse(r.created_at))) return false
  if (!['pending','removing','completed','uncertain','rejected'].includes(r.status)) return false
  if ((r.started_at!==null)!==['removing','completed','uncertain'].includes(r.status) || (r.resolved_at!==null)!==['completed','uncertain','rejected'].includes(r.status)) return false
  const start=r.started_at===null?null:Date.parse(r.started_at),end=r.resolved_at===null?null:Date.parse(r.resolved_at),created=Date.parse(r.created_at)
  return (start===null||Number.isFinite(start)&&start>=created)&&(end===null||Number.isFinite(end)&&end>=(start??created))
}
const key='newsrs-work-link-cleanup-review-v1'
function saved():{item:Request|null;invalid:boolean} { try { const raw=sessionStorage.getItem(key); if(raw===null)return {item:null,invalid:false};const item:unknown=JSON.parse(raw);return isRequest(item)&&item.status==='pending'?{item,invalid:false}:{item:null,invalid:true} } catch { return {item:null,invalid:true} } }
function same(a:Request,b:Request) { return a.id===b.id&&a.candidate_id===b.candidate_id&&a.job_id===b.job_id&&a.revision===b.revision&&a.size_bytes===b.size_bytes&&a.policy_revision===b.policy_revision&&a.created_at===b.created_at }

export function AgentWorkLinkCleanupPanel() {
  const [initial]=useState(saved),[tracking,setTracking]=useState<Request|null>(initial.item),[invalid,setInvalid]=useState(initial.invalid)
  const [policy, setPolicy] = useState<Policy | null>(null), [mode, setMode] = useState<Policy['mode']>('review'), [items, setItems] = useState<Request[]>([])
  const [busy, setBusy] = useState(false), [current, setCurrent] = useState(false), [error, setError] = useState(''), [notice, setNotice] = useState('')
  const [confirmation, setConfirmation] = useState<{id: string; accept: boolean} | null>(null)
  const cancel = useRef<HTMLButtonElement>(null), heading = useRef<HTMLHeadingElement>(null), returnFocus = useRef<string | null>(null), completed = useRef(false)
  useEffect(() => { if (confirmation) cancel.current?.focus(); else if (returnFocus.current) { document.getElementById(`work-link-cleanup-action-${returnFocus.current}`)?.focus(); returnFocus.current = null } }, [confirmation])
  useEffect(() => { if (!busy && completed.current) { completed.current = false; heading.current?.focus() } }, [busy])
  const load = useCallback(async () => {
    setBusy(true); setCurrent(false); setError('')
    try {
      const [p, list]: unknown[] = await Promise.all(['/api/v1/agent-work-link-cleanup/settings', '/api/v1/agent-work-link-cleanup/requests?limit=100'].map(async url => (await apiRequest(url, { cache: 'no-store', signal: AbortSignal.timeout(10000) })).json()))
      if (!isPolicy(p) || !Array.isArray(list) || list.length > 100 || !list.every(x=>isRequest(x)&&x.status==='pending')) throw new Error('Odpověď serveru není platná.')
      setPolicy(p); setMode(p.mode); setItems(list); setCurrent(true)
    } catch (e) { setError(e instanceof Error ? e.message : 'Stav žádostí nelze načíst.') } finally { setBusy(false) }
  }, [])
  useEffect(() => { void load() }, [load])
  async function save() {
    if (!policy || busy || !current || tracking || invalid) return
    setBusy(true); setCurrent(false); setError(''); setNotice('')
    try {
      const result: unknown = await (await apiRequest('/api/v1/agent-work-link-cleanup/settings', { method: 'PUT', headers: {'Content-Type':'application/json'}, body: JSON.stringify({mode, expected_revision: policy.revision}), signal: AbortSignal.timeout(10000) })).json()
      if (!isPolicy(result) || result.mode !== mode) throw new Error('Výsledek nastavení nelze ověřit.')
      setNotice('Nastavení uloženo.'); await load()
    } catch (e) { setError(`${e instanceof Error ? e.message : 'Nastavení nelze uložit.'} Obnovte stav.`) } finally { setBusy(false) }
  }
  async function resolve(item: Request, accept: boolean) {
    if (busy || !current || tracking || invalid || confirmation?.id !== item.id || confirmation.accept !== accept) return
    if (!storeReview(key,item)) {setInvalid(true);setError('Sledování nelze uložit; rozhodnutí nebylo odesláno.');return}
    setTracking(item)
    setBusy(true); setCurrent(false); setError(''); setNotice('')
    try {
      const result: unknown = await (await apiRequest(`/api/v1/agent-work-link-cleanup/requests/${item.id}/${accept ? 'accept' : 'reject'}`, {method:'POST', signal:AbortSignal.timeout(10000)})).json()
      const r = result as Request
      if (!isRequest(r) || !same(r,item) || (!accept && r.status !== 'rejected') || (accept && !['completed','removing','uncertain'].includes(r.status))) throw new Error('Výsledek žádosti nelze ověřit.')
      if (r.status==='removing' || !storeReview(key,null)) throw new Error('Výsledek nebo ukončení sledování nelze ověřit.')
      setTracking(null);completed.current = true; setConfirmation(null)
      setNotice(!accept ? 'Návrh byl zamítnut.' : r.status !== 'completed' ? `Výsledek odstranění není jistý. Žádost: ${item.id}.` : 'Pracovní odkaz byl odstraněn.')
      await load()
    } catch (e) { setError(`${e instanceof Error ? e.message : 'Žádost nelze vyřídit.'} Ověřte výsledek podle UUID: ${item.id}.`) } finally { setBusy(false) }
  }
  async function lookup() {
    if(!tracking||busy)return
    setBusy(true);setError('')
    try {
      const r:unknown=await(await apiRequest(`/api/v1/agent-work-link-cleanup/requests/${tracking.id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
      const item=r as Request
      if(!isRequest(item)||!same(item,tracking))throw Error()
      if(item.status==='pending'||item.status==='removing'){setNotice('Žádost dosud není dokončena; sledování pokračuje.');return}
      if(!storeReview(key,null))throw Error()
      setTracking(null);setConfirmation(null);setNotice(item.status==='completed'?'Pracovní odkaz byl odstraněn.':item.status==='rejected'?'Návrh byl zamítnut.':'Výsledek je nejistý; ověřte složku.');await load()
    } catch {setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')} finally {setBusy(false)}
  }
  return <section className="panel articles-panel" aria-labelledby="agent-work-link-cleanup"><div className="panel-heading"><h2 ref={heading} tabIndex={-1} id="agent-work-link-cleanup">Agentní úklid pracovních odkazů skladeb</h2><button type="button" disabled={busy} onClick={() => void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Hotová skladba zůstane zachována. Při potvrzení se znovu ověří oba odkazy a metadata; revize není kontrolní součet obsahu.</p>
    {error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}
    {tracking && <p>Výsledek žádosti <code>{tracking.id}</code> není ověřen. <button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Ukončit sledování?')&&storeReview(key,null))setTracking(null)}}>Ukončit sledování</button></p>}
    {invalid && <p role="alert">Uložené sledování nelze přečíst. <button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Odstranit záznam?')&&storeReview(key,null))setInvalid(false)}}>Odstranit nečitelný záznam</button></p>}
    {policy && <><label htmlFor="agent-work-link-cleanup-policy">Úklid navržený agentem</label>{' '}<select id="agent-work-link-cleanup-policy" value={mode} disabled={busy || !current || !!tracking || invalid} onChange={e => setMode(e.target.value as Policy['mode'])}><option value="review">Vyžadovat moje potvrzení</option><option value="direct">Povolit přímo</option></select>{' '}<button type="button" disabled={busy || !current || !!tracking || invalid || mode === policy.mode} onClick={() => void save()}>Uložit pravidlo</button></>}
    <h3>Čekající návrhy</h3>{current && !items.length && <p>Žádné čekající návrhy.</p>}<ul className="article-list">{items.map(item => { const valid=policy?.revision===item.policy_revision && policy.mode==='review'; return <li key={item.id}><p>Žádost: <code>{item.id}</code></p><p>Úloha: {item.job_id} · Odkaz: {item.candidate_id} · {item.size_bytes} bajtů</p><p>Revize: <code>{item.revision}</code></p>{!valid && <p role="status">Pravidlo se změnilo; návrh nelze potvrdit.</p>}
      {confirmation?.id===item.id ? <div className="delete-confirm" role="group" aria-label={confirmation.accept?'Potvrzení odstranění pracovního odkazu':'Potvrzení zamítnutí návrhu'}><p>{confirmation.accept?'Opravdu odstranit tento pracovní odkaz?':'Zamítnout návrh bez odstranění odkazu?'}</p><div className="feed-actions"><button ref={cancel} type="button" disabled={busy || !!tracking || invalid} onClick={() => {returnFocus.current=item.id;setConfirmation(null)}}>Zpět k návrhu</button><button type="button" disabled={busy || !current || !!tracking || invalid || (confirmation.accept && !valid)} onClick={() => void resolve(item,confirmation.accept)}>{confirmation.accept?'Potvrdit odstranění':'Potvrdit zamítnutí'}</button></div></div> : <><button id={`work-link-cleanup-action-${item.id}`} type="button" disabled={busy || !current || !!tracking || invalid || !valid} onClick={() => setConfirmation({id:item.id,accept:true})}>Odstranit pracovní odkaz</button>{' '}<button type="button" disabled={busy || !current || !!tracking || invalid} onClick={() => setConfirmation({id:item.id,accept:false})}>Zamítnout návrh</button></>}
    </li> })}</ul></div></section>
}
