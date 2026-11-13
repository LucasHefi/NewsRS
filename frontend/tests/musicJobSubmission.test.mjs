import test from 'node:test'
import assert from 'node:assert/strict'
import { musicSubmissionUncertain, submitMusicJob } from '../src/musicJobSubmission.ts'

const valid = { job_id: '61ddf658-8a88-4f26-a4b7-df6843e0d320', status: 'queued', created: true, worker_started: false, worker_mode: 'external' }

test('a valid reply confirms the job and sends the original request key', async () => {
  const previous = globalThis.fetch
  try {
    globalThis.fetch = async (url, options) => {
      assert.equal(url, '/api/v1/music/jobs')
      assert.equal(JSON.parse(options.body).request_key, 'test-key')
      assert.equal(options.method, 'POST')
      assert(options.signal instanceof AbortSignal)
      return Response.json(valid)
    }
    assert.deepEqual(await submitMusicJob('/api/v1/music/jobs', { request_key: 'test-key' }), valid)
  } finally { globalThis.fetch = previous }
})

test('an unreadable, incomplete or server-error reply is an uncertain outcome', async () => {
  const previous = globalThis.fetch
  try {
    for (const response of [new Response('{', { status: 200 }), Response.json({ ...valid, created: 'yes' }), Response.json({}, { status: 503 })]) {
      globalThis.fetch = async () => response
      await assert.rejects(submitMusicJob('/retry', {}), error => musicSubmissionUncertain(error))
    }
    assert.equal(musicSubmissionUncertain(new DOMException('timeout', 'TimeoutError')), true)
  } finally { globalThis.fetch = previous }
})

test('a rejected request preserves the server explanation', async () => {
  const previous = globalThis.fetch
  try {
    globalThis.fetch = async () => Response.json({ detail: 'Text se změnil.' }, { status: 409 })
    await assert.rejects(submitMusicJob('/retry', {}), error => error.message === 'Text se změnil.' && !musicSubmissionUncertain(error))
  } finally { globalThis.fetch = previous }
})

test('a user can stop waiting without treating the server outcome as known', async () => {
  const previous=globalThis.fetch, previousTimeout=AbortSignal.timeout, controller=new AbortController()
  try {
    let duration
    AbortSignal.timeout=value=>{duration=value;return previousTimeout(value)}
    globalThis.fetch=async (_url,options)=>new Promise((_resolve,reject)=>options.signal.addEventListener('abort',()=>reject(options.signal.reason)))
    const pending=submitMusicJob('/api/v1/music/jobs',{request_key:'test-key'},controller.signal)
    controller.abort()
    await assert.rejects(pending,error=>error.name==='AbortError' && musicSubmissionUncertain(error))
    assert.equal(duration,180000)
  } finally {globalThis.fetch=previous;AbortSignal.timeout=previousTimeout}
})
