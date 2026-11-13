const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const [origin,id]=process.argv.slice(2)
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||!/^[-a-f0-9]{36}$/.test(id||'')||process.env.NEWSRS_A11Y_ISOLATED!=='1')throw Error('Expected isolated fixture')
 const browser=await chromium.launch({headless:false,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--force-renderer-accessibility','--disable-gpu','--disable-background-networking']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(origin);await page.bringToFront();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní úklid pracovních odkazů skladeb',exact:true})})
  const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:id})});await row.waitFor()
  const policy=panel.getByLabel('Úklid navržený agentem');await policy.focus();await page.waitForTimeout(2000)
  const action=row.getByRole('button',{name:'Odstranit pracovní odkaz'});await action.focus();await page.waitForTimeout(2000);await page.keyboard.press('Enter')
  const group=panel.getByRole('group',{name:'Potvrzení odstranění pracovního odkazu'});await group.waitFor()
  assert(await group.getByRole('button',{name:'Zpět k návrhu'}).evaluate(el=>el===document.activeElement));await page.waitForTimeout(2000)
  await page.keyboard.press('Tab');const confirm=group.getByRole('button',{name:'Potvrdit odstranění'});assert(await confirm.evaluate(el=>el===document.activeElement));await page.waitForTimeout(2000)
  const route=`**/api/v1/agent-work-link-cleanup/requests/${id}/accept`
  let routed;const routedDone=new Promise(resolve=>{routed=resolve})
  await page.route(route,async r=>{try{const response=await r.fetch();assert.equal(response.status(),200);await r.fulfill({status:503,json:{detail:'synthetic lost response'}})}finally{routed()}})
  await page.keyboard.press('Enter');await routedDone;await panel.getByText('Výsledek žádosti',{exact:false}).first().waitFor();await page.unroute(route)
  const lookup=panel.getByRole('button',{name:'Ověřit výsledek žádosti'});await page.waitForFunction(()=>Array.from(document.querySelectorAll('button')).some(b=>b.textContent==='Ověřit výsledek žádosti'&&!b.disabled))
  await lookup.focus();await page.waitForTimeout(2000);await page.keyboard.press('Enter');await panel.getByText('Pracovní odkaz byl odstraněn.').waitFor();await page.waitForTimeout(1000)
  assert.equal((await(await page.request.get(origin+'/api/v1/agent-work-link-cleanup/requests/'+id)).json()).status,'completed')
  console.log(JSON.stringify({ok:true,keyboard:true,lost_response:true,recovered:true,viewport_width:390}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
