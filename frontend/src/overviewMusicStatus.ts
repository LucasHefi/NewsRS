import {canonicalId} from './playlistValidation.ts'
import type {MusicProgressStage} from './musicProgress.ts'

export type ActiveJob = { id:string; title:string; status:'running'|'cancel_requested'; engine:string; model:string; progress:number|null; progress_stage?:MusicProgressStage|null; steps:number; duration_seconds:number }
export type MusicStatus = { active:ActiveJob[]; waiting:number }
const stages = ['nar_steps','ace_preparing','ace_generating','ace_decoding','ace_finishing']

/** The queue summary is a single observation; invalid data must not appear as an empty or healthy queue. */
export function isMusicStatus(value:unknown):value is MusicStatus {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const candidate = value as MusicStatus
  if (!Array.isArray(candidate.active) || candidate.active.length > 20 || !Number.isSafeInteger(candidate.waiting) || candidate.waiting < 0) return false
  const ids = new Set<string>()
  return candidate.active.every(item => {
    if (!item || !canonicalId(item.id) || ids.has(item.id) || typeof item.title !== 'string' || typeof item.engine !== 'string' || typeof item.model !== 'string' ||
        !['running','cancel_requested'].includes(item.status) || !Number.isSafeInteger(item.steps) || item.steps < 1 ||
        !Number.isSafeInteger(item.duration_seconds) || item.duration_seconds < 1 ||
        !(item.progress_stage == null || stages.includes(item.progress_stage)) ||
        !(item.progress === null || (typeof item.progress === 'number' && Number.isFinite(item.progress) && item.progress >= 0 && item.progress <= 1))) return false
    ids.add(item.id)
    return true
  })
}
