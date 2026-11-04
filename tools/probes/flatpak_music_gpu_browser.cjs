#!/usr/bin/env node
// Only the disposable Flatpak/worker fixture may invoke this synthetic test.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')

async function main() {
  const input = JSON.parse(process.argv[2])
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(input.origin) || !input.chromium.startsWith('/') || !/^[a-f0-9-]{36}$/.test(input.lyric_id)) throw Error('Invalid disposable fixture')
  const browser = await chromium.launch({ headless: true, executablePath: input.chromium, args: ['--no-sandbox', '--mute-audio'] })
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    await page.goto(input.origin)
    await page.getByRole('button', { name: 'Generování', exact: true }).first().click()
    const form = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Nová hudební úloha' }) })
    await form.getByLabel('Schválený text').selectOption(input.lyric_id)
    await form.getByLabel('Hudební styl').fill('Czech language, melodic pop')
    await form.getByLabel('Požadovaná délka v sekundách').fill('10')
    await form.getByLabel('Počet kroků').fill('8')
    await form.getByLabel('Seed', { exact: true }).fill('42')
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/v1/music/jobs') && r.request().method() === 'POST', { timeout: 90000 }),
      form.getByRole('button', { name: 'Zařadit generování' }).click(),
    ])
    assert.equal(response.status(), 200)
    const created = await response.json()
    assert.equal(created.created, true); assert.equal(created.worker_mode, 'external'); assert.equal(created.worker_started, false)
    assert.match(created.job_id, /^[a-f0-9-]{36}$/)
    console.log(JSON.stringify({ stage: 'queued', job_id: created.job_id }))
    await form.getByText('Úloha je ve frontě; ověřte, že externí pracovní proces na hostiteli běží.').waitFor()
    const player = page.getByLabel('Přehrát skladbu Zkušební píseň')
    await player.waitFor({ timeout: 180000 })
    const duration = await player.evaluate(audio => new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(Error('Audio metadata timeout')), 20000)
      audio.addEventListener('loadedmetadata', () => { clearTimeout(timer); resolve(audio.duration) }, { once: true })
      audio.addEventListener('error', () => { clearTimeout(timer); reject(Error('Audio metadata unavailable')) }, { once: true })
      audio.load()
    }))
    assert(Number.isFinite(duration) && duration > 0)
    const decoded = await player.evaluate(async audio => {
      const response = await fetch(audio.src)
      if (!response.ok) throw Error('Audio fetch failed')
      const context = new OfflineAudioContext(2, 1, 48000)
      const samples = await context.decodeAudioData(await response.arrayBuffer())
      const channel = samples.getChannelData(0)
      return { frames: samples.length, rate: samples.sampleRate, nonzero: channel.some(value => value !== 0) }
    })
    assert(decoded.frames > 0 && decoded.rate === 48000 && decoded.nonzero)
    // Preserve draft state until the parent independently checks its WAV.
    await new Promise((resolve, reject) => {
      process.stdin.once('data', chunk => chunk.toString() === 'approve\n' ? resolve() : reject(Error('Invalid fixture signal')))
      process.stdin.once('end', () => reject(Error('Missing fixture signal')))
      process.stdin.resume()
    })
    await page.getByRole('button', { name: 'Schválit skladbu Zkušební píseň' }).click()
    const add = page.getByRole('button', { name: 'Přidat skladbu Zkušební píseň do playlistu' })
    await add.waitFor()
    let playlist = await page.evaluate(async () => (await fetch('/api/v1/playlist')).json())
    const job = (await page.evaluate(async () => (await fetch('/api/v1/music/jobs')).json())).find(item => item.id === created.job_id)
    assert.equal(job?.status, 'succeeded')
    if (!playlist.entries.some(entry => entry.artifact_id === job.result_id && entry.approved)) {
      const [added] = await Promise.all([
        page.waitForResponse(r => r.url().endsWith('/api/v1/playlist/entries') && r.request().method() === 'POST'),
        add.click(),
      ])
      assert.equal(added.status(), 201)
    }
    playlist = await page.evaluate(async () => (await fetch('/api/v1/playlist')).json())
    assert(playlist.entries.some(entry => entry.artifact_id === job.result_id && entry.approved))
    console.log(JSON.stringify({ ok: true, job_id: created.job_id, ui_queued: true, audio_metadata_seconds: duration, offline_decoded: decoded,
      ui_approved: true, approved_track_in_playlist: true, physical_audio_used: false }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
