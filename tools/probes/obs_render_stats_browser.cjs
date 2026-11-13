#!/usr/bin/env node
// Test UI against a disposable app and simulated OBS responses, without real OBS or audio.
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs')
const {tmpdir}=require('node:os')
const {join,resolve}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
  const index=process.argv.indexOf('--chromium')
  if(!process.argv.includes('--run-disposable-browser')||index<0||!process.argv[index+1]?.startsWith('/'))throw Error('Explicit disposable browser and Chromium required')
  const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-obs-render-ui-'))
  const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'visual_text_layers_server.py'),'--disposable-test-data',dir])
  let browser
  try {
    const origin=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('Server timeout')),60000)
      server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timer);ok(line)}})
      server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);bad(Error('Server exited '+code))})})
    browser=await chromium.launch({headless:true,executablePath:process.argv[index+1],args:['--no-sandbox','--mute-audio']})
    const page=await browser.newPage({viewport:{width:1280,height:900}})
    let mode='stats'
    const stats={active_fps:24.34,average_render_ms:4.5,render_skipped_frames:2,render_total_frames:1500,output_skipped_frames:1,output_total_frames:1499}
    const snapshot={port:4455,obs_version:'33.0.1',websocket_version:'5.7.6',active:true,reconnecting:false,duration_ms:5000,output_bytes:12345,skipped_frames:0,total_frames:150,current_scene:'Fiktivní scéna',scenes:['Fiktivní scéna'],scenes_truncated:false,width:1920,height:1080,fps_numerator:30,fps_denominator:1,checked_at:new Date().toISOString()}
    await page.route('**/api/v1/obs/check',route=>mode==='failure'?route.fulfill({status:503,json:{}}):route.fulfill({status:200,json:{...snapshot,...(mode==='invalidtotal'?{skipped_frames:151}:{}),render_stats:mode==='stats'?stats:mode==='invalid'?{...stats,active_fps:-1}:mode==='invalidcounts'?{...stats,render_skipped_frames:1501}:null}}))
    await page.goto(origin)
    const overview=page.locator('aside.stream-panel')
    assert.match(await overview.innerText(),/Vykreslování OBS\s+Nedostupné/)
    await page.getByRole('button',{name:'Stream',exact:true}).first().click()
    const panel=page.locator('section.panel').filter({has:page.getByRole('heading',{name:'Stav OBS',exact:true})})
    async function check(){await panel.getByLabel('Heslo WebSocketu OBS').fill('synthetic-password');await panel.getByRole('button',{name:'Zjistit stav jednorázově'}).click()}
    await check();await panel.getByText('Aktuální rychlost vykreslování OBS:',{exact:false}).waitFor()
    assert.match(await panel.innerText(),/24,3 snímků\/s/)
    await panel.getByText('Počítadla OBS:',{exact:false}).waitFor()
    await page.getByRole('button',{name:'Přehled',exact:true}).first().click()
    assert.match(await overview.innerText(),/Vykreslování OBS\s+24,3 sn\.\/s/)
    await page.getByRole('button',{name:'Stream',exact:true}).first().click()
    mode='unavailable';await check();await panel.getByText('Statistiky vykreslování OBS nejsou dostupné.').waitFor()
    assert.equal(await panel.getByText('Aktuální rychlost vykreslování OBS:',{exact:false}).count(),0)
    mode='invalid';await check();await panel.getByText('Statistiky vykreslování OBS nejsou dostupné.').waitFor()
    mode='stats';await check();await panel.getByText('Aktuální rychlost vykreslování OBS:',{exact:false}).waitFor()
    mode='invalidcounts';await check();await panel.getByText('Statistiky vykreslování OBS nejsou dostupné.').waitFor()
    mode='invalidtotal';await check();await panel.getByRole('alert').waitFor();assert.equal(await panel.getByRole('heading',{name:'Údaje z poslední kontroly'}).count(),0)
    mode='failure';await check();await panel.getByRole('alert').waitFor()
    assert.equal(await panel.getByRole('heading',{name:'Údaje z poslední kontroly'}).count(),0)
    await page.getByRole('button',{name:'Přehled',exact:true}).first().click()
    assert.match(await overview.innerText(),/Vykreslování OBS\s+Nedostupné/)
    console.log(JSON.stringify({ok:true,synthetic_obs:true,render_fps_displayed:true,settings_and_render_distinguished:true,impossible_counts_rejected:true,unavailable_invalid_and_failure_clear:true,packaged_backend_and_ui:!!process.env.NEWSRS_TEST_BACKEND_ROOT}))
  } finally {if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
