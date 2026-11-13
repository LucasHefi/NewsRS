import {test} from 'node:test'
import assert from 'node:assert/strict'
import {localReviewStatus} from '../src/localReviewReceipt.ts'
const item={request_id:'abc',expected_revision:null,created_at:10},keys=['request_id','expected_revision']
const receipt={...item,status:'approved',resolved_at:null,result_revision:null}
test('receipt identity, time, state and result revision must be coherent',()=>{
 assert.equal(localReviewStatus(receipt,item,keys),'approved')
 assert.equal(localReviewStatus({...receipt,status:'completed',resolved_at:12,result_revision:'abc'},item,keys),'completed')
 for(const bad of [{...receipt,request_id:'other'},{...receipt,created_at:11},{...receipt,status:'completed',resolved_at:12,result_revision:'other'},{...receipt,status:'rejected',resolved_at:9},{...receipt,status:'applying',resolved_at:12},{...receipt,status:'unknown'}])assert.equal(localReviewStatus(bad,item,keys),null)
})
