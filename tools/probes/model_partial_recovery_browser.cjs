#!/usr/bin/env node
// Real model manager and UI with synthetic, in-memory HTTP and a disposable database.
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {mkdtempSync,rmSync,readFileSync,existsSync}=require('node:fs')
const {tmpdir}=require('node:os')
const {join,resolve}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Disposable browser and absolute Chromium required')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-model-recovery-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'model_partial_recovery_server.py'),'--disposable-test-data',dir]);let browser
 try {
  const origin=await new Promise((ok,fail)=>{let out='';const timer=setTimeout(()=>fail(Error('Server timeout')),60000)
   server.stdout.on('data',data=>{out+=data;const line=out.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timer);ok(line)}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);fail(Error('Server exit '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox']})
  const page=await browser.newPage();await page.goto(origin);await page.getByRole('button',{name:'Modely',exact:true}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'YuE2 3B'})})
  await panel.getByLabel('Seznámil/a jsem se s podmínkami této konkrétní verze modelu.').check()
  await panel.getByRole('button',{name:'Uložit potvrzení'}).click()
  await panel.getByText('Seznámení s podmínkami této konkrétní revize je zaznamenáno.').waitFor()
  await panel.getByRole('button',{name:'Stáhnout nebo pokračovat'}).click()
  await panel.getByText('Kontrolní součet staženého souboru nesouhlasí.',{exact:false}).waitFor({timeout:15000})
  const folder=join(dir,'models/yue2-gguf/e630f2b8f6aedf8254c3186438633c1b5eeaf80a'),partial=join(folder,'YuE2-3B-Q8_0.gguf.part'),final=join(folder,'YuE2-3B-Q8_0.gguf')
  assert.equal(existsSync(partial),true);assert.equal(existsSync(final),false)
  await panel.getByText('Začít přípravu souborů znovu',{exact:true}).click()
  const reset=panel.getByRole('button',{name:'Odstranit rozpracované části'})
  assert.equal(await reset.isDisabled(),true)
  await panel.getByLabel('Chci odstranit rozpracované části.').check();await reset.click()
  await panel.getByText('Rozpracované části byly odstraněny.').waitFor()
  assert.equal(existsSync(partial),false);assert.equal(readFileSync(join(folder,'YuE2-Vae-F32.gguf'),'utf8'),'synthetic vae contents')
  await panel.getByRole('button',{name:'Stáhnout nebo pokračovat'}).click()
  await panel.getByText('Soubory v úložišti NewsRS byly zkontrolovány.',{exact:false}).waitFor({timeout:15000})
  assert.equal(readFileSync(final,'utf8'),'synthetic model contents');assert.equal(existsSync(partial),false)
  console.log(JSON.stringify({ok:true,actual_manager_and_ui:true,synthetic_manifest_and_http:true,corrupt_partial_preserved:true,explicit_reset_required:true,vae_preserved:true,redownload_verified:true,no_real_model_or_user_consent:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
