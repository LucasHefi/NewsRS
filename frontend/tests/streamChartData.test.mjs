import test from 'node:test'
import assert from 'node:assert/strict'
import { updateLiveSamples, ambiguousBucketStarts, bucketMarkerX, historyBucketsWithinWindow } from '../src/streamChartData.ts'

const watch = (time, bitrate) => ({phase:'watching', snapshot:{checked_at:new Date(time).toISOString()}, bitrateKbps:bitrate})
test('stale and failed observations introduce one gap and recovery starts a new segment', () => {
  let samples=updateLiveSamples([],watch(100000,1200),100000,true)
  samples=updateLiveSamples(samples,watch(105000,1400),105000,true)
  samples=updateLiveSamples(samples,watch(105000,1400),145001,false)
  assert.deepEqual(samples.map(x=>x.bitrate),[1200,1400,null])
  assert.strictEqual(updateLiveSamples(samples,watch(105000,1400),150000,false),samples)
  samples=updateLiveSamples(samples,watch(151000,1300),151000,true)
  assert.deepEqual(samples.map(x=>x.bitrate),[1200,1400,null,1300])
  samples=updateLiveSamples(samples,{phase:'retrying',snapshot:null,bitrateKbps:null},152000,false)
  assert.equal(samples.at(-1).bitrate,null)
  assert.deepEqual(updateLiveSamples(samples,{phase:'idle',snapshot:null,bitrateKbps:null},153000,false),[])
})
test('a backwards clock or delayed observation starts a new ordered series', () => {
  const before=[{time:200000,bitrate:5},{time:240000,bitrate:null}]
  assert.deepEqual(updateLiveSamples(before,watch(230000,10),240001,true),[{time:230000,bitrate:10}])
})
test('a resumed tab cannot visually bridge observations it never rendered', () => {
  const first=updateLiveSamples([],watch(100000,1200),100000,true)
  const resumed=updateLiveSamples(first,watch(160000,1300),160000,true)
  assert.deepEqual(resumed,[{time:100000,bitrate:1200},{time:100001,bitrate:null},{time:160000,bitrate:1300}])
  assert.deepEqual(updateLiveSamples(first,watch(115000,1300),115000,true).map(x=>x.bitrate),[1200,1300])
  assert.deepEqual(updateLiveSamples(first,watch(160000,null),160000,true).map(x=>x.bitrate),[1200,null])
  assert.deepEqual(updateLiveSamples(resumed,watch(165000,1400),165000,true).map(x=>x.bitrate),[1200,null,1300,1400])
})
test('only shared intervals are ambiguous regardless of offset representation', () => {
  const samples=[{start:'2026-11-11T12:00:00Z'},{start:'2026-11-11T13:00:00+01:00'},{start:'2026-11-11T12:01:00Z'}]
  assert.deepEqual([...ambiguousBucketStarts(samples)],[String(Date.parse(samples[0].start))])
})

test('bucket marker is a point within the visible portion, including clipped edge intervals', () => {
  assert.equal(bucketMarkerX(0, 100, 0, 1000), 30)
  assert.equal(bucketMarkerX(-50, 100, 0, 1000), 15)
  assert.equal(bucketMarkerX(950, 100, 0, 1000), 585)
})

test('history accepts only buckets intersecting the requested window and server clock tolerance', () => {
  const end='2026-11-13T12:00:57Z'
  const point=start=>({start})
  assert.equal(historyBucketsWithinWindow([point('2026-11-13T11:00:00Z'),point('2026-11-13T12:01:00Z')],end,60,60),true)
  assert.equal(historyBucketsWithinWindow([point('2026-11-13T10:59:00Z')],end,60,60),false)
  assert.equal(historyBucketsWithinWindow([point('2026-11-13T12:02:00Z')],end,60,60),false)
  assert.equal(historyBucketsWithinWindow([point('invalid')],end,60,60),false)
})
