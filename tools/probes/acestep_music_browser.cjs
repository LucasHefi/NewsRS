#!/usr/bin/env node
// Only for the caller's disposable synthetic NewsRS server.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
async function main() {
  const input = JSON.parse(process.argv[2])
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(input.origin) || !input.chromium.startsWith('/') || !input.upstream.startsWith('/') || !/^[a-f0-9-]{36}$/.test(input.lyric_id)) throw Error('Invalid disposable fixture')
  const browser = await chromium.launch({ headless: true, executablePath: input.chromium, args: ['--no-sandbox', '--mute-audio'] })
  const stop = () => { browser.close().finally(() => process.exit(143)) }
  process.once('SIGTERM',stop)
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    await page.goto(input.origin)
    await page.getByRole('button', { name: 'Generování', exact: true }).first().click()
    const form = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Nová hudební úloha' }) })
    await form.getByLabel('Varianta modelu').selectOption('acestep-v15-turbo')
    await form.getByLabel('Schválený text').selectOption(input.lyric_id)
    await form.getByLabel('Požadovaná délka v sekundách').fill(String(input.duration || 10))
    if (input.steps) await form.getByLabel('Počet kroků').fill(String(input.steps))
    await form.getByLabel('Hudební styl').fill('Czech language, melodic pop, clear vocal, piano')
    await form.getByLabel('Složka připraveného ACE-Step').fill(input.upstream)
    if (input.screenshot) await page.screenshot({ path: input.screenshot, fullPage: true })
    const [configured] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/v1/music/acestep/settings') && r.request().method() === 'POST', { timeout: 90000 }),
      form.getByRole('button', { name: 'Ověřit a použít prostředí ACE-Step' }).click(),
    ])
    assert.equal(configured.status(), 200);assert.equal((await configured.json()).source,'saved')
    await form.getByText('Prostředí ACE-Step bylo ověřeno a nastaveno.').waitFor()
    assert.equal(await form.getByRole('button', { name: 'Zařadit generování' }).isDisabled(), true)
    await form.getByLabel('Seznámil(a) jsem se s uvedenou modelovou kartou.').check()
    const [ack] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/v1/music/acestep/acknowledgment') && r.request().method() === 'POST'),
      form.getByRole('button', { name: 'Potvrdit modelovou kartu ACE-Step' }).click(),
    ])
    assert.equal(ack.status(), 200)
    await form.getByText('Potvrzení modelové karty ACE-Step bylo uloženo.').waitFor()
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/v1/music/jobs') && r.request().method() === 'POST', { timeout: 90000 }),
      form.getByRole('button', { name: 'Zařadit generování' }).click(),
    ])
    assert.equal(response.status(), 200)
    const created = await response.json()
    const expectedMode = input.expected_mode || 'local'
    assert(created.created && created.worker_mode === expectedMode && created.worker_started === (expectedMode === 'local'))
    const player = page.getByLabel('Přehrát skladbu Fiktivní píseň')
    const phases = []
    const observe = async () => {
      if (!input.observe_phase) return
      const deadline = Date.now() + 180000
      while (Date.now() < deadline) {
        const jobs = await page.evaluate(async () => (await fetch('/api/v1/music/jobs')).json())
        const job = jobs.find(item => item.id === created.job_id)
        if (job?.status === 'succeeded') break
        if (['failed','interrupted','cancelled'].includes(job?.status)) throw Error('Synthetic job stopped before completion')
        if (job?.progress_stage) {
          assert.equal(job.progress, null)
          if (phases.at(-1) !== job.progress_stage) phases.push(job.progress_stage)
        }
        await new Promise(resolve => setTimeout(resolve, 250))
      }
      assert(phases.includes('ace_generating'), 'No ACE-Step generating phase was observed')
    }
    await Promise.all([player.waitFor({ timeout: 180000 }), observe()])
    const audio = await player.evaluate(async element => {
      const response = await fetch(element.src)
      if (!response.ok) throw Error('Audio unavailable')
      const context = new OfflineAudioContext(2,1,48000)
      const decoded = await context.decodeAudioData(await response.arrayBuffer())
      return { frames: decoded.length, sample_rate: decoded.sampleRate, nonzero: decoded.getChannelData(0).some(v => v !== 0) }
    })
    assert(audio.frames > 0 && audio.sample_rate === 48000 && audio.nonzero)
    const job = (await page.evaluate(async () => (await fetch('/api/v1/music/jobs')).json())).find(x => x.id === created.job_id)
    assert.equal(job.engine,'acestep');assert.equal(job.model,'acestep-v15-turbo');assert.equal(job.status,'succeeded')
    const runtime = await page.evaluate(async () => (await fetch('/api/v1/music/runtime')).json())
    assert.equal(runtime.acestep.license_acknowledged,true);assert.equal(runtime.license_acknowledged,false)
    await page.getByRole('button', { name: 'Schválit skladbu Fiktivní píseň' }).click()
    const add = page.getByRole('button', { name: 'Přidat skladbu Fiktivní píseň do playlistu' })
    await add.waitFor()
    const playlist = await page.evaluate(async () => (await fetch('/api/v1/playlist')).json())
    if (!playlist.entries.some(x => x.artifact_id === job.result_id && x.approved)) {
      const [added] = await Promise.all([
        page.waitForResponse(r => r.url().endsWith('/api/v1/playlist/entries') && r.request().method() === 'POST'),
        add.click(),
      ])
      assert.equal(added.status(), 201)
    }
    const confirmed = await page.evaluate(async () => (await (await fetch('/api/v1/playlist')).json()).entries)
    assert(confirmed.some(x => x.artifact_id === job.result_id && x.approved))
    console.log(JSON.stringify({ok:true,model:'acestep-v15-turbo',job_id:job.id,ui_configured_and_verified:true,individual_model_confirmation:true,
      yue_confirmation_unchanged:true,worker_mode:expectedMode,local_worker_started:created.worker_started,
      approved_track_in_playlist:true,offline_audio:audio,physical_audio_used:false,observed_api_phases:phases}))
  } finally { process.removeListener('SIGTERM',stop); await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
