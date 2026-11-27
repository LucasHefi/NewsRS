import test from 'node:test'
import assert from 'node:assert/strict'
import { articleChoiceLabel } from '../src/articleChoiceLabel.ts'

test('distinguishes identical article names in the current list and reports missing dates', () => {
  const first = { id: 'one', title: 'Zpráva', feed_title: 'Zdroj', current_revision_id: 'v1', published_at: null }
  const second = { ...first, id: 'two', current_revision_id: 'v2', published_at: '2020-01-01T12:00:00Z' }
  assert.match(articleChoiceLabel(first, 0), /^1\. Zdroj: Zpráva · datum není dostupné$/)
  assert.match(articleChoiceLabel(second, 1), /^2\. Zdroj: Zpráva · /)
  assert.notEqual(articleChoiceLabel(first, 0), articleChoiceLabel(second, 1))
})
