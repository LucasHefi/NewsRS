#!/usr/bin/env node
// Real backend, monitoring thread, browser and synthetic readings in a disposable directory.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const flag=process.argv.indexOf('--run-disposable-browser'), index=process.argv.indexOf('--chromium')
  if (flag < 0 || index < 0 || !process.argv[index+1]?.startsWith('/')) throw Error('Explicit disposable browser and Chromium path required')
  const root=resolve(__dirname,'../..'), dir=mkdtempSync(join(tmpdir(),'newsrs-alert-history-'))
  const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'alert_history_browser_server.py'),'--disposable-test-data',dir])
  let browser
  try {
    const origin=await new Promise((ok,bad)=>{
      let buffer='';const timeout=setTimeout(()=>bad(Error('server timeout')),60000)
      server.stdout.on('data',chunk=>{buffer+=chunk;const line=buffer.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timeout);ok(line)}})
      server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timeout);bad(Error('server exited '+code))})
    })
    browser=await chromium.launch({headless:true,executablePath:process.argv[index+1],args:['--no-sandbox']})
    const page=await browser.newPage();await page.goto(origin)
    async function waitForHistory(predicate) {
      const until=Date.now()+15000
      while(Date.now()<until) {
        const data=await (await page.request.get(origin+'/api/v1/alert-history')).json()
        if(predicate(data)) return
        await new Promise(resolve=>setTimeout(resolve,100))
      }
      throw Error('Timed out waiting for the background observation')
    }
    await page.getByRole('button',{name:/^Upozornění:/}).click()
    const panel=page.getByRole('region',{name:'Centrum upozornění'})
    let effect={state:'active',latency_frames:0,clipped_samples:0}
    const effectRoute=route=>route.fulfill({status:200,json:effect})
    await page.route('**/api/v1/obs/hls-bridge/live-effect-status',effectRoute)
    await Promise.all([page.waitForResponse(response=>response.url().endsWith('/api/v1/obs/hls-bridge/live-effect-status')),
      page.evaluate(()=>window.dispatchEvent(new Event('focus')))])
    effect={state:'fallback',latency_frames:0,clipped_samples:0}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('VST3 efekt selhal a most přešel na přímý zvuk.',{exact:false}).waitFor()
    assert.match(await page.getByRole('button',{name:/^Upozornění:/}).getAttribute('aria-label'),/průběžný VST3 efekt/)
    effect={state:'unavailable'}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('Stav průběžného VST3 efektu není známý.',{exact:false}).waitFor()
    assert.equal(await panel.getByText('VST3 efekt selhal a most přešel na přímý zvuk.',{exact:false}).count(),0)
    effect={state:'active',latency_frames:0,clipped_samples:3}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('VST3 efekt zaznamenal přebuzené vzorky.',{exact:false}).waitFor()
    effect={state:'failed',latency_frames:0,clipped_samples:3}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('Průběžný tok s VST3 hlásí selhání.',{exact:false}).waitFor()
    effect={state:'stopped'}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('Průběžný tok s VST3 hlásí selhání.',{exact:false}).waitFor({state:'hidden'})
    await page.unroute('**/api/v1/obs/hls-bridge/live-effect-status',effectRoute)
    const trackId='00000000-0000-0000-0000-000000000001'
    let audio={state:'ready',phase:'sending',entry_id:trackId,skipped:0,last_skipped_entry_id:null}
    const audioRoute=route=>route.fulfill({status:200,json:audio})
    await page.route('**/api/v1/obs/hls-bridge/live-status',audioRoute)
    await Promise.all([page.waitForResponse(response=>response.url().endsWith('/api/v1/obs/hls-bridge/live-status')),
      page.evaluate(()=>window.dispatchEvent(new Event('focus')))])
    audio={state:'ready',phase:'waiting',entry_id:null,skipped:0,last_skipped_entry_id:null}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('Průběžný zvukový tok čeká na další skladbu a připravuje ticho.').waitFor()
    audio={state:'unavailable'}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('Stav průběžného zvukového toku není známý.',{exact:false}).waitFor()
    audio={state:'ready',phase:'failed',entry_id:null,skipped:0,last_skipped_entry_id:null}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('Průběžný zvukový tok hlásí selhání.',{exact:false}).waitFor()
    audio={state:'ready',phase:'sending',entry_id:trackId,skipped:1,last_skipped_entry_id:trackId}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('Průběžný zvukový tok přeskočil nedostupné položky.',{exact:false}).waitFor()
    audio={state:'stopped'}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('Průběžný zvukový tok přeskočil nedostupné položky.',{exact:false}).waitFor({state:'hidden'})
    await page.unroute('**/api/v1/obs/hls-bridge/live-status',audioRoute)
    await panel.getByText('Historie upozornění',{exact:true}).click()
    await panel.getByText('Úložiště: Bez aktuálního upozornění',{exact:true}).waitFor({timeout:15000})
    assert.equal((await page.request.post(origin+'/test-only/disk/low')).ok(),true)
    await waitForHistory(x=>x.events.some(e=>e.key==='disk'&&e.state==='critical'))
    await panel.getByRole('button',{name:'Obnovit historii'}).click()
    await panel.getByText('Úložiště: Kritický stav',{exact:true}).waitFor()
    let release
    const hold=new Promise(resolve=>{release=resolve})
    let requested
    const requestStarted=new Promise(resolve=>{requested=resolve})
    const delay=async route=>{requested();await hold;await route.continue()}
    await page.route('**/api/v1/alert-history?**',delay)
    await panel.getByRole('button',{name:'Obnovit historii'}).click()
    await requestStarted
    await panel.getByText('Obnovuji historii…').waitFor()
    assert.equal(await panel.getByText('Úložiště: Kritický stav',{exact:true}).count(),1)
    release()
    await panel.getByText('Obnovuji historii…').waitFor({state:'hidden'})
    await page.unroute('**/api/v1/alert-history?**',delay)
    assert.equal((await page.request.post(origin+'/test-only/disk/normal')).ok(),true)
    await waitForHistory(x=>{const e=x.events.filter(e=>e.key==='disk');return e[0]?.state==='normal'&&e.some(x=>x.state==='critical')})
    await page.reload();await page.getByRole('button',{name:/^Upozornění:/}).click();await panel.getByText('Historie upozornění',{exact:true}).click()
    await panel.getByText('Úložiště: Kritický stav',{exact:true}).waitFor()
    await panel.getByText('Teplota NVIDIA GPU: Stav není známý',{exact:true}).waitFor()
    const stale=await (await page.request.get(origin+'/api/v1/alert-history')).json()
    stale.last_observed_at='2000-01-01T00:00:00.000000Z'
    const staleRoute=route=>route.fulfill({status:200,json:stale})
    await page.route('**/api/v1/alert-history?**',staleRoute)
    await panel.getByRole('button',{name:'Obnovit historii'}).click()
    await panel.getByText('Poslední kontrola není aktuální nebo nesouhlasí systémový čas. Sledování nemusí fungovat.').waitFor()
    await page.unroute('**/api/v1/alert-history?**',staleRoute)
    await page.route('**/api/v1/alert-history?**',route=>route.fulfill({status:503,json:{detail:'test'}}))
    await panel.getByRole('button',{name:'Obnovit historii'}).click();await panel.getByText('Historii nelze načíst.').waitFor()
    assert.equal(await panel.getByText('Úložiště: Kritický stav',{exact:true}).count(),0)
    const alerts=await (await page.request.get(origin+'/api/v1/alerts')).json()
    const outdated={...alerts,observed_at:'2000-01-01T00:00:00Z'}
    const alertsRoute=route=>route.fulfill({status:200,json:outdated})
    await page.route('**/api/v1/alerts',alertsRoute)
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('Poslední kontrola zastarala nebo má neplatný čas. Aktuální stav není známý.').waitFor()
    assert.equal(await panel.getByText('Ve sledovaných oblastech nejsou aktuální upozornění.').count(),0)
    await page.unroute('**/api/v1/alerts',alertsRoute)
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('Poslední kontrola zastarala nebo má neplatný čas. Aktuální stav není známý.').waitFor({state:'hidden'})
    await panel.getByRole('button',{name:'Zavřít',exact:true}).click()
    await page.route('**/api/v1/obs/check',route=>route.fulfill({status:200,json:{port:4455,obs_version:'test',websocket_version:'test',active:true,reconnecting:false,duration_ms:1000,output_bytes:0,skipped_frames:0,total_frames:0,current_scene:null,scenes:[],scenes_truncated:false,width:640,height:360,fps_numerator:30,fps_denominator:1,checked_at:'2000-01-01T00:00:00Z',render_stats:null}}))
    await page.getByRole('button',{name:'Stream',exact:true}).click()
    const obsPanel=page.locator('section.panel').filter({has:page.getByRole('heading',{name:'Stav OBS',exact:true})})
    await obsPanel.getByLabel('Heslo WebSocketu OBS').fill('syntetické-heslo')
    await obsPanel.getByRole('button',{name:'Zjistit stav jednorázově'}).click()
    await obsPanel.getByRole('heading',{name:'Údaje z poslední kontroly'}).waitFor()
    await page.getByRole('button',{name:/^Upozornění:/}).click()
    await panel.getByText('Poslední kontrola OBS není aktuální nebo nesouhlasí systémový čas; současný stav vysílání není známý.',{exact:false}).waitFor()
    console.log(JSON.stringify({ok:true, real_api:true,background_monitor:true,synthetic_readings:true,critical_and_recovery:true,unknown_sensor:true,persisted_after_reload:true,existing_history_preserved_while_refreshing:true,stale_monitor_warning:true,stale_current_alerts_unknown:true,stale_direct_obs_unknown:true,focus_refresh_recovers:true,failed_load_clears_old_history:true,packaged_backend_and_ui:!!process.env.NEWSRS_TEST_BACKEND_ROOT}))
  } finally {if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
