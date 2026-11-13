// Disposable fixture: an actual MCP request, a real local commit and a lost response.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable fixture')
 const rejecting=process.argv[3]==='reject';if(process.argv[3]&&!rejecting)throw Error('Invalid action')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-vst3-preview-review-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_vst3_preview_review_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x);let browser
 try{
  const config=await new Promise((ok,bad)=>{const timer=setTimeout(()=>bad(Error('Fixture timed out: '+stderr)),30000);const lines=readline.createInterface({input:server.stdout});lines.once('line',line=>{clearTimeout(timer);try{ok(JSON.parse(line))}catch(e){bad(e)}});server.once('exit',()=>{clearTimeout(timer);bad(Error('Fixture exited: '+stderr))})})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']});const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(config.origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zpracování a náhledy VST3'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní VST3 náhled skladby',exact:true})}),row=panel.locator('li').filter({has:page.locator('code').filter({hasText:config.request_id})})
  await row.getByRole('button',{name:rejecting?'Zamítnout žádost':'Povolit náhled'}).click();const confirm=panel.getByRole('group',{name:rejecting?'Potvrzení zamítnutí žádosti':'Potvrzení náhledu skladby'});await confirm.waitFor()
  await page.evaluate(()=>{window.originalSet=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k==='newsrs-vst3-preview-review-v1')throw new DOMException('Synthetic failure','QuotaExceededError');return window.originalSet.call(this,k,v)}})
  await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit náhled'}).click();await panel.getByText('rozhodnutí nebylo odesláno',{exact:false}).waitFor()
  let pending=await(await page.request.get(`${config.origin}/api/v1/agent-vst3-preview/requests/${config.request_id}`)).json();assert.equal(pending.status,'pending')
  await page.evaluate(()=>{Storage.prototype.setItem=window.originalSet});page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  const accept=`**/api/v1/agent-vst3-preview/requests/${config.request_id}/${rejecting?'reject':'accept'}`,unavailable=route=>route.fulfill({status:503,json:{detail:'synthetic unavailable'}})
  await page.route(accept,unavailable);await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit náhled'}).click();await panel.getByText('Ověřte výsledek podle identifikátoru',{exact:false}).waitFor();await page.unroute(accept,unavailable)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Žádost stále čeká',{exact:false}).waitFor();assert(await panel.getByLabel('Náhled skladby agentem').isDisabled())
  page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Ukončit sledování'}).click();await panel.getByRole('button',{name:'Obnovit stav'}).click();await row.getByRole('button',{name:rejecting?'Zamítnout žádost':'Povolit náhled'}).click();await confirm.waitFor()
  const lost=async route=>{const result=await route.fetch();assert.equal(result.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost response'}})}
  await page.route(accept,lost);await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit náhled'}).click();await panel.getByText('Ověřte výsledek podle identifikátoru',{exact:false}).waitFor();await page.unroute(accept,lost)
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zpracování a náhledy VST3'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor();assert(await panel.getByLabel('Náhled skladby agentem').isDisabled())
  const lookup=`**/api/v1/agent-vst3-preview/requests/${config.request_id}`,forged=async route=>{const response=await route.fetch(),value=await response.json();value.policy_revision++;await route.fulfill({json:value})}
  if(!rejecting){
   const saved=await page.evaluate(()=>sessionStorage.getItem('newsrs-vst3-preview-review-v1'));assert(saved)
   const running=async route=>{const response=await route.fetch(),value=await response.json();value.status='running';value.started_at=value.created_at;value.resolved_at=null;await route.fulfill({json:value})}
   await page.route(lookup,running);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Příprava probíhá; výsledek zůstává sledovaný.').waitFor();assert.notEqual(await page.evaluate(()=>sessionStorage.getItem('newsrs-vst3-preview-review-v1')),null);await page.unroute(lookup,running)
   const ready=async route=>{const response=await route.fetch(),value=await response.json(),created=value.created_at;value.status='ready';value.started_at=created;value.resolved_at=created;value.result={sha256:'a'.repeat(64),file_identity:'b'.repeat(64),size_bytes:1024,frames:value.source.frames,latency_samples:0,clipped_samples:0,created_at:created,expires_at:created+3600};await route.fulfill({json:value})}
   await page.route(lookup,ready);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('náhled byl připraven; dostupnost souboru ověřte před přehráním',{exact:false}).waitFor();await page.unroute(lookup,ready)
   await page.evaluate(value=>sessionStorage.setItem('newsrs-vst3-preview-review-v1',value),saved);await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zpracování a náhledy VST3'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
  }
  await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText(`Žádost ${config.request_id}: ${rejecting?'zamítnuta':'schválena; agent ji ještě musí předat'}.`).waitFor()
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-vst3-preview-review-v1')),null)
  const actual=await(await page.request.get(`${config.origin}/api/v1/agent-vst3-preview/requests/${config.request_id}`)).json();assert.equal(actual.status,rejecting?'rejected':'approved');assert.equal((await(await page.request.get(`${config.origin}/api/v1/tracks`)).json()).length,1)
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1));console.log(JSON.stringify({ok:true,action:rejecting?'reject':'accept',real_mcp:true,lost_reply:true,storage_failure:true,forged_policy_revision:true,viewport:390}))
 }finally{if(browser)await browser.close();if(server.exitCode===null&&server.signalCode===null){const stopped=new Promise(ok=>server.once('exit',ok));server.kill('SIGTERM');await stopped}rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
