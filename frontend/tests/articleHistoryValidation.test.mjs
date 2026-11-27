import assert from 'node:assert/strict'
import { test } from 'node:test'
import { isArticleHistory } from '../src/articleHistoryValidation.ts'

const valid = () => ({ revisions: [{ id: 'r1', sequence: 1, title: 'Titulek', summary: null, url: null, captured_at: '2026-11-13T12:00:00Z', inferred: false }], decisions: [{ sequence: 1, revision_id: 'r1', decision: 'selected', created_at: '2026-11-13T12:00:00Z', origin: 'manual', rule_revision: null, terms: null, matched_term: null, max_age_hours: null }] })
test('accepts valid history including an empty history', () => {
  assert.equal(isArticleHistory(valid()), true)
  assert.equal(isArticleHistory({ revisions: [], decisions: [] }), true)
})
test('rejects malformed history records', () => {
  for (const value of [null, {}, { revisions: null, decisions: [] }, { revisions: [null], decisions: [] }, { revisions: [], decisions: [{...valid().decisions[0], terms: [null]}] }, { ...valid(), decisions: [{...valid().decisions[0], decision: 'invalid'}] }, { ...valid(), revisions: [{...valid().revisions[0], captured_at: 'invalid'}] }]) assert.equal(isArticleHistory(value), false)
})
