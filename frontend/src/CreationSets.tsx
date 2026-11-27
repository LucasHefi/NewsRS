import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { apiRequest } from './api'
import { HistoryPager } from './HistoryPager'
import { CatalogDeleteButton } from './CatalogDeleteButton'
import { duplicateName } from './duplicateName'
import { ChevronRight, Pin, Plus } from 'lucide-react'
import { compatibleMusicDuration, FULL_TEXT_DURATION, MusicDurationField, musicDurationLabel } from './MusicDurationField'

type Draft = { name:string; description:string; enabled:boolean; prompt_revision_id:string; style_revision_id:string; lyric_style:string;
  output_limit:number; timeout_seconds:number; model:string; duration_seconds:number; steps:number; seed:number; prevent_early_end:boolean }
export type CreationSet = Draft & { id:string; set_id:string; sequence:number; created_at:string }
export type TextStyleRequest = { setId?: string }
export function presetDurationLabel(preset: CreationSet) {
  return musicDurationLabel(preset.duration_seconds)
}
export type PreparedSet = { set:CreationSet; prompt:{id:string; name:string; revision_id:string; sequence:number; instruction:string};
  style:{id:string; name:string; revision_id:string; sequence:number; instruction:string; description:string; created_at:string; enabled:boolean} }
type Prompt = { id:string; name:string; enabled:boolean; current:{id:string; sequence:number} }
type Style = { style_id:string; id:string; name:string; sequence:number; enabled:boolean }
const blank:Draft = { name:'', description:'', enabled:true, prompt_revision_id:'', style_revision_id:'', lyric_style:'',
  output_limit:1024, timeout_seconds:60, model:'yue2-3b-q8_0', duration_seconds:45, steps:32, seed:42, prevent_early_end:false }
export function isSet(value:unknown):value is CreationSet {
  if (!value || typeof value !== 'object') return false
  const x = value as CreationSet
  return [x.id,x.set_id,x.prompt_revision_id,x.style_revision_id].every(value=>typeof value==='string'&&uuid.test(value)) &&
    ['name','description','lyric_style','model','created_at'].every(k => typeof x[k as keyof CreationSet] === 'string') &&
    ['sequence','output_limit','timeout_seconds','duration_seconds','steps','seed'].every(k => Number.isSafeInteger(x[k as keyof CreationSet])) &&
    x.sequence>0 && x.output_limit>=16 && x.output_limit<=8192 && x.timeout_seconds>=1 && x.timeout_seconds<=120 &&
    compatibleMusicDuration(x.duration_seconds,x.model) && x.steps>=1 && x.steps<=64 && x.seed>=0 && x.seed<=2147483647 &&
    ['yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k','acestep-v15-turbo'].includes(x.model) &&
    typeof x.enabled === 'boolean' && typeof x.prevent_early_end === 'boolean' &&
    !((x.model==='acestep-v15-turbo' || x.duration_seconds === FULL_TEXT_DURATION) && x.prevent_early_end) &&
    Number.isFinite(Date.parse(x.created_at))
}
function validPrepared(value:unknown):value is PreparedSet {
  if (!value || typeof value !== 'object') return false
  const v = value as PreparedSet
  return isSet(v.set) && !!v.prompt && !!v.style && ['id','name','revision_id','instruction'].every(k => typeof v.prompt[k as keyof PreparedSet['prompt']] === 'string') &&
    ['id','name','revision_id','instruction','description','created_at'].every(k => typeof v.style[k as keyof PreparedSet['style']] === 'string') &&
    [v.prompt.id,v.prompt.revision_id,v.style.id,v.style.revision_id].every(id=>uuid.test(id)) &&
    Number.isSafeInteger(v.prompt.sequence) && v.prompt.sequence>0 && Number.isSafeInteger(v.style.sequence) && v.style.sequence>0 &&
    v.prompt.instruction.trim().length>0 && v.style.instruction.trim().length>0 && Number.isFinite(Date.parse(v.style.created_at)) && v.style.enabled === true &&
    v.prompt.revision_id === v.set.prompt_revision_id && v.style.revision_id === v.set.style_revision_id
}
type SetExport = { format:'newsrs-creation-set-revision'; version:1; exported_at:string; set:CreationSet;
  prompt:{template_id:string;revision_id:string;sequence:number;instruction:string;origin:'local'|'imported';created_at:string;current_name:string;current_enabled:boolean};
  style:{style_id:string;id:string;sequence:number;name:string;description:string;instruction:string;enabled:boolean;created_at:string} }
