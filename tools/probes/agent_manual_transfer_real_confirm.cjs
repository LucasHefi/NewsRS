#!/usr/bin/env node
// Called only by the disposable integration test with a synthetic worker.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const [flag,origin,id,chrome]=process.argv.slice(2)
 if(flag!=='--isolated-test-server'||!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||!/^[a-f0-9-]{36}$/.test(id)||!chrome?.startsWith('/'))throw Error('Expected isolated test server')
 const browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(origin);await page.getByRole('button',{name:'Modely',exact:true}).first().click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní zastavení ruční přípravy'})})
  const row=panel.locator('li').filter({hasText:id})
  await row.waitFor()
  // A malformed duplicate list must not allow a decision or change the server request.
  const duplicate=async route=>{const response=await route.fetch(),value=await response.json();assert(value.length);await route.fulfill({json:[...value,value[0]]})}
  await page.route('**/api/v1/agent-manual-transfer-cancel/requests',duplicate)
  await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await panel.getByRole('alert').filter({hasText:'Žádosti o zastavení přenosu nelze načíst.'}).waitFor()
  assert(await row.getByRole('button',{name:'Povolit',exact:true}).isDisabled())
  assert(await row.getByRole('button',{name:'Zamítnout',exact:true}).isDisabled())
  const pending=await(await page.request.get(`${origin}/api/v1/agent-manual-transfer-cancel/requests`)).json()
  assert(pending.some(item=>item.proposal.request_id===id&&item.status==='pending'))
  await page.unroute('**/api/v1/agent-manual-transfer-cancel/requests',duplicate)
  await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await panel.getByRole('alert').filter({hasText:'Žádosti o zastavení přenosu nelze načíst.'}).waitFor({state:'hidden'})
  await panel.locator('button:not([disabled])').filter({hasText:'Obnovit stav'}).waitFor()
  await row.getByText('Běžící ruční přenos odpovídá návrhu',{exact:false}).waitFor()
  await row.getByRole('button',{name:'Povolit',exact:true}).focus();await page.keyboard.press('Enter')
  assert(await row.getByRole('button',{name:'Zpět'}).evaluate(el=>el===document.activeElement))
  await page.evaluate(()=>{window.transferSet=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k==='newsrs-manual-transfer-cancel-review-v1')throw new DOMException('Synthetic failure','QuotaExceededError');return window.transferSet.call(this,k,v)}})
  await row.getByRole('button',{name:'Potvrdit povolení'}).click();await panel.getByText('rozhodnutí nebylo odesláno',{exact:false}).waitFor()
  const unchanged=await(await page.request.get(`${origin}/api/v1/agent-manual-transfer-cancel/requests/${id}`)).json();assert.equal(unchanged.status,'pending')
  await page.evaluate(()=>{Storage.prototype.setItem=window.transferSet});page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  await row.getByText('Běžící ruční přenos odpovídá návrhu',{exact:false}).waitFor();await row.getByRole('button',{name:'Povolit',exact:true}).click()
  const accept=`**/api/v1/agent-manual-transfer-cancel/requests/${id}/accept`,unavailable=route=>route.fulfill({status:503,json:{detail:'synthetic unavailable'}})
  await page.route(accept,unavailable);await row.getByRole('button',{name:'Potvrdit povolení'}).click();await panel.getByText('Výsledek rozhodnutí není známý.',{exact:false}).waitFor();await page.unroute(accept,unavailable)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Žádost stále čeká',{exact:false}).waitFor();assert(await panel.getByLabel('Zastavení ruční přípravy agentem').isDisabled())
  page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Ukončit sledování'}).click();await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await row.getByText('Běžící ruční přenos odpovídá návrhu',{exact:false}).waitFor();await row.getByRole('button',{name:'Povolit',exact:true}).click()
  const lost=async route=>{const response=await route.fetch();assert.equal(response.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost response'}})}
  await page.route(accept,lost);await row.getByRole('button',{name:'Potvrdit povolení'}).click();await panel.getByText('Výsledek rozhodnutí není známý.',{exact:false}).waitFor();await page.unroute(accept,lost)
  await page.reload();await page.getByRole('button',{name:'Modely',exact:true}).first().click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
  const lookup=`**/api/v1/agent-manual-transfer-cancel/requests/${id}`,forged=async route=>{const response=await route.fetch(),value=await response.json();value.proposal.transfer_id='f'.repeat(32);await route.fulfill({json:value})}
  const savedTracking=await page.evaluate(()=>sessionStorage.getItem('newsrs-manual-transfer-cancel-review-v1'));assert(savedTracking)
  const completed=async route=>{const response=await route.fetch(),value=await response.json();value.status='completed';value.result='requested';value.started_at=value.created_at;value.resolved_at=value.created_at;await route.fulfill({json:value})}
  await page.route(lookup,completed);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('přenos ještě může běžet',{exact:false}).waitFor();await page.unroute(lookup,completed)
  await page.evaluate(value=>sessionStorage.setItem('newsrs-manual-transfer-cancel-review-v1',value),savedTracking);await page.reload();await page.getByRole('button',{name:'Modely',exact:true}).first().click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
  await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('povolena; agent ji ještě musí předat',{exact:false}).waitFor();assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-manual-transfer-cancel-review-v1')),null)
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
