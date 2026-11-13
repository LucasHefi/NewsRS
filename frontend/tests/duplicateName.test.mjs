import test from 'node:test'
import assert from 'node:assert/strict'
import { duplicateName } from '../src/duplicateName.ts'

test('duplicate names respect code-point limits and do not split graphemes when supported', () => {
  assert.equal(duplicateName('Krátký styl'), 'Krátký styl — kopie')
  assert.equal(duplicateName('A'.repeat(151)+'🎵Z'), 'A'.repeat(151)+'🎵 — kopie')
  if (Intl.Segmenter) {
    assert.equal(duplicateName('A'.repeat(151)+'👩‍👩‍👧Z'), 'A'.repeat(151)+' — kopie')
    assert.equal(duplicateName('A'.repeat(151)+'e\u0301Z'), 'A'.repeat(151)+' — kopie')
    assert.equal(duplicateName('e'+'\u0301'.repeat(152)), 'Kopie')
  }
  assert(Array.from(duplicateName('🎵'.repeat(160))).length <= 160)
})

test('fallback without Segmenter keeps valid code points within the limit', () => {
  const descriptor=Object.getOwnPropertyDescriptor(Intl,'Segmenter')
  try {
    Object.defineProperty(Intl,'Segmenter',{value:undefined,configurable:true})
    assert.equal(duplicateName('A'.repeat(151)+'🎵Z'), 'A'.repeat(151)+'🎵 — kopie')
  } finally {
    if(descriptor) Object.defineProperty(Intl,'Segmenter',descriptor)
    else delete Intl.Segmenter
  }
})
