#!/usr/bin/env node
// Test dashboard timestamps against explicitly simulated hardware readings.
const {chromium}=require('playwright'),{spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join}=require('node:path'),assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium')
 if(!process.argv.includes('--run-disposable-browser')||i<0||!process.argv[i+1]?.startsWith('/'))throw Error('Explicit disposable browser required')
 const dir=mkdtempSync(join(tmpdir(),'newsrs-hardware-fresh-')),server=spawn(join(__dirname,'../../.venv/bin/python'),[join(__dirname,'visual_text_layers_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const origin=await new Promise((ok,bad)=>{let b='';const timer=setTimeout(()=>bad(Error('Server timeout')),60000);server.stdout.on('data',c=>{b+=c;const line=b.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timer);ok(line)}});server.stderr.on('data',c=>process.stderr.write(c));server.on('exit',c=>bad(Error('Server exit '+c)))})
  browser=await chromium.launch({headless:true,executablePath:process.argv[i+1],args:['--no-sandbox']});const page=await browser.newPage();let mode='fresh'
  await page.route('**/api/v1/system/metrics',route=>{const now=Date.now(),stamp=delta=>new Date(now+delta).toISOString();return route.fulfill({json:{observed_at:stamp(mode==='all-stale'?-30000:0),sample_seconds:.3,cpu:{utilization_percent:36,source:'test'},memory:{values:{total_bytes:8000,available_bytes:4000,used_estimate_bytes:4000},source:'test'},gpu:{observed_at:stamp(mode==='gpu-stale'?-20000:0),source:'test',devices:[{index:0,name:'Test GPU',utilization_percent:62,memory_used_bytes:1000,memory_total_bytes:2000,temperature_celsius:55}]},network:{interfaces:[],truncated:false,source:'test'},thermal:{sensors:[],truncated:false,source:'test'}}})})
  await page.goto(origin);const panel=page.locator('.hardware')
  await panel.getByRole('progressbar',{name:'GPU 0 · Test GPU'}).waitFor();await panel.getByRole('progressbar',{name:'CPU'}).waitFor()
  mode='gpu-stale';await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await panel.getByText('Poslední měření GPU není aktuální; současné hodnoty nejsou známé.').waitFor({timeout:12000})
  assert.equal(await panel.getByRole('progressbar',{name:'GPU 0 · Test GPU'}).count(),0)
  assert.equal(await panel.getByRole('progressbar',{name:'CPU'}).count(),1)
  mode='all-stale';await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await panel.getByText('Poslední měření počítače není aktuální; současné hodnoty nejsou známé.').waitFor({timeout:12000})
  assert.equal(await panel.getByRole('progressbar',{name:'CPU'}).count(),0)
  mode='fresh';await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await panel.getByRole('progressbar',{name:'GPU 0 · Test GPU'}).waitFor({timeout:12000})
  await panel.getByRole('progressbar',{name:'CPU'}).waitFor()
  let release, requested
  const held=new Promise(done=>{release=done}), started=new Promise(done=>{requested=done})
  const delayed=async route=>{requested();await held;await route.continue().catch(()=>{})}
  await page.route('**/api/v1/system/metrics',delayed)
  await page.evaluate(()=>{window.__originalDateNow=Date.now;Date.now=()=>window.__originalDateNow()+30000;document.dispatchEvent(new Event('visibilitychange'))})
  await started
  await panel.getByText('Poslední měření počítače není aktuální; současné hodnoty nejsou známé.').waitFor()
  assert.equal(await panel.getByRole('progressbar',{name:'CPU'}).count(),0)
  await page.unroute('**/api/v1/system/metrics',delayed)
  await page.evaluate(()=>{Date.now=window.__originalDateNow;document.dispatchEvent(new Event('visibilitychange'))})
  release()
  await panel.getByRole('progressbar',{name:'CPU'}).waitFor({timeout:12000})
  console.log(JSON.stringify({ok:true,simulated_metrics:true,disposable_data:true,gpu_age_independent:true,other_metrics_retained:true,stale_snapshot_hidden:true,fresh_data_recovers:true,resume_clock_jump_hides_stale_during_delay:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
