#!/usr/bin/env node
// Disposable UI check using a simulated job response; no model is started.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw new Error('Use --run-disposable-browser --chromium /absolute/path/to/chromium')
  const root = resolve(__dirname, '../..')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-yue-progress-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'visual_text_layers_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((resolveOrigin, reject) => {
      let output = ''; const timer = setTimeout(() => reject(new Error('Server timeout')), 60000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); resolveOrigin(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); reject(new Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: process.argv[index + 1], args: ['--no-sandbox'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
    const job = { id: '00000000-0000-4000-8000-000000000001', lyric_revision_id:'00000000-0000-4000-8000-000000000002', title: 'Zkušební skladba', status: 'running', engine: 'yue2', model: 'yue2-3b-q8_0', duration_seconds: 45, steps: 64, progress: .5, progress_stage: 'nar_steps', failure_code: null, result_id: null, retry_of_job_id: null, retry_job_id: null }
    await page.route('**/api/v1/music/jobs**', async route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/v1/music/jobs/active') return route.fulfill({ json: { active: [job], waiting: 0 } })
      if (path === '/api/v1/music/jobs') return route.fulfill({ json: [job] })
      return route.continue()
    })
    await page.goto(origin)
    await page.getByRole('button', { name: 'Tvorba', exact: true }).click()
    await page.getByText('Ruční tvorba a fronta generování', { exact: true }).click()
    await page.getByRole('button', { name: 'Generování a skladby', exact: true }).click()
    await page.getByText('Nejvyšší hlášený krok výpočtu zvuku: 32 z 64. Nejde o celkový průběh skladby.', { exact: false }).waitFor()
    const row = page.locator('#music-jobs li').filter({ hasText: 'Zkušební skladba' })
    const progress = row.locator('progress.music-job-progress')
    assert.equal(await progress.getAttribute('aria-hidden'), 'true')
    const description = row.locator('p[tabindex="0"]').first()
    await description.focus(); assert(await description.evaluate(element => element === document.activeElement))
    job.progress = .75
    await page.waitForFunction(() => document.querySelector('#music-jobs progress')?.getAttribute('value') === '0.75', null, { timeout: 12000 })
    assert((await description.innerText()).includes('48 z 64'))
    assert(await description.evaluate(element => element === document.activeElement))
    Object.assign(job, { engine: 'acestep', model: 'acestep-v15-turbo', progress: null, progress_stage: 'ace_generating' })
    const ace = 'Poslední hlášená fáze ACE-Step: generování hudby. Nejde o procento dokončení.'
    await row.getByText(ace, { exact: false }).waitFor({ timeout: 12000 })
    assert.equal(await progress.count(), 0)
    assert(await description.evaluate(element => element === document.activeElement))
    console.log(JSON.stringify({ ok: true, synthetic_api_response: true, music_phase_labeled: true, progress_hidden_from_accessibility: true, focus_preserved: true, ace_phase_labeled_without_percent: true, no_model_started: true }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
