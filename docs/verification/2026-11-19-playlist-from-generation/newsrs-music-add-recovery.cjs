const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { resolve, join } = require('node:path')
const assert = require('node:assert/strict')

async function run() {
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-overview-player-'))
  const server = spawn(resolve('.venv/bin/python'), [
    resolve('tools/probes/overview_player_server.py'), '--disposable-test-data', dir,
  ])
  let browser
  try {
    const { url, track_id: trackId } = await new Promise((done, fail) => {
      const timer = setTimeout(() => fail(new Error('Disposable fixture timeout')), 20000)
      let output = ''
      server.stdout.on('data', data => {
        output += data
        if (output.includes('\n')) {
          clearTimeout(timer)
          done(JSON.parse(output.split('\n')[0]))
        }
      })
      server.stderr.on('data', data => process.stderr.write(data))
    })
    browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', args: ['--mute-audio', '--no-sandbox'] })
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } })
    page.setDefaultTimeout(12000)
    const key = 'newsrs-playlist-mutation-review'
    const path = '/api/v1/playlist'
    const library = page.locator('#track-library')
    const jobs = page.locator('#music-jobs')
    const openMusic = () => page.locator('.nav-item').filter({ hasText: /^Generování$/ }).click()
    const libraryAdd = library.getByRole('button', { name: /^Přidat 1\. skladbu .* do playlistu/ })
    const jobAdd = jobs.getByRole('button', { name: 'Přidat do playlistu', exact: true })
    const recovery = area => area.getByRole('button', { name: 'Ověřit v Playlistu', exact: true })
    const pending = () => page.evaluate(key => JSON.parse(sessionStorage.getItem(key)), key)
    const list = async () => (await page.request.get(url + path)).json()
    const empty = async () => {
      const state = await list()
      const response = await page.request.post(url + path + '/entries/' + state.entries[0].id + '/remove', {
        headers: { origin: url }, data: { expected_revision: state.revision },
      })
      assert.equal(response.status(), 200, await response.text())
    }

    let posts = 0
    let unexpectedError
    await page.route('**' + path + '/entries', async route => {
      if (route.request().method() !== 'POST') return route.continue()
      posts++
      if (posts > 2) return route.continue()
      if (posts === 1) {
        try {
          const original = await route.fetch()
          const state = await original.json()
          assert.equal(original.status(), 201, JSON.stringify(state))
          assert.deepEqual(state.entries.map(entry => entry.artifact_id), [trackId])
        } catch (error) { unexpectedError = error }
      }
      await route.fulfill({ status: 503, json: { detail: 'Testovací ztráta odpovědi.' } })
    })

    await page.goto(url)
    await empty()
    await openMusic()
    await libraryAdd.click()
    await recovery(library).waitFor()
    if (unexpectedError) throw unexpectedError
    assert.equal((await pending()).origin, 'library')
    await page.reload()
    await openMusic()
    await recovery(library).waitFor()
    await libraryAdd.click()
    await library.getByRole('alert').filter({ hasText: 'Výsledek předchozí změny vyžaduje kontrolu' }).waitFor()
    assert.equal(posts, 1)
    await recovery(library).press('Enter')
    await page.getByRole('status').filter({ hasText: 'Aktuální playlist odpovídá požadované změně.' }).waitFor()
    assert.equal(await pending(), null)
    assert.deepEqual((await list()).entries.map(entry => entry.artifact_id), [trackId])

    await empty()
    await openMusic()
    await jobAdd.click()
    await recovery(jobs).waitFor()
    assert.equal((await pending()).origin, 'jobs')
    await recovery(jobs).press('Enter')
    const dismiss = page.getByRole('button', { name: /Zkontroloval\(a\) jsem pořadí/ })
    await dismiss.waitFor()
    assert.equal((await pending()).origin, 'jobs')
    assert.deepEqual((await list()).entries, [])
    assert.equal(posts, 2)
    await dismiss.click()
    await dismiss.waitFor({ state: 'hidden' })
    assert.equal(await pending(), null)
    await openMusic()
    await jobAdd.click()
    await jobs.getByRole('status').filter({ hasText: 'byla přidána do playlistu.' }).waitFor()
    assert.equal(posts, 3)
    assert.equal(await pending(), null)
    assert.deepEqual((await list()).entries.map(entry => entry.artifact_id), [trackId])
    console.log(JSON.stringify({ ok: true, viewport: 390, library_write_committed_then_503: true,
      reload_kept_origin: true, duplicate_from_music_blocked_until_review: true, playlist_verified_order: true,
      job_503_without_write_held_for_manual_review: true, explicit_review_then_add: true }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(resolve => {
      if (server.exitCode !== null) return resolve()
      server.once('exit', resolve)
      setTimeout(resolve, 2000).unref()
    })
    rmSync(dir, { recursive: true, force: true })
  }
}
run().catch(error => { console.error(error); process.exitCode = 1 })
