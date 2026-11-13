// Disposable fixture: an actual MCP request, a real local commit and a lost response.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable fixture')
 const scenario=process.argv[3]||'skip',rejecting=scenario==='reject';if(!['skip','assign','create','reopen','reject'].includes(scenario))throw Error('Invalid action')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-feed-conflict-review-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_feed_conflict_review_server.py','--disposable-test-data',dir,scenario==='reject'?'skip':scenario],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x);let browser
 try{
  const config=await new Promise((ok,bad)=>{const timer=setTimeout(()=>bad(Error('Fixture timed out: '+stderr)),30000);const lines=readline.createInterface({input:server.stdout});lines.once('line',line=>{clearTimeout(timer);try{ok(JSON.parse(line))}catch(e){bad(e)}});server.once('exit',()=>{clearTimeout(timer);bad(Error('Fixture exited: '+stderr))})})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']});const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(config.origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zprávy a texty'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní rozhodnutí o sporných položkách',exact:true})}),row=panel.locator('li').filter({has:page.locator('code').filter({hasText:config.request_id})})
  await row.getByRole('button',{name:rejecting?'Zamítnout návrh':'Provést návrh'}).click();const confirm=panel.getByRole('group',{name:rejecting?'Potvrzení zamítnutí návrhu':'Potvrzení rozhodnutí'});await confirm.waitFor()
  await page.evaluate(()=>{window.originalSet=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k==='newsrs-feed-conflict-review-v1')throw new DOMException('Synthetic failure','QuotaExceededError');return window.originalSet.call(this,k,v)}})
  await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit rozhodnutí'}).click();await panel.getByText('rozhodnutí nebylo odesláno',{exact:false}).waitFor()
  let pending=await(await page.request.get(`${config.origin}/api/v1/agent-feed-conflicts/requests/${config.request_id}`)).json();assert.equal(pending.status,'pending')
  await page.evaluate(()=>{Storage.prototype.setItem=window.originalSet});page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  const accept=`**/api/v1/agent-feed-conflicts/requests/${config.request_id}/${rejecting?'reject':'accept'}`,unavailable=route=>route.fulfill({status:503,json:{detail:'synthetic unavailable'}})
  await page.route(accept,unavailable);await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit rozhodnutí'}).click();await panel.getByText('Ověřte výsledek podle identifikátoru.',{exact:false}).waitFor();await page.unroute(accept,unavailable)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Žádost stále čeká',{exact:false}).waitFor();assert(await panel.getByLabel('Rozhodnutí o sporných položkách navržená agentem').isDisabled())
  page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Ukončit sledování'}).click();await panel.getByRole('button',{name:'Obnovit stav'}).click();await row.getByRole('button',{name:rejecting?'Zamítnout návrh':'Provést návrh'}).click();await confirm.waitFor()
  const lost=async route=>{const result=await route.fetch();assert.equal(result.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost response'}})}
  await page.route(accept,lost);await confirm.getByRole('button',{name:rejecting?'Potvrdit zamítnutí':'Potvrdit rozhodnutí'}).click();await panel.getByText('Ověřte výsledek podle identifikátoru.',{exact:false}).waitFor();await page.unroute(accept,lost)
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zprávy a texty'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor();assert(await panel.getByLabel('Rozhodnutí o sporných položkách navržená agentem').isDisabled())
  const lookup=`**/api/v1/agent-feed-conflicts/requests/${config.request_id}`,forged=async route=>{const response=await route.fetch(),value=await response.json();value.policy_revision++;await route.fulfill({json:value})}
  await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText(`Žádost ${config.request_id} byla ${rejecting?'zamítnuta':'provedena'}.`).waitFor()
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-feed-conflict-review-v1')),null)
  const actual=await(await page.request.get(`${config.origin}/api/v1/agent-feed-conflicts/requests/${config.request_id}`)).json();assert.equal(actual.status,rejecting?'rejected':'accepted');if(!rejecting)assert.equal(actual.result.state,scenario==='assign'||scenario==='create'?'assigned':scenario==='reopen'?'pending':'skipped')
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1));console.log(JSON.stringify({ok:true,action:scenario,real_mcp:true,lost_reply:true,storage_failure:true,forged_policy_revision:true,viewport:390}))
 }finally{if(browser)await browser.close();if(server.exitCode===null&&server.signalCode===null){const stopped=new Promise(ok=>server.once('exit',ok));server.kill('SIGTERM');await stopped}rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
