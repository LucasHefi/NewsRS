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
    let activityRequests = 0
    await page.route('**/auth/activity',route => { activityRequests++; return route.continue() })
    const failStatus = route => route.fulfill({status:503,json:{detail:'synthetic outage'}})
    await page.route('**/auth/status',failStatus)
    await page.getByRole('button',{name:'Nastavení'}).click()
    await page.getByText('Stav přihlášení nelze ověřit.').waitFor()
    assert.equal(await page.getByRole('button',{name:'Odhlásit se',exact:true}).count(),0)
    await page.unroute('**/auth/status',failStatus)
    await page.getByRole('button',{name:'Znovu ověřit přihlášení'}).click()
    await page.waitForFunction(() => performance.now() > 0)
    for (let i=0; i<50 && activityRequests===0; i++) await new Promise(resolve=>setTimeout(resolve,100))
    assert.equal(activityRequests,1)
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
    let logoutRequests = 0
    await page.route('**/auth/logout',async route => { logoutRequests++; const result=await route.fetch();assert.equal(result.status(),200);await route.abort() })
    await page.getByRole('button',{name:'Odhlásit se',exact:true}).click()
    await page.getByText('Odhlášení se nepodařilo potvrdit.',{exact:false}).waitFor()
    assert.equal(logoutRequests,1)
    assert.equal((await first.request.get(base+'/api/v1/feeds')).status(),401)
    await page.unrouteAll({behavior:'wait'})
    await first.close(); await second.close()
    process.stdout.write(JSON.stringify({ok:true,two_sessions_listed:true,confirmation_required:true,
      other_revoked:true,current_retained:true,history_recorded:true,status_failure_and_retry:true,
      logout_response_lost_no_retry:true, user_activity_reported_and_throttled:true})+'\n')
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
