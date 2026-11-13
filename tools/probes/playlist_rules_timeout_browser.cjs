const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const assert = require('node:assert/strict')
const { resolve } = require('node:path')
const root = resolve(__dirname, '../..')
const index = process.argv.indexOf('--chromium')
if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw Error('Use --run-disposable-browser --chromium /absolute/path/to/chromium')
const dir = mkdtempSync('/tmp/newsrs-playlist-timeout-')
const server = spawn(root+'/.venv/bin/python', [root+'/tools/probes/model_removal_server.py', '--disposable-test-data', dir])
;(async () => {
  let browser
  try {
    const origin = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(Error('server timeout')), 30000)
      server.stdout.on('data', data => { const line = String(data).split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); resolve(line) } })
      server.on('exit', code => reject(Error('server exited '+code)))
    })
    browser = await chromium.launch({executablePath:process.argv[index + 1], headless:true, args:['--no-sandbox']})
    const page = await browser.newPage(); let slowGet = true, slowPut = true, writes = 0, holdGet = false, releaseGet = null
    await page.addInitScript(()=>{const original=window.setInterval;window.setInterval=(fn,delay,...args)=>delay===10000?0:original(fn,delay,...args)})
    await page.route('**/api/v1/playlist/rules', async route => { try {
      if (route.request().method() === 'GET' && slowGet) {
        slowGet = false; await new Promise(resolve => setTimeout(resolve, 12000))
        return route.continue().catch(() => {})
      }
      if (route.request().method() === 'GET' && holdGet) {
        await new Promise(resolve => {releaseGet=resolve})
        return route.continue().catch(() => {})
      }
      if (route.request().method() === 'PUT' && slowPut) {
        slowPut = false; writes++; const response = await route.fetch()
        await new Promise(resolve => setTimeout(resolve, 12000))
        return route.fulfill({response}).catch(() => {})
      }
      return route.continue().catch(() => {})
    } catch (error) { if (!page.isClosed()) console.error('route:', error.message) }
    })
    await page.goto(origin)
    await page.getByText('Načítání pravidel trvá příliš dlouho.', {exact:false}).waitFor({timeout:16000})
    await page.getByText('Pravidla přehrávání', {exact:false}).first().click()
    await page.getByRole('button', {name:'Načíst pravidla znovu'}).first().click()
    const repeat = page.getByLabel('Opakovat playlist').first()
    await repeat.waitFor(); await page.waitForFunction(() => !document.querySelector('input[type=checkbox]')?.disabled)
    assert.equal(await repeat.isChecked(), false)
    await repeat.click()
    await page.getByText('Uložení pravidel trvá příliš dlouho a jeho výsledek není znám.', {exact:false}).waitFor({timeout:16000})
    assert.equal(await repeat.getAttribute('aria-disabled'), 'true')
    await page.getByRole('button', {name:'Načíst pravidla znovu'}).first().click()
    await page.waitForFunction(() => [...document.querySelectorAll('label')].some(x => x.textContent.includes('Opakovat playlist') && x.querySelector('input')?.checked && !x.querySelector('input')?.disabled))
    assert.equal(writes, 1)
    await repeat.focus();holdGet=true;await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
    for(let n=0;n<100&&!releaseGet;n++)await page.waitForTimeout(20)
    assert(releaseGet);await page.waitForFunction(el=>el.getAttribute('aria-disabled')==='true',await repeat.elementHandle())
    assert(await repeat.evaluate(el=>el===document.activeElement))
    await page.keyboard.press('Space');assert.equal(await repeat.isChecked(),true);assert.equal(writes,1)
    holdGet=false;releaseGet();await page.waitForFunction(el=>el.getAttribute('aria-disabled')==='false',await repeat.elementHandle())
    assert(await repeat.evaluate(el=>el===document.activeElement))
    console.log(JSON.stringify({get_timeout_and_retry:true, put_committed_but_response_timed_out:true, no_automatic_retry:true, actual_state_reloaded:true,focus_preserved_during_refresh:true,disabled_keyboard_change_blocked:true}))
  } finally {
    if (browser) { for (const context of browser.contexts()) for (const page of context.pages()) await page.unrouteAll({behavior:'ignoreErrors'}); await browser.close() }
    server.kill('SIGTERM'); await new Promise(resolve => { if (server.exitCode !== null) return resolve(); server.once('exit', resolve); setTimeout(resolve, 3000) })
    rmSync(dir, {recursive:true,force:true})
  }
})().catch(error => { console.error(error); process.exitCode=1 })
