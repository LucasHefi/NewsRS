#!/usr/bin/env node
// Dashboard freshness behavior using a disposable backend and simulated OBS.
const {chromium} = require('playwright'), {spawn} = require('node:child_process')
const {mkdtempSync,rmSync} = require('node:fs'), {tmpdir} = require('node:os'), {join} = require('node:path')
const assert = require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium')
 if(!process.argv.includes('--run-disposable-browser')||i<0||!process.argv[i+1]?.startsWith('/'))throw Error('Explicit disposable browser required')
 const dir=mkdtempSync(join(tmpdir(),'newsrs-overview-obs-')), server=spawn(join(__dirname,'../../.venv/bin/python'),[join(__dirname,'visual_text_layers_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const origin=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('Server timeout')),60000);server.stdout.on('data',data=>{out+=data;const line=out.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timer);ok(line)}});server.stderr.on('data',x=>process.stderr.write(x));server.on('exit',code=>bad(Error('Server exit '+code)))})
  browser=await chromium.launch({headless:true,executablePath:process.argv[i+1],args:['--no-sandbox']});const page=await browser.newPage()
  await page.route('**/api/v1/obs/check',route=>route.fulfill({status:200,json:{port:4455,obs_version:'test',websocket_version:'test',active:true,reconnecting:false,duration_ms:1000,output_bytes:0,skipped_frames:0,total_frames:0,current_scene:null,scenes:[],scenes_truncated:false,width:1234,height:678,fps_numerator:30,fps_denominator:1,checked_at:new Date().toISOString(),render_stats:null}}))
  await page.goto(origin);await page.getByRole('button',{name:'Stream',exact:true}).first().click()
  const obs=page.locator('section.panel').filter({has:page.getByRole('heading',{name:'Stav OBS',exact:true})})
  await obs.getByLabel('Heslo WebSocketu OBS').fill('synteticke-heslo')
  await obs.getByRole('button',{name:'Zjistit stav jednorázově'}).click();await obs.getByRole('heading',{name:'Údaje z poslední kontroly'}).waitFor()
  await page.getByRole('button',{name:'Přehled',exact:true}).first().click()
  const main=page.locator('main'), workflow=main.locator('section').filter({has:page.getByRole('heading',{name:'Průběh tvorby'})})
  await workflow.getByText('Při kontrole vysílalo',{exact:true}).waitFor()
  await main.getByText('1234 × 678',{exact:true}).waitFor()
  await page.evaluate(()=>{window.__realNow=Date.now;Date.now=()=>window.__realNow()+40000;window.dispatchEvent(new Event('focus'))})
  await workflow.getByText('Stav OBS není známý',{exact:true}).waitFor()
  await main.getByText('údaje již nejsou aktuální.',{exact:false}).waitFor()
  assert.equal(await main.getByText('1234 × 678',{exact:true}).count(),0)
  await page.evaluate(()=>{Date.now=window.__realNow;window.dispatchEvent(new Event('focus'))})
  await workflow.getByText('Při kontrole vysílalo',{exact:true}).waitFor()
  await main.getByText('1234 × 678',{exact:true}).waitFor()
  console.log(JSON.stringify({ok:true,simulated_obs:true,disposable_data:true,fresh_snapshot_shown:true,stale_status_unknown:true,stale_metrics_hidden:true,freshness_restored:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
