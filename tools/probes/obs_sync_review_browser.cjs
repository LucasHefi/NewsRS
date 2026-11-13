// Invoked only inside the private OBS fixture; intercepts the response after a real approval.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const [origin,id]=process.argv.slice(2)
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||!/^[a-f0-9-]{36}$/.test(id||''))throw Error('Invalid private fixture')
 const orca=process.env.NEWSRS_SYNC_ORCA==='1'
 const browser=await chromium.launch({headless:!orca,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--mute-audio',...(orca?['--force-renderer-accessibility','--disable-gpu','--disable-background-networking']:[])]})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(origin);if(orca)await page.bringToFront()
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Vysílání a OBS'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní synchronizace playlistu do OBS',exact:true})})
  const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:id})})
  await row.getByText('Položek ve zdroji: 1 · nových položek: 2',{exact:false}).waitFor()
  const listRoute='**/api/v1/agent-obs-sync/requests?limit=100'
  const duplicate=async route=>{const response=await route.fetch(),items=await response.json();assert(items.length);const other={...items[0],snapshot:{...items[0].snapshot,new_count:items[0].snapshot.new_count+1}};await route.fulfill({json:[...items,other]})}
  await page.route(listRoute,duplicate);await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await panel.getByText('Neplatná odpověď serveru.').waitFor()
  assert.equal(await row.count(),0);assert(await panel.getByLabel('Synchronizace playlistu agentem').isDisabled())
  const pendingRequest=await(await page.request.get(`${origin}/api/v1/agent-obs-sync/requests/${id}`)).json();assert.equal(pendingRequest.status,'pending')
  await page.unroute(listRoute,duplicate);await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await row.getByRole('button',{name:'Povolit synchronizaci'}).waitFor();assert(await row.getByRole('button',{name:'Povolit synchronizaci'}).isEnabled())
  const accessibility=await page.context().newCDPSession(page),tree=await accessibility.send('Accessibility.getFullAXTree')
  assert(tree.nodes.some(node=>node.role?.value==='button'&&node.name?.value==='Povolit synchronizaci'))
  for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']){
   await page.getByRole('button',{name:theme}).click()
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))
  }
  const accept=`**/api/v1/agent-obs-sync/requests/${id}/accept`
  await page.evaluate(()=>{window.__syncSet=Storage.prototype.setItem;Storage.prototype.setItem=function(key,value){if(key==='newsrs-obs-sync-review-v1')throw new DOMException('Synthetic quota failure','QuotaExceededError');return window.__syncSet.call(this,key,value)}})
  let sent=0;const unavailable=route=>{sent++;return route.fulfill({status:503,json:{detail:'synthetic unavailable'}})}
  await page.route(accept,unavailable);page.once('dialog',dialog=>dialog.accept())
  const button=row.getByRole('button',{name:'Povolit synchronizaci'});await button.focus();if(orca)await page.waitForTimeout(2500);await page.keyboard.press('Enter')
  await panel.getByText('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.').waitFor();assert.equal(sent,0)
  await page.unroute(accept,unavailable)
  await page.evaluate(()=>{Storage.prototype.setItem=window.__syncSet;delete window.__syncSet})
  page.once('dialog',dialog=>dialog.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await page.route(accept,async route=>{const result=await route.fetch();assert.equal(result.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost reply'}})})
  page.once('dialog',dialog=>dialog.accept())
  await button.click()
  await panel.getByText('Ověřte výsledek podle identifikátoru.',{exact:false}).waitFor();await page.unroute(accept)
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Vysílání a OBS'}).click()
  await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
  assert(await panel.getByLabel('Synchronizace playlistu agentem').isDisabled())
  const path=`**/api/v1/agent-obs-sync/requests/${id}`
  await page.evaluate(()=>{window.__syncRemove=Storage.prototype.removeItem;Storage.prototype.removeItem=function(key){if(key==='newsrs-obs-sync-review-v1')throw new DOMException('Synthetic remove failure','SecurityError');return window.__syncRemove.call(this,key)}})
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click()
  await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor()
  assert(await panel.getByLabel('Synchronizace playlistu agentem').isDisabled())
  await page.evaluate(()=>{Storage.prototype.removeItem=window.__syncRemove;delete window.__syncRemove})
  const missing=route=>route.fulfill({status:404,json:{detail:'synthetic missing'}})
  await page.route(path,missing);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click()
  await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(path,missing)
  const pending=async route=>{const response=await route.fetch();const value=await response.json();value.status='pending';value.result=null;value.started_at=null;value.resolved_at=null;await route.fulfill({json:value})}
  await page.route(path,pending);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click()
  await panel.getByText('Žádost stále čeká; původní rozhodnutí může ještě doběhnout.',{exact:false}).waitFor();await page.unroute(path,pending)
  assert(await panel.getByLabel('Synchronizace playlistu agentem').isDisabled())
  const forged=async route=>{const response=await route.fetch();const value=await response.json();value.snapshot.audio_port=value.snapshot.audio_port===65535?65534:value.snapshot.audio_port+1;await route.fulfill({json:value})}
  await page.route(path,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click()
  await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(path,forged)
  await page.waitForFunction(()=>Array.from(document.querySelectorAll('button')).some(button=>button.textContent==='Ověřit výsledek žádosti'&&!button.disabled))
  const lookup=panel.getByRole('button',{name:'Ověřit výsledek žádosti'});await lookup.focus();if(orca)await page.waitForTimeout(2500);await page.keyboard.press('Enter')
  await panel.getByText('schválena, agent ji ještě musí provést',{exact:false}).waitFor()
  assert.equal(await panel.getByText('Další rozhodnutí jsou pozastavena.',{exact:false}).count(),0)
  assert(await panel.getByLabel('Synchronizace playlistu agentem').isEnabled())
  await page.evaluate(()=>sessionStorage.setItem('newsrs-obs-sync-review-v1','{invalid'))
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Vysílání a OBS'}).click()
  await panel.getByText('Uložené sledování nelze přečíst',{exact:false}).waitFor()
  assert(await panel.getByLabel('Synchronizace playlistu agentem').isDisabled())
  page.once('dialog',dialog=>dialog.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  console.log(JSON.stringify({ok:true,keyboard:true,viewport_width:390,lost_reply_after_approval:true,reload_recovery:true,forged_result_rejected:true}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
