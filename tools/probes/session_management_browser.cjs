#!/usr/bin/env node
// Run only through the disposable, fixed-port local access harness.
const { chromium } = require('playwright-core')
const assert = require('node:assert/strict')
async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-synthetic-auth') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw Error('Explicit synthetic authorization and Chromium path required')
  const browser = await chromium.launch({headless:true, executablePath:process.argv[index + 1], args:['--no-sandbox']})
  try {
    const base = 'http://newsrs.localhost:18765'
    const first = await browser.newContext(), second = await browser.newContext()
    const page = await first.newPage(), other = await second.newPage()
    for (const tab of [page, other]) {
      await tab.goto(base); await tab.getByLabel('Heslo').fill('synteticke-heslo-2026-xyz')
      await tab.getByRole('button',{name:'Přihlásit se'}).click()
      await tab.getByRole('button',{name:'Nastavení'}).waitFor()
    }
    await page.getByRole('button',{name:'Nastavení'}).click()
    await page.getByRole('button',{name:'Načíst aktivní přihlášení'}).click()
    await page.getByText('toto přihlášení', {exact:false}).waitFor()
    const end = page.getByRole('button',{name:/^Ukončit relaci /})
    assert.equal(await end.count(), 1)
    await end.click()
    await page.getByRole('button',{name:/^Potvrdit ukončení relace /}).click()
    await page.getByText('Přihlášení bylo ukončeno. Seznam načtěte znovu.').waitFor()
    assert.equal((await second.request.get(base+'/api/v1/feeds')).status(), 401)
    assert.equal((await first.request.get(base+'/api/v1/feeds')).status(), 200)
    await page.getByRole('button',{name:'Načíst aktivní přihlášení'}).click()
    await page.getByText('toto přihlášení', {exact:false}).waitFor()
    assert.equal(await page.getByRole('button',{name:/^Ukončit relaci /}).count(), 0)
    const history = await page.evaluate(async () => (await fetch('/api/v1/access-events')).json())
    assert(history.events.some(event => event.action === 'logout'))
    await first.close(); await second.close()
    process.stdout.write(JSON.stringify({ok:true,two_sessions_listed:true,confirmation_required:true,
      other_revoked:true,current_retained:true,history_recorded:true})+'\n')
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
