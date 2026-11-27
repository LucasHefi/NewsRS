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
    if (process.argv.includes('--cancel')) {
      const row = panel.locator('li').filter({hasText:'Rozpracováno'})
      const cancel = row.getByRole('button',{name:/Zrušit \d+\. úlohu Píseň/})
      let writes = 0
      await page.route(`**/api/v1/music/jobs/${config.job_id}/cancel`,async route=>{
        writes++
        const response=await route.fetch()
        assert.equal(response.status(),200)
        const data=await response.json()
        assert.equal(data.status,'cancel_requested')
        await route.fulfill({response,json:{...data,id:'00000000-0000-4000-8000-000000000000',status:'cancelled'}})
      })
      await cancel.focus()
      await page.keyboard.press('Enter')
      await panel.getByRole('alert').filter({hasText:'Požadavek mohl proběhnout'}).waitFor()
      await panel.locator('li').getByText('Čeká na zastavení',{exact:true}).waitFor()
      assert.equal(writes,1)
      assert.equal((await (await page.request.get(config.origin+'/api/v1/music/jobs')).json())[0].status,'cancel_requested')
      assert.equal(await panel.getByText('Úloha je zrušena.',{exact:true}).count(),0)
      console.log(JSON.stringify({ok:true,running_job_cancellation_requested:true,wrong_job_response_detected:true,refreshed_actual_pending_state:true,single_mutation:true,model_checks_simulated:true,no_model_started:true}))
      return
    }
    writeFileSync(join(dir,'terminate-synthetic-worker'),'stop',{flag:'wx'})
    await panel.locator('li').getByText('Přerušeno',{exact:true}).waitFor({timeout:25000})
    await panel.getByText('Úloha se sama znovu nespustí.').waitFor()
    assert.equal(await panel.getByRole('button',{name:/Opakovat \d+\. úlohu Píseň/}).count(),1)
    const jobs = await (await page.request.get(config.origin+'/api/v1/music/jobs')).json()
    assert.equal(jobs.length,1); assert.equal(jobs[0].status,'interrupted'); assert.equal(jobs[0].retry_job_id,null)
    const original = await (await page.request.get(config.origin+`/api/v1/music/jobs/${config.job_id}/input`)).json()
    if (process.argv.includes('--revoke-source')) {
      const articles = await (await page.request.get(config.origin+'/api/v1/articles')).json()
      assert.equal(articles.length,1)
      assert.equal((await page.request.post(config.origin+`/api/v1/articles/${articles[0].id}/decision`,{data:{decision:'rejected'}})).status(),200)
      const row = panel.locator('li').filter({hasText:'Přerušeno'})
      await row.getByRole('button',{name:/Zobrazit zadání.*úlohy/}).click()
      await row.getByText('Při poslední kontrole původní text nebo některý zdroj nebyl aktuálně schválený.',{exact:false}).waitFor()
      let rejectedWrites=0
      await page.route('**/api/v1/music/jobs/*/retry',route=>{rejectedWrites++;return route.continue()})
      await row.getByRole('button',{name:/Opakovat \d+\. úlohu Píseň/}).click()
      await panel.getByText('Text nebo jeho zdroj již není aktuálně schválený.',{exact:false}).waitFor()
      const remaining=await (await page.request.get(config.origin+'/api/v1/music/jobs')).json()
      assert.equal(rejectedWrites,1); assert.equal(remaining.length,1); assert.equal(remaining[0].status,'interrupted'); assert.equal(remaining[0].retry_job_id,null)
      console.log(JSON.stringify({ok:true,real_app_recovery:true,source_revoked_after_interruption:true,warning_visible:true,retry_rejected:true,no_retry_created:true,model_checks_simulated:true,no_model_started:true}))
      return
    }
    let writes = 0
    await page.route('**/api/v1/music/jobs/*/retry', route => { writes++; return route.continue() })
    await panel.getByRole('button',{name:/Opakovat \d+\. úlohu Píseň/}).click()
    await panel.getByText('Opakování je ve frontě; ověřte, že externí hudební proces běží.',{exact:true}).waitFor()
    const updated = await (await page.request.get(config.origin+'/api/v1/music/jobs')).json()
    assert.equal(writes,1); assert.equal(updated.length,2)
    const old = updated.find(job => job.id === config.job_id), retry = updated.find(job => job.retry_of_job_id === config.job_id)
    assert.equal(old.status,'interrupted'); assert.equal(old.retry_job_id,retry.id); assert.equal(retry.status,'queued')
    const retried = await (await page.request.get(config.origin+`/api/v1/music/jobs/${retry.id}/input`)).json()
    for (const field of ['lyric_revision_id','lyric_title','lyric_body','style','seed','duration_seconds','steps','model','prevent_early_end']) assert.deepEqual(retried[field],original[field],field)
    assert.equal(await panel.getByRole('button',{name:/Opakovat \d+\. úlohu Píseň/}).count(),0)
    console.log(JSON.stringify({ok:true, real_app_recovery:true, synthetic_locked_worker_terminated:true, browser_running_to_interrupted:true, retry_offered_not_automatic:true, explicit_retry_one_write:true, original_input_preserved:true, model_checks_simulated:true, no_model_started:true}))
  } finally {
    if (browser) await browser.close()
    try { writeFileSync(join(dir,'terminate-synthetic-worker'),'stop',{flag:'wx'}) } catch {}
    server.kill('SIGTERM'); await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit',done); setTimeout(() => { server.kill('SIGKILL'); done() },10000) })
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
