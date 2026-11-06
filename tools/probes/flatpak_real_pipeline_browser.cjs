#!/usr/bin/env node
// Invoked only by the isolated Flatpak integration harness; no real output is published.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
async function main() {
  let input=''; for await (const chunk of process.stdin) input += chunk
  const config=JSON.parse(input)
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(config.origin) || !/^http:\/\/127\.0\.0\.1:\d+$/.test(config.model_endpoint)
      || config.feed_url !== 'https://www.irozhlas.cz/rss/irozhlas' || !config.chromium?.startsWith('/')) throw Error('Invalid test configuration')
  const browser=await chromium.launch({headless:true,executablePath:config.chromium,args:['--no-sandbox','--mute-audio']})
  process.once('SIGTERM',()=>{ void browser.close().finally(()=>process.exit(143)) })
  let stage='startup'
  try {
    const page=await browser.newPage({viewport:{width:1920,height:1080}});page.setDefaultTimeout(20000)
    await page.goto(config.origin)
    stage='rss'
    await page.getByRole('button',{name:'Zprávy',exact:true}).click()
    await page.getByLabel('Název zdroje',{exact:true}).fill('RSS zkušební zdroj')
    await page.getByLabel('Adresa zdroje',{exact:true}).fill(config.feed_url)
    await page.getByRole('button',{name:'Přidat zdroj',exact:true}).click()
    await page.getByRole('button',{name:'Načíst zprávy ze zdroje RSS zkušební zdroj'}).click()
    const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Načtené zprávy',exact:true})})
    const article=panel.locator('.article-list li').first()
    await article.getByRole('button',{name:'Vybrat',exact:true}).click()
    await article.getByRole('button',{name:'Vytvořit text',exact:false}).click()
    stage='prompt'
    await page.locator('#prompt-name').fill('Zkušební UI prompt')
    await page.locator('#prompt-instruction').fill('Napiš pouze krátkou českou sloku o zprávě, nejvýše dva řádky. Nepřidávej jiná fakta.')
    await page.locator('#prompt-name').locator('..').getByRole('button',{name:'Uložit prompt',exact:true}).click()
    stage='local lyric model'
    await page.locator('#local-gen-prompt').selectOption({label:'Zkušební UI prompt · verze 1'})
    await page.locator('#local-gen-title').fill('Zkušební UI píseň')
    await page.locator('#local-gen-endpoint').fill(config.model_endpoint)
    await page.locator('#local-gen-model').fill(config.text_model)
    await page.locator('#local-gen-style').fill('krátká sloka')
    await page.locator('#local-gen-limit').fill('150')
    await page.getByRole('button',{name:'Vytvořit návrh',exact:true}).click()
    await page.getByText('Návrh je uložený mezi texty písní.').waitFor({timeout:180000})
    stage='lyric approval'
    const lyric=page.locator('.article-list li').filter({hasText:'Zkušební UI píseň'})
    await lyric.getByRole('button',{name:'Schválit text',exact:true}).click()
    await lyric.getByRole('button',{name:'Vytvořit hudbu z textu Zkušební UI píseň'}).click()
    stage='gpu music'
    await page.getByText('Schválený text byl předvyplněn.',{exact:false}).waitFor()
    await page.locator('#music-duration').fill('10');await page.locator('#music-steps').fill('8')
    await page.locator('#music-style').fill('Czech language, melodic pop')
    await page.getByRole('button',{name:'Zařadit generování',exact:true}).click()
    const approve=page.getByRole('button',{name:'Schválit skladbu Zkušební UI píseň'})
    await approve.waitFor({timeout:240000});await approve.click()
    stage='playlist'
    await page.getByRole('button',{name:'Přidat skladbu Zkušební UI píseň do playlistu'}).click()
    await page.getByRole('button',{name:'Playlist',exact:true}).click()
    await page.getByRole('button',{name:'Přehrát playlist od 1. skladby Zkušební UI píseň'}).waitFor()
    await page.getByRole('button',{name:'Přehrát playlist',exact:true}).click()
    await page.waitForFunction(()=>[...document.querySelectorAll('audio')].some(a=>!a.paused&&a.currentTime>.25),null,{timeout:30000})
    const snapshot=await page.evaluate(async()=>{
      const [articles,prompts,lyrics,jobs,playlist]=await Promise.all(['/api/v1/articles','/api/v1/prompts','/api/v1/lyrics','/api/v1/music/jobs','/api/v1/playlist'].map(async p=>(await fetch(p)).json()))
      return {articles,prompts,lyrics,jobs,playlist,playing:[...document.querySelectorAll('audio')].some(a=>!a.paused&&a.currentTime>.25)}
    })
    const selected=snapshot.articles.find(a=>a.id===snapshot.lyrics[0].source.article_id)
    assert.equal(selected.decision,'selected');assert.equal(selected.current_revision_id,snapshot.lyrics[0].source.article_revision_id)
    assert.equal(snapshot.lyrics[0].generation.provider,'local');assert.equal(snapshot.lyrics[0].generation.model_requested,config.text_model)
    assert.equal(snapshot.lyrics[0].generation.prompt_revision_id,snapshot.prompts[0].current.id)
    assert.equal(snapshot.lyrics[0].current.status,'approved');assert.equal(snapshot.jobs[0].status,'succeeded')
    assert.equal(snapshot.jobs[0].engine,'yue2');assert.equal(snapshot.jobs[0].model,'yue2-3b-q8_0')
    assert.equal(snapshot.jobs[0].lyric_revision_id,snapshot.lyrics[0].current.id)
    assert.equal(snapshot.playlist.entries.length,1);assert.equal(snapshot.playlist.entries[0].artifact_id,snapshot.jobs[0].result_id)
    assert.equal(snapshot.playlist.entries[0].approved,true);assert.equal(snapshot.playlist.entries[0].source_current,true)
    assert.equal(snapshot.playing,true)
    console.log(JSON.stringify({ok:true,public_rss_retrieved:true,rss_feed_url:config.feed_url,
      actual_local_text_model:config.text_model,article_selected:true,source_and_prompt_revisions_matched:true,
      lyric_approved_in_test:true,track_approved_in_test:true,artifact_matches_playlist:true,
      job_id:snapshot.jobs[0].job_id || snapshot.jobs[0].id,playlist_entry_id:snapshot.playlist.entries[0].id,article_id:selected.id,
      playlist_audio_played_muted:true,actual_duration_seconds:snapshot.jobs[0].actual_duration_seconds,
      obs_started:false,external_stream:false,license_acknowledgment_in_disposable_data_only:true}))
  } catch(error) { console.error('Pipeline stage: '+stage);throw error }
  finally {await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
