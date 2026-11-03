import test from 'node:test'
import assert from 'node:assert/strict'
import { candidateIndices, chooseEntry, Unplayable } from '../src/playlistRules.ts'

test('order follows playlist, with at most one bounded repeat cycle', () => {
  assert.deepEqual(candidateIndices(3, null, true), [0, 1, 2])
  assert.deepEqual(candidateIndices(3, 1, false), [2])
  assert.deepEqual(candidateIndices(3, 1, true), [2, 0, 1])
  assert.deepEqual(candidateIndices(1, 0, false), [])
  assert.deepEqual(candidateIndices(1, 0, true), [0])
  assert.throws(() => candidateIndices(1001, null, true))
  assert.throws(() => candidateIndices(0, 0, true))
})

test('starting from a selected item follows current order and bounds wrapping', async () => {
  assert.deepEqual(candidateIndices(4, null, false, 2), [2, 3])
  assert.deepEqual(candidateIndices(4, null, true, 2), [2, 3, 0, 1])
  assert.throws(() => candidateIndices(4, 0, true, 2))
  assert.throws(() => candidateIndices(2, null, false, 2))
  const seen = []
  const result = await chooseEntry(['a', 'b', 'c'], null, true, true,
    async item => { seen.push(item); if (item !== 'a') throw new Unplayable(); return 'playing' }, () => false, 1)
  assert.deepEqual(seen, ['b', 'c', 'a'])
  assert.deepEqual(result, { played: true, skipped: 2, phase: 'playing' })
})

test('invalid entries stop by default; opt-in skips to first playable entry', async () => {
  const seen = []
  const play = async item => { seen.push(item); if (item < 2) throw new Unplayable(); return 'playing' }
  await assert.rejects(chooseEntry([0, 1, 2], null, false, false, play, () => false), Unplayable)
  seen.length = 0
  const result = await chooseEntry([0, 1, 2], null, false, true, play, () => false)
  assert.deepEqual(seen, [0, 1, 2]); assert.deepEqual(result, { played: true, skipped: 2, phase: 'playing' })
})

test('all invalid entries are tried once even with repeat enabled', async () => {
  const seen = []
  await assert.rejects(chooseEntry(['a', 'b'], 0, true, true, async item => { seen.push(item); throw new Unplayable() }, () => false), /Žádnou z 2/)
  assert.deepEqual(seen, ['b', 'a'])
})

test('network and other unexpected failures are never skipped', async () => {
  const seen = []
  await assert.rejects(chooseEntry([0, 1], null, false, true, async item => { seen.push(item); throw new Error('offline') }, () => false), /offline/)
  assert.deepEqual(seen, [0])
})

test('stop and paused autoplay do not advance to later entries', async () => {
  let stopped = false; const seen = []
  const stoppedResult = await chooseEntry([0, 1], null, false, true, async item => { seen.push(item); stopped = true; throw new Unplayable() }, () => stopped)
  assert.equal(stoppedResult.phase, 'cancelled'); assert.deepEqual(seen, [0])
  const paused = await chooseEntry([0, 1], null, false, true, async () => 'paused', () => false)
  assert.deepEqual(paused, { played: true, skipped: 0, phase: 'paused' })
})
