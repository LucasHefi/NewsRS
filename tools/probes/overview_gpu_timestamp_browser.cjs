// Disposable API and synthetic samples; compare the displayed GPU observation time.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Explicit disposable run required')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-overview-player-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/overview_player_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x)
 let browser
 try{
  const config=await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Fixture timeout: '+stderr)),60000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line))}catch(e){reject(e)}});server.once('exit',()=>reject(Error('Fixture exited: '+stderr)))})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}});let gpuOffset=-8000
  await page.route('**/api/v1/alerts',async route=>{const now=Date.now(),body={observed_at:new Date(now).toISOString(),gpu_observed_at:new Date(now+gpuOffset).toISOString(),issues:[{key:'gpu_temperature',severity:'warning',count:1},{key:'feeds',severity:'warning',count:2}],checks:{disk:'available',gpu:'available',feeds:'available',jobs:'available'}};await route.fulfill({json:body})})
  const response=page.waitForResponse(r=>r.url().endsWith('/api/v1/alerts'))
  await page.goto(config.url);const sample=await(await response).json()
  const panel=page.locator('section.overview-priority'),gpu=panel.locator('li').filter({hasText:'Zvýšená teplota GPU'}),feeds=panel.locator('li').filter({hasText:'Zdroje zpráv vyžadující kontrolu'})
  const [gpuTime,alertTime]=await page.evaluate(([gpu,alerts])=>[new Date(gpu).toLocaleTimeString('cs-CZ'),new Date(alerts).toLocaleTimeString('cs-CZ')],[sample.gpu_observed_at,sample.observed_at])
  assert.notEqual(gpuTime,alertTime);await gpu.getByText(`Zdroj: měření GPU · poslední kontrola ${gpuTime}`).waitFor();await feeds.getByText(`Zdroj: upozornění · poslední kontrola ${alertTime}`).waitFor()
  gpuOffset=-13000;await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/v1/alerts')),page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))])
  await panel.getByText('Nedostupné nebo neúplné kontroly: GPU.',{exact:false}).waitFor();assert.equal(await gpu.count(),0)
  gpuOffset=5000;await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/v1/alerts')),page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))])
  await panel.getByText('Nedostupné nebo neúplné kontroly: GPU.',{exact:false}).waitFor();assert.equal(await gpu.count(),0)
  // A return to the window must trigger an immediate request, and a response
  // spanning a simulated sleep or clock jump must not become fresh at arrival.
  await page.unroute('**/api/v1/alerts')
  let requests=0,hold=false,release,arrived
  await page.route('**/api/v1/alerts',async route=>{
   requests++
   if(hold){arrived();await new Promise(resolve=>{release=resolve})}
   const now=Date.now();await route.fulfill({json:{observed_at:new Date(now).toISOString(),gpu_observed_at:new Date(now).toISOString(),issues:[{key:'feeds',severity:'warning',count:2}],checks:{disk:'available',gpu:'available',feeds:'available',jobs:'available'}}}).catch(()=>{})
  })
  const before=requests
  await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/v1/alerts')),page.evaluate(()=>window.dispatchEvent(new Event('focus')))])
  assert(requests>before);await feeds.waitFor()
  hold=true;const pending=new Promise(resolve=>{arrived=resolve})
  await page.evaluate(()=>{window.__realDateNow=Date.now;window.dispatchEvent(new Event('focus'))})
  await pending
  await page.evaluate(()=>{Date.now=()=>window.__realDateNow()+60000})
  hold=false;release()
  await panel.getByText('Nelze ověřit:',{exact:false}).waitFor();assert.equal(await feeds.count(),0)
  await page.evaluate(()=>{Date.now=window.__realDateNow})
  await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/v1/alerts')),page.evaluate(()=>window.dispatchEvent(new Event('focus')))])
  await feeds.waitFor()
  for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name:theme}).click();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))}
  console.log(JSON.stringify({ok:true,gpu_timestamp_distinct:true,stale_and_future_gpu_unknown:true,focus_refresh:true,delayed_response_rejected:true,viewport:390,both_themes:true,synthetic_samples:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
