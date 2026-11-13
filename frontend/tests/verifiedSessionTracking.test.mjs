import {test} from 'node:test'
import assert from 'node:assert/strict'
import {storeReview} from '../src/verifiedSessionTracking.ts'

test('review persistence detects storage errors and silent failures',()=>{
  const data=new Map();let mode='normal'
  globalThis.sessionStorage={
    setItem(key,value){if(mode==='throw-write')throw Error();if(mode!=='drop-write')data.set(key,value)},
    getItem(key){if(mode==='throw-read')throw Error();return data.get(key)??null},
    removeItem(key){if(mode==='throw-remove')throw Error();if(mode!=='drop-remove')data.delete(key)}
  }
  const value={id:'request',revision:1}
  assert.equal(storeReview('x',value),true)
  assert.deepEqual(JSON.parse(data.get('x')),value)
  mode='throw-write';assert.equal(storeReview('y',value),false)
  mode='drop-write';assert.equal(storeReview('y',value),false)
  mode='throw-read';assert.equal(storeReview('y',value),false)
  mode='throw-remove';assert.equal(storeReview('x',null),false);assert(data.has('x'))
  mode='drop-remove';assert.equal(storeReview('x',null),false);assert(data.has('x'))
  mode='normal';assert.equal(storeReview('x',null),true);assert(!data.has('x'))
})
