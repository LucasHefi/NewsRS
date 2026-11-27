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
    const key = 'newsrs-track-decision-needs-check'
    const library = page.locator('#track-library')
    const openMusic = () => page.locator('.nav-item').filter({ hasText: /^Generování$/ }).click()
    const reject = library.getByRole('button', { name: /^Zamítnout 1\. skladbu/ })
    const approve = library.getByRole('button', { name: /^Schválit 1\. skladbu/ })
    const verify = library.getByRole('button', { name: 'Ověřit rozhodnutí', exact: true })
    const path = '/api/v1/tracks/' + trackId + '/decisions'
    const store = () => page.evaluate(key => sessionStorage.getItem(key), key)
    let posts = 0
    let lookup = 0
    let unexpectedError
    await page.route('**' + path, async route => {
      if (route.request().method() !== 'POST') return route.continue()
      posts++
      if (posts !== 1) return route.continue()
      try {
        const original = await route.fetch()
        const result = await original.json()
        assert.equal(original.status(), 201, JSON.stringify(result))
        assert.equal(result.decision, 'rejected')
        assert.equal(result.sequence, 2)
        assert.equal(result.request_id, route.request().headers()['x-newsrs-request-id'])
      } catch (error) { unexpectedError = error }
      await route.fulfill({ status: 503, json: { detail: 'Testovací výpadek odpovědi po zápisu.' } })
    })
    await page.route('**/decision-receipts/*', async route => {
      lookup++
      if (lookup === 1) return route.fulfill({ status: 404, json: { detail: 'Simulovaný dočasný výpadek.' } })
      return route.continue()
    })
    await page.goto(url)
    await openMusic()
    await reject.click()
    await verify.waitFor()
    await library.getByRole('alert').filter({ hasText: 'Testovací výpadek odpovědi' }).waitFor()
    if (unexpectedError) throw unexpectedError
    const pending = JSON.parse(await store())
    assert.equal(pending.artifactId, trackId)
    assert.equal(pending.sequence, 1)
    await page.reload()
    await openMusic()
    await verify.waitFor()
    await page.waitForFunction(() => [...document.querySelectorAll('#track-library button')]
      .some(button => button.textContent.includes('Ověřit rozhodnutí') && button.getAttribute('aria-disabled') === 'false'))
    await verify.focus()
    await verify.press('Enter')
    await library.getByText('Historie zatím potvrzení neobsahuje.', { exact: false }).waitFor()
    assert.equal(JSON.parse(await store()).requestId, pending.requestId)
    assert.equal(await approve.getAttribute('aria-disabled'), 'true')
    assert.equal(await verify.evaluate(button => button === document.activeElement), true)
    const competing = await page.request.post(url + path, {
      headers: { origin: url },
      data: { decision: 'draft', expected_sequence: 2 },
    })
    assert.equal(competing.status(), 201, await competing.text())
    await verify.press('Enter')
    await library.getByRole('status').filter({ hasText: 'Historie potvrdila rozhodnutí' }).waitFor()
    await library.locator('.tag').filter({ hasText: /^Návrh$/ }).waitFor()
    assert.equal(await store(), null)
    assert.equal(await page.getByRole('status').filter({ hasText: 'Historie potvrdila rozhodnutí' }).count(), 1)
    assert.equal(await library.evaluate(section => section === document.activeElement), true)
    assert.equal(posts, 1)
    assert.equal(lookup, 2)
    await approve.click()
    await library.getByRole('status').filter({ hasText: 'je v historii označena' }).waitFor()
    assert.equal(posts, 2)
    assert.equal(await store(), null)
    const history = await (await page.request.get(url + path)).json()
    assert.deepEqual(history.map(item => [item.sequence, item.decision]), [
      [4, 'approved'], [3, 'draft'], [2, 'rejected'], [1, 'approved'],
    ])
    console.log(JSON.stringify({ ok: true, viewport: 390, post_committed_then_503: true, reload: true,
      temporary_404_kept_pending: true, no_write_replay: true, subsequent_editor_distinguished: true,
      focus_preserved: true, single_announcement: true, next_decision_accepted: true }))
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
