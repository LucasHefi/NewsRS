import { strict as assert } from 'node:assert'
import { test } from 'node:test'
import { historySegments, isHistorySampleSeries } from '../src/historySegments.ts'
const sample = (s, cpu) => ({observed_at:new Date(Date.UTC(2026,10,13,0,0,s)).toISOString(),cpu,ram:null,gpu:null})
test('a missed observation and an unavailable value break the line', () => {
  const segments = historySegments([sample(0,10),sample(10,20),sample(30,30),sample(40,null),sample(50,50)], 'cpu')
  assert.deepEqual(segments.map(x => x.length),[2,1,1])
})
test('empty history and unavailable metric produce no invented zero', () => {
  assert.deepEqual(historySegments([], 'cpu'),[])
  assert.deepEqual(historySegments([sample(0,null)], 'cpu'),[])
})

test('rejects out-of-order, duplicate and invalid observations', () => {
  assert.equal(isHistorySampleSeries([sample(0, 10), sample(10, 20)]), true)
  assert.equal(isHistorySampleSeries([sample(10, 10), sample(0, 20)]), false)
  assert.equal(isHistorySampleSeries([sample(10, 10), sample(10, 20)]), false)
  assert.equal(isHistorySampleSeries([sample(0, 101)]), false)
  assert.equal(isHistorySampleSeries([sample(0, null), null]), false)
})
