#!/usr/bin/env node
// Read-only UI test against the disposable instance owned by packaged_upgrade_smoke.py.
const { chromium } = require('playwright')
const { realpathSync } = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const [flag,origin,data,chrome]=process.argv.slice(2)
  if(flag!=='--disposable-upgrade' || !/^http:\/\/127\.0\.0\.1:\d+$/.test(origin) || !path.isAbsolute(chrome)) throw Error('Explicit disposable origin and Chromium required')
  const resolved=realpathSync(data)
  if(!/^\/tmp\/newsrs-packaged-upgrade-[^/]+\/flatpak\/data$/.test(resolved)) throw Error('Expected disposable Flatpak upgrade data')
  const browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox']})
  try {
    const page=await browser.newPage(); await page.goto(origin)
    await page.getByRole('button',{name:/^Upozornění:/}).click()
    const panel=page.getByRole('region',{name:'Centrum upozornění'})
    await panel.getByText('Historie upozornění',{exact:true}).click()
    await panel.getByText('Úložiště: Bez aktuálního upozornění',{exact:true}).waitFor({timeout:15000})
    await panel.getByText('Poslední zapsaná kontrola:',{exact:false}).waitFor()
    const observed=await (await page.request.get(origin+'/api/v1/alert-history')).json()
    assert(observed.last_observed_at && observed.events.length>=4)
    observed.last_observed_at='2000-01-01T00:00:00.000000Z'
    const fake=route=>route.fulfill({status:200,json:observed})
    await page.route('**/api/v1/alert-history?**',fake)
    await panel.getByRole('button',{name:'Obnovit historii'}).click()
    await panel.getByText('Poslední kontrola není aktuální nebo nesouhlasí systémový čas. Sledování nemusí fungovat.').waitFor()
    await page.unroute('**/api/v1/alert-history?**',fake)
    await page.route('**/api/v1/alert-history?**',route=>route.fulfill({status:503,json:{detail:'test'}}))
    await panel.getByRole('button',{name:'Obnovit historii'}).click()
    await panel.getByText('Historii nelze načíst.').waitFor()
    assert.equal(await panel.getByText('Úložiště: Bez aktuálního upozornění',{exact:true}).count(),0)
    console.log(JSON.stringify({ok:true,packaged_flatpak:true,actual_history_api:true,stale_and_failure_simulated:true,read_only:true}))
  } finally { await browser.close() }
}
main().catch(error=>{console.error(error);process.exitCode=1})
