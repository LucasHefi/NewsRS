#!/usr/bin/env node
// Exercise a manual retry against an isolated database and simulated alert outage.
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs')
const {tmpdir}=require('node:os')
const {join,resolve}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
  const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
  if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Explicit disposable browser and Chromium required')
  const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-overview-empty-'))
  const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'overview_empty_server.py'),'--disposable-test-data',dir]);let browser
  try{
    const {url}=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Server timeout')),60000)
      server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
      server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Server exited '+code))})})
    browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
    const page=await browser.newPage({viewport:{width:390,height:844}})
    let mode='fail',calls=0,release
    await page.route('**/api/v1/alerts',async route=>{calls++
      if(mode==='fail')return route.fulfill({status:503,json:{detail:'synthetic outage'}})
      if(mode==='hold')await new Promise(done=>{release=done})
      const now=new Date().toISOString()
      return route.fulfill({json:{observed_at:now,gpu_observed_at:now,issues:[{key:'feeds',severity:'warning',count:1}],checks:{disk:'available',gpu:'available',feeds:'available',jobs:'available'}}}).catch(()=>{})
    })
    await page.goto(url)
    const priority=page.locator('section.overview-priority')
    await priority.getByText('Nelze ověřit: upozornění',{exact:false}).waitFor()
    const retry=priority.getByRole('button',{name:'Obnovit kontroly'})
    await page.waitForFunction(el=>el.getAttribute('aria-disabled')==='false',await retry.elementHandle())
    for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']){
      await page.getByRole('button',{name:theme}).click()
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))
      assert(await retry.isVisible())
    }
    mode='hold';const before=calls
    await retry.focus();await page.keyboard.press('Enter')
    for(let n=0;n<100&&!release;n++)await page.waitForTimeout(20)
    assert(release,'Retry did not issue request')
    await page.waitForFunction(el=>el.getAttribute('aria-disabled')==='true',await retry.elementHandle())
    assert(await retry.evaluate(el=>el===document.activeElement))
    await page.keyboard.press('Enter');await page.waitForTimeout(250)
    assert.equal(calls,before+1,'Repeated activation while loading must not send another request')
    mode='success';release()
    await priority.getByText('Zdroje zpráv vyžadující kontrolu: 1',{exact:false}).waitFor()
    await page.waitForFunction(el=>el.getAttribute('aria-disabled')==='false',await retry.elementHandle())
    assert(await retry.evaluate(el=>el===document.activeElement),'Retry must retain keyboard focus')
    assert.equal(await priority.getByText('Nelze ověřit: upozornění',{exact:false}).count(),0)
    const open=priority.getByRole('button',{name:'Zkontrolovat zdroje'})
    await open.focus();await page.keyboard.press('Enter')
    await page.getByRole('heading',{name:'Zprávy',level:1}).waitFor()
    const filter=page.locator('#feed-filter');await filter.waitFor()
    assert.equal(await filter.inputValue(),'problem')
    assert(await filter.evaluate(el=>el===document.activeElement))
    console.log(JSON.stringify({ok:true,real_local_api:true,synthetic_alert_outage:true,keyboard_retry:true,no_duplicate_while_loading:true,focus_preserved:true,alert_navigation:true,themes:2,viewport_width:390}))
  }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
