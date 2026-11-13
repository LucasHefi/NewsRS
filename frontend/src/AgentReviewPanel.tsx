import { storeReview } from './verifiedSessionTracking'
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Policy = { revision: number; track_decisions: 'direct' | 'review' }
type Review = { id: string; artifact_id: string; decision: 'approved' | 'rejected' | 'draft'; expected_sequence: number; expected_sha256: string; policy_revision: number; status: 'pending'|'accepted'|'rejected'; result_sequence:number|null;playlist_result:'not_applicable'|'disabled'|'already_approved'|'already_present'|'full'|'added'|null;created_at:string;resolved_at:string|null }
const labels = { approved: 'Schválit skladbu', rejected: 'Zamítnout skladbu', draft: 'Vrátit skladbu do rozpracovaných' }
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
function validPolicy(value: unknown): value is Policy {
  if (!value || typeof value !== 'object') return false
  const p = value as Policy
  return Number.isSafeInteger(p.revision) && p.revision >= 0 && (p.track_decisions === 'direct' || p.track_decisions === 'review')
}
function validReview(value:unknown):value is Review {if(!value||typeof value!=='object'||Array.isArray(value))return false;const r=value as Review
 if(typeof r.id!=='string'||!uuid.test(r.id)||typeof r.artifact_id!=='string'||!uuid.test(r.artifact_id)||!Object.hasOwn(labels,r.decision)||!Number.isSafeInteger(r.expected_sequence)||r.expected_sequence<0||r.expected_sequence>1000000||typeof r.expected_sha256!=='string'||!/^[a-f0-9]{64}$/.test(r.expected_sha256)||!Number.isSafeInteger(r.policy_revision)||r.policy_revision<1||r.policy_revision>2147483647||typeof r.created_at!=='string'||!Number.isFinite(Date.parse(r.created_at)))return false
 if(r.status==='pending'||r.status==='rejected')return r.result_sequence===null&&r.playlist_result===null&&(r.status==='pending'?r.resolved_at===null:typeof r.resolved_at==='string'&&Number.isFinite(Date.parse(r.resolved_at)))
 return r.status==='accepted'&&r.result_sequence===r.expected_sequence+1&&typeof r.resolved_at==='string'&&Number.isFinite(Date.parse(r.resolved_at))&&['not_applicable','disabled','already_approved','already_present','full','added'].includes(r.playlist_result??'')&&((r.decision==='approved')!==(r.playlist_result==='not_applicable'))
}
function validReviews(value:unknown):value is Review[]{return Array.isArray(value)&&value.length<=100&&new Set(value.map((r:Review|null)=>r?.id)).size===value.length&&value.every(r=>validReview(r)&&r.status==='pending')}
const key='newsrs-track-review-tracking-v1'
function same(a:Review,b:Review){return a.id===b.id&&a.artifact_id===b.artifact_id&&a.decision===b.decision&&a.expected_sequence===b.expected_sequence&&a.expected_sha256===b.expected_sha256&&a.policy_revision===b.policy_revision&&a.created_at===b.created_at}
function stored():{item:Review|null;invalid:boolean}{try{const raw=sessionStorage.getItem(key);if(raw===null)return {item:null,invalid:false};const x:unknown=JSON.parse(raw);return validReview(x)&&x.status==='pending'?{item:x,invalid:false}:{item:null,invalid:true}}catch{return {item:null,invalid:true}}}
function store(item:Review|null){return storeReview(key,item)}
function describe(item:Review){if(item.status==='rejected')return 'Návrh byl zamítnut bez změny skladby.';const playlist={not_applicable:'Playlist se tímto rozhodnutím neměnil.',disabled:'Automatické přidávání do playlistu je vypnuté.',already_approved:'Skladba již byla schválena.',already_present:'Skladba již v playlistu je.',full:'Playlist je plný; skladba nebyla přidána.',added:'Skladba byla přidána do playlistu.'};return `Návrh byl proveden. ${item.playlist_result?playlist[item.playlist_result]:''}`}

