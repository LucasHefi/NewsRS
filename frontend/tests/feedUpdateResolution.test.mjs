import { test } from 'node:test'
import assert from 'node:assert/strict'
import { matchesFeedUpdateResolution } from '../src/feedUpdateResolution.ts'
const item={id:'request',feed_id:'feed',expected_version:3,expected_rule_revision:2,policy_revision:4,title:'Title',url:'https://example.org/',enabled:true,refresh_interval_minutes:null}
test('accepts only the requested successful update or a legitimate no-op',()=>{
  const result={...item,status:'accepted',result_version:4}
  assert.equal(matchesFeedUpdateResolution(result,item,true),true)
  assert.equal(matchesFeedUpdateResolution({...result,result_version:3},item,true),true)
  for(const patch of [{id:'other'},{feed_id:'other'},{status:'pending'},{result_version:5},{expected_rule_revision:3},{policy_revision:5},{enabled:false},{title:'different'}, {refresh_interval_minutes:30}])
    assert.equal(matchesFeedUpdateResolution({...result,...patch},item,true),false)
})
test('does not present an uncertain or mismatched rejection as completed',()=>{
  const result={...item,status:'rejected',result_version:null}
  assert.equal(matchesFeedUpdateResolution(result,item,false),true)
  assert.equal(matchesFeedUpdateResolution({...result,result_version:3},item,false),false)
  assert.equal(matchesFeedUpdateResolution(null,item,false),false)
  assert.equal(matchesFeedUpdateResolution({...result,status:'accepted'},item,false),false)
})
