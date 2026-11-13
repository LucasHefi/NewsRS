const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const [origin,id]=process.argv.slice(2)
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||!/^[-a-f0-9]{36}$/.test(id||'')||process.env.NEWSRS_A11Y_ISOLATED!=='1')throw Error('Expected isolated fixture')
 const browser=await chromium.launch({headless:false,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--force-renderer-accessibility','--disable-gpu','--disable-background-networking']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}})
  let issue=true
  const synthetic=route=>route.fulfill({json:{revision:1,entries:issue?[{id:'11111111-1111-4111-8111-111111111111',artifact_id:'22222222-2222-4222-8222-222222222222',title:'Test',source_title:'Test',article_title:'Test',duration_seconds:30,approved:true,file_present:false,source_current:true,lyric_current:true}]:[]}})
  await page.route('**/api/v1/playlist',synthetic)
  await page.goto(origin);await page.bringToFront();await page.waitForTimeout(3000)
  const warning=page.getByRole('button',{name:'Zkontrolovat playlist',exact:true});await warning.waitFor();await warning.focus();await page.waitForTimeout(2000)
  issue=false;await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await page.locator('#priority-playlist-invalid-status').waitFor();assert(await warning.evaluate(el=>el===document.activeElement));await page.waitForTimeout(3000)
  await page.unroute('**/api/v1/playlist',synthetic)
  const review=page.getByRole('button',{name:'Zkontrolovat žádosti: Změny uložených scén',exact:true});await review.waitFor();await review.focus();await page.waitForTimeout(2000)
  await page.route('**/api/v1/agent-review-summary',route=>route.fulfill({json:{observed_at:new Date().toISOString(),coverage:'database_only',counts:[]}}))
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await page.getByRole('status').filter({hasText:'Stav se změnil nebo jej nelze ověřit.'}).waitFor();await page.waitForTimeout(2000)
  assert(await review.evaluate(el=>el===document.activeElement))
  await page.unroute('**/api/v1/agent-review-summary');await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await page.getByText('Agentní žádosti – Změny uložených scén: 2',{exact:false}).waitFor();await page.keyboard.press('Enter')
  try { await page.waitForFunction(()=>document.activeElement?.id==='agent-scene-library',null,{timeout:10000}) }
  catch(error) { console.error('Review navigation:',await page.evaluate(()=>({active:document.activeElement?.outerHTML?.slice(0,400),title:document.title,heading:!!document.getElementById('agent-scene-library')})));throw error }
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní změny uložených scén',exact:true})})
  const policy=panel.getByLabel('Změny scén navržené agentem');await policy.waitFor();await page.waitForTimeout(3000);await policy.focus();await page.waitForTimeout(2000)
  const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:id})})
  const action=row.getByRole('button',{name:'Provést návrh'});await action.focus();await page.waitForTimeout(2000);await page.keyboard.press('Enter')
  const group=panel.getByRole('group',{name:'Potvrzení změny scény'});await group.waitFor();assert(await group.getByRole('button',{name:'Zpět k návrhu'}).evaluate(el=>el===document.activeElement));await page.waitForTimeout(3000)
  await page.keyboard.press('Tab');const confirm=group.getByRole('button',{name:'Potvrdit změnu'});assert(await confirm.evaluate(el=>el===document.activeElement));await page.waitForTimeout(3000)
  const acceptRoute=`**/api/v1/agent-scene-library/requests/${id}/accept`
  const lost=async route=>{const response=await route.fetch();assert.equal(response.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost response'}})}
  await page.route(acceptRoute,lost)
  await page.keyboard.press('Enter');await panel.getByText('Výsledek žádosti',{exact:false}).first().waitFor();await page.unroute(acceptRoute,lost)
  const lookup=panel.getByRole('button',{name:'Ověřit výsledek žádosti'});await page.waitForFunction(()=>Array.from(document.querySelectorAll('button')).some(button=>button.textContent==='Ověřit výsledek žádosti'&&!button.disabled));await lookup.focus();await page.waitForTimeout(3000)
  await page.keyboard.press('Enter');await panel.getByText('změna byla provedena',{exact:false}).waitFor();await page.waitForTimeout(2000)
  console.log(JSON.stringify({ok:true,keyboard:true,priority_focus_retained:true,overview_review_action:true,scene_confirmed:true,viewport_width:390}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
