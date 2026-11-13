#!/usr/bin/env node
// Disposable local API and Chrome's real per-tab zoom, controlled by a temporary extension.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync,writeFileSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-remaining-')),ext=mkdtempSync(join(tmpdir(),'newsrs-zoom-extension-')),profile=mkdtempSync(join(tmpdir(),'newsrs-zoom-profile-'))
 writeFileSync(join(ext,'manifest.json'),JSON.stringify({manifest_version:3,name:'NewsRS test zoom',version:'1.0',permissions:['tabs'],background:{service_worker:'worker.js'}}))
 writeFileSync(join(ext,'worker.js'),'chrome.runtime.onInstalled.addListener(() => {});')
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'playlist_remaining_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('fixture timeout')),90000);server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);bad(Error('fixture exit '+code))})})
  browser=await chromium.launchPersistentContext(profile,{headless:true,executablePath:chrome,viewport:{width:1280,height:850},ignoreDefaultArgs:['--disable-extensions'],args:['--no-sandbox','--mute-audio','--disable-extensions-except='+ext,'--load-extension='+ext]})
  const worker=browser.serviceWorkers()[0]||await browser.waitForEvent('serviceworker',{timeout:15000})
  const page=await browser.newPage();await page.goto(config.url)
  await worker.evaluate(async origin=>{const tabs=await chrome.tabs.query({url:origin+'/*'});if(tabs.length!==1)throw Error('Unexpected tabs');await chrome.tabs.setZoom(tabs[0].id,2)},config.url)
  await page.waitForFunction(()=>devicePixelRatio===2 && innerWidth===640)
  const backend=page.locator('.connection');await backend.getByText('Backend dostupný').waitFor()
  await page.route('**/api/v1/health',route=>route.fulfill({status:503,body:'unavailable'}))
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await backend.getByText('Backend nedostupný').waitFor()
  assert.equal(await page.locator('.connection + [role="alert"]').innerText(),'Backend nedostupný')
  await page.unroute('**/api/v1/health');await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await backend.getByText('Backend dostupný').waitFor()
  await page.getByRole('button',{name:'Playlist',exact:true}).first().click()
  const summary=page.locator('section').filter({has:page.getByRole('heading',{name:'Souhrn playlistu',exact:true})})
  await summary.getByText('Poslední kontrola playlistu:',{exact:false}).waitFor()
  await page.evaluate(()=>{window.__idleDateNow=Date.now;Date.now=()=>window.__idleDateNow()+31000})
  await summary.getByText('Souhrn vychází ze zastaralé',{exact:false}).waitFor()
  for(const name of ['Zapnout světlý motiv','Zapnout tmavý motiv']){
   await page.getByRole('button',{name}).click()
   assert(await summary.getByText('Souhrn vychází ze zastaralé',{exact:false}).isVisible())
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
  }
  await page.evaluate(()=>{Date.now=window.__idleDateNow;delete window.__idleDateNow;window.dispatchEvent(new Event('focus'))})
  await summary.getByText('Souhrn vychází ze zastaralé',{exact:false}).waitFor({state:'hidden'})
  const order=page.locator('section').filter({has:page.getByRole('heading',{name:'Pořadí skladeb',exact:true})})
  await order.getByText('Vyžaduje kontrolu: soubor není dostupný.').waitFor()
  const checkbox=order.getByRole('checkbox',{name:'Zobrazit jen položky vyžadující kontrolu'});await checkbox.focus();await page.keyboard.press('Space')
  await order.getByText('Zobrazeno položek: 1 z 3.',{exact:false}).waitFor()
  assert(await checkbox.evaluate(el=>el===document.activeElement));assert.equal(await order.locator('[data-playlist-entry]').count(),1)
  const player=page.locator('section.solo-player');await player.locator('summary').click()
  const repeat=player.getByRole('checkbox',{name:'Opakovat playlist'});await repeat.focus();assert(await repeat.evaluate(el=>el===document.activeElement))
  const fit=await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth,dpr:devicePixelRatio}))
  assert(fit.scroll<=fit.width+1,JSON.stringify(fit))
  await page.getByRole('button',{name:'Stream',exact:true}).first().click()
  const history=page.locator('section').filter({has:page.getByRole('heading',{name:'Historie provozu',exact:true})})
  await history.getByRole('button',{name:'Načíst historii znovu'}).waitFor()
  const reload=history.getByRole('button',{name:'Načíst historii znovu'});await reload.focus();assert(await reload.evaluate(el=>el===document.activeElement))
  for(const name of ['Zapnout světlý motiv','Zapnout tmavý motiv']){
   await page.getByRole('button',{name}).click()
   const dimensions=await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth}))
   assert(dimensions.scroll<=dimensions.width+1,JSON.stringify(dimensions))
  }
  console.log(JSON.stringify({ok:true,chrome_zoom:200,css_width:fit.width,keyboard:true,backend_failure_and_recovery:true,invalid_item:true,idle_summary_stale:true,stream_history:true,both_themes:true,real_local_api:true,synthetic_audio:true,no_page_horizontal_overflow:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});for(const path of [dir,ext,profile])rmSync(path,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
