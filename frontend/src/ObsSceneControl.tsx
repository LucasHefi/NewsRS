import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

export type ObsSceneTarget = { sceneName: string; audioName: string | null; audioPort: number | null; audioKind: 'vlc' | 'hls' | 'live' | null; obsPort: number }
type Action = 'scene' | 'audio_on' | 'audio_off' | 'resize_visual' | 'fit_visual'
type Visual = {state:'unknown'} | {state:'match'|'mismatch'; width:number; height:number; base_width:number; base_height:number}
type Preview = { ticket: string; profile: string; collection: string; current_scene: string | null; scene_name: string; stream_active: boolean; recording_active: boolean; audio: { enabled: boolean; name: string } | null; playlist_revision: number | null; visual: Visual }
const messages: Record<string,string> = {
  changed:'OBS potvrdilo změnu a následná kontrola odpovídá.', unchanged:'Požadovaný stav už v OBS platil; nic se neměnilo.',
  conflict:'Stav OBS se od náhledu změnil. Příkaz nebyl odeslán; načtěte nový náhled.', expired:'Náhled vypršel; příkaz nebyl odeslán.',
  unrecognized_audio:'Zvukový zdroj neodpovídá očekávanému místnímu mostu. Zkontrolujte jeho nastavení v OBS.',
  unrecognized_visual:'Obrazový zdroj nelze bezpečně rozpoznat. Zkontrolujte jeho nastavení přímo v OBS.',
  resize_required:'Nejprve přizpůsobte rozměry obrazového zdroje plátnu a zkontrolujte je znovu.',
  audio_details_required:'Scéna obsahuje zvukový zdroj NewsRS. Doplňte jeho název, druh a port pro kontrolu.',
  playlist_changed:'Playlist se změnil nebo neodpovídá zdroji. Zkontrolujte jej před dalším pokusem.',
  playlist_changed_after:'Playlist se změnil během přepnutí. Zvuk se již mohl spustit; zkontrolujte jej a případně zastavte přímo v OBS.',
  uncertain:'Výsledek není známý. Před dalším pokusem zkontrolujte scénu a zvuk přímo v OBS.',
}

function validPreview(value: unknown): value is Preview {
  if (!value || typeof value!=='object') return false
  const v=value as Record<string,unknown>; const a=v.audio as Record<string,unknown> | null; const image=v.visual as Record<string,unknown> | null
  return typeof v.ticket==='string' && /^[A-Za-z0-9_-]{43}$/.test(v.ticket) && typeof v.profile==='string' &&
    typeof v.collection==='string' && typeof v.scene_name==='string' && (v.current_scene===null || typeof v.current_scene==='string') &&
    typeof v.stream_active==='boolean' && typeof v.recording_active==='boolean' &&
    (a===null || (!!a && typeof a.name==='string' && typeof a.enabled==='boolean')) &&
    (v.playlist_revision===null || Number.isInteger(v.playlist_revision)) && !!image &&
    (image.state==='unknown' || ((image.state==='match' || image.state==='mismatch') &&
      ['width','height','base_width','base_height'].every(key=>typeof image[key]==='number' && Number.isInteger(image[key]) && (image[key] as number)>0 && (image[key] as number)<=8192)))
}