function ReviewTrack({ review, onReady }: { review: Review; onReady:(ready:boolean)=>void }) {
  const id=review.artifact_id
  const [track, setTrack] = useState<{ title: string; source_title: string; article_title: string; file_present:boolean; source_current: boolean; lyric_current: boolean; decision_sequence: number } | null>(null)
  const [error, setError] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    void apiRequest(`/api/v1/tracks?artifact_id=${id}`, { cache: 'no-store', signal: AbortSignal.any([controller.signal,AbortSignal.timeout(10000)]) }).then(response => response.json()).then((rows: unknown) => {
      if (!Array.isArray(rows) || rows.length !== 1) throw new Error()
      const item = rows[0]
      if (!item || item.id !== id || typeof item.title !== 'string' || typeof item.source_title !== 'string' || typeof item.article_title !== 'string' || typeof item.file_present!=='boolean' || typeof item.source_current !== 'boolean' || typeof item.lyric_current !== 'boolean' || !Number.isSafeInteger(item.decision_sequence)) throw new Error()
      setTrack(item);onReady(item.decision_sequence===review.expected_sequence&&(review.decision!=='approved'||(item.file_present&&item.source_current&&item.lyric_current)))
    }).catch(() => { if (!controller.signal.aborted){setError(true);onReady(false)} })
    return () => controller.abort()
  }, [id,review.expected_sequence,review.decision,onReady])
  if (error) return <p role="alert">Podrobnosti skladby se nepodařilo načíst; před potvrzením ověřte skladbu v knihovně.</p>
  if (!track) return <p>Načítání podrobností skladby…</p>
  return <><p><strong>{track.title}</strong> · {track.source_title} · {track.article_title} · aktuální verze rozhodnutí: {track.decision_sequence} · soubor {track.file_present?'při kontrole nalezen':'při kontrole nenalezen'} · zdroj {track.source_current ? 'aktuální' : 'neaktuální'} · text {track.lyric_current ? 'aktuální' : 'neaktuální'}</p>{(track.decision_sequence!==review.expected_sequence||(review.decision==='approved'&&(!track.file_present||!track.source_current||!track.lyric_current)))&&<p role="status">Rozhodnutí, soubor, zdroj nebo text nejsou v očekávaném stavu; návrh nelze potvrdit.</p>}</>
}

function ReviewCard({review,policy,busy,current,resolve}:{review:Review;policy:Policy|null;busy:boolean;current:boolean;resolve:(review:Review,accept:boolean)=>void}){
  const [ready,setReady]=useState(false)
  return <li><strong>{labels[review.decision]}</strong><ReviewTrack review={review} onReady={setReady}/><p>Skladba: <code>{review.artifact_id}</code> · verze rozhodnutí: {review.expected_sequence}</p><p>Žádost: <code>{review.id}</code> {policy && review.policy_revision !== policy.revision && <strong>— pravidlo se změnilo, návrh již nelze potvrdit</strong>}</p><audio controls preload="none" aria-label={`Poslechnout skladbu ${review.artifact_id}`} src={`/api/v1/tracks/${review.artifact_id}/audio`} /><p><button type="button" disabled={busy || !current || !ready || policy?.track_decisions !== 'review' || review.policy_revision !== policy.revision} onClick={() => resolve(review,true)}>Provést návrh</button>{' '}<button type="button" disabled={busy || !current} onClick={() => resolve(review,false)}>Zamítnout návrh</button></p></li>
}

