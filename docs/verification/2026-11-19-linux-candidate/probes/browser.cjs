const { chromium } = require('playwright')
const assert = require('node:assert/strict')

async function main() {
  const origin = process.argv[2]
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin || '') || process.env.NEWSRS_A11Y_ISOLATED !== '1') {
    throw Error('Expected isolated fixture')
  }
  const browser = await chromium.launch({ headless: false, executablePath: '/opt/google/chrome/google-chrome',
    args: ['--no-sandbox', '--force-renderer-accessibility', '--disable-gpu', '--disable-background-networking', '--mute-audio'] })
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 850 } })
    const playlist = (await (await page.request.get(origin + '/api/v1/playlist')).json())
    const response = await page.request.post(origin + '/api/v1/playlist/entries/' + playlist.entries[0].id + '/remove', {
      headers: { origin }, data: { expected_revision: playlist.revision },
    })
    assert.equal(response.status(), 200)
    await page.route('**/api/v1/playlist/entries', async route => {
      assert.equal((await route.fetch()).status(), 201)
      await route.fulfill({ status: 503, json: { detail: 'Testovací výpadek po zápisu.' } })
    })
    await page.goto(origin)
    await page.bringToFront()
    const music = page.locator('.nav-item').filter({ hasText: /^Generování$/ })
    await music.focus()
    await music.press('Enter')
    const library = page.locator('#track-library')
    const add = library.getByRole('button', { name: /^Přidat 1\. skladbu .* do playlistu/ })
    await add.focus()
    await page.waitForTimeout(2000)
    await add.press('Enter')
    await library.getByRole('alert').filter({ hasText: 'Výsledek změny není známý' }).waitFor()
    await page.waitForTimeout(4000)
    const review = library.getByRole('button', { name: 'Ověřit v Playlistu', exact: true })
    await review.focus()
    await page.waitForTimeout(3500)
    await review.press('Enter')
    await page.getByRole('status').filter({ hasText: 'Aktuální playlist odpovídá požadované změně' }).waitFor()
    await page.waitForTimeout(4000)
    console.log(JSON.stringify({ ok: true, real_backend: true, keyboard: true, viewport: 390,
      lost_response: true, verified_order: true }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
