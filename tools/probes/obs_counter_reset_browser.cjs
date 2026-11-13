#!/usr/bin/env node
// Disposable UI fixture with simulated OBS counters; no OBS or stream is used.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path'),assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser and Chromium')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-remaining-')),server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'playlist_remaining_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Fixture timeout')),60000);server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Fixture exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}});let count=0,previous=0
  await page.route('**/api/v1/obs/check',route=>{
   const now=Date.now(),elapsed=count?now-previous:0;previous=now
   // Other counters advance normally while the skipped counter resets on the fourth sample.
   count++;const n=count-1
   return route.fulfill({status:200,json:{port:4455,obs_version:'synthetic',websocket_version:'synthetic',active:true,reconnecting:false,
    duration_ms:1000+n*5000,output_bytes:100000+n*500000,skipped_frames:n<3?5+n:1,total_frames:100+n*150,
    current_scene:'Test',scenes:['Test'],scenes_truncated:false,width:1280,height:720,fps_numerator:30,fps_denominator:1,checked_at:new Date(now).toISOString(),render_stats:null}})
  })
  await page.goto(config.url);await page.getByRole('button',{name:'Stream',exact:true}).first().click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Stav OBS',exact:true})})
  await panel.getByLabel('Heslo WebSocketu OBS').fill('synthetic-password');await panel.getByRole('button',{name:'Spustit sledování'}).click()
  const dashboard=page.locator('section').filter({has:page.getByRole('heading',{name:'Živá režie',exact:true})})
  const bitrate=dashboard.locator('dt').filter({hasText:'Datový tok · odhad'}).locator('..').locator('dd')
  await page.waitForFunction(()=>document.querySelector('.stream-chart-bar')&&document.querySelectorAll('.stream-chart-bar').length>=2,null,{timeout:20000})
  assert.match(await bitrate.innerText(),/kb\/s/)
  await page.waitForFunction(()=>document.querySelector('.stream-chart-gap')&&document.querySelector('.stream-chart')?.getAttribute('aria-label')?.includes('Nejnovější měření není dostupné'),null,{timeout:10000})
  assert.equal(await bitrate.innerText(),'Nedostupný');assert(count>=4)
  await panel.getByRole('button',{name:'Zastavit sledování'}).click()
  console.log(JSON.stringify({ok:true,synthetic_obs:true,independent_skipped_reset:true,live_bitrate_unknown:true,chart_gap:true,accessible_gap_label:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
