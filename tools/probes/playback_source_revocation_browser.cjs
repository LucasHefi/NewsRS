#!/usr/bin/env node
// Disposable browser and muted synthetic audio; no OBS or real media.
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs')
const {tmpdir}=require('node:os')
const {join,resolve}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Disposable browser and absolute Chromium required')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-overview-player-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'overview_player_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,fail)=>{let output='';const timer=setTimeout(()=>fail(Error('Fixture timeout')),60000)
   server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);fail(Error('Fixture exit '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage();await page.goto(config.url)
  const player=page.locator('section.player-panel')
  await player.locator('summary').click()
  await page.waitForFunction(()=>{const label=[...document.querySelectorAll('label')].find(item=>item.textContent.includes('Opakovat playlist'));return label && !label.querySelector('input').disabled})
  let audioHeads=0
  const watchAudio=route=>{ if(route.request().method()==='HEAD')audioHeads++; return route.continue() }
  await page.route('**/api/v1/playlist/entries/*/audio',watchAudio)
  const invalid=async route=>{const response=await route.fetch();const data=await response.json();data.entries[0].approved='true';await route.fulfill({json:data})}
  await page.route('**/api/v1/playlist',invalid)
  const released=page.waitForResponse(response=>response.url().endsWith('/api/v1/playback/lease/release')&&response.status()===200)
  await player.getByRole('button',{name:'Přehrát playlist'}).click()
  await player.getByText('Odpověď playlistu není platná.',{exact:false}).waitFor()
  await released
  assert.equal(audioHeads,0)
  assert.equal(await page.locator('audio').evaluate(audio=>audio.paused),true)
  await page.unroute('**/api/v1/playlist',invalid)
  await player.getByRole('button',{name:'Přehrát playlist'}).click()
  try { await player.getByRole('button',{name:'Pozastavit'}).waitFor({timeout:15000}) } catch (error) { console.error('Stav přehrávače:', await player.innerText()); throw error }
  await page.waitForFunction(()=>{const audio=document.querySelector('audio');return audio&&!audio.paused&&audio.currentTime>0},{timeout:10000})
  await page.route('**/api/v1/playlist',invalid)
  const releaseAfterNext=page.waitForResponse(response=>response.url().endsWith('/api/v1/playback/lease/release')&&response.status()===200)
  await player.getByRole('button',{name:'Další skladba'}).click()
  await player.getByText('Odpověď playlistu není platná.',{exact:false}).waitFor()
  await releaseAfterNext
  assert.equal(await page.locator('audio').evaluate(audio=>audio.paused),true)
  await page.unroute('**/api/v1/playlist',invalid)
  const playingReport=page.waitForResponse(response=>response.url().endsWith('/api/v1/playback/lease/heartbeat')&&JSON.parse(response.request().postData()||'{}').entry_id!==null)
  await player.getByRole('button',{name:'Přehrát playlist'}).click()
  await player.getByRole('button',{name:'Pozastavit'}).waitFor()
  await playingReport
  const articles=await (await page.request.get(config.url+'/api/v1/articles')).json();assert.equal(articles.length,1)
  assert.equal((await page.request.post(config.url+`/api/v1/articles/${articles[0].id}/decision`,{data:{decision:'rejected'}})).status(),200)
  const check=page.waitForResponse(response=>response.url().endsWith('/api/v1/playback/lease/heartbeat')&&response.status()===409,{timeout:4000})
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await check
  await player.getByText('Skladba, její text nebo zdroj již nejsou schválené či dostupné',{exact:false}).waitFor({timeout:15000})
  await player.getByRole('button',{name:'Přehrát playlist'}).waitFor()
  assert.equal(await page.locator('audio').evaluate(audio=>audio.paused),true)
  const list=await (await page.request.get(config.url+'/api/v1/playlist')).json();assert.equal(list.entries[0].source_current,false)
  assert.equal((await page.request.get(config.url+`/api/v1/playlist/entries/${list.entries[0].id}/audio`)).status(),409)
  console.log(JSON.stringify({ok:true,actual_browser_and_backend:true,synthetic_muted_audio:true,invalid_playlist_refused_at_start_and_next:true,lease_released_and_recovered:true,source_revoked_during_playback:true,visible_event_rechecked_lease:true,playback_stopped_and_explained:true,new_audio_request_denied:true,no_obs_or_stream:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
