import {test} from 'node:test'
import assert from 'node:assert/strict'
import {reviewTargets} from '../src/agentReviewTargets.ts'
import {reviewGroups} from '../src/settingsReviewGroups.ts'
test('every settings review target belongs to exactly one disclosure',()=>{
 const expected=Object.entries(reviewTargets).filter(([,value])=>value[0]==='settings').map(([id])=>id).sort()
 const actual=Object.values(reviewGroups).flat()
 assert.equal(new Set(actual).size,actual.length)
 assert.deepEqual([...actual].sort(),expected)
})
