import {canonicalId} from './playlistValidation.ts'

export type PlaylistEntry = { id:string; title:string; duration_seconds:number; approved:boolean; file_present:boolean; source_current:boolean; lyric_current:boolean }
export type PlaylistPreview = { total:number; current_found:boolean; entries:PlaylistEntry[] }

/** The preview API counts entries after the current item and returns at most three. */
export function isPlaylistPreview(value:unknown):value is PlaylistPreview {
  if(!value||typeof value!=='object'||Array.isArray(value))return false
  const row=value as PlaylistPreview
  if(!Number.isSafeInteger(row.total)||row.total<0||row.total>1000||typeof row.current_found!=='boolean'||!Array.isArray(row.entries)||row.entries.length!==Math.min(row.total,3)||(!row.current_found&&row.total!==0))return false
  const ids=new Set<string>()
  return row.entries.every(item=>{
    if(!item||!canonicalId(item.id)||ids.has(item.id)||typeof item.title!=='string'||typeof item.duration_seconds!=='number'||!Number.isFinite(item.duration_seconds)||item.duration_seconds<0||![item.approved,item.file_present,item.source_current,item.lyric_current].every(v=>typeof v==='boolean'))return false
    ids.add(item.id);return true
  })
}
export function isInitialPlaylistPreview(value:unknown):value is PlaylistPreview {
  return isPlaylistPreview(value)&&value.current_found
}

export type WorkflowStatus = { selected_articles:number; approved_lyrics:number; lyric_documents:number; track_records:number; playlist_entries:number }
export function isWorkflowStatus(value:unknown):value is WorkflowStatus {
  if(!value||typeof value!=='object'||Array.isArray(value))return false
  const row=value as WorkflowStatus
  return [row.selected_articles,row.approved_lyrics,row.lyric_documents,row.track_records,row.playlist_entries].every(count=>Number.isSafeInteger(count)&&count>=0)&&row.approved_lyrics<=row.lyric_documents
}