function isSetExport(value:unknown):value is SetExport {
  if(!value || typeof value!=='object')return false
  const x=value as SetExport
  return x.format==='newsrs-creation-set-revision' && x.version===1 && typeof x.exported_at==='string' && isSet(x.set) && !!x.prompt && !!x.style &&
    ['template_id','revision_id','instruction','created_at','current_name'].every(k=>typeof x.prompt[k as keyof SetExport['prompt']]==='string') &&
    (x.prompt.origin==='local'||x.prompt.origin==='imported') && typeof x.prompt.current_enabled==='boolean' && Number.isSafeInteger(x.prompt.sequence) && x.prompt.sequence>0 &&
    ['style_id','id','name','description','instruction','created_at'].every(k=>typeof x.style[k as keyof SetExport['style']]==='string') &&
    typeof x.style.enabled==='boolean' && Number.isSafeInteger(x.style.sequence) && x.style.sequence>0 &&
    x.set.prompt_revision_id===x.prompt.revision_id && x.set.style_revision_id===x.style.id
}
type SetImportReceipt = { id:string; archive_sha256:string; prompt_revision_id:string; style_revision_id:string; set_revision_id:string; created_at:string; archive:SetExport }
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const importStorageKey = 'newsrs-creation-set-import-request'
function validImportReceipt(value:unknown,id:string,expected:SetExport|null):value is SetImportReceipt {
  if(!value || typeof value!=='object')return false
  const r=value as SetImportReceipt
  return r.id===id && [r.id,r.prompt_revision_id,r.style_revision_id,r.set_revision_id].every(v=>typeof v==='string' && uuid.test(v)) &&
    typeof r.archive_sha256==='string' && /^[0-9a-f]{64}$/.test(r.archive_sha256) && typeof r.created_at==='string' && isSetExport(r.archive) &&
    (!expected || JSON.stringify(r.archive)===JSON.stringify(expected))
}
function storedImportId():string { try { const id=sessionStorage.getItem(importStorageKey) ?? '';return uuid.test(id)?id:'' } catch { return '' } }
function storeImportId(id:string) { try { if(id)sessionStorage.setItem(importStorageKey,id);else sessionStorage.removeItem(importStorageKey) } catch { /* UUID remains visible in the form. */ } }
function content(item:CreationSet):Draft { return Object.fromEntries(Object.keys(blank).map(k => [k, item[k as keyof Draft]])) as Draft }

