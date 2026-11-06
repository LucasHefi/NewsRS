import test from 'node:test'
import assert from 'node:assert/strict'
import { compareAlertLevels, notificationText } from '../src/localNotifications.ts'
import { parseLiveEffect, liveEffectMessage } from '../src/liveEffectAlert.ts'
import { parseLiveAudio, liveAudioMessage } from '../src/liveAudioAlert.ts'

const baseline = { backend: 'ok', disk: 'ok', feeds: 'ok', jobs: 'ok', gpu_temperature: 'unknown', obs_direct: 'unknown', obs_background: 'unknown', live_vst3: 'unknown', live_audio: 'unknown' }
const update = (before, patch) => compareAlertLevels(before, { ...before, ...patch })

test('new, escalating, persistent, downgraded and no-longer-reported states', () => {
  let { next, changes } = update(baseline, { disk: 'warning', feeds: 'warning' })
  assert.deepEqual(changes.map(item => [item.key, item.kind]), [['disk', 'new'], ['feeds', 'new']])
  ;({ next, changes } = update(next, { disk: 'warning', feeds: 'warning' }))
  assert.deepEqual(changes, [])
  ;({ next, changes } = update(next, { disk: 'critical' }))
  assert.deepEqual(changes.map(item => [item.key, item.kind]), [['disk', 'worse']])
  ;({ next, changes } = update(next, { disk: 'warning' }))
  assert.deepEqual(changes.map(item => [item.key, item.kind]), [['disk', 'lower']])
  ;({ next, changes } = update(next, { disk: 'ok', feeds: 'ok' }))
  assert.deepEqual(changes.map(item => [item.key, item.kind]), [['disk', 'cleared'], ['feeds', 'cleared']])
  assert.match(notificationText(changes).body, /V poslední kontrole již nejsou hlášena/)
})

test('unavailable checks never count as recovered or erase previous severity', () => {
  let { next } = update(baseline, { disk: 'critical', gpu_temperature: 'warning', obs_direct: 'warning' })
  const original = next
  const lost = update(next, { backend: 'warning', disk: 'unknown', gpu_temperature: 'unknown', obs_direct: 'unknown' })
  assert.deepEqual(lost.changes.map(item => item.key), ['backend'])
  assert.equal(lost.next.disk, original.disk)
  assert.equal(lost.next.gpu_temperature, original.gpu_temperature)
  assert.equal(lost.next.obs_direct, original.obs_direct)
  const returned = update(lost.next, { backend: 'ok', disk: 'critical', gpu_temperature: 'warning', obs_direct: 'warning' })
  assert.deepEqual(returned.changes.map(item => [item.key, item.kind]), [['backend', 'cleared']])
})

test('newly available observations can report a problem without claiming unknown states were healthy', () => {
  const { changes } = update(baseline, { gpu_temperature: 'critical', obs_direct: 'warning' })
  assert.deepEqual(changes.map(item => item.kind), ['new', 'new'])
  const text = notificationText(changes)
  assert.match(text.body, /teplota GPU \(kritické\)/)
  assert.match(text.body, /sledování OBS/)
  assert(!text.body.includes('http'))
})

test('independent OBS monitors do not clear each other when one stops', () => {
  const active = update(baseline, { obs_direct: 'warning', obs_background: 'ok' })
  const stopped = update(active.next, { obs_direct: 'unknown', obs_background: 'ok' })
  assert.deepEqual(stopped.changes, [])
  assert.equal(stopped.next.obs_direct, 'warning')
  const recovered = update(stopped.next, { obs_direct: 'ok', obs_background: 'ok' })
  assert.deepEqual(recovered.changes.map(item => [item.key, item.kind]), [['obs_direct', 'cleared']])
  const backgroundIssue = update(recovered.next, { obs_background: 'warning' })
  const backgroundStopped = update(backgroundIssue.next, { obs_direct: 'ok', obs_background: 'unknown' })
  assert.deepEqual(backgroundStopped.changes, [])
  assert.equal(backgroundStopped.next.obs_background, 'warning')
})

test('VST3 failures and clipping are distinct from unavailable or malformed observations', () => {
  const active = {state:'active', latency_frames:0, clipped_samples:0}
  assert.equal(liveEffectMessage(parseLiveEffect(active)), null)
  assert.match(liveEffectMessage(parseLiveEffect({...active, state:'fallback'})), /přímý zvuk/)
  assert.match(liveEffectMessage(parseLiveEffect({...active, state:'failed'})), /selhání/)
  assert.match(liveEffectMessage(parseLiveEffect({...active, clipped_samples:1})), /přebuzené/)
  assert.equal(liveEffectMessage(parseLiveEffect({state:'unavailable'})), null)
  for (const bad of [{...active,clipped_samples:-1}, {...active,latency_frames:Infinity}, {state:'active'}, {state:'other'}])
    assert.throws(()=>parseLiveEffect(bad))
  const warned=update(baseline,{live_vst3:'warning'})
  const lost=update(warned.next,{live_vst3:'unknown'})
  assert.equal(lost.next.live_vst3,'warning')
  assert.deepEqual(lost.changes,[])
  assert.equal(update(lost.next,{live_vst3:'ok'}).changes[0].kind,'cleared')
})

test('live audio distinguishes waiting, failure and skipped items from unknown state', () => {
  const entry='00000000-0000-0000-0000-000000000001'
  const base={state:'ready',phase:'sending',entry_id:entry,skipped:0,last_skipped_entry_id:null}
  assert.equal(liveAudioMessage(parseLiveAudio(base)),null)
  assert.match(liveAudioMessage(parseLiveAudio({...base,skipped:1,last_skipped_entry_id:entry})),/přeskočil/)
  for (const phase of ['waiting','waiting_invalid','busy','failed'])
    assert.ok(liveAudioMessage(parseLiveAudio({...base,phase,entry_id:null})))
  assert.equal(liveAudioMessage(parseLiveAudio({state:'unavailable'})),null)
  for (const bad of [{...base,skipped:1}, {...base,entry_id:null}, {...base,phase:'waiting'}, {...base,skipped:1001}])
    assert.throws(()=>parseLiveAudio(bad))
  const warned=update(baseline,{live_audio:'warning'})
  const lost=update(warned.next,{live_audio:'unknown'})
  assert.equal(lost.next.live_audio,'warning')
  assert.deepEqual(lost.changes,[])
})
