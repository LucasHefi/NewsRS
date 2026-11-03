import test from 'node:test'
import assert from 'node:assert/strict'
import { compareObsVideo } from '../src/obsVideoCompare.ts'

const draft = { width: 1920, height: 1080, fps_numerator: 30000, fps_denominator: 1001 }
const snapshot = { width: 1920, height: 1080, fps_numerator: 60000, fps_denominator: 2002 }

test('compares ratios exactly rather than rounding similar frame rates', () => {
  assert.deepEqual(compareObsVideo(draft, snapshot), { resolution: 'same', fps: 'same' })
  assert.deepEqual(compareObsVideo(draft, { ...snapshot, fps_numerator: 30, fps_denominator: 1 }), { resolution: 'same', fps: 'different' })
  assert.deepEqual(compareObsVideo({ ...draft, width: 1280, height: 720 }, snapshot), { resolution: 'different', fps: 'same' })
})

test('missing or invalid values remain unknown independently', () => {
  assert.deepEqual(compareObsVideo(draft, null), { resolution: 'unknown', fps: 'unknown' })
  assert.deepEqual(compareObsVideo({ ...draft, width: NaN }, snapshot), { resolution: 'unknown', fps: 'same' })
  assert.deepEqual(compareObsVideo({ ...draft, fps_denominator: 0 }, snapshot), { resolution: 'same', fps: 'unknown' })
})
