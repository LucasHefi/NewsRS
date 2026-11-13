import { test } from 'node:test'
import assert from 'node:assert/strict'
import { playlistDuration, remainingPlaylist } from '../src/playlistDuration.ts'
const entry = (id, duration, valid = true) => ({ id, duration_seconds: duration, approved: valid, file_present: true, source_current: true, lyric_current: true })
const list = [entry('a', 100), entry('b', 50), entry('c', 25, false)]
test('remaining pass uses actual player position and skips only when enabled', () => {
  assert.equal(remainingPlaylist(list, 'a', 20, 100, false), null)
  assert.deepEqual(remainingPlaylist(list, 'a', 20, 100, true), { seconds: 130, skipped: 1 })
  assert.deepEqual(remainingPlaylist(list, 'b', 10, 50, true), { seconds: 40, skipped: 1 })
})
test('unknown or inconsistent player state does not produce an estimate', () => {
  for (const [id, position, duration] of [['missing', 0, 100], ['a', 0, null], ['a', -1, 100], ['a', 102, 100], ['a', 0, Infinity]]) {
    assert.equal(remainingPlaylist(list, id, position, duration, true), null)
  }
})
test('unknown future duration does not masquerade as zero; skipped items need no duration', () => {
  assert.equal(remainingPlaylist([entry('a', 100), entry('b', 0)], 'a', 20, 100, true), null)
  assert.equal(remainingPlaylist([entry('a', 100), entry('b', NaN)], 'a', 20, 100, true), null)
  assert.deepEqual(remainingPlaylist([entry('a', 100), entry('b', 0, false)], 'a', 20, 100, true), { seconds: 80, skipped: 1 })
})

test('an invalid or revoked current entry makes the estimate unknown', () => {
  for (const field of ['approved','file_present','source_current','lyric_current']) {
    const current = { ...entry('a', 100), [field]: false }
    assert.equal(remainingPlaylist([current, entry('b', 50)], 'a', 20, 100, true), null)
  }
})
test('an empty playlist is zero; unknown recorded durations remain unknown', () => {
  assert.equal(playlistDuration([]), 0)
  assert.equal(playlistDuration([entry('a', 100),entry('b', 50)]), 150)
  for (const duration of [0, -1, NaN, Infinity]) assert.equal(playlistDuration([entry('a', duration)]), null)
})
