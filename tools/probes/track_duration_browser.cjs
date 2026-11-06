#!/usr/bin/env node
// Verify duration labels using simulated track data and a disposable UI server.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync, readFileSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw new Error('Use --run-disposable-browser --chromium /absolute/path/to/chromium')
  const root = resolve(__dirname, '../..')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-track-duration-'))
  const realApi = process.env.NEWSRS_TEST_REAL_API === '1'
  const server = spawn(process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python'), [join(__dirname, realApi ? 'track_duration_server.py' : 'visual_text_layers_server.py'), '--disposable-test-data', dir])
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
    const base = { model: 'yue2-3b-q8_0', status: 'draft', decision_sequence: 0, source_title: 'Zdroj', article_title: 'Fiktivní zpráva', file_present: true, source_current: true, lyric_current: true, vst3_derivation: null }
    const tracks = [
      { ...base, id: 'short', title: 'Kratší', duration_seconds: 36.918666, requested_duration_seconds: 45 },
      { ...base, id: 'close', title: 'Téměř shodná', duration_seconds: 44.998, requested_duration_seconds: 45 },
      { ...base, id: 'long', title: 'Delší', duration_seconds: 46.5, requested_duration_seconds: 45 },
      { ...base, id: 'copy', title: 'Upravená kopie', duration_seconds: 36.918666, requested_duration_seconds: null, vst3_derivation: { source_artifact_id: 'source', source_decision_sequence: 1, class_id: 'class', latency_samples: 0, clipped_samples: 0, snapshot_signature: 'hash', parameters: [], recovered: false } },
    ]
    if (!realApi) await page.route('**/api/v1/tracks?**', route => route.fulfill({ json: tracks }))
    await page.goto(origin)
    await page.getByRole('button', { name: 'Generování', exact: true }).first().click()
    const library = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'Knihovna skladeb' }) })
    const row = title => library.locator('ul.article-list > li').filter({ has: page.getByText(title, { exact: true }) })
    const short = row(realApi ? 'Píseň' : 'Kratší')
    await short.getByText('Oproti zadání je skladba o 8,08 s kratší.').waitFor()
    assert.match(await short.innerText(), /Skutečná délka 36,92 s · požadováno 45 s/)
    if (!realApi) {
      assert.match(await row('Delší').innerText(), /Oproti zadání je skladba o 1,5 s delší/)
      assert.doesNotMatch(await row('Téměř shodná').innerText(), /Oproti zadání/)
      assert.doesNotMatch(await row('Upravená kopie').innerText(), /požadováno|Oproti zadání/)
    } else {
      const track = (await (await fetch(origin + '/api/v1/tracks')).json())[0]
      assert.equal(track.requested_duration_seconds, 45)
      const [download] = await Promise.all([page.waitForEvent('download'), short.getByRole('link', { name: 'Stáhnout skladbu Píseň jako WAV' }).click()])
      assert.equal(download.suggestedFilename(), `newsrs-${track.id}.wav`)
      assert.deepEqual(readFileSync(await download.path()), Buffer.from(await (await fetch(origin + `/api/v1/tracks/${track.id}/audio`)).arrayBuffer()))
      assert.equal((await (await fetch(origin + '/api/v1/tracks')).json())[0].status, track.status)
    }
    console.log(JSON.stringify({ ok: true, synthetic_track: true, real_api: realApi, shorter_visible: true,
      longer_visible: !realApi, small_difference_not_flagged: !realApi, vst3_not_mislabeled: !realApi, track_downloaded_and_matched: realApi,
      packaged_backend_and_ui: Boolean(process.env.NEWSRS_TEST_WEB_ROOT && process.env.NEWSRS_TEST_BACKEND_ROOT) }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
