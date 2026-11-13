import {test} from 'node:test'
import assert from 'node:assert/strict'
import {isMusicStatus} from '../src/overviewMusicStatus.ts'
const job={id:'00000000-0000-4000-8000-000000000001',title:'Test',engine:'yue2',model:'test',status:'running',progress:0.5,progress_stage:'nar_steps',steps:32,duration_seconds:45}
test('queue accepts valid and empty observations and rejects invalid or duplicate jobs',()=>{
 assert(isMusicStatus({active:[],waiting:0}))
 assert(isMusicStatus({active:[job],waiting:1}))
 for(const value of [
  {active:[job,job],waiting:0},{active:[{...job,id:'invalid'}],waiting:0},
  {active:[{...job,steps:0}],waiting:0},{active:[{...job,steps:NaN}],waiting:0},
  {active:[{...job,duration_seconds:0}],waiting:0},{active:[{...job,progress_stage:'unexpected'}],waiting:0},
  {active:[{...job,progress:Infinity}],waiting:0},{active:[{...job,status:'queued'}],waiting:0},
  {active:[job],waiting:Number.MAX_SAFE_INTEGER+1},{active:Array(21).fill(job),waiting:0},
 ]) assert.equal(isMusicStatus(value),false)
})
