import test from 'node:test'
import assert from 'node:assert/strict'
import { ObsMonitor } from '../src/obsMonitor.ts'
import { updateLiveSamples } from '../src/streamChartData.ts'

const tick = async () => { for (let n = 0; n < 4; n++) await new Promise(resolve => setImmediate(resolve)) }
const snapshot = { port: 4455, obs_version: '33', websocket_version: '5', active: true, reconnecting: false, duration_ms: 1,
  output_bytes: 10, skipped_frames: 0, total_frames: 30, current_scene: 'Studio', scenes: ['Studio'], scenes_truncated: false,
  width: 1920, height: 1080, fps_numerator: 30, fps_denominator: 1, checked_at: '2026-11-02T12:00:00Z' }
const success = () => new Response(JSON.stringify(snapshot), { status: 200, headers: { 'Content-Type': 'application/json' } })

function harness(answers) {
  const changes = [], calls = [], timers = []
  let now = 0
  const deps = {
    request: (...args) => { calls.push(args); const answer = answers.shift(); return typeof answer === 'function' ? answer(...args) : Promise.resolve(answer) },
    schedule: (fn, ms) => { const timer = { fn, ms }; timers.push(timer); return timer },
    cancel: timer => { const at = timers.indexOf(timer); if (at >= 0) timers.splice(at, 1) },
    now: () => now,
  }
  const monitor = new ObsMonitor(value => changes.push(value), deps)
  return { monitor, changes, calls, timers, current: () => changes.at(-1), run: () => { const timer = timers.shift(); now += timer.ms; timer.fn() }, advance: ms => { now += ms } }
}

test('explicit monitoring reconnects with backoff, clears stale data, and stops', async () => {
  const h = harness([success(), () => Promise.reject(new TypeError('offline')), () => Promise.reject(new TypeError('offline')), success()])
  assert.equal(h.calls.length, 0)
  h.monitor.start(4455, 'test-password', true)
  await tick()
  assert.equal(h.current().phase, 'watching'); assert.equal(h.current().snapshot.active, true)
  assert.equal(h.timers[0].ms, 5000)
  h.run(); await tick()
  assert.equal(h.current().phase, 'retrying'); assert.equal(h.current().snapshot, null); assert.equal(h.timers[0].ms, 5000)
  h.run(); await tick(); assert.equal(h.timers[0].ms, 10000)
  h.run(); await tick(); assert.equal(h.current().phase, 'watching'); assert.equal(h.timers[0].ms, 5000)
  h.monitor.stop(); assert.equal(h.current().phase, 'idle'); assert.equal(h.timers.length, 0)
  assert.ok(!JSON.stringify(h.changes).includes('test-password'))
  assert.ok(h.calls.every(([url, options]) => url === '/api/v1/obs/check' && options.method === 'POST'))
})

test('inactive after active persists through retries and clears after activity or stop', async () => {
  const answer = active => new Response(JSON.stringify({ ...snapshot, active }), { status: 200 })
  const h = harness([answer(false), answer(true), () => Promise.reject(new TypeError('offline')), answer(false), answer(false), answer(true), answer(false)])
  h.monitor.start(4455, 'secret', true); await tick(); assert.equal(h.current().inactiveAfterActive, false)
  h.run(); await tick(); assert.equal(h.current().inactiveAfterActive, false)
  h.run(); await tick(); assert.equal(h.current().phase, 'retrying')
  h.run(); await tick(); assert.equal(h.current().inactiveAfterActive, true)
  h.run(); await tick(); assert.equal(h.current().inactiveAfterActive, true)
  h.run(); await tick(); assert.equal(h.current().inactiveAfterActive, false)
  h.run(); await tick(); assert.equal(h.current().inactiveAfterActive, true)
  h.monitor.stop(); assert.equal(h.current().inactiveAfterActive, false)
})

test('authentication and protocol failures stop without retrying credentials', async () => {
  for (const code of ['authentication', 'authentication_required', 'invalid_response']) {
    const h = harness([new Response('{}', { status: 502, headers: { 'X-NewsRS-Obs-Error': code } })])
    h.monitor.start(4455, 'secret', true); await tick()
    assert.equal(h.current().phase, 'error'); assert.equal(h.current().snapshot, null); assert.equal(h.current().repeat, false)
    assert.equal(h.timers.length, 0); assert.ok(!JSON.stringify(h.changes).includes('secret'))
  }
})

test('stop cancels a pending request and ignores its late result', async () => {
  let finish
  const h = harness([() => new Promise(resolve => { finish = resolve })])
  h.monitor.start(4455, 'secret', true)
  const signal = h.calls[0][1].signal
  h.monitor.stop(); assert.equal(signal.aborted, true)
  finish(success()); await tick()
  assert.equal(h.current().phase, 'idle'); assert.equal(h.current().snapshot, null); assert.equal(h.timers.length, 0)
})

