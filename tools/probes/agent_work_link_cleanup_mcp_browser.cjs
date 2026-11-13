const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable run')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-work-link-browser-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_work_link_cleanup_mcp_browser_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x);let browser
 try{
  const c=await new Promise((ok,bad)=>{const timer=setTimeout(()=>bad(Error('fixture timeout '+stderr)),60000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{ok(JSON.parse(line))}catch(e){bad(e)}});server.once('exit',()=>{clearTimeout(timer);bad(Error('fixture exit '+stderr))})})
  browser=await chromium.launch({headless:true,executablePath:'/usr/bin/google-chrome',args:['--no-sandbox']});const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(c.url);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní úklid pracovních odkazů skladeb',exact:true})})
  await panel.getByText(c.job_id,{exact:false}).waitFor();await panel.getByRole('button',{name:'Odstranit pracovní odkaz'}).focus();await page.keyboard.press('Enter')
  const confirmation=panel.getByRole('group',{name:'Potvrzení odstranění pracovního odkazu'});await confirmation.waitFor()
  await page.evaluate(()=>{window.__cleanupStorageSet=Storage.prototype.setItem;Storage.prototype.setItem=function(){throw Error('synthetic storage failure')}})
  await confirmation.getByRole('button',{name:'Potvrdit odstranění'}).click();await panel.getByText('Sledování nelze uložit; rozhodnutí nebylo odesláno.').waitFor()
  assert.equal((await(await page.request.get(c.url+'/api/v1/agent-work-link-cleanup/requests/'+c.request_id)).json()).status,'pending')
  await page.evaluate(()=>{Storage.prototype.setItem=window.__cleanupStorageSet});page.once('dialog',dialog=>dialog.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  await page.route('**/api/v1/agent-work-link-cleanup/requests/*/accept',async route=>{await route.fetch();await route.abort()})
  await confirmation.getByRole('button',{name:'Potvrdit odstranění'}).focus();await page.keyboard.press('Enter')
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).waitFor();await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
  const lookup=panel.getByRole('button',{name:'Ověřit výsledek žádosti'});await lookup.waitFor();await page.waitForFunction(()=>[...document.querySelectorAll('button')].some(b=>b.textContent==='Ověřit výsledek žádosti'&&!b.disabled));await lookup.focus();await page.keyboard.press('Enter')
  try { await panel.getByText('Pracovní odkaz byl odstraněn.').waitFor({timeout:10000}) } catch(e) { throw Error('Cleanup panel: '+await panel.innerText()+'; '+e.message) }
  const result=await(await page.request.get(c.url+'/api/v1/agent-work-link-cleanup/requests/'+c.request_id)).json();assert.equal(result.status,'completed')
  const agentResult=await(await page.request.get(c.url+'/api/v1/probe/work-link-result')).json();assert.equal(agentResult.receipt.id,c.request_id);assert.equal(agentResult.receipt.status,'completed');assert.equal(agentResult.artifact_preserved,true);assert.equal(agentResult.work_removed,true)
  const policy=panel.getByLabel('Úklid navržený agentem');await policy.selectOption('direct');await panel.getByRole('button',{name:'Uložit pravidlo'}).click();await panel.getByText('Nastavení uloženo.').waitFor()
  const rule=await(await page.request.get(c.url+'/api/v1/agent-work-link-cleanup/settings')).json();assert.equal(rule.mode,'direct')
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1),true)
  for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']) {await page.getByRole('button',{name:theme}).click();assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1),true)}
  console.log(JSON.stringify({ok:true,synthetic_data:true,local_api:true,storage_failure_did_not_submit:true,keyboard_confirmation:true,lost_response_and_reload:true,receipt_completed:true,real_mcp_create_and_lookup:true,policy_changed:true,both_themes:true,viewport:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(ok=>{if(server.exitCode!==null)return ok();server.once('exit',ok);setTimeout(ok,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
