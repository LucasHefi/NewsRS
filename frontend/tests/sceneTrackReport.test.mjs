import test from 'node:test'
import assert from 'node:assert/strict'
import { parseCurrentTrack } from '../src/sceneTrackReport.ts'

test('a fresh playback report has a fixed expiration based on its observation', () => {
  const report = { title: 'Píseň', source_title: 'Zdroj', reported_at: 1000 }
  assert.deepEqual(parseCurrentTrack(report, 1005000), { title: 'Píseň', source: 'Zdroj', expiresAt: 1009000 })
  assert.equal(parseCurrentTrack(report, 1009000), null)
  assert.equal(parseCurrentTrack(report, 1012000), null)
})

test('unknown, invalid or implausibly future reports never produce a title', () => {
  for (const report of [null, {}, { title:'x', source_title:'y' }, { title:'x', source_title:'y', reported_at:Infinity },
                        { title:'x', source_title:'y', reported_at:1002 }, { title:'', source_title:'y', reported_at:1000 }]) {
    assert.equal(parseCurrentTrack(report, 1000000), null)
  }
  assert.equal(parseCurrentTrack({ title:'x', source_title:'', reported_at:1000 }, NaN), null)
})
