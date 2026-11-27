import { test } from 'node:test'
import assert from 'node:assert/strict'
import { lyricMutationConfirmed } from '../src/lyricMutationResult.ts'

const result = { id:'document-1', source:{article_revision_id:'source-1'}, current:{id:'revision-2', sequence:2, title:'Text', body:'Sloka', status:'approved'} }

test('confirms only a recognizable response for the requested document and state', () => {
  assert.equal(lyricMutationConfirmed(result, {documentId:'document-1', status:'approved'}), true)
  assert.equal(lyricMutationConfirmed(result, {documentId:'another', status:'approved'}), false)
  assert.equal(lyricMutationConfirmed({...result, current:{...result.current, status:'draft'}}, {documentId:'document-1', status:'approved'}), false)
  assert.equal(lyricMutationConfirmed({...result, current:{...result.current, sequence:0}}, {}), false)
  for (const value of [null, {}, '<html>OK</html>', {id:'document-1', current:{}}]) assert.equal(lyricMutationConfirmed(value, {}), false)
})

test('checks the source revision and draft state for creation', () => {
  const draft = {...result, current:{...result.current, status:'draft'}}
  assert.equal(lyricMutationConfirmed(draft, {sourceRevisionId:'source-1', status:'draft'}), true)
  assert.equal(lyricMutationConfirmed(draft, {sourceRevisionId:'source-2', status:'draft'}), false)
  assert.equal(lyricMutationConfirmed(result, {sourceRevisionId:'source-1', status:'draft'}), false)
})
