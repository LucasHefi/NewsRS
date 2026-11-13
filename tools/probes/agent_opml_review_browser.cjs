// Disposable fixture: an actual MCP request, a real local commit and a lost response.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable fixture')
 const rejecting=process.argv[3]==='reject';if(process.argv[3]&&!rejecting)throw Error('Invalid action')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-opml-review-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_opml_review_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x);let browser
 try{
  const config=await new Promise((ok,bad)=>{const timer=setTimeout(()=>bad(Error('Fixture timed out: '+stderr)),30000);const lines=readline.createInterface({input:server.stdout});lines.once('line',line=>{clearTimeout(timer);try{ok(JSON.parse(line))}catch(e){bad(e)}});server.once('exit',()=>{clearTimeout(timer);bad(Error('Fixture exited: '+stderr))})})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']});const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(config.origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zprávy a texty'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní import OPML',exact:true})}),row=panel.locator('li').filter({has:page.locator('code').filter({hasText:config.request_id})})
  await row.waitFor()
  const listRoute='**/api/v1/agent-opml/requests?limit=20',duplicate=async route=>{const response=await route.fetch(),items=await response.json();assert(items.length);await route.fulfill({json:[...items,items[0]]})}
  await page.route(listRoute,duplicate);await panel.getByRole('button',{name:'Obnovit stav'}).click();await panel.getByText('Odpověď serveru není platná.').waitFor()
  assert(await panel.getByLabel('Importy zdrojů navržené agentem').isDisabled());assert(await row.getByRole('button',{name:'Zamítnout návrh'}).isDisabled())
  await page.unroute(listRoute,duplicate);await panel.getByRole('button',{name:'Obnovit stav'}).click();await row.getByRole('button',{name:rejecting?'Zamítnout návrh':'Provést import'}).click({trial:true})
  await row.getByRole('button',{name:rejecting?'Zamítnout návrh':'Provést import'}).click();const confirm=panel.getByRole('group',{name:rejecting?'Potvrzení zamítnutí importu':'Potvrzení importu zdrojů'});await confirm.waitFor()
  await page.evaluate(()=>{window.originalSet=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k==='newsrs-opml-review-v1')throw new DOMException('Synthetic failure','QuotaExceededError');return window.originalSet.call(this,k,v)}})
  await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit import'}).click();await panel.getByText('rozhodnutí nebylo odesláno',{exact:false}).waitFor()
  let pending=await(await page.request.get(`${config.origin}/api/v1/agent-opml/requests/${config.request_id}`)).json();assert.equal(pending.status,'pending')
  await page.evaluate(()=>{Storage.prototype.setItem=window.originalSet});page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  const accept=`**/api/v1/agent-opml/requests/${config.request_id}/${rejecting?'reject':'accept'}`,unavailable=route=>route.fulfill({status:503,json:{detail:'synthetic unavailable'}})
  await page.route(accept,unavailable);await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit import'}).click();await panel.getByText('Ověřte výsledek podle identifikátoru.',{exact:false}).waitFor();await page.unroute(accept,unavailable)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Žádost stále čeká',{exact:false}).waitFor();try{assert(await panel.getByLabel('Importy zdrojů navržené agentem').isDisabled({timeout:10000}))}catch(error){console.error('OPML panel:',await panel.innerText());throw error}
  page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Ukončit sledování'}).click();await panel.getByRole('button',{name:'Obnovit stav'}).click();await row.getByRole('button',{name:rejecting?'Zamítnout návrh':'Provést import'}).click();await confirm.waitFor()
  const lost=async route=>{const result=await route.fetch();assert.equal(result.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost response'}})}
  await page.route(accept,lost);await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit import'}).click();await panel.getByText('Ověřte výsledek podle identifikátoru.',{exact:false}).waitFor();await page.unroute(accept,lost)
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zprávy a texty'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor();try{assert(await panel.getByLabel('Importy zdrojů navržené agentem').isDisabled({timeout:10000}))}catch(error){console.error('OPML panel:',await panel.innerText());throw error}
  const lookup=`**/api/v1/agent-opml/requests/${config.request_id}`,forged=async route=>{const response=await route.fetch(),value=await response.json();value.policy_revision++;await route.fulfill({json:value})}
  await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText(rejecting?`Žádost ${config.request_id} byla zamítnuta.`:`Žádost ${config.request_id} byla provedena; přidáno 1, přeskočeno 2.`).waitFor()
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-opml-review-v1')),null)
  const feeds=await(await page.request.get(`${config.origin}/api/v1/feeds`)).json();assert.equal(feeds.filter(f=>f.url==='https://example.org/new').length,rejecting?0:1)
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1));console.log(JSON.stringify({ok:true,action:rejecting?'reject':'accept',real_mcp:true,lost_reply:true,storage_failure:true,forged_policy_revision:true,viewport:390}))
 }finally{if(browser)await browser.close();if(server.exitCode===null&&server.signalCode===null){const stopped=new Promise(ok=>server.once('exit',ok));server.kill('SIGTERM');await stopped}rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
