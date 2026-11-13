#!/usr/bin/env node
// Verify the first action against an actual empty disposable database.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const arg = name => { const index = process.argv.indexOf(name); return index < 0 ? null : process.argv[index + 1] }
  const chrome = arg('--chromium'), screenshot = arg('--screenshot')
  if (!process.argv.includes('--run-disposable-browser') || !chrome?.startsWith('/')) throw Error('Explicit disposable browser and Chromium required')
  if (screenshot && !/^\/tmp\/newsrs-overview-empty-[a-z0-9-]+\.png$/.test(screenshot)) throw Error('Invalid screenshot path')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-overview-empty-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'overview_empty_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const { url } = await new Promise((ok, bad) => {
      let output = ''; const timer = setTimeout(() => bad(Error('Server timeout')), 60000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('{')) { clearTimeout(timer); ok(JSON.parse(line)) } })
      server.stderr.on('data', data => process.stderr.write(data)); server.on('exit', code => { clearTimeout(timer); bad(Error('Server exited ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } })
    await page.route('**/api/v1/system/metrics', route => route.fulfill({ status: 503, json: { detail: 'synthetic' } }))
    await page.route('**/api/v1/alerts', route => route.fulfill({ status: 503, json: { detail: 'synthetic' } }))
    await page.goto(url)
    const status = await (await page.request.get(url + '/api/v1/workflow/status')).json()
    assert.deepEqual(status, { selected_articles: 0, approved_lyrics: 0, lyric_documents: 0, track_records: 0, playlist_entries: 0 })
    const workflow = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Průběh tvorby' }) })
    await workflow.getByText('Začněte výběrem zprávy.', { exact: false }).waitFor()
    await workflow.getByText('Zdroj počtů: místní aplikace', { exact: false }).waitFor()
    assert.equal(await workflow.locator('.stage-first').count(), 1)
    assert.equal(await workflow.locator('.stage-first button').innerText(), 'Vybrat zprávy')
    if (screenshot) await page.screenshot({ path: screenshot, fullPage: true })
    let releaseStatus, sawStatus
    const heldStatus = new Promise(done => { releaseStatus=done })
    const statusRequested = new Promise(done => { sawStatus=done })
    const delayedStatus = async route => { sawStatus(); await heldStatus; await route.continue().catch(()=>{}) }
    await page.route('**/api/v1/workflow/status', delayedStatus)
    await page.evaluate(() => { Object.defineProperty(document, 'hidden', {configurable:true,value:true}); document.dispatchEvent(new Event('visibilitychange')) })
    await workflow.getByText('Začněte výběrem zprávy.', {exact:false}).waitFor({state:'hidden'})
    assert.equal(await workflow.getByText('Zdroj počtů:', {exact:false}).count(), 0)
    await page.evaluate(() => { Object.defineProperty(document, 'hidden', {configurable:true,value:false}); document.dispatchEvent(new Event('visibilitychange')) })
    await statusRequested
    assert.equal(await workflow.getByText('Začněte výběrem zprávy.',{exact:false}).count(),0)
    assert.ok(await workflow.getByText('Načítání stavu…',{exact:true}).count()>0)
    releaseStatus()
    await workflow.getByText('Začněte výběrem zprávy.',{exact:false}).waitFor()
    await workflow.getByText('Zdroj počtů: místní aplikace', {exact:false}).waitFor()
    await page.unroute('**/api/v1/workflow/status',delayedStatus)
    let holdSummaries=false, releaseSummaries, musicRequests=0, playlistRequests=0
    const summariesHeld=new Promise(done=>{releaseSummaries=done})
    const musicSummary=async route=>{if(holdSummaries){musicRequests++;await summariesHeld};await route.fulfill({json:{active:[],waiting:holdSummaries?2:7}}).catch(()=>{})}
    const playlistSummary=async route=>{if(holdSummaries){playlistRequests++;await summariesHeld};await route.fulfill({json:holdSummaries?{total:0,current_found:true,entries:[]}:{total:1,current_found:true,entries:[{id:'00000000-0000-4000-8000-000000000001',title:'Starý testovací název',duration_seconds:10,approved:true,file_present:true,source_current:true,lyric_current:true}]}}).catch(()=>{})}
    await page.route('**/api/v1/music/jobs/active',musicSummary)
    await page.route('**/api/v1/playlist/preview?**',playlistSummary)
    await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
    await page.getByText('Čekající úlohy: 7',{exact:true}).waitFor()
    await page.getByText('Starý testovací název · 10 s',{exact:true}).waitFor()
    holdSummaries=true
    await page.evaluate(()=>{Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'))})
    await page.getByText('Starý testovací název · 10 s',{exact:true}).waitFor({state:'hidden'})
    await page.evaluate(()=>{Object.defineProperty(document,'hidden',{configurable:true,value:false});document.dispatchEvent(new Event('visibilitychange'))})
    await page.waitForFunction(()=>document.querySelector('.queue-empty')?.textContent?.includes('Načítání playlistu'))
    assert.equal(await page.getByText('Čekající úlohy: 7',{exact:true}).count(),0)
    assert.equal(await page.getByText('Starý testovací název · 10 s',{exact:true}).count(),0)
    for(let n=0;n<100&&(!musicRequests||!playlistRequests);n++)await page.waitForTimeout(20)
    assert(musicRequests>=1&&playlistRequests>=1)
    releaseSummaries()
    await page.getByText('Čekající úlohy: 2',{exact:true}).waitFor()
    await page.locator('.queue-empty').getByText('Playlist je prázdný.').waitFor()
    await page.unroute('**/api/v1/music/jobs/active',musicSummary)
    await page.unroute('**/api/v1/playlist/preview?**',playlistSummary)
    let raceCalls=0, releaseOld, sawOld
    const oldHeld=new Promise(done=>{releaseOld=done}), oldRequested=new Promise(done=>{sawOld=done})
    const outOfOrder=async route=>{
      raceCalls++
      if(raceCalls===1){sawOld();await oldHeld;return route.fulfill({json:{selected_articles:99,approved_lyrics:0,lyric_documents:0,track_records:0,playlist_entries:0}}).catch(()=>{})}
      return route.fulfill({json:{selected_articles:1,approved_lyrics:0,lyric_documents:0,track_records:0,playlist_entries:0}}).catch(()=>{})
    }
    await page.route('**/api/v1/workflow/status',outOfOrder)
    await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
    await oldRequested
    await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
    await workflow.getByText('Vybraných zpráv: 1',{exact:true}).waitFor()
    releaseOld()
    await page.waitForTimeout(500)
    assert.equal(await workflow.getByText('Vybraných zpráv: 99',{exact:true}).count(),0)
    assert.equal(await workflow.getByText('Vybraných zpráv: 1',{exact:true}).count(),1)
    await page.unroute('**/api/v1/workflow/status',outOfOrder)
    await page.evaluate(async () => {
      async function request(path, method='GET', body) {
        const result=await fetch(path,{method,headers:body ? {'Content-Type':'application/json'} : {},body:body ? JSON.stringify(body) : undefined})
        if (!result.ok) throw Error('Synthetic setup failed: '+path+' '+result.status)
        return result.json()
      }
      const feed=await request('/api/v1/feeds','POST',{title:'Fiktivní zdroj',url:'https://example.org/rss'})
      await request('/api/v1/feeds/'+feed.id+'/refresh','POST')
      const articles=await request('/api/v1/articles')
      await request('/api/v1/articles/'+articles[0].id+'/decision','POST',{decision:'selected'})
    })
    await workflow.getByText('Máte vybrané zprávy a zatím žádné uložené texty.',{exact:false}).waitFor({timeout:12000})
    assert.equal(await workflow.locator('.stage-first button').innerText(),'Spravovat texty')
    await page.getByText('K této zprávě zatím není uložený text.').waitFor()
    const news = page.locator('section.news-panel')
    await news.getByRole('button',{name:'Vytvořit text ke zprávě Fiktivni zprava'}).waitFor()
    let releaseArticles, sawArticles
    const articlesHeld = new Promise(done => { releaseArticles = done }), articleRequested = new Promise(done => { sawArticles = done })
    const delayedArticles = async route => { sawArticles(); await articlesHeld; await route.continue().catch(()=>{}) }
    await page.route('**/api/v1/articles?decision=selected**', delayedArticles)
    await page.evaluate(() => { Object.defineProperty(document,'hidden',{configurable:true,value:true}); document.dispatchEvent(new Event('visibilitychange')) })
    await news.getByRole('button',{name:'Vytvořit text ke zprávě Fiktivni zprava'}).waitFor({state:'hidden'})
    const article = (await (await page.request.get(url+'/api/v1/articles')).json())[0]
    assert.equal((await page.request.post(url+`/api/v1/articles/${article.id}/decision`,{data:{decision:'rejected'}})).status(), 200)
    await page.evaluate(() => { Object.defineProperty(document,'hidden',{configurable:true,value:false}); document.dispatchEvent(new Event('visibilitychange')) })
    await articleRequested
    assert.equal(await news.getByRole('button',{name:'Vytvořit text ke zprávě Fiktivni zprava'}).count(), 0)
    await news.getByText('Načítání zpráv…').waitFor()
    releaseArticles()
    await news.getByText('Žádná vybraná zpráva nemá potvrzené aktuální znění.').waitFor()
    await page.unroute('**/api/v1/articles?decision=selected**', delayedArticles)
    assert.equal((await page.request.post(url+`/api/v1/articles/${article.id}/decision`,{data:{decision:'selected'}})).status(), 200)
    await news.getByRole('button',{name:'Vytvořit text ke zprávě Fiktivni zprava'}).waitFor({timeout:12000})
    await page.evaluate(async () => {
      const articles=await (await fetch('/api/v1/articles')).json(), article=articles[0]
      const result=await fetch('/api/v1/lyrics',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:article.id,article_revision_id:article.current_revision_id,title:'Fiktivní text',body:'Fiktivní sloka'})})
      if (result.status!==201) throw Error('Cannot create synthetic lyric: '+result.status)
    })
    await page.reload()
    await page.route('**/api/v1/workflow/articles/*/lyrics',route=>route.fulfill({status:503}))
    await page.reload();await page.getByText('Stav souvisejících textů není dostupný.').waitFor()
    assert.equal(await page.getByRole('button',{name:'Zobrazit texty ke zprávě Fiktivni zprava'}).count(),0)
    await page.unroute('**/api/v1/workflow/articles/*/lyrics');await page.reload()
    await page.getByRole('button',{name:'Zobrazit texty ke zprávě Fiktivni zprava'}).click()
    await page.waitForFunction(()=>document.activeElement?.id==='lyrics-list')
    assert.equal(await page.title(), 'Texty a prompty — NewsRS')
    const lyrics=page.locator('#lyrics-list')
    await lyrics.getByText('Fiktivní text',{exact:false}).first().waitFor()
    assert.equal(await lyrics.getByRole('checkbox',{name:'Jen texty k předané zprávě'}).isChecked(),true)
    let leaveWarning=''
    const acceptLeave=async dialog=>{leaveWarning=dialog.message();await dialog.accept()}
    page.once('dialog',acceptLeave)
    await lyrics.getByRole('button',{name:'Zobrazit skladby k textu Fiktivní text'}).click()
    await page.waitForFunction(()=>document.activeElement?.id==='track-library',null,{timeout:10000})
    page.removeListener('dialog',acceptLeave)
    if(leaveWarning)assert.match(leaveWarning,/Máte .*?(prompt|text|zadání)/i)
    assert.equal(await page.title(), 'Generování a skladby — NewsRS')
    assert.equal(await page.locator('#track-library').getByRole('checkbox',{name:'Jen skladby z předaného textu'}).isChecked(),true)
    await page.getByRole('button',{name:'Přehled',exact:true}).first().click()
    let response = null
    await page.route('**/api/v1/workflow/status', route => response ? route.fulfill({json:response}) : route.fulfill({status:503}))
    const scenarios = [
      [{selected_articles:1,lyric_documents:0,approved_lyrics:0,track_records:0,playlist_entries:0}, 'Máte vybrané zprávy a zatím žádné uložené texty.', 'Spravovat texty'],
      [{selected_articles:0,lyric_documents:1,approved_lyrics:0,track_records:0,playlist_entries:0}, 'Zkontrolujte uložené texty a jejich zdroje.', 'Spravovat texty'],
      [{selected_articles:1,lyric_documents:1,approved_lyrics:1,track_records:0,playlist_entries:0}, 'U schválených textů zkontrolujte zdroje a dostupnost hudebního modelu.', 'Spravovat hudbu'],
      [{selected_articles:1,lyric_documents:1,approved_lyrics:1,track_records:1,playlist_entries:0}, 'Zkontrolujte uložené skladby a případně je schvalte před přidáním do playlistu.', 'Spravovat hudbu'],
      [{selected_articles:0,lyric_documents:0,approved_lyrics:0,track_records:1,playlist_entries:1}, 'Zkontrolujte položky playlistu a jejich zdroje před dalším použitím.', 'Spravovat playlist'],
    ]
    for (const [data, message, action] of scenarios) {
      response=data; await page.reload(); await workflow.getByText(message,{exact:false}).waitFor()
      assert.equal(await workflow.locator('.stage-first').count(),1)
      assert.equal(await workflow.locator('.stage-first button').innerText(),action)
      assert.equal(await workflow.locator('.stage-first button').getAttribute('aria-describedby'),'workflow-suggestion')
    }
    response=null;await page.reload();await workflow.getByText('Stav není dostupný').first().waitFor()
    assert.equal(await workflow.locator('.stage-first').count(),0)
    await page.unroute('**/api/v1/workflow/status');await page.reload()
    await workflow.getByText('Zkontrolujte uložené texty a jejich zdroje.',{exact:false}).waitFor()
    await page.setViewportSize({ width: 390, height: 844 })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    assert.equal(await workflow.getByRole('button', { name: 'Vybrat zprávy' }).isVisible(), true)
    await workflow.getByRole('button', { name: 'Vybrat zprávy' }).click()
    await page.getByRole('heading', { name: 'Zprávy', level: 1 }).waitFor()
    await page.waitForFunction(() => document.activeElement?.id === 'main')
    assert.equal(await page.title(), 'Zprávy — NewsRS')
    await page.keyboard.press('Tab')
    assert.equal(await page.getByRole('combobox',{name:'Přejít na část stránky'}).evaluate(element=>element===document.activeElement),true)
    await page.keyboard.press('Tab')
    assert.equal(await page.evaluate(() => document.activeElement?.id), 'feed-title')
    console.log(JSON.stringify({ ok: true, actual_empty_database: true, visibility_refresh_hides_old_workflow: true, visibility_refresh_generation_playlist: true, visibility_refresh_hides_old_selected_news:true, late_response_cannot_replace_new_status: true, empty_recommendation: true, actual_selected_synthetic_news:true, actual_related_lyric_navigation:true, related_lookup_failure_unknown:true, news_navigation: true,
      no_horizontal_overflow_390: true, page_navigation_focus_and_title:true, related_tracks_focused:true, simulated_workflow_scenarios: scenarios.length, no_recommendation_on_error:true, metrics_and_alerts_simulated_unavailable: true, packaged_backend_and_ui: !!process.env.NEWSRS_TEST_BACKEND_ROOT }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
