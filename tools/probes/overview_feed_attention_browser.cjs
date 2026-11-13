#!/usr/bin/env node
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-feed-attention-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'overview_feed_attention_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('fixture timeout')),90000);server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);bad(Error('fixture exit '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox']})
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.origin)
  const warning=page.locator('section.overview-priority li').filter({hasText:'Zdroje zpráv vyžadující kontrolu'})
  const button=warning.getByRole('button',{name:'Zkontrolovat zdroje'});await button.waitFor();await button.focus();await page.keyboard.press('Enter')
  const filter=page.locator('#feed-filter');await filter.waitFor();await page.waitForFunction(()=>document.activeElement?.id==='feed-filter')
  assert.equal(await filter.inputValue(),'problem');await page.getByText('Filtru odpovídá 2 z 5 zdrojů.',{exact:false}).waitFor()
  const edit=page.getByRole('button',{name:'Upravit zdroj error'});await edit.focus()
  assert.equal((await page.request.post(config.origin+'/__test/clear-attention')).status(),200)
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await page.getByText('Zdroj již neodpovídá filtru; zůstane zobrazený, dokud z něj neodejdete.').waitFor()
  assert(await edit.evaluate(el=>el===document.activeElement));await filter.focus();await page.getByText('Aktuálně žádný zdroj filtru neodpovídá.',{exact:false}).waitFor();assert(!(await edit.isVisible()))
  await filter.selectOption('all');await page.getByText('Filtru odpovídá 5 z 5 zdrojů.',{exact:false}).waitFor()
  assert.equal((await page.request.post(config.origin+'/__test/set-error')).status(),200)
  await page.getByRole('button',{name:'Přehled',exact:true}).first().click();await button.waitFor()
  assert.equal((await page.request.post(config.origin+'/__test/clear-attention')).status(),200)
  await button.click();await page.getByText('Aktuálně žádný zdroj filtru neodpovídá.',{exact:false}).waitFor()
  await page.getByRole('button',{name:'Přehled',exact:true}).first().click();await page.getByRole('button',{name:'Zprávy',exact:true}).first().click();assert.equal(await filter.inputValue(),'all')
  console.log(JSON.stringify({ok:true,focus:true,focus_survives_refresh:true,attention:true,stale_alert_empty:true,normal_navigation:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
