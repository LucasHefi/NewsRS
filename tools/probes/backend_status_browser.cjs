// Disposable API; simulate focus, stale responses and a failed health request.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Explicit disposable run required')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-overview-player-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/overview_player_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x)
 let browser
 try{
  const config=await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Fixture timeout: '+stderr)),60000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line))}catch(e){reject(e)}});server.once('exit',()=>reject(Error('Fixture exited: '+stderr)))})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}});let mode='normal',arrived,release,requests=0
  await page.route('**/api/v1/health',async route=>{
   requests++
   if(mode==='hold'){arrived();await new Promise(resolve=>{release=resolve})}
   await route.fulfill(mode==='failure'?{status:503,body:'unavailable'}:{json:{status:'ok',service:'newsrs-backend'}}).catch(()=>{})
  })
  await page.goto(config.url)
  const status=page.locator('.connection');await status.getByText('Backend dostupný').waitFor()
  const announcement=page.locator('.connection + [role="alert"]')
  mode='hold';let wake=new Promise(resolve=>{arrived=resolve})
  await page.evaluate(()=>{window.__wakeDateNow=Date.now;Date.now=()=>window.__wakeDateNow()+20000})
  await wake;await status.getByText('Ověřuji backend').waitFor()
  await page.evaluate(()=>{Date.now=window.__wakeDateNow;delete window.__wakeDateNow})
  mode='normal';release();await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await status.getByText('Backend dostupný').waitFor()
  mode='hold';const pending=new Promise(resolve=>{arrived=resolve});const before=requests
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));await pending
  assert(requests>before);await status.getByText('Ověřuji backend').waitFor()
  assert.equal(await announcement.innerText(),'')
  await page.evaluate(()=>{window.__realDateNow=Date.now;Date.now=()=>window.__realDateNow()+20000})
  mode='normal';release();await page.waitForTimeout(500);await status.getByText('Ověřuji backend').waitFor()
  await page.evaluate(()=>{Date.now=window.__realDateNow;delete window.__realDateNow;window.dispatchEvent(new Event('focus'))})
  await status.getByText('Backend dostupný').waitFor()
  assert.equal(await announcement.innerText(),'')
  mode='failure';await page.evaluate(()=>window.dispatchEvent(new Event('focus')));await status.getByText('Backend nedostupný').waitFor()
  assert.equal(await announcement.innerText(),'Backend nedostupný')
  mode='normal';await page.evaluate(()=>window.dispatchEvent(new Event('focus')));await status.getByText('Backend dostupný').waitFor()
  assert.equal(await announcement.innerText(),'Backend dostupný')
  await page.evaluate(()=>{Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'))})
  await status.getByText('Ověřuji backend').waitFor()
  await page.evaluate(()=>{Object.defineProperty(document,'hidden',{configurable:true,value:false});document.dispatchEvent(new Event('visibilitychange'))})
  await status.getByText('Backend dostupný').waitFor()
  for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name:theme}).click();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))}
  console.log(JSON.stringify({ok:true,wake_without_focus:true,focus_refresh:true,stale_response_unknown:true,failure_and_recovery:true,announcement_changes_only:true,visibility_refresh:true,both_themes:true,viewport:390,synthetic_responses:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
