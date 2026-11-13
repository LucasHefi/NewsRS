#!/usr/bin/env node
// Only used with the disposable loopback server in the integration test.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const [flag,origin,id,chrome]=process.argv.slice(2)
 if(flag!=='--isolated-test-server'||!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||!/^[a-f0-9-]{36}$/.test(id)||!chrome?.startsWith('/'))throw Error('Expected isolated test server')
 const browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(origin)
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní odstranění modelu'})})
  const row=panel.locator('li').filter({hasText:id});await row.getByText('Soubor odpovídá žádosti',{exact:false}).waitFor()
  const permit=row.getByRole('button',{name:'Povolit',exact:true});await permit.focus();await page.keyboard.press('Enter')
  const back=row.getByRole('button',{name:'Zpět'});await back.waitFor();assert(await back.evaluate(el=>el===document.activeElement))
  await page.keyboard.press('Enter');assert(await permit.evaluate(el=>el===document.activeElement))
  await page.keyboard.press('Enter')
  await page.evaluate(()=>{window.removalSet=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k==='newsrs-model-removal-review-v1')throw new DOMException('Synthetic failure','QuotaExceededError');return window.removalSet.call(this,k,v)}})
  await row.getByRole('button',{name:'Potvrdit povolení'}).click();await panel.getByText('rozhodnutí nebylo odesláno',{exact:false}).waitFor()
  const pending=await(await page.request.get(`${origin}/api/v1/agent-model-removal/requests/${id}`)).json();assert.equal(pending.status,'pending')
  await page.evaluate(()=>{Storage.prototype.setItem=window.removalSet});page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  await row.getByText('Soubor odpovídá žádosti',{exact:false}).waitFor();await row.getByRole('button',{name:'Povolit',exact:true}).click()
  const accept=`**/api/v1/agent-model-removal/requests/${id}/accept`,unavailable=route=>route.fulfill({status:503,json:{detail:'synthetic unavailable'}})
  await page.route(accept,unavailable);await row.getByRole('button',{name:'Potvrdit povolení'}).click();await panel.getByText('Výsledek vyřízení není známý.',{exact:false}).waitFor();await page.unroute(accept,unavailable)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Žádost stále čeká',{exact:false}).waitFor();assert(await panel.getByLabel('Odstranění spravovaného modelu').isDisabled())
  page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Ukončit sledování'}).click();await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await row.getByText('Soubor odpovídá žádosti',{exact:false}).waitFor();await row.getByRole('button',{name:'Povolit',exact:true}).click()
  const lost=async route=>{const response=await route.fetch();assert.equal(response.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost response'}})}
  await page.route(accept,lost);await row.getByRole('button',{name:'Potvrdit povolení'}).click();await panel.getByText('Výsledek vyřízení není známý.',{exact:false}).waitFor();await page.unroute(accept,lost)
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
  const lookup=`**/api/v1/agent-model-removal/requests/${id}`,forged=async route=>{const response=await route.fetch(),value=await response.json();value.proposal.expected_size_bytes++;await route.fulfill({json:value})}
  await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('schválena; agent ji musí ještě předat',{exact:false}).waitFor();assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-model-removal-review-v1')),null)
  assert((await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1)))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
