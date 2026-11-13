#!/usr/bin/env node
// Called only by the disposable integration test with an in-memory keyring.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const [flag,origin,id,chrome]=process.argv.slice(2)
 if(flag!=='--isolated-test-server'||!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||!/^[a-f0-9-]{36}$/.test(id)||!chrome?.startsWith('/'))throw Error('Expected isolated test server')
 const browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}});let checks=0
  page.on('request',req=>{if(req.url().includes('/agent-provider-changes/context/'))checks++})
  await page.goto(origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zálohy, přístup a místní nastavení'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní změny klíčů'})})
  await panel.getByText('Klíč se v žádosti neukládá, ale je vstupem MCP klienta',{exact:false}).waitFor()
  await panel.getByText('Přímé předání vyžaduje místní rozhraní bez zvláštního přihlášení',{exact:false}).waitFor()
  const row=panel.locator('li').filter({hasText:id})
  await row.waitFor()
  // A malformed duplicate list must not allow a decision or change the server request.
  const duplicate=async route=>{const response=await route.fetch(),value=await response.json();assert(value.length);await route.fulfill({json:[...value,value[0]]})}
  await page.route('**/api/v1/agent-provider-changes/requests',duplicate)
  await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await panel.getByRole('alert').filter({hasText:'Žádosti o změny klíčů nelze načíst.'}).waitFor()
  assert(await row.getByRole('button',{name:'Povolit',exact:true}).isDisabled())
  assert(await row.getByRole('button',{name:'Zamítnout',exact:true}).isDisabled())
  const pending=await(await page.request.get(`${origin}/api/v1/agent-provider-changes/requests`)).json()
  assert(pending.some(item=>item.proposal.request_id===id&&item.status==='pending'))
  await page.unroute('**/api/v1/agent-provider-changes/requests',duplicate)
  await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await panel.getByRole('alert').filter({hasText:'Žádosti o změny klíčů nelze načíst.'}).waitFor({state:'hidden'})
  await panel.locator('button:not([disabled])').filter({hasText:'Obnovit stav'}).waitFor()
  await row.getByText('Agent dodá hodnotu až při předání',{exact:false}).waitFor()
  assert.equal(checks,0)
  await row.getByRole('button',{name:'Ověřit stav klíčenky'}).focus();await page.keyboard.press('Enter')
  await row.getByText('Stav odpovídá',{exact:false}).waitFor()
  await row.getByRole('button',{name:'Povolit',exact:true}).focus();await page.keyboard.press('Enter')
  assert(await row.getByRole('button',{name:'Zpět'}).evaluate(el=>el===document.activeElement))
  await page.evaluate(()=>{window.providerSet=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k==='newsrs-provider-change-review-v1')throw new DOMException('Synthetic failure','QuotaExceededError');return window.providerSet.call(this,k,v)}})
  await row.getByRole('button',{name:'Potvrdit povolení'}).click();await panel.getByText('rozhodnutí nebylo odesláno',{exact:false}).waitFor()
  const unchanged=await(await page.request.get(`${origin}/api/v1/agent-provider-changes/requests/${id}`)).json();assert.equal(unchanged.status,'pending')
  await page.evaluate(()=>{Storage.prototype.setItem=window.providerSet});page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  await row.getByRole('button',{name:'Ověřit stav klíčenky'}).click();await row.getByText('Stav odpovídá',{exact:false}).waitFor();await row.getByRole('button',{name:'Povolit',exact:true}).click()
  const accept=`**/api/v1/agent-provider-changes/requests/${id}/accept`,unavailable=route=>route.fulfill({status:503,json:{detail:'synthetic unavailable'}})
  await page.route(accept,unavailable);await row.getByRole('button',{name:'Potvrdit povolení'}).focus();await page.keyboard.press('Enter');await panel.getByText('Výsledek rozhodnutí není známý.',{exact:false}).waitFor();await page.unroute(accept,unavailable)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Žádost stále čeká',{exact:false}).waitFor();assert(await panel.getByLabel('Uložení klíče agentem').isDisabled())
  page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Ukončit sledování'}).click();await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await row.getByRole('button',{name:'Ověřit stav klíčenky'}).click();await row.getByText('Stav odpovídá',{exact:false}).waitFor();await row.getByRole('button',{name:'Povolit',exact:true}).click()
  const lost=async route=>{const response=await route.fetch();assert.equal(response.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost response'}})}
  await page.route(accept,lost);await row.getByRole('button',{name:'Potvrdit povolení'}).click();await panel.getByText('Výsledek rozhodnutí není známý.',{exact:false}).waitFor();await page.unroute(accept,lost)
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zálohy, přístup a místní nastavení'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
  const lookup=`**/api/v1/agent-provider-changes/requests/${id}`,forged=async route=>{const response=await route.fetch(),value=await response.json();value.policy_revision++;await route.fulfill({json:value})}
  await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('povolena; agent ji ještě musí předat',{exact:false}).waitFor();assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-provider-change-review-v1')),null)
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
