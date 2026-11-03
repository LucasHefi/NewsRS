import test from 'node:test'
import assert from 'node:assert/strict'
import { compareAlertLevels, notificationText } from '../src/localNotifications.ts'

const baseline = { backend: 'ok', disk: 'ok', feeds: 'ok', jobs: 'ok', gpu_temperature: 'unknown', obs: 'unknown' }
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
  let { next } = update(baseline, { disk: 'critical', gpu_temperature: 'warning', obs: 'warning' })
  const original = next
  const lost = update(next, { backend: 'warning', disk: 'unknown', gpu_temperature: 'unknown', obs: 'unknown' })
  assert.deepEqual(lost.changes.map(item => item.key), ['backend'])
  assert.equal(lost.next.disk, original.disk)
  assert.equal(lost.next.gpu_temperature, original.gpu_temperature)
  assert.equal(lost.next.obs, original.obs)
  const returned = update(lost.next, { backend: 'ok', disk: 'critical', gpu_temperature: 'warning', obs: 'warning' })
  assert.deepEqual(returned.changes.map(item => [item.key, item.kind]), [['backend', 'cleared']])
})

test('newly available observations can report a problem without claiming unknown states were healthy', () => {
  const { changes } = update(baseline, { gpu_temperature: 'critical', obs: 'warning' })
  assert.deepEqual(changes.map(item => item.kind), ['new', 'new'])
  const text = notificationText(changes)
  assert.match(text.body, /teplota GPU \(kritické\)/)
  assert.match(text.body, /sledování OBS/)
  assert(!text.body.includes('http'))
})
