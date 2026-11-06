#!/usr/bin/env node
// Run only within the disposable Secret Service harness; never use user credentials.
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs')
const {tmpdir}=require('node:os')
const {join,resolve}=require('node:path')
const assert=require('node:assert/strict')

async function main(){
 if(!process.argv.includes('--run-disposable-secret-service')||!process.env.HOME?.startsWith('/tmp/newsrs-secret-service-')||!process.env.DBUS_SESSION_BUS_ADDRESS?.startsWith('unix:'))throw Error('Disposable Secret Service is required')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-credentials-real-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'feed_selection_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const origin=await new Promise((ok,fail)=>{let out='';const timer=setTimeout(()=>fail(Error('Server timeout')),30000)
   server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timer);ok(line)}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);fail(Error('Server exit '+code))})})
  browser=await chromium.launch({headless:true,executablePath:'/usr/bin/google-chrome',args:['--no-sandbox']})
  const page=await browser.newPage();await page.goto(origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click()
  const panel=page.locator('div.article-content').filter({has:page.getByRole('heading',{name:'Anthropic',exact:true})})
  const key=panel.getByLabel('Přístupový klíč Anthropic')
  await key.fill('newsrs-synthetic-browser-key');await panel.getByRole('button',{name:'Uložit klíč do systémové klíčenky'}).click()
  await panel.getByText('Klíč byl předán systémové klíčence.').waitFor();assert.equal(await key.inputValue(),'')
  await panel.getByRole('button',{name:'Ověřit, zda je klíč uložen'}).click()
  await panel.getByText('Klíč je uložen.',{exact:false}).waitFor()
  await panel.getByLabel('Chci odstranit uložený klíč Anthropic.').check();await panel.getByRole('button',{name:'Odstranit klíč'}).click()
  await panel.getByText('Klíč byl odstraněn.').waitFor()
  await panel.getByRole('button',{name:'Ověřit, zda je klíč uložen'}).click()
  await panel.getByText('Pro tohoto poskytovatele není v klíčence uložen klíč.').waitFor()
  console.log(JSON.stringify({ok:true,real_secret_service:true,real_browser:true,save_check_remove:true,synthetic_key_only:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
