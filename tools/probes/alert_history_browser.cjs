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
    console.log(JSON.stringify({ok:true, real_api:true,background_monitor:true,synthetic_readings:true,critical_and_recovery:true,unknown_sensor:true,persisted_after_reload:true,existing_history_preserved_while_refreshing:true,stale_monitor_warning:true,failed_load_clears_old_history:true,packaged_backend_and_ui:!!process.env.NEWSRS_TEST_BACKEND_ROOT}))
  } finally {if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
