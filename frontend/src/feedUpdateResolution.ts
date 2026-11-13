/** A successful response must correspond to the specific pending proposal. */
export type FeedProposal = {
  id:string; feed_id:string; expected_version:number; expected_rule_revision:number; policy_revision:number
  title:string; url:string; enabled:boolean; refresh_interval_minutes:number|null
}
export function matchesFeedUpdateResolution(value:unknown,item:FeedProposal,accept:boolean):boolean {
  if(!value || typeof value!=='object')return false
  const data=value as Record<string,unknown>
  return data.id===item.id && data.feed_id===item.feed_id && data.status===(accept?'accepted':'rejected') &&
    data.expected_version===item.expected_version && data.expected_rule_revision===item.expected_rule_revision && data.policy_revision===item.policy_revision &&
    data.title===item.title && data.url===item.url && data.enabled===item.enabled &&
    data.refresh_interval_minutes===item.refresh_interval_minutes &&
    (accept?(data.result_version===item.expected_version||data.result_version===item.expected_version+1):data.result_version===null)
}
