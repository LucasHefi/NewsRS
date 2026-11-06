#!/usr/bin/env node
// Disposable browser, database and synthetic locked worker; no model runs.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync, writeFileSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const n = process.argv.indexOf('--chromium'), chrome = process.argv[n + 1]
  if (!process.argv.includes('--run-disposable-browser') || n < 0 || !chrome?.startsWith('/')) throw Error('Disposable browser and absolute Chromium path required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-recovery-ui-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'music_recovery_browser_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const config = await new Promise((ok, fail) => {
      let output = ''; const timer = setTimeout(() => fail(Error('Fixture timeout')), 60000)
      server.stdout.on('data', data => { output += data; if (output.includes('\n')) { clearTimeout(timer); ok(JSON.parse(output.split('\n')[0])) } })
      server.stderr.on('data', data => process.stderr.write(data)); server.on('exit', code => { clearTimeout(timer); fail(Error('Fixture exited ' + code)) })
    })
    browser = await chromium.launch({headless:true, executablePath:chrome, args:['--no-sandbox']})
    const page = await browser.newPage()
    await page.goto(config.origin)
    await page.getByRole('button',{name:'Generování',exact:true}).first().click()
    const panel = page.locator('#music-jobs')
    await panel.locator('li').getByText('Rozpracováno',{exact:true}).waitFor({timeout:15000})
    assert.equal((await (await page.request.get(config.origin+'/api/v1/music/jobs')).json()).find(job => job.id === config.job_id).status, 'running')
    writeFileSync(join(dir,'terminate-synthetic-worker'),'stop',{flag:'wx'})
    await panel.locator('li').getByText('Přerušeno',{exact:true}).waitFor({timeout:25000})
    await panel.getByText('Úloha se sama znovu nespustí.').waitFor()
    assert.equal(await panel.getByRole('button',{name:'Opakovat úlohu Píseň'}).count(),1)
    const jobs = await (await page.request.get(config.origin+'/api/v1/music/jobs')).json()
    assert.equal(jobs.length,1); assert.equal(jobs[0].status,'interrupted'); assert.equal(jobs[0].retry_job_id,null)
    console.log(JSON.stringify({ok:true, real_app_recovery:true, synthetic_locked_worker_terminated:true, browser_running_to_interrupted:true, retry_offered_not_automatic:true, no_model_started:true}))
  } finally {
    if (browser) await browser.close()
    try { writeFileSync(join(dir,'terminate-synthetic-worker'),'stop',{flag:'wx'}) } catch {}
    server.kill('SIGTERM'); await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit',done); setTimeout(() => { server.kill('SIGKILL'); done() },10000) })
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
