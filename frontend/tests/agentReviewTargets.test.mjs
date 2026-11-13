import {test} from 'node:test'
import assert from 'node:assert/strict'
import {isLocalReviewList,isReviewSummary} from '../src/agentReviewTargets.ts'
const one={request_id:'00000000-0000-4000-8000-000000000001',status:'pending'}
const two={request_id:'00000000-0000-4000-8000-000000000002',status:'approved'}
test('local journal lists reject duplicates, invalid identifiers, statuses, and limits',()=>{
 assert(isLocalReviewList([]));assert(isLocalReviewList([one,two]))
 for(const value of [[one,one],[{...one,request_id:'x'}],[{...one,status:'completed'}],Array(26).fill(one),null,{}])assert.equal(isLocalReviewList(value),false)
})
test('database summary never claims to cover local journals',()=>{
 const base={observed_at:new Date().toISOString(),coverage:'database_only',counts:[]}
 assert(isReviewSummary(base))
 assert(!isReviewSummary({...base,counts:[{kind:'agent-ace-settings',count:1}]}))
})
