// Disposable fixture and AT-SPI session are supplied by the isolated launcher.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
async function main() {
  const origin = process.argv[2]
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin || '') || process.env.NEWSRS_A11Y_ISOLATED !== '1') throw Error('Expected isolated fixture')
  const browser = await chromium.launch({ headless: false, executablePath: '/opt/google/chrome/google-chrome', args: ['--no-sandbox', '--force-renderer-accessibility', '--disable-gpu', '--disable-background-networking'] })
  try {
    const page = await browser.newPage({ viewport: { width: 1024, height: 768 } })
    let catalog, override
    await page.route('**/api/v1/models', async route => {
      if (!catalog) catalog = await (await route.fetch()).json()
      await route.fulfill({ json: override ?? catalog })
    })
    await page.goto(origin)
    await page.getByRole('button', { name: 'Nastavení', exact: true }).click()
    await page.getByRole('button', { name: 'Tvorba a modely', exact: true }).click()
    await page.getByRole('button', { name: 'Modely a místní engine', exact: true }).click()
    await page.bringToFront()
    const panel = page.locator('section').filter({ has: page.getByRole('heading', { name: 'YuE2 3B' }) })
    await panel.getByLabel('Seznámil/a jsem se s podmínkami této konkrétní verze modelu.').waitFor()
    await panel.getByRole('button', { name: 'Obnovit', exact: true }).focus()
    await page.waitForTimeout(2500)
    const variant = catalog.variants[0]
    override = structuredClone(catalog)
    Object.assign(override.download, { running: true, external: false, state: 'downloading', bytes: 4, file: variant.name, model: variant.model, operation: 'download', error: null })
    const downloadStart = Date.now()
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    await panel.locator('.model-phase-status').filter({ hasText: 'Stahuji' }).waitFor()
    const bar = panel.locator('#model-file-progress')
    await bar.waitFor(); assert.equal(await bar.getAttribute('aria-hidden'), 'true')
    await panel.getByText('4 B z 24 B', { exact: false }).waitFor()
    await page.waitForTimeout(3000)
    const downloadEnd = Date.now()
    const downloadFocusStart = Date.now()
    await panel.locator('.model-phase-status').focus()
    await page.waitForTimeout(3500)
    const downloadFocusEnd = Date.now()
    const growthStart = Date.now()
    for (const amount of [8, 12, 16]) {
      override.download.bytes = amount
      await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
      await page.waitForFunction(value => document.querySelector('#model-file-progress')?.getAttribute('value') === String(value), amount)
      await page.waitForTimeout(2000)
    }
    const growthEnd = Date.now()
    await panel.locator('.model-progress-value').focus()
    await page.waitForTimeout(2000)
    await panel.getByRole('button', { name: 'Obnovit', exact: true }).focus()
    override.download.state = 'verifying'
    const verifyStart = Date.now()
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    await panel.locator('.model-phase-status').filter({ hasText: 'Ověřuji soubor' }).waitFor()
    await page.waitForTimeout(3000)
    const verifyEnd = Date.now()
    const verifyFocusStart = Date.now()
    await panel.locator('.model-phase-status').focus()
    await page.waitForTimeout(3500)
    const verifyFocusEnd = Date.now()
    await panel.getByRole('button', { name: 'Obnovit', exact: true }).focus()
    await page.evaluate(() => {
      for (const role of ['status','log','alert']) {
        const element=document.createElement('div'); element.id='orca-probe-'+role; element.setAttribute('role',role)
        element.style.cssText='position:absolute;left:-9999px;top:0;width:1px;height:1px;overflow:hidden'
        document.body.appendChild(element)
      }
    })
    await page.waitForTimeout(1500)
    const candidates = {}
    for (const role of ['status','log','alert']) {
      const start=Date.now()
      await page.evaluate(value => { document.getElementById('orca-probe-'+value).textContent='Testovací fáze '+value },role)
      await page.waitForTimeout(2500)
      candidates[role]=[start,Date.now()]
    }
    console.log(JSON.stringify({ ok: true, growth_window: [growthStart, growthEnd], download_window: [downloadStart, downloadEnd], verify_window: [verifyStart, verifyEnd], download_focus_window:[downloadFocusStart,downloadFocusEnd], verify_focus_window:[verifyFocusStart,verifyFocusEnd], candidates, final_phase: 'verifying' }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
