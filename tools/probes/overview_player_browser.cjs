#!/usr/bin/env node
// Exercise the real player using only a temporary silent synthetic playlist.
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs')
const {tmpdir}=require('node:os')
const {join,resolve}=require('node:path')
const assert=require('node:assert/strict')
function contrast(a,b){
 const luminance=text=>{const match=text.match(/^rgb\((\d+),\s*(\d+),\s*(\d+)\)$/);if(!match)throw Error('Unexpected button color')
  const values=match.slice(1).map(v=>{const n=Number(v)/255;return n<=.04045?n/12.92:((n+.055)/1.055)**2.4})
  return values[0]*.2126+values[1]*.7152+values[2]*.0722}
 const x=luminance(a),y=luminance(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)
}
async function main(){
 const arg=name=>{const i=process.argv.indexOf(name);return i<0?null:process.argv[i+1]}
 const chrome=arg('--chromium'),external=arg('--external-synthetic-origin'),target=arg('--expected-track-id'),screenshots=arg('--screenshots')
 if(!process.argv.includes('--run-disposable-browser')||!chrome?.startsWith('/'))throw Error('Explicit disposable browser and Chromium required')
 if(external&&(!/^http:\/\/127\.0\.0\.1:\d+$/.test(external)||!/^[a-f0-9-]{36}$/.test(target||'')))throw Error('Invalid synthetic fixture identity')
 if(screenshots&&!/^\/tmp\/newsrs-player-[a-z0-9-]+$/.test(screenshots))throw Error('Screenshot prefix must be a safe temporary path')
 const root=resolve(__dirname,'../..'),dir=external?null:mkdtempSync(join(tmpdir(),'newsrs-overview-player-'))
 const server=external?null:spawn(join(root,'.venv/bin/python'),[join(__dirname,'overview_player_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=external?{url:external,track_id:target}:await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('Server timeout')),60000)
   server.stdout.on('data',chunk=>{out+=chunk;let line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Server exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:1920,height:1080}}),origin=config.url
  const entries=(await(await page.request.get(origin+'/api/v1/playlist')).json()).entries
  assert.equal(entries.length,1);assert.equal(entries[0].artifact_id,config.track_id);assert.equal(entries[0].title,'Píseň')
  await page.route('**/api/v1/system/metrics',route=>route.fulfill({status:503,json:{detail:'synthetic'}}))
  await page.route('**/api/v1/alerts',route=>route.fulfill({status:200,json:{observed_at:'2026-11-04T08:00:00Z',gpu_observed_at:null,issues:[],thresholds:{revision:0,disk_warning_mib:1024,disk_critical_mib:256,gpu_warning_c:85,gpu_critical_c:95},checks:{feeds:'available',jobs:'available',disk:'available',obs:'not_monitored',gpu:'unknown'}}}))
  await page.goto(origin);const player=page.locator('section.player-panel').first(),summary=player.locator('summary')
  const workflow=page.locator('section').filter({has:page.getByRole('heading',{name:'Průběh tvorby'})})
  for(const label of ['Vybraných zpráv: 1','Schválených textů: 1','Záznamů skladeb: 1','Položek playlistu: 1','Stav OBS není známý'])await workflow.getByText(label,{exact:true}).waitFor()
  const failWorkflow=route=>route.fulfill({status:503,json:{detail:'synthetic failure'}})
  await page.route('**/api/v1/workflow/status',failWorkflow)
  await workflow.getByText('Stav není dostupný',{exact:true}).first().waitFor()
  assert.equal(await workflow.getByText('Stav není dostupný',{exact:true}).count(),4)
  assert.equal(await workflow.getByText('Stav OBS není známý',{exact:true}).count(),1)
  await page.unroute('**/api/v1/workflow/status',failWorkflow)
  await workflow.getByText('Vybraných zpráv: 1',{exact:true}).waitFor()
  await player.getByRole('button',{name:'Přehrát playlist'}).waitFor()
  await player.getByText('Píseň ·',{exact:false}).waitFor()
  assert.equal(await player.getByRole('checkbox',{name:'Opakovat playlist'}).isVisible(),false)
  await page.getByRole('button',{name:'Přehrát playlist'}).focus();await page.keyboard.press('Tab')
  assert.equal(await page.evaluate(()=>document.activeElement?.getAttribute('type')),'range')
  assert.match(await page.evaluate(()=>document.activeElement?.closest('label')?.innerText||''),/Hlasitost/)
  await page.keyboard.press('ArrowLeft');assert.equal(await player.getByRole('slider',{name:/Hlasitost/}).inputValue(),'99')
  await page.keyboard.press('Tab');assert.equal(await page.evaluate(()=>document.activeElement?.tagName),'SUMMARY')
  await page.keyboard.press('Enter');assert.equal(await summary.locator('..').evaluate(el=>el.open),true)
  const [saved]=await Promise.all([
   page.waitForResponse(response=>response.url().endsWith('/api/v1/playlist/rules')&&response.request().method()==='PUT'),
   player.getByRole('checkbox',{name:'Opakovat playlist'}).click(),
  ])
  assert.equal((await saved.json()).repeat,true)
  await player.locator('input[type="checkbox"]:checked').first().waitFor()
  await summary.click();assert.match(await summary.innerText(),/opakování/)
  const colors=await page.evaluate(()=>{let b=document.querySelector('.player-primary'),s=getComputedStyle(b);return {color:s.color,bg:s.backgroundColor}})
  assert(contrast(colors.color,colors.bg)>=4.5)
  if(screenshots)await page.screenshot({path:screenshots+'-1920.png',fullPage:true})
  await page.setViewportSize({width:390,height:844})
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
  assert.equal(await player.locator('.album-placeholder').isVisible(),false)
  const bounds=await player.locator('button,input,summary').evaluateAll(nodes=>nodes.filter(x=>x.getClientRects().length).every(x=>{const b=x.getBoundingClientRect();return b.left>=0&&b.right<=innerWidth}))
  assert.equal(bounds,true)
  if(screenshots)await page.screenshot({path:screenshots+'-390.png',fullPage:true})
  await page.getByRole('button',{name:'Zapnout světlý motiv'}).click()
  const light=await page.evaluate(()=>{let b=document.querySelector('.player-primary'),s=getComputedStyle(b);return {color:s.color,bg:s.backgroundColor}})
  assert(contrast(light.color,light.bg)>=4.5)
  if(screenshots)await page.screenshot({path:screenshots+'-light.png',fullPage:true})
  await page.setViewportSize({width:1280,height:900});await page.evaluate(()=>{document.documentElement.style.zoom='2'})
  const zoom=await player.locator('button,input,summary').evaluateAll(nodes=>nodes.filter(x=>x.getClientRects().length).every(x=>{let b=x.getBoundingClientRect();return b.left>=-1&&b.right<=innerWidth+1}))
  assert.equal(zoom,true);await page.evaluate(()=>{document.documentElement.style.zoom=''})
  await page.getByRole('button',{name:'Zapnout tmavý motiv'}).click()
  await page.setViewportSize({width:1920,height:1080})
  await player.getByRole('button',{name:'Přehrát playlist'}).click()
  await player.getByRole('button',{name:'Pozastavit'}).waitFor({timeout:15000})
  if(screenshots)await page.screenshot({path:screenshots+'-playing.png',fullPage:true})
  assert.equal(await player.getByRole('button',{name:'Předchozí skladba'}).isEnabled(),true)
  assert.equal(await player.getByRole('button',{name:'Další skladba'}).isEnabled(),true)
  for(const name of ['Další skladba','Předchozí skladba']) {
   const [head]=await Promise.all([
    page.waitForResponse(response=>response.url().includes('/api/v1/playlist/entries/')&&response.url().endsWith('/audio')&&response.request().method()==='HEAD'),
    player.getByRole('button',{name}).click(),
   ]);assert.equal(head.status(),200)
   await player.getByRole('button',{name:'Pozastavit'}).waitFor()
  }
  await player.getByRole('button',{name:'Pozastavit'}).click();await player.getByRole('button',{name:'Přehrát',exact:true}).waitFor()
  await player.getByRole('button',{name:'Přehrát',exact:true}).click();await player.getByRole('button',{name:'Pozastavit'}).waitFor()
  await player.getByRole('button',{name:'Zastavit',exact:true}).click();await player.getByRole('button',{name:'Přehrát playlist'}).waitFor()
  await page.getByRole('button',{name:'Playlist',exact:true}).first().click()
  const solo=page.locator('section.solo-player');await solo.getByRole('button',{name:'Přehrát playlist'}).waitFor()
  assert.match(await solo.locator('summary').innerText(),/opakování/)
  await solo.locator('summary').click();assert.equal(await solo.getByRole('checkbox',{name:'Opakovat playlist'}).isChecked(),true)
  const fail=route=>route.fulfill({status:503,json:{detail:'synthetic failure'}})
  await page.route('**/api/v1/playlist/rules',fail)
  await solo.getByRole('button',{name:'Načíst pravidla znovu'}).click();await solo.getByRole('alert').waitFor()
  await solo.locator('summary').click();assert.equal(await solo.getByRole('alert').isVisible(),true)
  await page.unroute('**/api/v1/playlist/rules',fail)
  console.log(JSON.stringify({ok:true,real_api_and_silent_audio:true,workflow_counts_and_failure_recovery:true,hardware_metrics_simulated:true,keyboard_and_rules_persisted:true,play_pause_resume_stop:true,next_previous_tested:true,icon_controls_named:true,small_screen_no_overflow:true,css_zoom_200_controls_fit:true,dark_colors:colors,light_colors:light,failed_rules_visible_when_collapsed:true,packaged_flatpak:!!external,packaged_backend_and_ui:!!process.env.NEWSRS_TEST_BACKEND_ROOT}))
 }finally{if(browser)await browser.close();if(server){server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)})}if(dir)rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
