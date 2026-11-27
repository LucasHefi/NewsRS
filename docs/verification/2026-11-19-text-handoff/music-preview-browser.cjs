const { chromium } = require('playwright')
const assert = require('node:assert/strict')

async function main() {
  const origin = process.env.NEWSRS_TEST_ORIGIN
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
  const browser = await chromium.launch({ headless: true, executablePath: '/usr/bin/google-chrome',
    args: ['--no-sandbox', '--mute-audio', '--disable-background-networking'] })
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
    await page.goto(origin)
    await page.getByRole('button', { name: 'Playlist', exact: true }).press('Enter')
    const mainAudio = page.locator('audio[hidden]')
    await page.locator('.playlist-summary-play').click()
    await page.waitForFunction(() => {
      const player = document.querySelector('audio[hidden]')
      return !player.paused && player.currentTime > 0.25
    })
    await page.getByRole('button', { name: 'Generování', exact: true }).press('Enter')
    const library = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Knihovna skladeb' }) })
    const preview = library.locator('audio[controls]').first()
    await preview.waitFor()
    assert.equal(await mainAudio.evaluate(audio => audio.paused), false)
    await preview.evaluate(audio => audio.play())
    assert.equal(await mainAudio.evaluate(audio => audio.paused), true)
    assert.equal(await preview.evaluate(audio => audio.paused), false)
    const pausedAt = await mainAudio.evaluate(audio => audio.currentTime)
    await page.getByRole('button', { name: 'Přehrát', exact: true }).click()
    await page.waitForFunction(position => {
      const player = document.querySelector('audio[hidden]')
      return !player.paused && player.currentTime > position + 0.1
    }, pausedAt)
    assert.equal(await preview.evaluate(audio => audio.paused), true)
    assert.equal(await page.locator('audio').evaluateAll(audios => audios.filter(audio => !audio.paused).length), 1)
    console.log(JSON.stringify({ ok: true, silent_test_audio: true, shared_playback_continues_across_navigation: true,
      library_preview_pauses_playlist: true, playlist_resumes_position_and_pauses_preview: true }))
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
