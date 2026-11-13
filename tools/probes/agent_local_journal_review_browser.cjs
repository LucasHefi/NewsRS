// Disposable fixture: an actual MCP request, a real local commit and a lost response.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable fixture')
 const kind=process.argv[3],rejecting=process.argv[4]==='reject';if(!['dataset','plugin'].includes(kind)||(process.argv[4]&&!rejecting))throw Error('Invalid action')
 const endpoint=kind==='dataset'?'agent-dataset-selection':'agent-plugin-registry',key=`newsrs-${kind}-review-v1`,heading=kind==='dataset'?'Agentní výběr dat pro další spuštění':'Agentní správa textových pluginů',group=kind==='dataset'?'Potvrzení výběru dat':'Potvrzení změny pluginu',policy=kind==='dataset'?'Změny výběru agentem':'Změny pluginů agentem'
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-ace-review-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/overview_local_reviews_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x);let browser
 try{
  const config=await new Promise((ok,bad)=>{const timer=setTimeout(()=>bad(Error('Fixture timed out: '+stderr)),30000);const lines=readline.createInterface({input:server.stdout});lines.once('line',line=>{clearTimeout(timer);try{ok(JSON.parse(line))}catch(e){bad(e)}});server.once('exit',()=>{clearTimeout(timer);bad(Error('Fixture exited: '+stderr))})})
  config.request_id=kind==='dataset'?config.dataset_id:config.plugin_id
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']});const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(config.origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zálohy, přístup a místní nastavení'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:heading,exact:true})}),row=panel.locator('li').filter({has:page.locator('code').filter({hasText:config.request_id})})
  await row.getByRole('button',{name:rejecting?'Zamítnout žádost':'Povolit změnu'}).click();const confirm=panel.getByRole('group',{name:group});await confirm.waitFor()
  await page.evaluate(key=>{window.originalSet=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k===key)throw new DOMException('Synthetic failure','QuotaExceededError');return window.originalSet.call(this,k,v)}},key)
  await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit žádost'}).click();await panel.getByText('rozhodnutí nebylo odesláno',{exact:false}).waitFor()
  let pending=await(await page.request.get(`${config.origin}/api/v1/${endpoint}/requests/${config.request_id}`)).json();assert.equal(pending.status,'pending')
  await page.evaluate(()=>{Storage.prototype.setItem=window.originalSet});page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  const accept=`**/api/v1/${endpoint}/requests/${config.request_id}/${rejecting?'reject':'accept'}`,unavailable=route=>route.fulfill({status:503,json:{detail:'synthetic unavailable'}})
  await page.route(accept,unavailable);await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit žádost'}).click();await panel.getByText('Ověřte výsledek žádosti',{exact:false}).waitFor();await page.unroute(accept,unavailable)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Žádost stále čeká',{exact:false}).waitFor();assert(await panel.getByLabel(policy).isDisabled())
  page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Ukončit sledování'}).click();await panel.getByRole('button',{name:'Obnovit stav'}).click();await row.getByRole('button',{name:rejecting?'Zamítnout žádost':'Povolit změnu'}).click();await confirm.waitFor()
  const lost=async route=>{const result=await route.fetch();assert.equal(result.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost response'}})}
  await page.route(accept,lost);await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit žádost'}).click();await panel.getByText('Ověřte výsledek žádosti',{exact:false}).waitFor();await page.unroute(accept,lost)
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zálohy, přístup a místní nastavení'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor();assert(await panel.getByLabel(policy).isDisabled())
  const lookup=`**/api/v1/${endpoint}/requests/${config.request_id}`,forged=async route=>{const response=await route.fetch(),value=await response.json();value.expected_policy_revision++;await route.fulfill({json:value})}
  if(!rejecting){
   const saved=await page.evaluate(key=>sessionStorage.getItem(key),key);assert(saved)
   const applying=async route=>{const response=await route.fetch(),value=await response.json();value.status='applying';value.resolved_at=null;value.result_revision=null;await route.fulfill({json:value})};await page.route(lookup,applying);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Změna probíhá; výsledek zůstává sledovaný.').waitFor();await page.unroute(lookup,applying)
   const completed=valid=>async route=>{const response=await route.fetch(),value=await response.json();value.status='completed';value.resolved_at=value.created_at;value.result_revision=valid?value.request_id:'00000000-0000-4000-8000-000000000000';await route.fulfill({json:value})}
   const invalid=completed(false);await page.route(lookup,invalid);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,invalid)
   const valid=completed(true);await page.route(lookup,valid);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText(`Žádost ${config.request_id}: ${kind==='dataset'?'výběr byl uložen pro další spuštění':'registr byl změněn'}.`).waitFor();await page.unroute(lookup,valid)
   await page.evaluate(({key,value})=>sessionStorage.setItem(key,value),{key,value:saved});await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zálohy, přístup a místní nastavení'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
  }
  await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText(`Žádost ${config.request_id}: ${rejecting?'zamítnuta':'schválena; agent ji ještě musí předat'}.`).waitFor()
  assert.equal(await page.evaluate(key=>sessionStorage.getItem(key),key),null)
  const actual=await(await page.request.get(`${config.origin}/api/v1/${endpoint}/requests/${config.request_id}`)).json();assert.equal(actual.status,rejecting?'rejected':'approved')
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1));console.log(JSON.stringify({ok:true,action:rejecting?'reject':'accept',real_mcp:false,real_local_journal:true,lost_reply:true,storage_failure:true,forged_policy_revision:true,synthetic_result_revision:!rejecting,viewport:390}))
 }finally{if(browser)await browser.close();if(server.exitCode===null&&server.signalCode===null){const stopped=new Promise(ok=>server.once('exit',ok));server.kill('SIGTERM');await stopped}rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