export function CreationSets({ onUse, onChanged, onDeleted, styleCatalogVersion = 0, pinnedIds, onTogglePin, textStyleRequest }: {
  onUse: (value:PreparedSet) => void
  onChanged: (saved?: CreationSet) => void
  onDeleted: (id: string) => void
  styleCatalogVersion?: number
  pinnedIds: string[]
  onTogglePin: (id: string) => void
  textStyleRequest?: TextStyleRequest | null
}) {
  const [items, setItems] = useState<CreationSet[]>([]); const [prompts, setPrompts] = useState<Prompt[]>([]); const [styles, setStyles] = useState<Style[]>([])
  const [selected, setSelected] = useState<CreationSet|null>(null); const [draft, setDraft] = useState<Draft>(blank)
  const [detailOpen, setDetailOpen] = useState(false)
  const [preview, setPreview] = useState<PreparedSet|null>(null); const [history, setHistory] = useState<CreationSet[]|null>(null)
  const [setPage,setSetPage] = useState(0); const [promptPage,setPromptPage] = useState(0); const [stylePage,setStylePage] = useState(0)
  const [setQueryInput,setSetQueryInput] = useState(''); const [setQuery,setSetQuery] = useState('')
  const [promptQueryInput,setPromptQueryInput] = useState(''); const [promptQuery,setPromptQuery] = useState('')
  const [styleQueryInput,setStyleQueryInput] = useState(''); const [styleQuery,setStyleQuery] = useState('')
  const [setEnabled,setSetEnabled] = useState<'all'|'active'|'paused'>('all')
  const [setMore,setSetMore] = useState(false); const [promptMore,setPromptMore] = useState(false); const [styleMore,setStyleMore] = useState(false)
  const [loading,setLoading] = useState(false); const loadSerial = useRef(0)
  const [pinnedPrompt,setPinnedPrompt] = useState<Prompt|null>(null); const [pinnedStyle,setPinnedStyle] = useState<Style|null>(null)
  const [historyOpen,setHistoryOpen] = useState(false); const [historyPage,setHistoryPage] = useState(0); const [historyMore,setHistoryMore] = useState(false); const [historyError,setHistoryError] = useState('')
  const [historyAttempt,setHistoryAttempt] = useState(0); const historyToggle = useRef<HTMLButtonElement>(null)
  const previewHeading = useRef<HTMLHeadingElement>(null)
  const prepareButton = useRef<HTMLButtonElement>(null)
  const nameInput = useRef<HTMLInputElement>(null)
  const lyricStyleInput = useRef<HTMLInputElement>(null)
  const handledTextStyle = useRef<TextStyleRequest | null>(null)
  const listHeading = useRef<HTMLHeadingElement>(null)
  const discardDialog = useRef<HTMLDialogElement>(null)
  const discardClosing = useRef(false)
  const discardTimer = useRef<number | null>(null)
  const [isDiscardClosing, setDiscardClosing] = useState(false)
  useEffect(() => () => { if (discardTimer.current !== null) window.clearTimeout(discardTimer.current) }, [])
  function finishDiscardCancel() {
    if (discardTimer.current !== null) { window.clearTimeout(discardTimer.current); discardTimer.current = null }
    discardDialog.current?.close()
    discardClosing.current = false
    setDiscardClosing(false)
  }
  function cancelDiscard() {
    if (discardClosing.current) return
    discardClosing.current = true
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { finishDiscardCancel(); return }
    setDiscardClosing(true)
    discardTimer.current = window.setTimeout(finishDiscardCancel, 220)
  }
  const [busy, setBusy] = useState(false); const [unknown, setUnknown] = useState(false); const [error, setError] = useState(''); const [notice, setNotice] = useState('')
  const [importRaw,setImportRaw]=useState(''); const [importPreview,setImportPreview]=useState<SetExport|null>(null)
  const [importId,setImportId]=useState(storedImportId); const [importReceipt,setImportReceipt]=useState<SetImportReceipt|null>(null)
  const [importError,setImportError]=useState(''); const [importBusy,setImportBusy]=useState(false)
  const importInput=useRef<HTMLInputElement>(null); const importSerial=useRef(0)
  const baseline = selected ? content(selected) : blank
  const dirty = JSON.stringify(draft) !== JSON.stringify(baseline)
  const fullText = draft.duration_seconds === FULL_TEXT_DURATION
  useEffect(() => {
    if (preview && (document.activeElement === document.body || document.activeElement === prepareButton.current))
      previewHeading.current?.focus()
  }, [preview])
  useEffect(() => { if (!(dirty || busy || unknown || importBusy || importId)) return; const guard = (event:BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }; window.addEventListener('beforeunload', guard); return () => window.removeEventListener('beforeunload', guard) }, [dirty,busy,unknown,importBusy,importId])
  const load = useCallback(async () => {
    const serial = ++loadSerial.current; setLoading(true)
    try {
      const params = new URLSearchParams({limit:'51',offset:String(setPage*50),q:setQuery})
      if (setEnabled !== 'all') params.set('enabled',String(setEnabled === 'active'))
      const promptParams = new URLSearchParams({limit:'51',offset:String(promptPage*50),q:promptQuery,enabled:'true'})
      const styleParams = new URLSearchParams({limit:'51',offset:String(stylePage*50),q:styleQuery,enabled:'true'})
      const paths = [`/api/v1/creation-sets?${params}`, `/api/v1/prompts?${promptParams}`, `/api/v1/music/styles?${styleParams}`]
      const [a,b,c]:unknown[] = await Promise.all(paths.map(path => apiRequest(path, {cache:'no-store', signal:AbortSignal.timeout(10000)}).then(r => r.json())))
      if (!Array.isArray(a) || a.length>51 || !a.every(isSet) || !Array.isArray(b) || b.length>51 || !Array.isArray(c) || c.length>51 ||
          b.some(x => !x || typeof x.id !== 'string' || typeof x.name !== 'string' || typeof x.enabled !== 'boolean' || !x.current || typeof x.current.id !== 'string' || !Number.isSafeInteger(x.current.sequence)) ||
          c.some(x => !x || typeof x.id !== 'string' || typeof x.style_id !== 'string' || typeof x.name !== 'string' || typeof x.enabled !== 'boolean' || !Number.isSafeInteger(x.sequence))) throw new Error('invalid')
      if (serial !== loadSerial.current) return
      setItems(a.slice(0,50)); setPrompts(b.slice(0,50) as Prompt[]); setStyles(c.slice(0,50) as Style[])
      setSetMore(a.length>50); setPromptMore(b.length>50); setStyleMore(c.length>50); setUnknown(false); setError('')
    } catch { if (serial === loadSerial.current) { setUnknown(true); setError('Sady a podklady se nepodařilo načíst. Obnovte seznam.') } }
    finally { if (serial === loadSerial.current) setLoading(false) }
  }, [setPage,promptPage,stylePage,setQuery,setEnabled,promptQuery,styleQuery])
  useEffect(() => { void load(); return () => { loadSerial.current++ } }, [load, styleCatalogVersion])
  useEffect(() => {
    const match=prompts.find(item=>item.current.id===draft.prompt_revision_id)
    if (match) setPinnedPrompt(match)
  }, [prompts,draft.prompt_revision_id])
  useEffect(() => {
    const match=styles.find(item=>item.id===draft.style_revision_id)
    if (match) setPinnedStyle(match)
  }, [styles,draft.style_revision_id])
  function choose(value:CreationSet|null) { setSelected(value); setDraft(value ? content(value) : blank); setPinnedPrompt(value ? prompts.find(item=>item.current.id===value.prompt_revision_id) ?? null : null); setPinnedStyle(value ? styles.find(item=>item.id===value.style_revision_id) ?? null : null); setPreview(null); setHistory(null); setHistoryOpen(false); setHistoryPage(0); setError(''); setNotice('') }
  function openDetail(item: CreationSet | null) {
    if (textStyleRequest) handledTextStyle.current = textStyleRequest
    choose(item)
    setDetailOpen(true)
    requestAnimationFrame(() => {
      const style = textStyleRequest && lyricStyleInput.current
      if (style) {
        style.closest('details')?.setAttribute('open', '')
        style.focus({ preventScroll: true })
        style.scrollIntoView({ block: 'center' })
      } else nameInput.current?.focus()
    })
  }
  useEffect(() => {
    if (!textStyleRequest || handledTextStyle.current === textStyleRequest || busy || importBusy || importId || dirty || unknown) return
    if (!textStyleRequest.setId) {
      handledTextStyle.current = textStyleRequest
      setDetailOpen(false)
      requestAnimationFrame(() => listHeading.current?.focus())
      return
    }
    const { setId } = textStyleRequest
    const controller = new AbortController()
    void apiRequest(`/api/v1/creation-sets/${encodeURIComponent(setId)}`, {
      cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]),
    }).then(response => response.json()).then((item: unknown) => {
      if (controller.signal.aborted || handledTextStyle.current === textStyleRequest) return
      if (!isSet(item) || item.set_id !== setId) throw new Error()
      openDetail(item)
    }).catch(() => {
      if (controller.signal.aborted || handledTextStyle.current === textStyleRequest) return
      handledTextStyle.current = textStyleRequest
      setDetailOpen(false)
      setError('Předvolbu se nepodařilo otevřít. Vyberte ji ze seznamu.')
    })
    return () => controller.abort()
  }, [textStyleRequest, busy, importBusy, importId, dirty, unknown])
  function backToList() {
    setDraft(baseline)
    setDetailOpen(false)
    requestAnimationFrame(() => listHeading.current?.focus())
  }
  useEffect(() => {
    if (!historyOpen || !selected) return
    const controller = new AbortController(); setHistory(null); setHistoryError('')
    void apiRequest(`/api/v1/creation-sets/${selected.set_id}/revisions?limit=21&offset=${historyPage*20}`, {cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(10000)])}).then(r => r.json()).then((data:unknown) => {
      if (!Array.isArray(data) || data.length>21 || !data.every(item => isSet(item) && item.set_id===selected.set_id)) throw new Error()
      if (!controller.signal.aborted) { setHistory(data.slice(0,20)); setHistoryMore(data.length>20) }
    }).catch(() => { if (!controller.signal.aborted) setHistoryError('Historii sady se nepodařilo načíst.') })
    return () => controller.abort()
  }, [historyOpen,historyPage,selected?.set_id,historyAttempt])
  async function save(event:FormEvent) {
    event.preventDefault(); if (busy || unknown || loading || !crypto?.randomUUID) return
    const identifier = selected?.set_id ?? crypto.randomUUID()
    const expected={...draft,name:draft.name.trim(),description:draft.description.trim(),lyric_style:draft.lyric_style.trim()}
    const changed=selected!==null && JSON.stringify(content(selected))!==JSON.stringify(expected)
    setBusy(true); setError(''); setNotice(''); setPreview(null)
    try {
      const result:unknown = await (await apiRequest(selected ? `/api/v1/creation-sets/${identifier}` : '/api/v1/creation-sets', {method:selected ? 'PUT' : 'POST', headers:{'Content-Type':'application/json'}, signal:AbortSignal.timeout(10000), body:JSON.stringify(selected ? {...draft,expected_revision_id:selected.id} : {...draft,id:identifier})})).json()
      if (!isSet(result) || result.set_id !== identifier || JSON.stringify(content(result)) !== JSON.stringify(expected) ||
          (selected ? (changed ? result.sequence!==selected.sequence+1 || result.id===selected.id : result.sequence!==selected.sequence || result.id!==selected.id || result.created_at!==selected.created_at) : result.sequence!==1)) throw new Error('invalid')
      choose(result); setNotice('Sada byla uložena.'); onChanged(result); await load()
    } catch { setUnknown(true); setError(`Výsledek změny není známý. Obnovte seznam a ověřte sadu ${identifier}.`) }
    finally { setBusy(false) }
  }
  async function duplicate() {
    if (!selected || busy || unknown || loading || !crypto?.randomUUID) return
    const identifier = crypto.randomUUID(), name = duplicateName(selected.name); setBusy(true); setError('')
    try {
      const data:unknown = await (await apiRequest(`/api/v1/creation-sets/${selected.set_id}/duplicate`, {method:'POST',headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout(10000),body:JSON.stringify({id:identifier,name,expected_revision_id:selected.id})})).json()
      if (!isSet(data) || data.set_id !== identifier || data.sequence !== 1 ||
          JSON.stringify(content(data)) !== JSON.stringify({...content(selected),name,enabled:true})) throw new Error('invalid')
      choose(data); setNotice('Kopie byla vytvořena.'); onChanged(); await load()
    } catch { setUnknown(true); setError(`Výsledek kopírování není známý. Obnovte seznam a ověřte sadu ${identifier}.`) }
    finally { setBusy(false) }
  }
  async function remove() {
    if (!selected || busy || dirty || unknown || loading) return
    setBusy(true); setError(''); setNotice('')
    try {
      const response = await apiRequest(`/api/v1/creation-sets/${encodeURIComponent(selected.set_id)}`, {
        method: 'DELETE', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify({ expected_revision_id: selected.id }),
      })
      if (response.status !== 204) throw new Error('Smazání se nepodařilo ověřit.')
      backToList(); choose(null); setNotice('Předvolba byla smazána.')
      setItems(previous => previous.filter(item => item.set_id !== selected.set_id))
      onDeleted(selected.set_id)
      if (setPage > 0 && items.length === 1) setSetPage(value => value - 1)
      else await load()
    } catch (reason) {
      setError(reason instanceof TypeError || reason instanceof DOMException
        ? 'Výsledek smazání není známý. Obnovte seznam předvoleb.'
        : reason instanceof Error ? reason.message : 'Předvolbu se nepodařilo smazat.')
    } finally { setBusy(false) }
  }
  async function prepare() {
    if (!selected || busy || unknown || loading) return
    setBusy(true); setPreview(null); setError('')
    try {
      const data:unknown = await (await apiRequest(`/api/v1/creation-sets/${selected.set_id}/prepare`, {method:'POST',headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout(10000),body:JSON.stringify({expected_revision_id:selected.id})})).json()
      if (!validPrepared(data) || data.set.id !== selected.id || data.set.set_id !== selected.set_id ||
          data.set.sequence !== selected.sequence || data.set.created_at !== selected.created_at ||
          JSON.stringify(content(data.set)) !== JSON.stringify(content(selected))) throw new Error('Náhled neodpovídá sadě.')
      setPreview(data)
    } catch (err) { setError(err instanceof Error ? err.message : 'Sadu nelze připravit.') }
    finally { setBusy(false) }
  }
  async function exportRevision(item:CreationSet) {
    if(busy)return
    setBusy(true);setError('');setNotice('')
    try {
      const response=await apiRequest(`/api/v1/creation-sets/${encodeURIComponent(item.set_id)}/revisions/${encodeURIComponent(item.id)}/export`,{cache:'no-store',signal:AbortSignal.timeout(10000)})
      const value:unknown=await response.json()
      if(!isSetExport(value)||value.set.id!==item.id||value.set.set_id!==item.set_id||JSON.stringify(content(value.set))!==JSON.stringify(content(item)))throw new Error('Export neodpovídá vybrané verzi sady.')
      const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}))
      try { const link=document.createElement('a');link.href=url;link.download=`newsrs-sada-${item.set_id}-v${item.sequence}.json`;link.click() }
      finally { window.setTimeout(()=>URL.revokeObjectURL(url),30000) }
      setNotice(`Export uložené verze ${item.sequence} byl připraven ke stažení.`)
    } catch(e){setError(e instanceof Error?e.message:'Export sady se nezdařil.')}
    finally{setBusy(false)}
  }
  async function previewImport(file:File|null) {
    const serial=++importSerial.current;setImportPreview(null);setImportRaw('');setImportReceipt(null);setImportError('')
    if(!file)return
    if(file.size>260000){setImportError('Soubor je příliš velký; limit pro import je 260 000 bajtů.');return}
    setImportBusy(true)
    try {
      const raw=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer())
      const result:unknown=await (await apiRequest('/api/v1/creation-sets/import-preview',{method:'POST',headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout(10000),body:`{"archive":${raw}}`})).json()
      if(!isSetExport(result))throw new Error('Odpověď náhledu není platná.')
      if(serial===importSerial.current){setImportRaw(raw);setImportPreview(result)}
    } catch {if(serial===importSerial.current)setImportError('Archiv se nepodařilo ověřit. Zkontrolujte soubor a zkuste jej vybrat znovu.')}
    finally {if(serial===importSerial.current)setImportBusy(false)}
  }
  async function sendImport() {
    if(importBusy || !importPreview || !importRaw || !crypto?.randomUUID)return
    const id=importId || crypto.randomUUID();storeImportId(id);setImportId(id);setImportBusy(true);setImportError('')
    try {
      const result:unknown=await (await apiRequest('/api/v1/creation-sets/import',{method:'POST',headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout(10000),body:`{"request_id":${JSON.stringify(id)},"archive":${importRaw}}`})).json()
      if(!validImportReceipt(result,id,importPreview))throw new Error('invalid')
      setImportReceipt(result);storeImportId('');setImportId('');setImportPreview(null);setImportRaw('');if(importInput.current)importInput.current.value='';onChanged();await load()
    } catch {setImportError('Výsledek importu není ověřen. Zjistěte stav podle uvedeného identifikátoru nebo zopakujte stejnou žádost.')}
    finally {setImportBusy(false)}
  }
  async function checkImport() {
    if(importBusy || !uuid.test(importId))return
    setImportBusy(true);setImportError('')
    try {
      const result:unknown=await (await apiRequest(`/api/v1/creation-sets/imports/${encodeURIComponent(importId)}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json()
      if(!validImportReceipt(result,importId,importPreview))throw new Error('invalid')
      setImportReceipt(result);storeImportId('');setImportId('');setImportPreview(null);setImportRaw('');if(importInput.current)importInput.current.value='';onChanged();await load()
    } catch {setImportError('Výsledek zatím nelze ověřit. Žádost mohla být provedena nebo ještě probíhá; nevytvářejte novou kopii bez kontroly.')}
    finally {setImportBusy(false)}
  }
  const update = <K extends keyof Draft>(key:K, value:Draft[K]) => { setDraft(previous => ({...previous,[key]:value})); setPreview(null) }
  function searchPrompt() { if (busy || loading) return; const query=promptQueryInput.trim(); setPromptPage(0); if (query===promptQuery && promptPage===0) void load(); else setPromptQuery(query) }
  function searchStyle() { if (busy || loading) return; const query=styleQueryInput.trim(); setStylePage(0); if (query===styleQuery && stylePage===0) void load(); else setStyleQuery(query) }
  return <section className="panel catalog-editor" aria-labelledby="creation-sets-title">
    <div className="panel-heading catalog-heading">
      <h2 id="creation-sets-title" ref={listHeading} tabIndex={-1}>{detailOpen ? selected?.name ?? 'Nová předvolba' : 'Předvolby'}</h2>
      <button className="song-link" type="button" disabled={busy || loading} onClick={() => void load()}>Obnovit</button>
    </div>
    <div className="article-content">
    {error && <p role="alert" className="error-message">{error}</p>}{notice && <p role="status">{notice}</p>}
    {!detailOpen && <>
      <div className="catalog-toolbar">
        <button className="song-primary" type="button" disabled={busy || unknown || loading} onClick={() => openDetail(null)}><Plus size={18} aria-hidden /> Nová předvolba</button>
      </div>
    <form className="catalog-search" onSubmit={event => { event.preventDefault(); if (busy || dirty || loading) return; setSetPage(0); const query=setQueryInput.trim(); if (query===setQuery && setPage===0) void load(); else setSetQuery(query) }}>
      <label htmlFor="creation-set-search">Hledat sadu podle názvu</label><input id="creation-set-search" maxLength={160} value={setQueryInput} disabled={busy || dirty || loading} onChange={event => setSetQueryInput(event.target.value)} />
      <label htmlFor="creation-set-enabled">Stav sady</label><select id="creation-set-enabled" value={setEnabled} disabled={busy || dirty || loading} onChange={event => { setSetPage(0); setSetEnabled(event.target.value as typeof setEnabled) }}><option value="all">Všechny sady</option><option value="active">Aktivní</option><option value="paused">Pozastavené / archivované</option></select>
      <button type="submit" disabled={busy || dirty || loading}>Hledat sady</button>
    </form>
      {loading && <p role="status">Načítám předvolby…</p>}
      {!loading && !unknown && !items.length && <p role="status">Žádná předvolba neodpovídá filtru.</p>}
      <ul className="catalog-list">
        {items.map(item => {
          const pinned = pinnedIds.includes(item.set_id)
          return <li key={item.set_id}>
            <button type="button" className="catalog-entry" disabled={busy || unknown || loading}
              onClick={() => openDetail(item)}>
              <span><strong>{item.name}</strong><small>{presetDurationLabel(item)}{item.description ? ' · ' + item.description : ''}{item.enabled ? '' : ' · Pozastaveno'}</small></span>
              <ChevronRight size={19} aria-hidden />
            </button>
            {item.enabled && <button type="button" className="song-secondary catalog-pin" aria-pressed={pinned}
              disabled={!pinned && pinnedIds.length >= 3} aria-label={'Připnout předvolbu ' + item.name}
              onClick={() => onTogglePin(item.set_id)}><Pin size={17} aria-hidden /></button>}
          </li>
        })}
      </ul>
      {(setPage > 0 || setMore) && <div className="feed-actions"><button type="button" disabled={busy || dirty || loading || setPage===0} onClick={() => setSetPage(value => value-1)}>Předchozí sady</button><span>Strana {setPage+1}</span><button type="button" disabled={busy || dirty || loading || unknown || !setMore || setPage>=2000} onClick={() => setSetPage(value => value+1)}>Další sady</button></div>}
      <details className="song-details" open={importId ? true : undefined}>
        <summary>Import předvolby</summary>
    <section className="panel" aria-labelledby="set-import-title"><h3 id="set-import-title">Import archivní sady</h3>
      <p>Import vytvoří nové kopie promptu, stylu a sady se zachovaným stavem aktivace. Nepřepisuje existující záznamy. Původ uvedený v souboru není ověřený; zkontrolujte jeho obsah.</p>
      <label htmlFor="set-import-file">Archiv sady ve formátu JSON</label><input ref={importInput} id="set-import-file" type="file" accept="application/json,.json" disabled={importBusy || !!importId || busy || dirty} onChange={event=>void previewImport(event.target.files?.[0] ?? null)} />
      {importError && <p role="alert" className="error-message">{importError}</p>}
      {importBusy && <p role="status">Ověřování importu…</p>}
      {importPreview && <div><h4>Náhled importu</h4>
        <p>Sada: {importPreview.set.name} · verze ve zdroji {importPreview.set.sequence} · {importPreview.set.enabled?'aktivní':'pozastavená'}</p><p>Popis: {importPreview.set.description || 'žádný'}</p>
        <p>Prompt: {importPreview.prompt.current_name} · verze ve zdroji {importPreview.prompt.sequence} · {importPreview.prompt.current_enabled?'aktivní':'pozastavený'} · původ v archivu {importPreview.prompt.origin}</p><p style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{importPreview.prompt.instruction}</p>
        <p>Hudební styl: {importPreview.style.name} · verze ve zdroji {importPreview.style.sequence} · {importPreview.style.enabled?'aktivní':'pozastavený'}</p><p style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{importPreview.style.instruction}</p><p>Popis stylu: {importPreview.style.description || 'žádný'}</p>
        <p>Doplnění textu: {importPreview.set.lyric_style || 'žádné'} · limit {importPreview.set.output_limit} tokenů · {importPreview.set.timeout_seconds} s</p><p>Model {importPreview.set.model} · {presetDurationLabel(importPreview.set)} · {importPreview.set.steps} kroků · seed {importPreview.set.seed} · potlačení předčasného ukončení {importPreview.set.prevent_early_end?'ano':'ne'}</p>
        <button type="button" disabled={importBusy || busy || dirty} onClick={()=>void sendImport()}>{importId?'Zopakovat stejný import':'Importovat tyto hodnoty'}</button>
      </div>}
      {importId && <div><p>Identifikátor žádosti: <code>{importId}</code></p><p>Dokud není výsledek ověřen, uchovejte tento identifikátor. Stejné UUID nezaloží další kopii.</p><button type="button" disabled={importBusy} onClick={()=>void checkImport()}>Ověřit výsledek importu</button><button type="button" disabled={importBusy} onClick={()=>{storeImportId('');setImportId('');setImportPreview(null);setImportRaw('');setImportError('Sledování ukončeno. Import mohl být proveden; další import může vytvořit další kopii.');if(importInput.current)importInput.current.value=''}}>Ukončit sledování výsledku</button></div>}
      {importReceipt && <p role="status">Import byl ověřen: {importReceipt.archive.set.name}. Nová verze sady <code>{importReceipt.set_revision_id}</code>; potvrzení <code>{importReceipt.id}</code>.</p>}
    </section>
      </details>
    </>}
    {detailOpen && <>
      <button className="song-link" type="button" disabled={busy} onClick={() => {
        if (dirty) discardDialog.current?.showModal()
        else backToList()
      }}>← Zpět na předvolby</button>
      <dialog ref={discardDialog} className={`song-dialog catalog-discard-dialog${isDiscardClosing ? ' song-dialog-closing' : ''}`} role="alertdialog" aria-labelledby="preset-discard-title" aria-describedby="preset-discard-description"
        onCancel={event => { event.preventDefault(); cancelDiscard() }}
        onKeyDownCapture={event => { if (discardClosing.current) { event.preventDefault(); event.stopPropagation() } }}
        onAnimationEnd={event => { if (event.target === event.currentTarget && event.animationName === 'newsrs-dialog-exit' && discardClosing.current) finishDiscardCancel() }}>
        <h2 id="preset-discard-title">Neuložené změny</h2>
        <p id="preset-discard-description">Chcete se vrátit na seznam předvoleb bez uložení změn?</p>
        <div className="song-dialog-footer">
          <button type="button" className="song-secondary" autoFocus onClick={cancelDiscard}>Pokračovat v úpravách</button>
          <button type="button" className="song-primary" onClick={() => {
            if (discardClosing.current) return
            discardDialog.current?.close()
            backToList()
          }}>Odejít bez uložení</button>
        </div>
      </dialog>
    {selected && items.some(item => item.set_id===selected.set_id && item.id!==selected.id) && <p role="status">Tato sada má novější uloženou verzi. Formulář zachovává původní výběr. <button type="button" disabled={busy || dirty || loading} onClick={() => choose(items.find(item => item.set_id===selected.set_id) ?? selected)}>Načíst aktuální verzi sady</button></p>}
    {dirty && <p>Máte neuložené změny. <button type="button" disabled={busy} onClick={() => { choose(selected); nameInput.current?.focus() }}>Zahodit změny</button></p>}
    <form className="feed-form catalog-form" onSubmit={event => void save(event)} onInvalidCapture={event => { if (event.target instanceof HTMLElement) event.target.closest('details')?.setAttribute('open','') }}><fieldset className="editor-fields" disabled={busy}>
      <label htmlFor="set-name">Název sady</label><input ref={nameInput} id="set-name" required maxLength={160} value={draft.name} onChange={e => update('name',e.target.value)} />
      <label htmlFor="set-description">Popis sady</label><input id="set-description" maxLength={1000} value={draft.description} onChange={e => update('description',e.target.value)} />
      <label><input type="checkbox" checked={draft.enabled} onChange={e => update('enabled',e.target.checked)} /> Sada je aktivní</label>
      <label htmlFor="set-prompt">Verze textového promptu</label><select id="set-prompt" required value={draft.prompt_revision_id} onChange={e => { setPinnedPrompt(prompts.find(item => item.current.id===e.target.value) ?? null); update('prompt_revision_id',e.target.value) }}><option value="">Vyberte prompt</option>{draft.prompt_revision_id && !prompts.some(p => p.enabled && p.current.id === draft.prompt_revision_id) && <option value={draft.prompt_revision_id}>{pinnedPrompt?.current.id===draft.prompt_revision_id ? `${pinnedPrompt.name} · vybraná verze mimo výsledky, ověřte aktuálnost` : 'Vybraná verze není ve výsledcích nebo již není aktuální'}</option>}{prompts.filter(p => p.enabled).map(p => <option key={p.id} value={p.current.id}>{p.name} · verze {p.current.sequence}</option>)}</select>{!loading && !unknown && !prompts.length && <p role="status">Žádný aktivní prompt na této stránce neodpovídá hledání.</p>}<div className="feed-actions"><button type="button" disabled={busy || loading || promptPage===0} onClick={() => setPromptPage(value=>value-1)}>Předchozí prompty pro sadu</button><span>Strana promptů {promptPage+1}</span><button type="button" disabled={busy || loading || unknown || !promptMore || promptPage>=2000} onClick={() => setPromptPage(value=>value+1)}>Další prompty pro sadu</button></div>
      <label htmlFor="set-style">Verze hudebního stylu</label><select id="set-style" required value={draft.style_revision_id} onChange={e => { setPinnedStyle(styles.find(item => item.id===e.target.value) ?? null); update('style_revision_id',e.target.value) }}><option value="">Vyberte styl</option>{draft.style_revision_id && !styles.some(s => s.enabled && s.id === draft.style_revision_id) && <option value={draft.style_revision_id}>{pinnedStyle?.id===draft.style_revision_id ? `${pinnedStyle.name} · vybraná verze mimo výsledky, ověřte aktuálnost` : 'Vybraná verze není ve výsledcích nebo již není aktuální'}</option>}{styles.filter(s => s.enabled).map(s => <option key={s.style_id} value={s.id}>{s.name} · verze {s.sequence}</option>)}</select>{!loading && !unknown && !styles.length && <p role="status">Žádný aktivní styl na této stránce neodpovídá hledání.</p>}<div className="feed-actions"><button type="button" disabled={busy || loading || stylePage===0} onClick={() => setStylePage(value=>value-1)}>Předchozí styly pro sadu</button><span>Strana stylů {stylePage+1}</span><button type="button" disabled={busy || loading || unknown || !styleMore || stylePage>=2000} onClick={() => setStylePage(value=>value+1)}>Další styly pro sadu</button></div>
      <details className="song-details"><summary>Hledání dalšího promptu nebo stylu</summary>
      <label htmlFor="set-prompt-search">Hledat aktivní prompt pro sadu</label><input id="set-prompt-search" maxLength={160} value={promptQueryInput} disabled={busy || loading} onChange={e=>setPromptQueryInput(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();searchPrompt()}}} /><button type="button" disabled={busy || loading} onClick={searchPrompt}>Hledat prompty pro sadu</button>
      <label htmlFor="set-style-search">Hledat aktivní hudební styl pro sadu</label><input id="set-style-search" maxLength={160} value={styleQueryInput} disabled={busy || loading} onChange={e=>setStyleQueryInput(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();searchStyle()}}} /><button type="button" disabled={busy || loading} onClick={searchStyle}>Hledat styly pro sadu</button>
      </details>
      <MusicDurationField key={selected?.set_id ?? 'new'} value={draft.duration_seconds} model={draft.model} onChange={value => {
        update('duration_seconds',value)
        if (value === FULL_TEXT_DURATION) update('prevent_early_end',false)
      }} />
      <details className="song-details catalog-advanced"><summary>Pokročilé nastavení</summary>
      <label htmlFor="set-lyric-style">Doplnění stylu textu</label><input ref={lyricStyleInput} id="set-lyric-style" maxLength={500} value={draft.lyric_style} onChange={e => update('lyric_style',e.target.value)} />
      <label htmlFor="set-limit">Výstupní limit textu</label><input id="set-limit" type="number" min={16} max={8192} required value={draft.output_limit} onChange={e => update('output_limit',Number(e.target.value))} />
      <label htmlFor="set-timeout">Časový limit textu (s)</label><input id="set-timeout" type="number" min={1} max={120} required value={draft.timeout_seconds} onChange={e => update('timeout_seconds',Number(e.target.value))} />
      <label htmlFor="set-model">Hudební model</label><select id="set-model" value={draft.model} onChange={e => { update('model',e.target.value); if (e.target.value === 'acestep-v15-turbo') update('prevent_early_end',false) }}><option value="yue2-3b-q8_0">YuE2 Q8</option><option value="yue2-3b-q5_k_m">YuE2 Q5</option><option value="yue2-3b-q6_k">YuE2 Q6</option><option value="acestep-v15-turbo">ACE-Step 1.5 Turbo</option></select>
      <label htmlFor="set-steps">Kroky hudby</label><input id="set-steps" type="number" min={1} max={64} required value={draft.steps} onChange={e => update('steps',Number(e.target.value))} />
      <label htmlFor="set-seed">Seed hudby</label><input id="set-seed" type="number" min={0} max={2147483647} required value={draft.seed} onChange={e => update('seed',Number(e.target.value))} />
      <label><input type="checkbox" checked={draft.prevent_early_end} disabled={fullText || draft.model === 'acestep-v15-turbo'} onChange={e => update('prevent_early_end',e.target.checked)} /> Potlačit předčasné ukončení YuE2</label>
      </details>
      <div className="catalog-editor-actions">
        <button type="submit" className="song-primary catalog-save" disabled={busy || unknown || loading || !compatibleMusicDuration(draft.duration_seconds,draft.model)}>Uložit předvolbu</button>
        {selected && <CatalogDeleteButton label="Smazat předvolbu" name={selected.name} disabled={busy || dirty || unknown || loading} onConfirm={() => void remove()} />}
      </div>
      {selected && <details className="song-details" open={historyOpen || preview ? true : undefined}>
        <summary>Další akce</summary>
      <div className="feed-actions"><button type="button" disabled={busy || unknown || loading || !selected || dirty} onClick={() => void duplicate()}>Duplikovat uloženou sadu</button><button ref={prepareButton} type="button" disabled={busy || unknown || loading || !selected?.enabled || dirty} onClick={() => void prepare()}>Připravit náhled</button><button type="button" disabled={!selected || busy} onClick={() => {if(selected)void exportRevision(selected)}}>Exportovat uloženou verzi</button><button ref={historyToggle} type="button" aria-expanded={historyOpen} disabled={!selected || busy} onClick={() => {setHistoryOpen(value=>!value);setHistoryPage(0)}}>{historyOpen ? 'Skrýt historii' : 'Historie'}</button></div>
      </details>}

    </fieldset></form>
    {historyOpen && <div className="article-history"><h3>Historie sady</h3>{historyError ? <p role="alert" className="error-message">{historyError} <button type="button" onClick={() => {historyToggle.current?.focus(); setHistoryAttempt(value=>value+1)}}>Zkusit historii sady znovu</button></p> : !history ? <p role="status">Načítání historie…</p> : <ol>{history.map(item => <li key={item.id}>Verze {item.sequence} · {item.name} · {new Date(item.created_at).toLocaleString('cs-CZ')} · prompt {item.prompt_revision_id} · styl {item.style_revision_id} <button type="button" disabled={busy} aria-label={`Exportovat verzi ${item.sequence} sady ${item.name}`} onClick={() => void exportRevision(item)}>Exportovat verzi</button></li>)}</ol>}
      <HistoryPager page={historyPage} more={historyMore} ready={history !== null && !historyError} label={`Stránky historie sady ${selected?.name ?? ''}`} newer="Novější verze sady" older="Starší verze sady" onPage={setHistoryPage} /><p>Pořadí stránek se při souběžné změně může posunout.</p></div>}
    {preview && <div className="panel"><h3 ref={previewHeading} tabIndex={-1}>Náhled uložené sady: {preview.set.name} · verze {preview.set.sequence}</h3><p>Prompt: {preview.prompt.name} · verze {preview.prompt.sequence}</p><p>{preview.prompt.instruction}</p><p>Hudební styl: {preview.style.name} · verze {preview.style.sequence}</p><p>{preview.style.instruction}</p><p>Doplnění textu: {preview.set.lyric_style || 'žádné'} · limit {preview.set.output_limit} tokenů · {preview.set.timeout_seconds} s</p><p>Hudební model {preview.set.model} · {presetDurationLabel(preview.set)} · {preview.set.steps} kroků · seed {preview.set.seed} · potlačení předčasného ukončení {preview.set.prevent_early_end ? 'ano' : 'ne'}</p><p>Použití přepíše odpovídající rozepsané hodnoty v textovém a hudebním formuláři. Nic negeneruje ani neschvaluje.</p><button type="button" onClick={() => onUse(preview)}>Použít tyto hodnoty ve formulářích</button></div>}
    </>}
  </div></section>
}
