import test from 'node:test'
import assert from 'node:assert/strict'
import { PlaybackLease } from '../src/playbackLease.ts'

const token = 'a'.repeat(43)
const ok = value => new Response(JSON.stringify(value), { status: 200 })
const tick = async () => { for (let i = 0; i < 4; i++) await new Promise(resolve => setImmediate(resolve)) }
function harness(answers) {
  const calls = [], timers = [], reasons = []; let lost = 0
  const deps = {
    request: (...args) => { calls.push(args); const answer = answers.shift(); return typeof answer === 'function' ? answer(...args) : Promise.resolve(answer) },
    schedule: (fn, ms) => { const timer = { fn, ms }; timers.push(timer); return timer },
    cancel: timer => { const index = timers.indexOf(timer); if (index >= 0) timers.splice(index, 1) },
  }
  const lease = new PlaybackLease(reason => { lost++; reasons.push(reason) }, deps)
  return { lease, calls, timers, reasons, lost: () => lost, run: () => timers.shift().fn() }
}

test('acquire, renew, and close release the same lease', async () => {
  const h = harness([ok({ token, valid_for_seconds: 20 }), ok({ valid_for_seconds: 20 }), ok({ released: true })])
  assert.equal(await h.lease.acquire(), true); assert.equal(h.timers[0].ms, 5000)
  h.run(); await tick(); assert.equal(h.lost(), 0); assert.equal(h.timers.length, 1)
  assert.equal(JSON.parse(h.calls[1][1].body).token, token)
  h.lease.close(); await tick()
  assert.equal(h.timers.length, 0); assert.equal(h.calls[2][0], '/api/v1/playback/lease/release')
  assert.equal(JSON.parse(h.calls[2][1].body).token, token)
})

test('competing player is rejected before heartbeat', async () => {
  const h = harness([new Response('{}', { status: 409 })])
  await assert.rejects(h.lease.acquire(), /jiný přehrávač/)
  assert.equal(h.timers.length, 0); assert.equal(h.calls.length, 1)
})

test('lost renewal stops player and releases token', async () => {
  const h = harness([ok({ token, valid_for_seconds: 20 }), new Response('{}', { status: 409 }), ok({ released: false })])
  await h.lease.acquire(); h.run(); await tick()
  assert.equal(h.lost(), 1); assert.equal(h.timers.length, 0)
  assert.deepEqual(h.reasons, ['unavailable'])
  assert.equal(h.calls[2][0], '/api/v1/playback/lease/release')
})

test('revoked current entry stops playback with a distinct reason', async () => {
  const denied = new Response('{}', { status: 409, headers: { 'X-NewsRS-Playback-Error': 'not_playable' } })
  const h = harness([ok({ token, valid_for_seconds: 20 }), denied, ok({ released: true })])
  await h.lease.acquire(); h.lease.reportPlaying('01234567-89ab-cdef-0123-456789abcdef'); await tick()
  assert.deepEqual(h.reasons, ['not_playable']); assert.equal(h.timers.length, 0)
})

test('a revoked old report does not stop a new entry or a pause', async () => {
  for (const next of ['11234567-89ab-cdef-0123-456789abcdef', null]) {
    let finish
    const h = harness([ok({ token, valid_for_seconds: 20 }), () => new Promise(resolve => { finish = resolve }), ok({ valid_for_seconds: 20 }), ok({ released: true })])
    await h.lease.acquire(); h.lease.reportPlaying('01234567-89ab-cdef-0123-456789abcdef')
    h.lease.reportPlaying(next)
    finish(new Response('{}', { status: 409, headers: { 'X-NewsRS-Playback-Error': 'not_playable' } })); await tick()
    assert.equal(h.lost(), 0); assert.equal(h.timers[0].ms, 0)
    h.run(); await tick(); assert.equal(JSON.parse(h.calls[2][1].body).entry_id, next)
    h.lease.close()
  }
})

test('closing during acquisition releases any late token', async () => {
  let finish
  const h = harness([() => new Promise(resolve => { finish = resolve }), ok({ released: true })])
  const pending = h.lease.acquire(); h.lease.close()
  assert.equal(h.calls[0][1].signal.aborted, true)
  finish(ok({ token, valid_for_seconds: 20 }))
  assert.equal(await pending, false); await tick()
  assert.equal(h.calls[1][0], '/api/v1/playback/lease/release'); assert.equal(h.lost(), 0)
})

test('closing during renewal ignores the late response', async () => {
  let finish
  const h = harness([ok({ token, valid_for_seconds: 20 }), () => new Promise(resolve => { finish = resolve }), ok({ released: true })])
  await h.lease.acquire(); h.run(); h.lease.close()
  assert.equal(h.calls[1][1].signal.aborted, true)
  finish(ok({ valid_for_seconds: 20 })); await tick()
  assert.equal(h.timers.length, 0); assert.equal(h.lost(), 0)
  assert.equal(h.calls[2][0], '/api/v1/playback/lease/release')
})

test('unusable lease duration is released and rejected', async () => {
  const h = harness([ok({ token, valid_for_seconds: 2 }), ok({ released: true })])
  await assert.rejects(h.lease.acquire(), /nelze ověřit/); await tick()
  assert.equal(h.calls[1][0], '/api/v1/playback/lease/release'); assert.equal(h.timers.length, 0)
})

