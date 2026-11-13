// Two isolated local review paths with a deliberately lost post-commit response.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function run(browser,kind){
 const isStart=kind==='start',dir=mkdtempSync(path.join(tmpdir(),isStart?'newsrs-start-fresh-':'newsrs-local-fresh-'))
 const server=spawn(path.resolve('.venv/bin/python'),[`tools/probes/agent_local_${kind}_freshness_server.py`,'--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x)
 try{
  const c=await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Fixture timeout '+stderr)),30000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line))}catch(e){reject(e)}});server.once('exit',()=>{clearTimeout(timer);reject(Error('Fixture exited '+stderr))})})
  const page=await browser.newPage({viewport:{width:390,height:850}})
  try{
   const panel=page.locator('section').filter({has:page.getByRole('heading',{name:isStart?'Agentní spuštění místního přehrávače':'Agentní ovládání místního přehrávače',exact:true})})
   const heartbeat=async()=>{const response=await page.request.post(c.origin+(isStart?'/api/v1/agent-local-start/presence':'/api/v1/playback/lease/heartbeat'),{data:isStart?c.sample:{token:c.token,entry_id:c.sample.entry_id,local_player:c.sample}});assert.equal(response.status(),200);return response.json()}
   await page.goto(c.origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Playlist a místní přehrávání'}).click();await heartbeat();await panel.getByRole('button',{name:'Obnovit stav'}).click()
   const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:c.id})}),open=row.getByRole('button',{name:isStart?'Povolit spuštění':'Povolit příkaz'})
   await open.waitFor();await page.waitForFunction(el=>!el.disabled&&el.getAttribute('aria-disabled')!=='true',await open.elementHandle())
   const request=`**/api/v1/agent-local-${kind}/requests/${c.id}/accept`;await page.route(request,async route=>{const response=await route.fetch();assert.equal(response.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost reply'}})})
   await open.click();await row.getByRole('button',{name:isStart?'Potvrdit spuštění':'Potvrdit příkaz'}).click();await panel.locator('[role=alert]').filter({hasText:'Ověřte výsledek žádosti.'}).waitFor();await page.unroute(request)
   await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Playlist a místní přehrávání'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
   const lookup=`**/api/v1/agent-local-${kind}/requests/${c.id}`;const forged=async route=>{const response=await route.fetch(),body=await response.json();body.title+=' podvrh';await route.fulfill({json:body})}
   await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
   const impossible=async route=>{const response=await route.fetch(),body=await response.json();body.result_code='applied';await route.fulfill({json:body})}
   await page.route(lookup,impossible);const impossibleResponse=page.waitForResponse(r=>r.url().endsWith(`/api/v1/agent-local-${kind}/requests/${c.id}`));await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await impossibleResponse;await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,impossible)
   await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Příkaz čeká na předání; výsledek zatím není znám.',{exact:false}).waitFor()
   const delivered=await heartbeat();assert.equal(delivered.command?.request_id,c.id)
   await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Příkaz byl předán; výsledek zatím není znám.',{exact:false}).waitFor()
   const ack=await page.request.post(`${c.origin}/api/v1/agent-local-${kind}/requests/${c.id}/ack`,{data:{claim:delivered.command.claim,result:'applied'}});assert.equal(ack.status(),200)
   await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Příkaz byl potvrzen přehrávačem jako provedený.',{exact:false}).waitFor();assert.equal(await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).count(),0)
   await page.evaluate(k=>sessionStorage.setItem(k,'{bad'),`newsrs-local-${kind}-review-v1`);await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Playlist a místní přehrávání'}).click();await panel.getByText('Uložené sledování nelze přečíst',{exact:false}).waitFor();page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
   console.log(JSON.stringify({kind,ok:true,real_api:true,lost_reply:true,reload:true,forged_response_rejected:true,inconsistent_status_rejected:true,invalid_storage:true,ready:true,delivered:true,completed:true,synthetic_player:true}))
  }finally{await page.close()}
 }finally{server.kill('SIGTERM');await new Promise(resolve=>server.once('exit',resolve));rmSync(dir,{recursive:true,force:true})}
}
async function main(){if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable run');const browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']});try{await run(browser,'start');await run(browser,'control')}finally{await browser.close()}}
main().catch(e=>{console.error(e);process.exitCode=1})
