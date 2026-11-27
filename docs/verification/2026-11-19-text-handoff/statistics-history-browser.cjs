const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const { join } = require('node:path')

async function main() {
  const origin = process.env.NEWSRS_TEST_ORIGIN
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
  const browser = await chromium.launch({ headless: true, executablePath: '/usr/bin/google-chrome',
    args: ['--no-sandbox', '--mute-audio', '--disable-background-networking'] })
  try {
    const evidence = []
    for (const [width, theme] of [[390, 'dark'], [1440, 'light']]) {
      const page = await browser.newPage({ viewport: { width, height: 950 }, reducedMotion: 'reduce' })
      await page.clock.install()
      let unavailable = false
      const base = Date.now() - 100000
      const samples = [[0, 10], [10, 25], [20, null], [30, 30], [40, 45], [75, 50], [85, 60]]
        .map(([seconds, cpu]) => ({ observed_at: new Date(base + seconds * 1000).toISOString(),
          cpu, ram: 35, gpu: null }))
      await page.route('**/api/v1/system/history', route => unavailable
        ? route.fulfill({ status: 503, json: { detail: 'synthetic history outage' } })
        : route.fulfill({ json: { samples } }))
      await page.goto(origin)
      if (theme === 'light') await page.getByRole('button', { name: 'Zapnout světlý motiv' }).click()
      await page.getByRole('button', { name: 'Statistiky', exact: true }).press('Enter')
      const history = page.getByText('Historie počítače', { exact: true })
      await history.press('Enter')
      const cpu = page.locator('figure').filter({ has: page.getByRole('img', { name: /^CPU: historie/ }) })
      const text = cpu.getByText(/Poslední známá hodnota 60 %.*rozsah 10–60 % z 6 dostupných vzorků/)
      await text.waitFor()
      assert.equal(await cpu.locator('polyline').count(), 3)
      assert.equal(await cpu.locator('circle').count(), 0)
      assert.equal(await cpu.getByRole('img', { name: /Mezery znamenají nedostupné vzorky/ }).count(), 1)
      const gpu = page.locator('figure').filter({ has: page.getByRole('img', { name: /^GPU: historie/ }) })
      await gpu.getByText('Žádná hodnota v této historii není dostupná.').waitFor()
      unavailable = true
      await page.clock.fastForward(31000)
      const stale = page.getByRole('status').filter({ hasText: 'Zobrazeny jsou poslední načtené vzorky.' })
      await stale.waitFor()
      assert(await text.isVisible())
      unavailable = false
      await page.clock.fastForward(31000)
      await stale.waitFor({ state: 'hidden' })
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      await cpu.scrollIntoViewIfNeeded()
      await page.screenshot({ path: join(process.env.NEWSRS_TEST_VISUAL, 'statistics-' + width + '-' + theme + '.png') })
      evidence.push({ width, theme, cpu_strokes: 3, explicit_null_and_missing_interval: true,
        accessible_chart_name_and_text_summary: true, unavailable_gpu: true, stale_history_preserved_and_recovered: true })
      await page.close()
    }
    console.log(JSON.stringify({ ok: true, controlled_history_samples: true, evidence }))
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
