#!/usr/bin/env node
// Source UI and disposable database; all RSS data is synthetic.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium'), chrome = process.argv[index + 1]
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !chrome?.startsWith('/')) throw Error('Explicit disposable browser and Chromium required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-overview-empty-'))
  const server = spawn(join(root,'.venv/bin/python'), [join(__dirname,'overview_empty_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const url = await new Promise((ok, fail) => {
      let out = ''; const timer = setTimeout(() => fail(Error('Server timeout')), 60000)
      server.stdout.on('data', chunk => { out += chunk; const line = out.split('\n')[0]; if (line.startsWith('{')) { clearTimeout(timer); ok(JSON.parse(line).url) } })
      server.stderr.on('data', chunk => process.stderr.write(chunk)); server.on('exit', code => { clearTimeout(timer); fail(Error('Server exit '+code)) })
    })
    browser = await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox']})
    const page = await browser.newPage({viewport:{width:1280,height:800}})
    await page.goto(url)
    const nav = page.getByRole('button',{name:'Statistiky',exact:true})
    await nav.click()
    await page.getByRole('heading',{name:'Statistiky',level:1}).waitFor()
    assert.equal(await page.title(),'Statistiky — NewsRS')
    assert.equal(await nav.getAttribute('aria-current'),'page')
    await page.waitForFunction(() => document.activeElement?.id === 'main')
    const summary = page.locator('section').filter({has:page.getByRole('heading',{name:'Souhrn knihovny'})})
    const count = label => summary.locator('div').filter({has:page.getByText(label,{exact:true})}).locator('dd').first()
    await count('Vybrané zprávy s aktuálním zněním').waitFor()
    assert.equal(await count('Vybrané zprávy s aktuálním zněním').innerText(),'0')
    await summary.getByText('Údaje o posluchačích, dosahu a doručení vysílání jednotlivými platformami zatím nejsou dostupné.').waitFor()
    const feed = await (await page.request.post(url+'/api/v1/feeds',{data:{title:'Fiktivní zdroj',url:'https://example.org/rss'}})).json()
    assert.equal((await page.request.post(url+`/api/v1/feeds/${feed.id}/refresh`)).status(),200)
    const article = (await (await page.request.get(url+'/api/v1/articles')).json())[0]
    assert.equal((await page.request.post(url+`/api/v1/articles/${article.id}/decision`,{data:{decision:'selected'}})).status(),200)
    await summary.getByRole('button',{name:'Obnovit souhrn'}).click()
    await page.waitForFunction(() => [...document.querySelectorAll('#statistics-summary')].length === 1 && [...document.querySelectorAll('dt')].some(dt => dt.textContent === 'Vybrané zprávy s aktuálním zněním' && dt.nextElementSibling?.textContent === '1'))
    const history = page.locator('section').filter({has:page.getByRole('heading',{name:'Historie práce'})})
    await history.getByRole('button',{name:'Zobrazit',exact:true}).click()
    await history.getByText('Zpráva vybrána',{exact:false}).waitFor()
    await page.route('**/api/v1/workflow/status', route => route.fulfill({status:503}))
    await summary.getByRole('button',{name:'Obnovit souhrn'}).click()
    await summary.getByRole('alert').waitFor()
    assert.match(await summary.getByRole('alert').innerText(), /Souhrn není dostupný/)
    assert.equal(await count('Vybrané zprávy s aktuálním zněním').count(),0)
    await page.unroute('**/api/v1/workflow/status')
    await summary.getByRole('button',{name:'Obnovit souhrn'}).click()
    await count('Vybrané zprávy s aktuálním zněním').waitFor()
    assert.equal(await count('Vybrané zprávy s aktuálním zněním').innerText(),'1')
    await page.setViewportSize({width:390,height:844})
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),true)
    console.log(JSON.stringify({ok:true,real_disposable_database:true,real_selected_news_count:true,history_loaded:true,error_hides_old_count:true,manual_recovery:true,small_screen_no_overflow:true,platform_audience_unavailable:true}))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM'); await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit',done); setTimeout(done,5000) })
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
