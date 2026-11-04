import test from 'node:test'
import assert from 'node:assert/strict'
import { PlaybackWatchdog } from '../src/playbackWatchdog.ts'

test('a visible playing clock must remain still for twenty observed seconds', () => {
  const w = new PlaybackWatchdog()
  for (const time of [0, 5000, 10000, 15000]) assert.equal(w.sample(time, 4, true, true), false)
  assert.equal(w.sample(20000, 4, true, true), true)
})

test('progress, seeks, pause, hidden tabs and delayed timers reset the observation', () => {
  const w = new PlaybackWatchdog()
  assert.equal(w.sample(0, 1, true, true), false)
  assert.equal(w.sample(10000, 1.1, true, true), false)
  assert.equal(w.sample(20000, 0, true, true), false) // seek backwards
  assert.equal(w.sample(25000, 0, false, true), false)
  assert.equal(w.sample(50000, 0, true, true), false)
  assert.equal(w.sample(55000, 0, true, false), false)
  assert.equal(w.sample(60000, 0, true, true), false)
  assert.equal(w.sample(90000, 0, true, true), false) // delayed timer
  assert.equal(w.sample(95000, Number.NaN, true, true), false)
  assert.equal(w.sample(100000, 0, true, true), false)
})
