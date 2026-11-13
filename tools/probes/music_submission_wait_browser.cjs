#!/usr/bin/env node
// Disposable backend, simulated submission latency; no model or external service.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict'),{randomUUID}=require('node:crypto')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser and Chromium')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-queue-ui-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'music_queue_visibility_server.py'),'--disposable-test-data',dir]);let browser,page
 try{
  const config=await new Promise((ok,bad)=>{let text='';const timer=setTimeout(()=>bad(Error('fixture timeout')),60000)
   server.stdout.on('data',chunk=>{text+=chunk;const line=text.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('fixture exit '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox']});page=await browser.newPage({viewport:{width:390,height:850}})
  await page.route('**/api/v1/music/runtime',async route=>{const upstream=await route.fetch();const data=await upstream.json();data.license_acknowledged=true;data.generation_available=true;data.variants=data.variants.map(v=>({...v,detected:true}));await route.fulfill({json:data})})
  let calls=0,lastId=''
  await page.route('**/api/v1/music/jobs',async route=>{
   if(route.request().method()!=='POST')return route.continue()
   calls++;lastId=route.request().postDataJSON().request_key
   await new Promise(resolve=>setTimeout(resolve,calls===1?11500:3000))
   try{await route.fulfill({json:{job_id:randomUUID(),status:'queued',created:true,worker_started:false,worker_mode:'external'}})}catch{}
  })
  let lookup='missing'
  await page.route('**/api/v1/music/jobs/request-receipts/*',route=>lookup==='missing'?route.fulfill({status:404,json:{detail:'not found'}}):route.fulfill({json:{request_key:lookup==='wrong'?randomUUID():lastId,job:lookup==='bad'?{id:randomUUID(),status:'queued'}:{id:randomUUID(),lyric_revision_id:randomUUID(),title:'Píseň',engine:'yue2',model:'yue2-3b-q8_0',status:'queued',duration_seconds:10,steps:8,progress:null,failure_code:null,result_id:null,retry_of_job_id:null,retry_job_id:null}}}))
  page.on('dialog',dialog=>dialog.accept())
  await page.goto(config.origin);await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  const form=page.locator('section').filter({has:page.getByRole('heading',{name:'Nová hudební úloha'})})
  await page.evaluate(()=>sessionStorage.setItem('newsrs-unresolved-music-request',''))
  await page.reload();await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  await form.getByText('Uložené sledování hudebního požadavku nelze přečíst.',{exact:false}).waitFor()
  assert(await form.getByRole('button',{name:'Zařadit generování'}).isDisabled())
  await form.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-unresolved-music-request')),null)
  const select=form.getByLabel('Schválený text');await select.locator('option').filter({hasText:'Píseň'}).waitFor({state:'attached'})
  await select.selectOption({label:'Píseň'})
  await form.getByRole('button',{name:'Zařadit generování'}).click()
  await form.getByText('Ověřují se modelové soubory',{exact:false}).waitFor()
  await page.waitForTimeout(10500);assert.equal(await form.getByText('Výsledek zařazení není známý.',{exact:false}).count(),0)
  await form.getByText('Úloha je ve frontě; ověřte',{exact:false}).waitFor();assert.equal(calls,1)
  await form.getByRole('button',{name:'Zařadit generování'}).click()
  const stop=form.getByRole('button',{name:'Přestat čekat na odpověď'});await stop.focus();await page.keyboard.press('Enter')
  await form.getByText('Výsledek zařazení není známý.',{exact:false}).waitFor()
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-last-music-request')),lastId)
  assert.equal(await form.getByRole('button',{name:'Zařadit generování'}).isDisabled(),true)
  await page.reload();await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  await form.getByText('Výsledek tohoto pokusu není ověřený.',{exact:false}).waitFor()
  await form.getByRole('button',{name:'Zjistit stav posledního pokusu'}).click();await form.getByText('Ani nenalezený požadavek nedokazuje',{exact:false}).waitFor()
  assert.equal(await form.getByRole('button',{name:'Zařadit generování'}).isDisabled(),true)
  lookup='bad';await form.getByRole('button',{name:'Zjistit stav posledního pokusu'}).click();await form.getByText('Ani nenalezený požadavek nedokazuje',{exact:false}).waitFor()
  assert.equal(await form.getByRole('button',{name:'Zařadit generování'}).isDisabled(),true)
  lookup='wrong';await form.getByRole('button',{name:'Zjistit stav posledního pokusu'}).click();await form.getByText('Ani nenalezený požadavek nedokazuje',{exact:false}).waitFor()
  assert.equal(await form.getByRole('button',{name:'Zařadit generování'}).isDisabled(),true)
  await page.evaluate(()=>{window.__musicRemove=Storage.prototype.removeItem;Storage.prototype.removeItem=function(key){if(key==='newsrs-unresolved-music-request')throw new DOMException('Synthetic failure','SecurityError');return window.__musicRemove.call(this,key)}})
  lookup='ok';await form.getByRole('button',{name:'Zjistit stav posledního pokusu'}).click();await form.getByText('Výsledek byl načten, ale uložené sledování nelze odstranit',{exact:false}).waitFor()
  assert(await form.getByRole('button',{name:'Zařadit generování'}).isDisabled());assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-unresolved-music-request')),lastId)
  await page.evaluate(()=>{Storage.prototype.removeItem=window.__musicRemove;delete window.__musicRemove})
  await form.getByRole('button',{name:'Zjistit stav posledního pokusu'}).click();await form.getByText('Poslední pokus: Čeká ve frontě.').waitFor()
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-unresolved-music-request')),null)
  assert.equal(calls,2)
  await page.evaluate(()=>{window.__musicSet=Storage.prototype.setItem;Storage.prototype.setItem=function(key,value){if(key==='newsrs-unresolved-music-request')throw new DOMException('Synthetic failure','QuotaExceededError');return window.__musicSet.call(this,key,value)}})
  await select.selectOption({label:'Píseň'});await form.getByRole('button',{name:'Zařadit generování'}).click();await form.getByRole('button',{name:'Přestat čekat na odpověď'}).click()
  await form.getByText('Sledování je dostupné pouze v tomto okně',{exact:false}).waitFor();assert(await form.getByRole('button',{name:'Zařadit generování'}).isDisabled())
  await form.getByRole('button',{name:'Ukončit sledování neověřeného pokusu'}).click();await page.evaluate(()=>{Storage.prototype.setItem=window.__musicSet;delete window.__musicSet})
  assert.equal(calls,3)
  const inaccessible=await browser.newPage({viewport:{width:390,height:850}})
  try{await inaccessible.addInitScript(()=>{const read=Storage.prototype.getItem;Storage.prototype.getItem=function(key){if(key==='newsrs-unresolved-music-request')throw new DOMException('Synthetic failure','SecurityError');return read.call(this,key)}});await inaccessible.goto(config.origin);await inaccessible.getByRole('button',{name:'Generování',exact:true}).first().click();const other=inaccessible.locator('section').filter({has:inaccessible.getByRole('heading',{name:'Nová hudební úloha'})});await other.getByText('Uložené sledování hudebního požadavku nelze přečíst.',{exact:false}).waitFor();assert(await other.getByRole('button',{name:'Zařadit generování'}).isDisabled())}finally{await inaccessible.close()}
  console.log(JSON.stringify({ok:true,over_ten_seconds:true,cancel_wait_keyboard:true,reload_preserves_pending:true,missing_invalid_and_wrong_uuid_do_not_unlock:true,empty_record_blocks:true,read_failure_blocks:true,remove_failure_blocks:true,write_failure_warns:true,no_automatic_resubmit:true,simulated_submission:true,viewport_width:390}))
 }finally{if(page)await page.unrouteAll({behavior:'ignoreErrors'});if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
