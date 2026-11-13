#!/usr/bin/env node
// Actual local backend, disposable silent track, intentionally stalled requests.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const arg=name=>{const index=process.argv.indexOf(name);return index<0?null:process.argv[index+1]}
  const chrome=arg('--chromium'), external=arg('--external-synthetic-origin'), target=arg('--expected-track-id')
  if (!process.argv.includes('--run-disposable-browser') || !chrome?.startsWith('/')) throw Error('Explicit disposable browser required')
  if (external && (!/^http:\/\/127\.0\.0\.1:\d+$/.test(external)||!/^[a-f0-9-]{36}$/.test(target||''))) throw Error('Invalid synthetic fixture identity')
  const root=resolve(__dirname,'../..'), dir=external?null:mkdtempSync(join(tmpdir(),'newsrs-overview-player-'))
  const server=external?null:spawn(join(root,'.venv/bin/python'),[join(__dirname,'overview_player_server.py'),'--disposable-test-data',dir]);let browser
  try {
    const config=external?{url:external,track_id:target}:await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('Server timeout')),60000)
      server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
      server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>bad(Error('Server exited '+code)))})
    browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
    const page=await browser.newPage()
    const entries=(await (await page.request.get(config.url+'/api/v1/playlist')).json()).entries
    assert.equal(entries.length,1);assert.equal(entries[0].artifact_id,config.track_id);assert.equal(entries[0].title,'Píseň')
    await page.goto(config.url)
    const player=page.locator('section.player-panel').first()
    await player.getByRole('button',{name:'Přehrát playlist'}).waitFor()
    await page.waitForFunction(()=>document.querySelector('section.player-panel input[type="checkbox"]')?.getAttribute('aria-disabled') === 'false')
    const pattern='**/api/v1/playlist/entries/*/audio'
    await page.route(pattern, route=>{if(route.request().method()!=='HEAD')return route.continue()})
    let released=page.waitForResponse(r=>r.url().endsWith('/api/v1/playback/lease/release')&&r.status()===200,{timeout:30000})
    await player.getByRole('button',{name:'Přehrát playlist'}).click()
    await player.getByText('Příprava přehrávání trvá příliš dlouho.',{exact:false}).waitFor({timeout:30000})
    await released;await page.unroute(pattern)
    // A stale, never-resolving media promise must not retain the browser lock.
    await page.evaluate(()=>{const audio=document.querySelector('audio');audio.play=()=>new Promise(resolve=>{window.__resolveLatePlay=resolve})})
    released=page.waitForResponse(r=>r.url().endsWith('/api/v1/playback/lease/release')&&r.status()===200,{timeout:30000})
    await player.getByRole('button',{name:'Přehrát playlist'}).click()
    await page.waitForFunction(()=>typeof window.__resolveLatePlay==='function')
    await player.getByText('Příprava přehrávání trvá příliš dlouho.',{exact:false}).waitFor({timeout:30000})
    await released
    await page.evaluate(()=>{delete document.querySelector('audio').play})
    await player.getByRole('button',{name:'Přehrát playlist'}).click()
    await player.getByRole('button',{name:'Pozastavit'}).waitFor()
    await page.evaluate(()=>window.__resolveLatePlay())
    await page.waitForTimeout(500)
    assert.equal(await player.getByRole('button',{name:'Pozastavit'}).isVisible(),true)
    await player.getByRole('button',{name:'Pozastavit'}).click()
    await player.getByRole('button',{name:'Přehrát',exact:true}).waitFor()
    await page.evaluate(()=>{const audio=document.querySelector('audio');audio.play=()=>new Promise(()=>{})})
    released=page.waitForResponse(r=>r.url().endsWith('/api/v1/playback/lease/release')&&r.status()===200,{timeout:30000})
    await player.getByRole('button',{name:'Přehrát',exact:true}).click()
    await player.getByText('Příprava přehrávání trvá příliš dlouho.',{exact:false}).waitFor({timeout:30000})
    await released;await page.evaluate(()=>{delete document.querySelector('audio').play})
    await player.getByRole('button',{name:'Přehrát playlist'}).click()
    await player.getByRole('button',{name:'Pozastavit'}).waitFor()
    await player.getByRole('button',{name:'Zastavit',exact:true}).click()
    console.log(JSON.stringify({ok:true,actual_backend:true,synthetic_silent_audio:true,head_timeout_releases_lease:true,
      pending_play_releases_lock_and_lease:true,late_play_cannot_stop_new_playback:true,resume_timeout_releases_lock_and_lease:true,packaged_flatpak:!!external}))
  } finally {
    if(browser)await browser.close()
    if(server){server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)})}
    if(dir)rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
