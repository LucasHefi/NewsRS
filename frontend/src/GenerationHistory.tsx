import { failures } from './textGenerationFailures'
import { useEffect, useState } from 'react'
import { apiRequest } from './api'
import { SetImportOrigin } from './SetImportOrigin'

type Item = { id:string; status:'running'|'uncertain'|'completed'|'failed'|'interrupted'; provider:'local'|'openai'|'anthropic'|'plugin'; prompt_name:string; article_title:string; model_requested:string; document_id:string|null; created_at:string; failure_code:string|null }
type Input = { system_instruction:string; source_message:string; output_limit:number; timeout_seconds:number; creation_set_revision_id:string|null }
const labels: Record<Item['status'],string> = {running:'Zpracovává se',uncertain:'Výsledek není známý',completed:'Dokončeno',failed:'Neúspěšné',interrupted:'Přerušeno'}
const providers: Record<Item['provider'],string> = {local:'místní služba',openai:'OpenAI',anthropic:'Anthropic',plugin:'plugin'}

function HistoryInput({ id }: { id:string }) {
  const [open,setOpen]=useState(false); const [input,setInput]=useState<Input|null>(null); const [error,setError]=useState('')
  useEffect(()=>{
    if(!open)return
    const controller=new AbortController();setInput(null);setError('')
    apiRequest(`/api/v1/lyric-generations/${encodeURIComponent(id)}/input`,{signal:controller.signal,cache:'no-store'})
      .then(response=>response.json()).then((value:unknown)=>{
        if(!value || typeof value!=='object')throw new Error('Zadání nelze ověřit.')
        const item=value as Record<string,unknown>
        if(item.generation_id!==id||typeof item.system_instruction!=='string'||typeof item.source_message!=='string'||(item.creation_set_revision_id!==null&&typeof item.creation_set_revision_id!=='string')||!Number.isInteger(item.output_limit)||!Number.isInteger(item.timeout_seconds))throw new Error('Zadání nelze ověřit.')
        if(!controller.signal.aborted)setInput(item as Input)
      }).catch(reason=>{if(!controller.signal.aborted)setError(reason instanceof Error?reason.message:'Zadání nelze načíst.')})
    return ()=>controller.abort()
  },[id,open])
  return <div><button type="button" className="subtle-button enabled-button" aria-expanded={open} onClick={()=>setOpen(!open)}>{open?'Skrýt zadání požadavku':'Zobrazit zadání požadavku'}</button>
    {open&&(error?<p role="alert" className="error-message">{error}</p>:!input?<p role="status">Načítání zadání…</p>:<div><p>Uložený připravený vstup. U přerušeného požadavku nelze z tohoto záznamu určit, zda jej služba zpracovala nebo zpoplatnila.</p>{input.creation_set_revision_id && <><p>Výchozí verze sady: {input.creation_set_revision_id}. Hodnoty mohly být pro tento požadavek upraveny.</p><SetImportOrigin key={input.creation_set_revision_id} revisionId={input.creation_set_revision_id} /></>}<h4>Pokyny</h4><pre className="prompt-instruction">{input.system_instruction}</pre><h4>Podklady a styl</h4><pre className="prompt-instruction">{input.source_message}</pre><p>Limit výstupu: {input.output_limit} tokenů · časový limit: {input.timeout_seconds} s.</p></div>)}
  </div>
}

export function GenerationHistory({ refreshVersion }: { refreshVersion:string }) {
  const [open,setOpen]=useState(false);const [page,setPage]=useState(0);const [reload,setReload]=useState(0)
  const [items,setItems]=useState<Item[]|null>(null);const [error,setError]=useState('')
  useEffect(()=>{
    if(!open)return
    const controller=new AbortController();setItems(null);setError('')
    apiRequest(`/api/v1/lyric-generations?limit=21&offset=${page*20}`,{signal:controller.signal,cache:'no-store'})
      .then(response=>response.json()).then((value:unknown)=>{
        if(!Array.isArray(value)||!value.every(item=>item&&typeof item.id==='string'&&typeof item.article_title==='string'&&typeof item.prompt_name==='string'&&typeof item.model_requested==='string'&&typeof item.created_at==='string'&&Object.hasOwn(labels,item.status)&&Object.hasOwn(providers,item.provider)))throw new Error('Historii nelze ověřit.')
        if(!controller.signal.aborted)setItems(value as Item[])
      }).catch(reason=>{if(!controller.signal.aborted)setError(reason instanceof Error?reason.message:'Historii nelze načíst.')})
    return ()=>controller.abort()
  },[open,page,reload,refreshVersion])
  return <div className="article-content"><button type="button" className="subtle-button enabled-button" aria-expanded={open} onClick={()=>setOpen(!open)}>{open?'Skrýt historii požadavků':'Historie požadavků na text'}</button>
    {open&&<div><p>Po obnovení zálohy se nedokončené požadavky označí jako přerušené a samy se neopakují. U vzdálené služby může výpočet pokračovat nebo být zpoplatněn.</p>
      <button type="button" className="subtle-button enabled-button" onClick={()=>setReload(value=>value+1)}>Obnovit historii požadavků</button>
      {error?<p role="alert" className="error-message">{error}</p>:!items?<p role="status">Načítání historie požadavků…</p>:items.length===0?<p>Na této stránce nejsou žádné požadavky.</p>:<ul className="article-list">{items.slice(0,20).map(item=><li key={item.id}><strong>{item.article_title}</strong> · {labels[item.status]}<p>{providers[item.provider]} · {item.model_requested} · prompt {item.prompt_name} · <time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString('cs-CZ')}</time></p>{item.status==='completed'&&<p>Návrh je uložený mezi texty písní.</p>}{item.status==='failed'&&<p className="error-message">{failures[item.failure_code || ''] || 'Návrh se nepodařilo vytvořit.'}</p>}{item.status==='uncertain'&&<p>Výsledek není známý; požadavek se automaticky neopakuje.</p>}<HistoryInput id={item.id} /></li>)}</ul>}
      <div className="article-pagination"><button type="button" className="subtle-button enabled-button" disabled={!items||page===0} onClick={()=>setPage(value=>value-1)}>Novější požadavky</button><span>Strana {page+1}</span><button type="button" className="subtle-button enabled-button" disabled={!items||items.length<=20} onClick={()=>setPage(value=>value+1)}>Starší požadavky</button></div>
    </div>}
  </div>
}