test('resuming monitoring clears old state, refreshes immediately, and ignores an older response', async () => {
  let finish
  const h = harness([success(), () => new Promise(resolve => { finish = resolve }), success()])
  h.monitor.start(4455, 'secret', true); await tick()
  h.run(); await tick()
  const oldSignal = h.calls[1][1].signal
  h.monitor.resume()
  assert.equal(oldSignal.aborted, true)
  assert.equal(h.current().phase, 'checking'); assert.equal(h.current().snapshot, null)
  assert.equal(h.current().bitrateKbps, null); assert.equal(h.calls.length, 3)
  await tick(); assert.equal(h.current().phase, 'watching')
  finish(new Response(JSON.stringify({ ...snapshot, active: false }), { status: 200 }))
  await tick(); assert.equal(h.current().snapshot.active, true); assert.equal(h.timers.length, 1)
  h.monitor.stop()
})

test('resuming does not repeat a one-shot check or restart stopped monitoring', async () => {
  const h = harness([success()])
  h.monitor.start(4455, 'secret', false); await tick()
  h.monitor.resume(); assert.equal(h.calls.length, 1); assert.equal(h.current().phase, 'snapshot')
  h.monitor.stop(); h.monitor.resume(); assert.equal(h.calls.length, 1); assert.equal(h.current().phase, 'idle')
})

test('resuming still detects that a previously active stream became inactive', async () => {
  const inactive = new Response(JSON.stringify({ ...snapshot, active: false }), { status: 200 })
  const h = harness([success(), inactive])
  h.monitor.startBroker(true); await tick()
  h.monitor.resume(); await tick()
  assert.equal(h.current().snapshot.active, false)
  assert.equal(h.current().inactiveAfterActive, true)
  h.monitor.stop()
})

test('one-shot check does not schedule retries or automatic polling', async () => {
  const h = harness([success()])
  h.monitor.start(4455, 'secret', false); await tick()
  assert.equal(h.current().phase, 'snapshot'); assert.equal(h.current().snapshot.current_scene, 'Studio'); assert.equal(h.timers.length, 0)
  const bad = harness([new Response('{bad', { status: 200 })])
  bad.monitor.start(4455, 'secret', true); await tick()
  assert.equal(bad.current().phase, 'error'); assert.equal(bad.timers.length, 0)
})

test('temporary backend or proxy failure can recover', async () => {
  const h = harness([new Response('backend offline', { status: 500 }), success()])
  h.monitor.start(4455, 'secret', true); await tick()
  assert.equal(h.current().phase, 'retrying'); assert.equal(h.current().snapshot, null); assert.equal(h.timers[0].ms, 5000)
  h.run(); await tick(); assert.equal(h.current().phase, 'watching')
  h.monitor.stop()
})

test('broker monitoring sends no credentials, clears stale data and retries', async () => {
  const unavailable = new Response('{}', { status: 502, headers: { 'X-NewsRS-Obs-Error': 'broker_unavailable' } })
  const h = harness([success(), unavailable, success()])
  h.monitor.startBroker(true); await tick()
  assert.equal(h.current().phase, 'watching'); assert.equal(h.current().source, 'broker')
  assert.equal(h.calls[0][0], '/api/v1/obs/broker/check'); assert.equal(h.calls[0][1].body, '{}')
  h.run(); await tick(); assert.equal(h.current().phase, 'retrying'); assert.equal(h.current().snapshot, null)
  h.run(); await tick(); assert.equal(h.current().phase, 'watching'); assert.equal(h.current().snapshot.port, 4455)
  h.monitor.stop(); assert.equal(h.current().source, null)
})

test('total bitrate uses source time and rejects resets, reconnects and long gaps', async () => {
  let index=0
  const answer = overrides => new Response(JSON.stringify({ ...snapshot, checked_at:new Date(Date.parse(snapshot.checked_at)+5000*index++).toISOString(), ...overrides }), { status: 200 })
  const h = harness([
    answer({ duration_ms: 1000, output_bytes: 10, total_frames: 30 }),
    answer({ duration_ms: 6000, output_bytes: 500010, total_frames: 180 }),
    answer({ duration_ms: 10, output_bytes: 1, total_frames: 1 }),
    answer({ duration_ms: 5010, output_bytes: 500001, total_frames: 151 }),
    answer({ duration_ms: 10010, output_bytes: 1000001, total_frames: 301, reconnecting: true }),
    answer({ duration_ms: 15010, output_bytes: 1500001, total_frames: 451 }),
    answer({ duration_ms: 40010, output_bytes: 4000001, total_frames: 1201 }),
  ])
  h.monitor.start(4455, 'secret', true); await tick(); assert.equal(h.current().bitrateKbps, null)
  h.run(); await tick(); assert.equal(h.current().bitrateKbps, 800)
  h.run(); await tick(); assert.equal(h.current().bitrateKbps, null)
  h.run(); await tick(); assert.equal(h.current().bitrateKbps, 800)
  h.run(); await tick(); assert.equal(h.current().bitrateKbps, null)
  h.run(); await tick(); assert.equal(h.current().bitrateKbps, null)
  h.advance(20000); h.run(); await tick(); assert.equal(h.current().bitrateKbps, null)
  h.monitor.stop()
})