test('a pause during an in-flight playback report sends the latest state next', async () => {
  let finish
  const h = harness([ok({ token, valid_for_seconds: 20 }), () => new Promise(resolve => { finish = resolve }), ok({ valid_for_seconds: 20 }), ok({ released: true })])
  await h.lease.acquire()
  const entry = '01234567-89ab-cdef-0123-456789abcdef'
  h.lease.reportPlaying(entry)
  assert.equal(JSON.parse(h.calls[1][1].body).entry_id, entry)
  h.lease.reportPlaying(null)
  assert.equal(h.calls.length, 2)
  finish(ok({ valid_for_seconds: 20 })); await tick()
  assert.equal(h.timers[0].ms, 0); h.run(); await tick()
  assert.equal(JSON.parse(h.calls[2][1].body).entry_id, null)
  h.lease.close()
})

test('restarting the same entry during a pending report creates a distinct playback report', async () => {
  let finish
  const h = harness([ok({ token, valid_for_seconds: 20 }), () => new Promise(resolve => { finish = resolve }),
    ok({ valid_for_seconds: 20 }), ok({ valid_for_seconds: 20 }), ok({ released: true })])
  const entry = '01234567-89ab-cdef-0123-456789abcdef'
  await h.lease.acquire(); h.lease.reportPlaying(entry)
  const first = JSON.parse(h.calls[1][1].body)
  assert.match(first.play_id, /^[0-9a-f-]{36}$/)
  h.lease.reportPlaying(null); h.lease.reportPlaying(entry)
  finish(ok({ valid_for_seconds: 20 })); await tick()
  assert.equal(h.timers[0].ms, 0); h.run(); await tick()
  const second = JSON.parse(h.calls[2][1].body)
  assert.equal(second.entry_id, entry); assert.notEqual(second.play_id, first.play_id)
  h.run(); await tick()
  assert.equal(JSON.parse(h.calls[3][1].body).play_id, second.play_id)
  h.lease.close()
})

test('returning to the tab checks the current lease immediately', async () => {
  const h = harness([ok({ token, valid_for_seconds: 20 }), new Response('{}', { status: 409 }), ok({ released: false })])
  await h.lease.acquire()
  h.lease.checkNow(); await tick()
  assert.equal(h.calls[1][0], '/api/v1/playback/lease/heartbeat')
  assert.equal(h.lost(), 1); assert.equal(h.timers.length, 0)
})

test('returning during a pending check revalidates after that response', async () => {
  let finish
  const h = harness([ok({ token, valid_for_seconds: 20 }), () => new Promise(resolve => { finish = resolve }),
    new Response('{}', { status: 409 }), ok({ released: false })])
  await h.lease.acquire(); h.run()
  h.lease.checkNow(); h.lease.checkNow()
  assert.equal(h.calls.length, 2)
  finish(ok({ valid_for_seconds: 20 })); await tick()
  assert.equal(h.timers.length, 1); assert.equal(h.timers[0].ms, 0)
  h.run(); await tick()
  assert.equal(h.lost(), 1); assert.equal(h.timers.length, 0)
})

test('heartbeat sends a consistent local pause sample without exposing a playing report', async () => {
  const calls = [], timers = [], entry = '01234567-89ab-cdef-0123-456789abcdef'
  let sample = { player_id: '11234567-89ab-cdef-0123-456789abcdef', phase: 'paused', entry_id: entry, transition: 2, position_seconds: 3, duration_seconds: null }
  const deps = { request: (...args) => { calls.push(args); return Promise.resolve(ok({ token, valid_for_seconds: 20 })) }, schedule: (fn, ms) => { const t = { fn, ms }; timers.push(t); return t }, cancel: () => {} }
  const lease = new PlaybackLease(() => {}, deps, () => sample)
  await lease.acquire(); timers.shift().fn(); await tick()
  assert.deepEqual(JSON.parse(calls[1][1].body).local_player, sample)
  sample = { ...sample, phase: 'playing', transition: 3 }
  timers.shift().fn(); await tick()
  assert.equal(JSON.parse(calls[2][1].body).local_player, undefined)
  lease.close()
})

test('a delivered command is passed only to the lease owner', async () => {
  const seen = [], timers = [], entry = '01234567-89ab-cdef-0123-456789abcdef'
  const sample = { player_id: '11234567-89ab-cdef-0123-456789abcdef', phase: 'paused', entry_id: entry, transition: 2, position_seconds: 3, duration_seconds: 10 }
  const command = { request_id:'21234567-89ab-cdef-0123-456789abcdef',claim:'b'.repeat(43),action:'resume',player_id:sample.player_id,entry_id:entry,phase:'paused',transition:2,playlist_revision:1,rules_revision:0,seek_seconds:null }
  const answers=[ok({ token, valid_for_seconds:20 }),ok({ valid_for_seconds:20, command }),ok({ released:true })]
  const deps={request:()=>Promise.resolve(answers.shift()),schedule:(fn,ms)=>{const t={fn,ms};timers.push(t);return t},cancel:()=>{}}
  const lease=new PlaybackLease(()=>{},deps,()=>sample,value=>seen.push(value))
  await lease.acquire();timers.shift().fn();await tick();assert.deepEqual(seen,[command]);lease.close()
})
