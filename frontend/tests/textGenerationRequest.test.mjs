import test from 'node:test'
import assert from 'node:assert/strict'
import { parseGeneration, sendTextGeneration, textGenerationUncertain } from '../src/textGenerationRequest.ts'

const saved = { id:'61ddf658-8a88-4f26-a4b7-df6843e0d320', status:'completed', failure_code:null,
  document_id:'a56e8c2f-03da-4d20-9fb8-1ac4e21ef41c' }

test('a valid saved draft retains the original request key', async () => {
  const previous=globalThis.fetch
  try {
    globalThis.fetch=async (_url, options)=>{assert.equal(JSON.parse(options.body).request_key,'synthetic-key');assert(options.signal instanceof AbortSignal);return Response.json(saved)}
    assert.deepEqual(await sendTextGeneration('/api/v1/lyric-generations',{request_key:'synthetic-key'}),saved)
  } finally { globalThis.fetch=previous }
})

test('incomplete success, malformed JSON and server errors cannot confirm a write', async () => {
  const previous=globalThis.fetch
  try {
    for (const response of [new Response('{',{status:200}),Response.json({...saved,document_id:null}),Response.json({},{status:503})]) {
      globalThis.fetch=async()=>response
      await assert.rejects(sendTextGeneration('/api/v1/lyric-generations',{}),error=>textGenerationUncertain(error))
    }
    assert.equal(textGenerationUncertain(new DOMException('timeout','TimeoutError')),true)
  } finally { globalThis.fetch=previous }
})

test('validation rejection remains distinct and invalid status cannot report success', async () => {
  const previous=globalThis.fetch
  try {
    globalThis.fetch=async()=>Response.json({detail:'Zdroj se změnil.'},{status:409})
    await assert.rejects(sendTextGeneration('/api/v1/lyric-generations',{}),error=>error.message==='Zdroj se změnil.' && !textGenerationUncertain(error))
    assert.throws(()=>parseGeneration({...saved,status:'other'}),TypeError)
  } finally { globalThis.fetch=previous }
})
