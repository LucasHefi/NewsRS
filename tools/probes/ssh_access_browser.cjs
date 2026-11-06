#!/usr/bin/env node
// Disposable local-only browser test; the Python harness provides the SSH tunnel.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-synthetic-auth') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw new Error('Explicit synthetic authorization and Chromium path required')
  const browser = await chromium.launch({headless:true, executablePath:process.argv[index + 1], args:['--no-sandbox']})
  try {
    const context = await browser.newContext({viewport:{width:1280,height:800}})
    const page = await context.newPage()
    const base = 'http://newsrs.localhost:18765'
    const unauth = await context.request.get(base + '/api/v1/feeds')
    assert.equal(unauth.status(), 401)
    assert.equal((await context.request.get(base + '/api/v1/live-alert-history')).status(), 401)
    assert.equal((await context.request.get('http://127.0.0.1:18765/api/v1/feeds')).status(), 403)
    assert.equal((await context.request.get('http://127.0.0.1:18765/api/v1/live-alert-history')).status(), 403)
    await page.goto(base + '/')
    await page.getByRole('heading', {name:'Přihlášení do NewsRS'}).waitFor()
    await page.getByLabel('Heslo').fill('nespravne-heslo')
    const [badLogin] = await Promise.all([page.waitForResponse(r => r.url().endsWith('/auth/login') && r.request().method() === 'POST'), page.getByRole('button', {name:'Přihlásit se'}).click()])
    if (badLogin.status() !== 401) throw new Error(`wrong-password form status ${badLogin.status()}; origin=${badLogin.request().headers().origin}; body=${(await badLogin.text()).slice(0,300)}`)
    await page.getByRole('alert').waitFor()
    await page.getByLabel('Heslo').fill('synteticke-heslo-2026-xyz')
    await page.getByRole('button', {name:'Přihlásit se'}).click()
    await page.getByRole('button', {name:'Nastavení'}).waitFor()
    const cookies = await context.cookies(base)
    const session = cookies.find(c => c.name === '__Host-newsrs-session')
    assert(session && session.secure && session.httpOnly && session.sameSite === 'Strict' && session.domain === 'newsrs.localhost')
    assert(!(await page.evaluate(() => document.cookie)).includes('__Host-newsrs-session'))
    assert(!(await context.cookies('http://127.0.0.1:18765')).some(c => c.name === '__Host-newsrs-session'))
    assert.equal((await context.request.get('http://127.0.0.1:18765/api/v1/live-alert-history')).status(), 403)
    const historyResponse = await context.request.get(base + '/api/v1/live-alert-history')
    assert.equal(historyResponse.status(), 200)
    assert.match(historyResponse.headers()['cache-control'], /no-store/)
    const audioHistory = await historyResponse.json()
    assert(audioHistory.events.every(event => ['audio','effect'].includes(event.key)))
    assert(!JSON.stringify(audioHistory).includes('synteticke-heslo') && !JSON.stringify(audioHistory).includes(session.value))
    await page.getByRole('button',{name:/^Upozornění:/}).click()
    const alerts = page.getByRole('region',{name:'Centrum upozornění'})
    await alerts.getByText('Historie průběžného zvuku',{exact:true}).click()
    await alerts.getByText('Zvukový tok: Most zastaven',{exact:true}).waitFor({timeout:15000})
    await alerts.getByRole('button',{name:'Zavřít',exact:true}).click()
    const added = await page.evaluate(async () => {
      const response = await fetch('/api/v1/feeds', {method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({title:'Fiktivní zdroj',url:'https://example.org/rss'})})
      return response.status
    })
    assert.equal(added, 201)
    const blocked = await context.request.post(base + '/api/v1/feeds', {
      headers:{Origin:'https://attacker.example'}, data:{title:'Fiktivní zdroj',url:'https://example.org/rss'}
    })
    assert.equal(blocked.status(), 403)
    await page.getByRole('button', {name:'Playlist', exact:true}).click()
    await page.getByText('V režimu s přihlášením není adresa M3U pro externí přehrávač dostupná.').waitFor()
    assert.equal(await page.locator('#local-playlist-url').count(), 0)
    await page.getByRole('button', {name:'Nastavení'}).click()
    await page.getByRole('button', {name:'Zobrazit historii přístupu'}).click()
    await page.getByText('Přihlášení přijato').waitFor()
    await page.getByText('Nesprávné heslo').waitFor()
    const beforeLogout = await page.evaluate(async () => (await fetch('/api/v1/access-events')).json())
    const priorSession = beforeLogout.events.find(e => e.action === 'login_accepted').session_ref
    await page.getByRole('button', {name:'Odhlásit se'}).click()
    await page.getByRole('heading', {name:'Přihlášení do NewsRS'}).waitFor()
    assert.equal((await context.request.get(base + '/api/v1/feeds')).status(), 401)
    assert.equal((await context.request.get(base + '/api/v1/live-alert-history')).status(), 401)
    assert.equal((await context.cookies(base)).filter(c => c.name === '__Host-newsrs-session').length, 0)
    await page.getByLabel('Heslo').fill('synteticke-heslo-2026-xyz')
    await page.getByRole('button', {name:'Přihlásit se'}).click()
    await page.getByRole('button', {name:'Nastavení'}).click()
    await page.getByRole('button', {name:'Zobrazit historii přístupu'}).click()
    await page.getByText('Odhlášení', {exact:true}).waitFor()
    const history = await page.evaluate(async () => (await fetch('/api/v1/access-events')).json())
    assert(history.events.some(e => e.action === 'logout' && e.session_ref === priorSession))
    assert(!JSON.stringify(history).includes('synteticke-heslo') && !JSON.stringify(history).includes(session.value))
    const other = await browser.newContext();const otherPage = await other.newPage()
    await otherPage.goto(base + '/');await otherPage.getByLabel('Heslo').fill('synteticke-heslo-2026-xyz')
    await otherPage.getByRole('button',{name:'Přihlásit se'}).click();await otherPage.getByRole('button',{name:'Nastavení'}).waitFor()
    await page.getByRole('button',{name:'Odhlásit všechna přihlášení'}).click()
    await page.getByRole('button',{name:'Potvrdit odhlášení všech'}).click()
    await page.getByRole('heading',{name:'Přihlášení do NewsRS'}).waitFor()
    assert.equal((await other.request.get(base+'/api/v1/feeds')).status(),401)
    await otherPage.reload();await otherPage.getByRole('heading',{name:'Přihlášení do NewsRS'}).waitFor();await other.close()
    await page.getByLabel('Heslo').fill('synteticke-heslo-2026-xyz');await page.getByRole('button',{name:'Přihlásit se'}).click()
    await page.getByRole('button',{name:'Nastavení'}).click()
    // Exercise the uncertain audit-write UI with a simulated response only;
    // the backend's real failure and revocation are separately unit-tested.
    await page.route('**/auth/logout', route => route.fulfill({status:503,json:{logged_out:true,recorded:false}}))
    await page.getByRole('button', {name:'Odhlásit se'}).click()
    await page.getByText('Byli jste odhlášeni, ale záznam odhlášení se nepodařilo uložit.').waitFor()
    await page.getByRole('link', {name:'Přejít k přihlášení'}).waitFor()
    await context.close()
    process.stdout.write(JSON.stringify({ok:true, authenticated_browser:true, wrong_password_rejected:true,
      unauthenticated_api_rejected:true, alternate_host_rejected:true, foreign_origin_rejected:true,
      secure_http_only_host_cookie:true, other_host_cookie_absent:true, synthetic_feed_created:true,
      protected_m3u_not_offered:true, access_history_displayed:true, logout_linked_to_session:true,
      history_excludes_secrets:true, live_audio_history_authenticated_and_visible:true, live_audio_history_denied_after_logout:true,
      logout_invalidated:true, logout_all_two_browser_sessions:true, logout_audit_failure_ui_simulated:true})+'\n')
  } finally { await browser.close() }
}
main().catch(e => { console.error(e); process.exitCode = 1 })
