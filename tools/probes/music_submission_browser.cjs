// Exercise uncertain queue replies using an isolated backend and no model.
const {chromium}=require('playwright'), {spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs'), {tmpdir}=require('node:os'), {join}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium')
 if(!process.argv.includes('--run-disposable-browser')||i<0||!process.argv[i+1]?.startsWith('/'))throw Error('Explicit disposable browser required')
 const dir=mkdtempSync(join(tmpdir(),'newsrs-submit-ui-'))
 const server=spawn(join(__dirname,'../../.venv/bin/python'),[join(__dirname,'music_submission_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('server timeout')),60000)
   server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);bad(Error('server exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:process.argv[i+1],args:['--no-sandbox']})
  const page=await browser.newPage()
  await page.route('**/api/v1/music/runtime',async route=>{const upstream=await route.fetch(), runtime=await upstream.json();runtime.license_acknowledged=true;runtime.generation_available=true;runtime.variants.forEach(v=>v.detected=true);return route.fulfill({response:upstream,json:runtime})})
  let sent=0, lastKey='', savedId=''
  await page.route('**/api/v1/music/jobs',async route=>{
   if(route.request().method()!=='POST')return route.continue()
   sent++;lastKey=route.request().postDataJSON().request_key
   const upstream=await route.fetch();assert.equal(upstream.status(),200);savedId=(await upstream.json()).job_id
   return route.fulfill({status:200,contentType:'application/json',body:'{'})
  })
  await page.goto(config.origin);await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  const form=page.locator('section').filter({has:page.getByRole('heading',{name:'Studio generování hudby'})})
  const select=form.getByLabel('Schválený text',{exact:true})
  const option=select.locator('option').filter({hasText:'Píseň'})
  await option.waitFor({state:'attached'})
  await select.selectOption(await option.getAttribute('value'))
  const advanced=form.locator('.music-advanced summary')
  const steps=form.locator('#music-steps')
  await advanced.click()
  await steps.fill('65')
  await advanced.click()
  await form.getByRole('button',{name:'Zařadit generování'}).click()
  assert.equal(await steps.evaluate(input=>input===document.activeElement && input.closest('details').open),true)
  assert.equal(sent,0)
  await steps.fill('32')
  await form.getByRole('button',{name:'Zařadit generování'}).click()
  await form.getByText('Výsledek zařazení není známý.',{exact:false}).waitFor()
  const actual=await (await page.request.get(config.origin+'/api/v1/music/jobs/by-request/'+lastKey)).json()
  assert.equal(actual.id,savedId);assert.equal(actual.status,'queued');assert.equal(sent,1)
  await form.getByRole('button',{name:'Zjistit stav posledního pokusu'}).click()
  await form.getByText('Poslední pokus: Čeká ve frontě.').waitFor();assert.equal(sent,1)
  let retries=0, retryKey='', retryId=''
  await page.route('**/api/v1/music/jobs/*/retry',async route=>{retries++;retryKey=route.request().postDataJSON().request_key;const upstream=await route.fetch();assert.equal(upstream.status(),200);retryId=(await upstream.json()).job_id;return route.fulfill({status:503,json:{detail:'synthetic lost response'}})})
  const panel=page.locator('#music-jobs');const retry=panel.getByRole('button',{name:/^Opakovat \d+\. úlohu Píseň$/});await retry.waitFor();await retry.click()
  await panel.getByText('Výsledek opakování není známý;',{exact:false}).waitFor()
  const repeated=await (await page.request.get(config.origin+'/api/v1/music/jobs/by-request/'+retryKey)).json()
  assert.equal(repeated.id,retryId);assert.equal(repeated.retry_of_job_id,config.failed_id);assert.equal(retries,1)
  await form.getByRole('button',{name:'Zjistit stav posledního pokusu'}).click()
  await form.getByText('Poslední pokus: Čeká ve frontě.').waitFor();assert.equal(retries,1)
  await page.unrouteAll({behavior:'wait'})
  console.log(JSON.stringify({ok:true,synthetic_model_checks:true,actual_queue_write:true,malformed_success_and_server_error:true,both_writes_recovered_by_key:true,no_automatic_retry:true,hidden_invalid_field_focused:true,no_model_started:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
