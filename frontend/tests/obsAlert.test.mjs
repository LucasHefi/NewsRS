import test from 'node:test'
import assert from 'node:assert/strict'
import { obsAlert } from '../src/obsAlert.ts'

const initial = { phase: 'idle', snapshot: null, bitrateKbps: null, inactiveAfterActive: false, error: '', repeat: false, retrySeconds: null, port: null, source: null }
const now = Date.now()
const snapshot = { reconnecting: false, checked_at: new Date(now).toISOString() }

test('OBS is not reported as healthy or broken before explicit monitoring', () => {
  assert.equal(obsAlert(initial), null)
  assert.equal(obsAlert({ ...initial, phase: 'error', error: 'invalid form' }), null)
  assert.equal(obsAlert({ ...initial, phase: 'checking', source: 'direct' }), null)
})

test('failed monitoring remains unknown until it recovers or is stopped', () => {
  assert.match(obsAlert({ ...initial, phase: 'retrying', source: 'direct', repeat: true }), /není známý/)
  assert.match(obsAlert({ ...initial, phase: 'error', source: 'broker' }), /přerušilo/)
  assert.equal(obsAlert({ ...initial, phase: 'watching', source: 'broker', snapshot }), null)
  assert.equal(obsAlert(initial), null)
})

test('reconnecting is explicitly a previous OBS observation, not platform status', () => {
  for (const phase of ['watching', 'snapshot']) {
    assert.match(obsAlert({ ...initial, phase, source: 'direct', snapshot: { ...snapshot, reconnecting: true } }), /poslední kontrole/)
  }
  assert.equal(obsAlert({ ...initial, phase: 'watching', source: 'direct', snapshot }), null)
})

test('a previously active output is reported without assuming why it stopped', () => {
  const state = { ...initial, phase: 'watching', source: 'direct', snapshot, inactiveAfterActive: true }
  assert.match(obsAlert(state), /mohl být zastaven i úmyslně/)
  assert.match(obsAlert({ ...state, snapshot: { ...snapshot, reconnecting: true } }), /opětovné připojování.*neaktivní/)
  assert.match(obsAlert({ ...state, phase: 'retrying', snapshot: null }), /není známý/)
  assert.equal(obsAlert({ ...state, inactiveAfterActive: false }), null)
})

test('stale or future OBS snapshots do not claim current status', () => {
  const state = { ...initial, phase: 'watching', source: 'direct', snapshot }
  assert.match(obsAlert(state, now + 36000), /není aktuální.*není známý/)
  assert.match(obsAlert(state, now - 6000), /nesouhlasí systémový čas/)
  assert.equal(obsAlert(state, now), null)
})
