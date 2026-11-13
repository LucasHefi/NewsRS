/** Validate the immutable proposal and the journal's result before ending tracking. */
export function localReviewStatus(value:unknown,item:Record<string,unknown>,keys:readonly string[]):string|null {
 if(!value||typeof value!=='object'||Array.isArray(value))return null
 const r=value as Record<string,unknown>
 if(keys.some(key=>r[key]!==item[key])||r.created_at!==item.created_at)return null
 const created=item.created_at
 if(typeof created!=='number'||!Number.isFinite(created)||created<0)return null
 const status=r.status
 if(typeof status!=='string'||!['pending','approved','applying','completed','uncertain','rejected'].includes(status))return null
 if(['pending','approved','applying'].includes(status)){if(r.resolved_at!==null)return null}
 else if(typeof r.resolved_at!=='number'||!Number.isFinite(r.resolved_at)||r.resolved_at<created)return null
 if(status==='completed'?r.result_revision!==item.request_id:r.result_revision!==null)return null
 return status
}