export function AgentReviewPanel() {
  const [initial]=useState(stored),[tracking,setTracking]=useState<Review|null>(initial.item),[invalid,setInvalid]=useState(initial.invalid),[saved,setSaved]=useState(!!initial.item)
  const [policy, setPolicy] = useState<Policy | null>(null)
  const [mode, setMode] = useState<Policy['track_decisions']>('direct')
  const [reviews, setReviews] = useState<Review[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [current, setCurrent] = useState(false)
  const [loadRevision,setLoadRevision]=useState(0)
  const heading=useRef<HTMLHeadingElement>(null),restore=useRef(false)
  useEffect(()=>{if(!busy&&restore.current){restore.current=false;if(document.activeElement===document.body)heading.current?.focus()}},[busy])
  const load = useCallback(async () => {
    setBusy(true); setError(''); setCurrent(false)
    try {
      const [p, r]: unknown[] = await Promise.all(['/api/v1/agent-reviews/settings', '/api/v1/agent-reviews/requests?limit=100'].map(async url => (await apiRequest(url, { cache: 'no-store', signal: AbortSignal.timeout(10000) })).json()))
      if (!validPolicy(p) || !validReviews(r)) throw new Error('Odpověď serveru není platná.')
      setPolicy(p); setMode(p.track_decisions); setReviews(r); setLoadRevision(n=>n+1);setCurrent(true)
    } catch (e) { setError(e instanceof Error ? e.message : 'Stav nelze načíst.') }
    finally { setBusy(false) }
  }, [])
  useEffect(() => { void load() }, [load])
  async function save() {
    if (!policy || busy || !current || tracking || invalid) return
    setBusy(true); setError(''); setNotice(''); setCurrent(false)
    try {
      const p: unknown = await (await apiRequest('/api/v1/agent-reviews/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ expected_revision: policy.revision, track_decisions: mode }), signal: AbortSignal.timeout(10000) })).json()
      if (!validPolicy(p)||p.track_decisions!==mode||p.revision!==policy.revision+1) throw new Error('Odpověď serveru není platná.')
      setNotice('Nastavení bylo uloženo.'); await load()
    } catch (e) { setError(`${e instanceof Error ? e.message : 'Nastavení nelze uložit.'} Výsledek ověřte obnovením stavu.`) }
    finally { setBusy(false) }
  }
  async function resolve(review: Review, accept: boolean) {
    if (busy || !current || tracking || invalid) return
    const action = labels[review.decision]
    if (!window.confirm(accept ? `Provést návrh agenta: ${action.toLowerCase()}? Schválená skladba se může automaticky přidat do playlistu a dostat do vysílání.` : 'Zamítnout tento návrh agenta bez změny skladby?')) return
    restore.current=!!heading.current?.closest('section')?.contains(document.activeElement);if(!store(review)){setInvalid(true);setError('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return}setSaved(true);setTracking(review);setBusy(true); setError(''); setNotice(''); setCurrent(false)
    try {
      const result:unknown=await(await apiRequest(`/api/v1/agent-reviews/requests/${review.id}/${accept ? 'accept' : 'reject'}`, { method: 'POST', signal: AbortSignal.timeout(10000) })).json()
      if(!validReview(result)||!same(result,review)||result.status!==(accept?'accepted':'rejected'))throw Error('Výsledek rozhodnutí nelze ověřit.')
      if(!store(null))throw Error('Sledování nelze odstranit.');setTracking(null);setSaved(false);setNotice(describe(result));await load()
    } catch (e) { setError(`${e instanceof Error ? e.message : 'Žádost nelze vyřídit.'} Ověřte výsledek žádosti ${review.id}.`) }
    finally { setBusy(false) }
  }
  async function lookup(){if(!tracking||busy)return;restore.current=!!heading.current?.closest('section')?.contains(document.activeElement);setBusy(true);setError('');try{const result:unknown=await(await apiRequest(`/api/v1/agent-reviews/requests/${tracking.id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();if(!validReview(result)||!same(result,tracking))throw Error();if(result.status==='pending'){setNotice('Žádost stále čeká; původní rozhodnutí může ještě doběhnout. Sledování pokračuje.');return}if(!store(null))throw Error();setTracking(null);setSaved(false);setNotice(describe(result));await load()}catch{setError('Výsledek žádosti nelze ověřit; sledování pokračuje.')}finally{setBusy(false)}}
  return <section className="panel articles-panel" aria-labelledby="agent-review-heading"><div className="panel-heading"><h2 id="agent-review-heading" ref={heading} tabIndex={-1}>Potvrzování agentních rozhodnutí</h2><button type="button" disabled={busy} onClick={() => void load()}>Obnovit stav</button></div><div className="article-content">
    <p>Toto nastavení platí pro agentní rozhodnutí o skladbách. Ostatní agentní operace, včetně ovládání OBS, se řídí vlastními oprávněními.</p>
    {error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}
    {tracking&&<div><p>Výsledek žádosti <code>{tracking.id}</code> není ověřen. {saved?'Sledování zůstane po obnovení této karty.':'Sledování je dostupné jen v tomto okně.'} Další rozhodnutí jsou pozastavena.</p><button type="button" disabled={busy} onClick={()=>void lookup()}>Ověřit výsledek žádosti</button>{' '}<button type="button" disabled={busy} onClick={()=>{if(window.confirm('Rozhodnutí mohlo proběhnout. Opravdu ukončit jeho sledování?')){if(store(null)){setTracking(null);setSaved(false)}else setError('Sledování nelze odstranit.')}}}>Ukončit sledování</button></div>}
    {invalid&&<div role="alert"><p>Uložené sledování nelze přečíst; dřívější rozhodnutí může mít neznámý výsledek.</p><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Dřívější rozhodnutí mohlo proběhnout. Opravdu odstranit nečitelný záznam?')){if(store(null))setInvalid(false);else setError('Záznam nelze odstranit.')}}}>Odstranit nečitelný záznam</button></div>}
    {policy && <><label htmlFor="agent-track-policy">Rozhodnutí agenta o skladbách</label>{' '}<select id="agent-track-policy" value={mode} disabled={busy || !current || !!tracking || invalid} onChange={e => setMode(e.target.value as Policy['track_decisions'])}><option value="direct">Povolit přímo</option><option value="review">Vyžadovat moje potvrzení</option></select>{' '}<button type="button" disabled={busy || !current || !!tracking || invalid || mode === policy.track_decisions} onClick={() => void save()}>Uložit pravidlo</button><p>Změna pravidla zneplatní čekající návrhy; ty lze zamítnout a požádat agenta o nové.</p></>}
    <h3>Čekající návrhy</h3>{current && !reviews.length && <p>Žádné čekající návrhy.</p>}
    <ul className="article-list">{reviews.map(review=><ReviewCard key={`${review.id}-${loadRevision}`} review={review} policy={policy} busy={busy} current={current&&!tracking&&!invalid} resolve={(item,accept)=>void resolve(item,accept)}/>)}</ul>
  </div></section>
}
