import { test } from 'node:test'
import assert from 'node:assert/strict'
import { parseRestoreResult } from '../src/restoreResult.ts'

const id = 'fc518d5a-ff55-4831-bef9-ee7357402e84'
const result = {restore_id:id, directory:`/tmp/restores/${id}`, artifacts:2, visual_assets:0, music_jobs_interrupted:1, lyric_requests_interrupted:0}

test('accepts a complete restore result with matching directory on supported path styles', () => {
  assert.equal(parseRestoreResult(result), result)
  assert.equal(parseRestoreResult({...result, directory:`C:\\newsrs\\restores\\${id}`}).restore_id, id)
})

test('rejects partial, inconsistent and invalid restore results', () => {
  for (const value of [null, {}, {directory:'/tmp/other'}, {...result, directory:'/tmp/other'},
    {...result, restore_id:'invalid'}, {...result, artifacts:-1}, {...result, visual_assets:0.5},
    {...result, lyric_requests_interrupted:null}, {...result, music_jobs_interrupted:undefined}]) {
    assert.throws(() => parseRestoreResult(value), /Odpověď obnovy není platná/)
  }
})
