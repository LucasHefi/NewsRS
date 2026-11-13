import assert from 'node:assert/strict'
import {priorities} from '../src/overviewPriority.ts'
const valid={duration_seconds:30,approved:true,file_present:true,source_current:true,lyric_current:true}
assert.deepEqual(priorities(null,null,null),[])
assert.deepEqual(priorities([], {entries:[valid]}, {active:[],waiting:0}),[])
const items=priorities([{key:'feeds',severity:'warning',count:2},{key:'disk',severity:'critical',count:1}],
  {entries:[valid,{...valid,source_current:false},{...valid,file_present:false}]},
  {active:[{title:'Test',status:'cancel_requested'}],waiting:1})
assert.deepEqual(items.map(x=>x.id),['alert-disk','playlist-invalid','alert-feeds','jobs-active','jobs-waiting'])
assert.match(items[1].text, /2/)
assert.match(priorities([], {entries:[valid,{...valid,duration_seconds:0}]}, null)[0].text, /1/)
assert.match(priorities([], {entries:[valid,{...valid,duration_seconds:NaN}]}, null)[0].text, /1/)
assert.match(items[3].text, /Fronta hlásí čekání na zastavení/)
assert.equal(items[3].queueFilter, 'cancel_requested')
assert.match(items[4].text, /Čekající hudební úlohy: 1/)
assert.equal(priorities([],null,{active:[],waiting:3})[0].id,'jobs-waiting')
console.log('overview priorities: ok')
