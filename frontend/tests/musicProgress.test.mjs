import test from 'node:test'
import assert from 'node:assert/strict'
import { musicProgressLabel } from '../src/musicProgress.ts'

test('ACE phases never invent a percentage or an estimated completion time', () => {
  for (const [stage, label] of [['ace_preparing','příprava vstupů'], ['ace_generating','generování hudby'],
    ['ace_decoding','dekódování zvuku'], ['ace_finishing','příprava výsledného audia']]) {
    const text = musicProgressLabel(stage, null, 8)
    assert(text.includes(label))
    assert(!/\d|%/.test(text))
  }
})

test('missing progress stays unknown and YuE2 step count keeps its limitation', () => {
  assert.equal(musicProgressLabel(null, null), 'Průběh není k dispozici.')
  assert.match(musicProgressLabel('nar_steps', 0.5, 8), /4 z 8.*Nejde o celkový průběh/)
})