test('live bitrate and chart break continuity on independent skipped-frame resets and impossible deltas', async () => {
  let index = 0
  const answer = (skipped, total) => new Response(JSON.stringify({ ...snapshot,
    checked_at:new Date(Date.parse(snapshot.checked_at)+5000*index).toISOString(),
    duration_ms:1000+5000*index, output_bytes:10+500000*index++, skipped_frames:skipped, total_frames:total }), {status:200})
  const h = harness([answer(5,100),answer(6,250),answer(1,400),answer(2,550),answer(202,700),answer(203,30701),answer(204,30851)])
  h.monitor.start(4455, 'secret', true); await tick()
  let chart=[]
  chart=updateLiveSamples(chart,h.current(),Date.parse(h.current().snapshot.checked_at),true)
  for (let i=0;i<6;i++) {
    h.run(); await tick()
    chart=updateLiveSamples(chart,h.current(),Date.parse(h.current().snapshot.checked_at),true)
  }
  assert.deepEqual(chart.map(sample=>sample.bitrate),[null,800,null,800,null,null,800])
  h.monitor.stop()
})

test('optional render stats are retained only when valid and never fabricated', async () => {
  const stats = { active_fps: 29.97, average_render_ms: 4.5, render_skipped_frames: 2, render_total_frames: 1500, output_skipped_frames: 1, output_total_frames: 1499 }
  const reply = render_stats => new Response(JSON.stringify({ ...snapshot, render_stats }), { status: 200 })
  const h = harness([reply({ ...stats, secret: 'must-not-survive' }), reply({ ...stats, active_fps: -1 }), success(), () => Promise.reject(new TypeError('offline'))])
  h.monitor.start(4455, 'secret', true); await tick(); assert.deepEqual(h.current().snapshot.render_stats, stats)
  h.run(); await tick(); assert.equal(h.current().snapshot.render_stats, null)
  h.run(); await tick(); assert.equal(h.current().snapshot.render_stats, null)
  h.run(); await tick(); assert.equal(h.current().snapshot, null); assert.equal(h.current().phase, 'retrying')
  h.monitor.stop()
})

test('delayed and duplicated broker observations do not invent a bitrate', async () => {
  const base=Date.parse(snapshot.checked_at)
  const answer=(time,duration,bytes)=>new Response(JSON.stringify({...snapshot,checked_at:new Date(base+time).toISOString(),duration_ms:duration,output_bytes:bytes}),{status:200})
  const h=harness([answer(0,10000,100000),answer(3000,13000,130000),answer(3000,18000,180000),answer(8000,23000,230000)])
  h.monitor.startBroker(true);await tick()
  h.run();await tick();assert.equal(h.current().bitrateKbps,80)
  h.run();await tick();assert.equal(h.current().bitrateKbps,null)
  h.run();await tick();assert.equal(h.current().bitrateKbps,null)
  h.monitor.stop()
})

test('impossible frame totals are unknown rather than displayed', async () => {
  const invalid = new Response(JSON.stringify({ ...snapshot, skipped_frames: 31, total_frames: 30 }), { status: 200 })
  const h = harness([invalid]); h.monitor.start(4455, 'secret', true); await tick()
  assert.equal(h.current().phase, 'error'); assert.equal(h.current().snapshot, null)
  const stats = { active_fps:30, average_render_ms:2, render_skipped_frames:2, render_total_frames:1, output_skipped_frames:0, output_total_frames:1 }
  const j = harness([new Response(JSON.stringify({...snapshot,render_stats:stats}),{status:200}), new Response(JSON.stringify({...snapshot,render_stats:{...stats,render_skipped_frames:1,output_skipped_frames:2}}),{status:200})])
  j.monitor.start(4455,'secret',true); await tick(); assert.equal(j.current().snapshot.render_stats,null)
  j.run(); await tick(); assert.equal(j.current().snapshot.render_stats,null); j.monitor.stop()
})
