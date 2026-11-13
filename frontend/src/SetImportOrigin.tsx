import { useState } from 'react'

type Origin={id:string;queried_revision_id:string;local_set_id:string;set_revision_id:string;archive_sha256:string;archive:{set:{name:string;sequence:number};exported_at:string}}
const idPattern=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/
export function SetImportOrigin({revisionId}:{revisionId:string}) {
  const [open,setOpen]=useState(false);const [busy,setBusy]=useState(false);const [error,setError]=useState('');const [origin,setOrigin]=useState<Origin|null>(null)
  async function show(){
    setOpen(true);setBusy(true);setError('');setOrigin(null)
    try{
      if(!idPattern.test(revisionId))throw new Error('Neplatná verze sady.')
      const response=await fetch(`/api/v1/creation-sets/revisions/${encodeURIComponent(revisionId)}/import-origin`,{cache:'no-store',signal:AbortSignal.timeout(10000)})
      if(response.status===404){setError('Pro tuto sadu není evidován importní původ.');return}
      if(!response.ok)throw new Error('Původ se nepodařilo načíst.')
      const value:unknown=await response.json()
      if(!value || typeof value!=='object')throw new Error('Odpověď původu není platná.')
      const x=value as Origin
      if(x.queried_revision_id!==revisionId || ![x.id,x.local_set_id,x.set_revision_id].every(v=>typeof v==='string'&&idPattern.test(v)) ||
         typeof x.archive_sha256!=='string' || !/^[0-9a-f]{64}$/.test(x.archive_sha256) || typeof x.archive?.set?.name!=='string' ||
         !Number.isSafeInteger(x.archive.set.sequence) || typeof x.archive.exported_at!=='string')throw new Error('Odpověď původu není platná.')
      setOrigin(x)
    }catch(e){setError(e instanceof Error?e.message:'Původ se nepodařilo načíst.')}
    finally{setBusy(false)}
  }
  return <div><button type="button" aria-expanded={open} disabled={busy} onClick={()=>{if(open)setOpen(false);else void show()}}>{open?'Skrýt importní původ sady':'Zjistit importní původ sady'}</button>
    {open && (busy?<p role="status">Načítání původu…</p>:error?<p role="status">{error}</p>:origin&&<div><p>Sada vznikla importem archivu „{origin.archive.set.name}“, verze {origin.archive.set.sequence}. Pozdější verze sady i zadání úlohy se mohly změnit.</p><p>Potvrzení importu: <code>{origin.id}</code> · původní místní verze: <code>{origin.set_revision_id}</code></p><p>Původ a obsah archivu jsou tvrzením zdroje; nejsou ověřením pravosti.</p></div>)}
  </div>
}
