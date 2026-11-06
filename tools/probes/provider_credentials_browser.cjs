#!/usr/bin/env node
// Disposable browser checks using only synthetic credential responses.
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs')
const {tmpdir}=require('node:os')
const {join,resolve}=require('node:path')
const assert=require('node:assert/strict')

async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Disposable browser required')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-credentials-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'feed_selection_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const origin=await new Promise((ok,fail)=>{let out='';const timer=setTimeout(()=>fail(Error('Server timeout')),60000)
   server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timer);ok(line)}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);fail(Error('Server exit '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox']})
  const page=await browser.newPage();let checks=0,puts=0,deletes=0,present=true
  await page.route('**/api/v1/provider-credentials/openai/check',route=>{checks++;return route.fulfill({json:checks===1?{present:'false'}:{present}})})
  await page.route('**/api/v1/provider-credentials/openai',async route=>{
   if(route.request().method()==='PUT'){puts++;assert.equal(route.request().postDataJSON().key,'synthetic-only');return route.fulfill({json:{saved:false}})}
   if(route.request().method()==='DELETE'){deletes++;present=false;await new Promise(done=>setTimeout(done,1200));return route.fulfill({json:{removed:true}}).catch(()=>{})}
   throw Error('Unexpected operation')
  })
  await page.goto(origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click()
  const panel=page.locator('div.article-content').filter({has:page.getByRole('heading',{name:'OpenAI',exact:true})})
  const input=panel.getByLabel('Přístupový klíč OpenAI')
  await input.fill('synthetic-only');await panel.getByRole('button',{name:'Uložit klíč do systémové klíčenky'}).click()
  await panel.getByText('Výsledek změny není potvrzen;', {exact:false}).waitFor()
  assert.equal(await input.inputValue(),'');assert(await input.isDisabled())
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click()
  await panel.getByText('Před další změnou ověřte stav klíče.',{exact:false}).waitFor()
  assert(await input.isDisabled())
  await panel.getByRole('button',{name:'Ověřit, zda je klíč uložen'}).click()
  await panel.getByText('Odpověď klíčenky není platná.').waitFor();assert(await input.isDisabled())
  await panel.getByRole('button',{name:'Ověřit, zda je klíč uložen'}).click()
  await panel.getByText('Klíč je uložen.',{exact:false}).waitFor();assert.equal(await input.isDisabled(),false)
  await page.evaluate(()=>{const old=AbortSignal.timeout.bind(AbortSignal);AbortSignal.timeout=ms=>old(ms===60000?500:ms)})
  await panel.getByLabel('Chci odstranit uložený klíč OpenAI.').check();await panel.getByRole('button',{name:'Odstranit klíč'}).click()
  await panel.getByText('Čekání na klíčenku vypršelo.',{exact:false}).waitFor()
  assert(await input.isDisabled());assert.equal(deletes,1)
  await panel.getByRole('button',{name:'Ověřit, zda je klíč uložen'}).click()
  await panel.getByText('Pro tohoto poskytovatele není v klíčence uložen klíč.',{exact:false}).waitFor()
  await panel.getByText('Předchozí operace může ještě doběhnout;', {exact:false}).waitFor()
  assert.equal(await input.isDisabled(),false);assert.equal(puts,1);assert.equal(deletes,1)
  console.log(JSON.stringify({ok:true,synthetic_responses:true,invalid_save_refused:true,invalid_check_refused:true,key_field_cleared:true,uncertain_write_requires_check:true,uncertain_state_survives_reload:true,delayed_deletion_not_retried:true,prior_operation_may_continue_explained:true,system_keyring_used:false}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