export function ObsSceneControl({ target }: { target: ObsSceneTarget | null }) {
  const [scene,setScene]=useState(''); const [audio,setAudio]=useState(''); const [audioPort,setAudioPort]=useState('')
  const [audioKind,setAudioKind]=useState<'vlc'|'hls'|'live'>('hls'); const [port,setPort]=useState('4455'); const [password,setPassword]=useState('')
  const [action,setAction]=useState<Action>('scene'); const [preview,setPreview]=useState<Preview|null>(null)
  const [confirmed,setConfirmed]=useState(false); const [busy,setBusy]=useState(false); const [message,setMessage]=useState('')
  const sequence=useRef(0); const locked=useRef(false)
  useEffect(()=>{ sequence.current++;setScene(target?.sceneName??'');setAudio(target?.audioName??'');setAudioPort(target?.audioPort?String(target.audioPort):'');setAudioKind(target?.audioKind??'hls');setPort(target?String(target.obsPort):'4455');setPreview(null);setConfirmed(false);setMessage('') },[target])
  useEffect(()=>()=>{sequence.current++},[])
  const validPort=(value:string)=>Number.isInteger(Number(value))&&Number(value)>=1&&Number(value)<=65535
  const match=/^NewsRS scéna ([0-9a-f]{32})$/.exec(scene)
  const audioValid=!!match && audio===`NewsRS zvuk ${match[1]}` && validPort(audioPort)
  const valid=!!match && validPort(port) && (action==='scene' || action==='resize_visual' || action==='fit_visual' ? (!audio || audioValid) : audioValid)
  function reset(){sequence.current++;setPreview(null);setConfirmed(false);setMessage('')}
  function body(){return {port:Number(port),password,scene_name:scene,action,
    audio_name:audio?audio:null,audio_port:audio?Number(audioPort):null,audio_kind:audio?audioKind:null}}
  async function check(){
    if(locked.current||!valid||!password)return
    locked.current=true;setBusy(true);reset();const request=++sequence.current
    try{
      const response=await apiRequest('/api/v1/obs/scene-control/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body())})
      const value:unknown=await response.json()
      if(request!==sequence.current)return
      if(value && typeof value==='object' && 'outcome' in value && typeof value.outcome==='string' && value.outcome!=='preview') {setMessage(messages[value.outcome]??'Scénu se nepodařilo ověřit.');return}
      if(!validPreview(value)||value.scene_name!==scene)throw new Error('Odpověď OBS není platná.')
      setPreview(value)
    }catch(error){if(request===sequence.current)setMessage(error instanceof Error?error.message:'Stav OBS nelze načíst.')}
    finally{locked.current=false;setBusy(false)}
  }
  async function execute(){
    if(locked.current||!valid||!password||!confirmed||!preview)return
    locked.current=true;setBusy(true);setMessage('')
    try{
      const response=await apiRequest('/api/v1/obs/scene-control/execute',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...body(),ticket:preview.ticket,confirmed:true})})
      const value:unknown=await response.json()
      if(!value||typeof value!=='object'||!('outcome'in value)||typeof value.outcome!=='string')throw new Error('unknown')
      setMessage(messages[value.outcome]??messages.uncertain)
    }catch{setMessage(messages.uncertain)}
    finally{setPreview(null);setConfirmed(false);setPassword('');locked.current=false;setBusy(false)}
  }
  return <div className="feed-form"><h3>Ovládání vytvořené OBS scény</h3>
    <p>Scénu lze přepnout do programu nebo zvlášť zapnout či vypnout její zvukovou položku. Přepnutí může okamžitě změnit probíhající vysílání či nahrávání; obsah scény a další zdroje ověřte v OBS. Zvuk už načtený v OBS může po odvolání schválení ještě pokračovat.</p>
    <p>Heslo se do dokončení nebo zrušení drží v paměti obrazovky a předává místnímu backendu; neukládá se trvale. Ověřte správný port OBS.</p>
    <label htmlFor="scene-control-name">Název vytvořené scény v OBS</label><input id="scene-control-name" value={scene} maxLength={45} disabled={busy} onChange={e=>{reset();setScene(e.target.value)}} />
    <label htmlFor="scene-control-audio">Název jejího zvukového zdroje (volitelné pro přepnutí scény)</label><input id="scene-control-audio" value={audio} maxLength={44} disabled={busy} onChange={e=>{reset();setAudio(e.target.value)}} />
    {audio && <><label htmlFor="scene-control-audio-kind">Druh zvukového zdroje</label><select id="scene-control-audio-kind" value={audioKind} disabled={busy} onChange={e=>{reset();setAudioKind(e.target.value as 'vlc'|'hls'|'live')}}><option value="hls">HLS most</option><option value="live">Průběžný zvukový tok</option><option value="vlc">VLC</option></select>
      <label htmlFor="scene-control-audio-port">Port zvukového mostu</label><input id="scene-control-audio-port" type="number" min={1} max={65535} value={audioPort} disabled={busy} onChange={e=>{reset();setAudioPort(e.target.value)}} /></>}
    <label htmlFor="scene-control-port">Port OBS pro ovládání scény</label><input id="scene-control-port" type="number" min={1} max={65535} value={port} disabled={busy} onChange={e=>{reset();setPort(e.target.value)}} />
    <label htmlFor="scene-control-password">Heslo OBS pro ovládání scény</label><input id="scene-control-password" type="password" autoComplete="off" maxLength={1024} value={password} disabled={busy} onChange={e=>{reset();setPassword(e.target.value)}} />
    <fieldset disabled={busy}><legend>Požadovaná změna</legend>
      <label><input type="radio" name="scene-control-action" checked={action==='scene'} onChange={()=>{reset();setAction('scene')}} /> Přepnout scénu do programu</label>
      <label><input type="radio" name="scene-control-action" checked={action==='audio_on'} onChange={()=>{reset();setAction('audio_on')}} /> Zapnout zvukovou položku</label>
      <label><input type="radio" name="scene-control-action" checked={action==='audio_off'} onChange={()=>{reset();setAction('audio_off')}} /> Vypnout zvukovou položku</label>
      <label><input type="radio" name="scene-control-action" checked={action==='resize_visual'} onChange={()=>{reset();setAction('resize_visual')}} /> Přizpůsobit rozměry obrazového zdroje plátnu</label>
      <label><input type="radio" name="scene-control-action" checked={action==='fit_visual'} onChange={()=>{reset();setAction('fit_visual')}} /> Umístit obrazový zdroj přes celé plátno</label>
    </fieldset>
    {!valid&&<p>Vyplňte název scény vytvořené NewsRS a pro zvuk odpovídající zdroj a port.</p>}
    <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy||!valid||!password} onClick={()=>void check()}>Zkontrolovat scénu v OBS</button>
      {preview&&<button type="button" className="subtle-button enabled-button" disabled={busy} onClick={()=>{reset();setPassword('')}}>Zrušit ovládání scény</button>}</div>
    {preview&&<div aria-live="polite"><p>Profil {preview.profile} · kolekce {preview.collection} · aktuální scéna {preview.current_scene??'nezjištěna'} · cílová scéna {preview.scene_name}. Vysílání: {preview.stream_active?'aktivní':'neaktivní'}; nahrávání: {preview.recording_active?'aktivní':'neaktivní'}.</p>
      {preview.visual.state==='unknown' ? <p>Rozměry obrazového zdroje NewsRS se nepodařilo zjistit. Zkontrolujte obraz přímo v OBS.</p> : <p>{preview.visual.state==='mismatch' ? 'Pozor: rozměry zdroje a plátna se liší. Upravte zdroj nebo jeho umístění v OBS a znovu zkontrolujte obraz.' : 'Rozměry obrazového zdroje odpovídají plátnu.'} Zdroj {preview.visual.width} × {preview.visual.height}, plátno {preview.visual.base_width} × {preview.visual.base_height}. Umístění a vzhled zkontrolujte přímo v OBS.</p>}
      {preview.audio&&<p>Zvukový zdroj {preview.audio.name}: položka je {preview.audio.enabled?'zapnutá':'vypnutá'}.{preview.playlist_revision!==null&&` Ověřená verze playlistu: ${preview.playlist_revision}.`}</p>}
      {action==='resize_visual'&&<p>Změní se rozměry obrazového zdroje v OBS. Stejný zdroj může být použit i v jiných scénách; změna se projeví také tam a může být vidět ve vysílání. Umístění, měřítko ani ořez položky se neupravují. Výsledek zkontrolujte v OBS.</p>}
      {action==='fit_visual'&&<p>Položka této scény se umístí přes celé plátno. Její dosavadní umístění, natočení, ořez a způsob přizpůsobení se přepíšou; změna může být vidět ve vysílání. Nejdříve musí rozměry zdroje odpovídat plátnu. Výsledek zkontrolujte v OBS.</p>}
      <p>Náhled je jednorázový a platí nejvýše 60 sekund. Kontrola obsahu všech zdrojů a cíle přenosu zůstává na obsluze.</p>
      <label><input type="checkbox" checked={confirmed} disabled={busy} onChange={e=>setConfirmed(e.target.checked)} /> Potvrzuji tuto změnu v OBS.</label>
      <button type="button" className="primary-button" disabled={busy||!confirmed} onClick={()=>void execute()}>{action==='scene'?'Přepnout scénu':action==='audio_on'?'Zapnout zvuk':action==='audio_off'?'Vypnout zvuk':action==='fit_visual'?'Umístit přes celé plátno':'Přizpůsobit rozměry'}</button></div>}
    {busy&&<p role="status">Ověřuji OBS…</p>}{message&&<p role="status">{message}</p>}
  </div>
}
