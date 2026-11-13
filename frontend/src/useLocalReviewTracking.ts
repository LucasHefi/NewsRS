import {useState} from 'react'
import {apiRequest} from './api'

type Pending={request_id:string;status:'pending'}
type Saved<T>={item:T;accept:boolean}
type RecordValue={request_id:string;status:string}
export function validLocalReview(value:unknown):boolean{
 if(!value||typeof value!=='object'||Array.isArray(value))return false
 const r=value as Record<string,unknown>,created=r.created_at,expires=r.expires_at,delivered=r.delivered_at,resolved=r.resolved_at,code=r.result_code,status=r.status
 const stamp=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v)&&v>=0
 if(!stamp(created)||!stamp(expires)||expires-created!==300)return false
 if(delivered!==null&&(!stamp(delivered)||delivered<created))return false
 if(resolved!==null&&(!stamp(resolved)||resolved<created))return false
 if(!['pending','ready','delivered','completed','failed','rejected','expired','uncertain'].includes(String(status)))return false
 if((delivered!==null)!==['delivered','completed','failed','uncertain'].includes(String(status)))return false
 if((resolved!==null)!==['completed','failed','rejected','expired','uncertain'].includes(String(status)))return false
 return status==='completed'?code==='applied':status==='failed'?(code==='changed'||code==='unavailable'):code===null
}
const labels:Record<string,string>={ready:'Příkaz čeká na předání; výsledek zatím není znám.',delivered:'Příkaz byl předán; výsledek zatím není znám.',completed:'Příkaz byl potvrzen přehrávačem jako provedený.',failed:'Přehrávač oznámil, že příkaz neprovedl.',rejected:'Návrh byl zamítnut.',expired:'Platnost návrhu vypršela.',uncertain:'Výsledek po přerušení není jistý.',pending:'Žádost stále čeká; rozhodnutí může ještě doběhnout.'}
export function useLocalReviewTracking<T extends Pending>(key:string,path:string,isPending:(value:unknown)=>value is T,same:(value:unknown,item:T)=>value is RecordValue){
 const inspect=()=>{let raw:string|null;try{raw=sessionStorage.getItem(key)}catch{return {item:null as Saved<T>|null,invalid:true,unavailable:true}};if(raw===null)return {item:null as Saved<T>|null,invalid:false,unavailable:false};try{const value:unknown=JSON.parse(raw);const record=value as Saved<T>;return record&&typeof record.accept==='boolean'&&isPending(record.item)?{item:record,invalid:false,unavailable:false}:{item:null,invalid:true,unavailable:false}}catch{return {item:null as Saved<T>|null,invalid:true,unavailable:false}}}
 const [initial]=useState(inspect)
 const [tracking,setTracking]=useState<Saved<T>|null>(initial.item),[invalid,setInvalid]=useState(initial.invalid),[unavailable,setUnavailable]=useState(initial.unavailable),[saved,setSaved]=useState(!!initial.item),[checking,setChecking]=useState(false),[message,setMessage]=useState('')
 const store=(value:Saved<T>|null)=>{try{if(value){const encoded=JSON.stringify(value);sessionStorage.setItem(key,encoded);return sessionStorage.getItem(key)===encoded}sessionStorage.removeItem(key);return sessionStorage.getItem(key)===null}catch{return false}}
 const begin=(item:T,accept:boolean)=>{const value={item,accept},encoded=JSON.stringify(value);try{sessionStorage.setItem(key,encoded);if(sessionStorage.getItem(key)!==encoded)throw Error()}catch{setInvalid(true);setUnavailable(true);setMessage('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.');return false}setSaved(true);setTracking(value);setMessage('');return true}
 const clear=()=>{if(!store(null))return false;setTracking(null);setSaved(false);setInvalid(false);setMessage('');return true}
 const retry=()=>{const result=inspect();setTracking(result.item);setSaved(!!result.item);setInvalid(result.invalid);setUnavailable(result.unavailable);setMessage(result.unavailable?'Úložiště je nadále nedostupné.':result.invalid?'Záznam sledování nelze přečíst.':'Úložiště bylo znovu načteno.')}
 const lookup=async()=>{if(!tracking||checking)return false;setChecking(true);setMessage('');try{const value:unknown=await(await apiRequest(`${path}/${tracking.item.request_id}`,{cache:'no-store',signal:AbortSignal.timeout(10000)})).json();if(!same(value,tracking.item)||!Object.hasOwn(labels,value.status))throw Error();const text=labels[value.status];if(['completed','failed','rejected','expired'].includes(value.status)){if(!clear())throw Error();setMessage(`${text} Žádost ${value.request_id}.`);return true}else{setMessage(`${text} Sledování pokračuje.`);return false}}catch{setMessage('Výsledek žádosti nelze ověřit; sledování pokračuje.');return false}finally{setChecking(false)}}
 return {tracking,invalid,unavailable,saved,checking,message,begin,clear,retry,lookup}
}
