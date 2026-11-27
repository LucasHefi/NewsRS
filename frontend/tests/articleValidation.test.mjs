import { strict as assert } from 'node:assert'
import { test } from 'node:test'
import { isArticlePage } from '../src/articleValidation.ts'
const article = () => ({ id:'article-1',feed_title:'Zdroj',title:'Zpráva',url:null,summary:null,published_at:null,decision:null,decision_origin:null,decision_stale:false,current_revision_id:'revision-1',decision_sequence:0 })
test('accepts current, bounded article pages', () => {
  assert.equal(isArticlePage([article()], 5), true)
  assert.equal(isArticlePage([], 5), true)
  assert.equal(isArticlePage([article()], 0), false)
})
test('rejects malformed or duplicate rows and unverifiable decision versions', () => {
  for (const value of [null, {}, [null], [article(), article()], [{...article(),title:{}}], [{...article(),decision:'wrong'}], [{...article(),decision_sequence:-1}], [{...article(),decision_sequence:null}], [{...article(),published_at:'invalid'}]]) assert.equal(isArticlePage(value, 5), false)
})
