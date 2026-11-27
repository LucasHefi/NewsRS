#!/usr/bin/env node
// Real local API and browser with a disposable silent playlist.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path'),assert=require('node:assert/strict')
const {randomUUID}=require('node:crypto')
async function main(){
 const index=process.argv.indexOf('--chromium'),chrome=process.argv[index+1]
 if(!process.argv.includes('--run-disposable-browser')||index<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser and absolute Chromium path')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-remaining-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'playlist_remaining_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Fixture timed out')),60000)
   server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Fixture exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}})
  let list=await(await page.request.get(config.url+'/api/v1/playlist')).json();const target=list.entries[0]
  let response=await page.request.post(config.url+`/api/v1/playlist/entries/${target.id}/remove`,{data:{expected_revision:list.revision}})
  assert.equal(response.status(),200);list=await response.json()
  await page.goto(config.url);await page.getByRole('button',{name:'Playlist',exact:true}).first().click()
  await page.getByText('Jak funguje místní playlist',{exact:true}).click()
  await page.getByText('NewsRS nezná stav ani polohu externího přehrávače.',{exact:false}).waitFor()
  await page.getByText('Funkce zatím nebyla ověřena ve Flatpaku ani při vysílání.',{exact:false}).waitFor()
  const order=page.locator('section').filter({has:page.getByRole('heading',{name:'Pořadí skladeb'})}),select=order.getByLabel('Přidat schválenou skladbu')
  await page.waitForFunction(id=>[...document.querySelector('#playlist-track').options].some(x=>x.value===id),target.artifact_id)
  await select.focus();await page.keyboard.press('ArrowDown');await page.keyboard.press('Enter');assert.equal(await select.inputValue(),target.artifact_id)
  const submit=order.getByRole('button',{name:'Přidat do playlistu'});assert(await submit.isEnabled())
  response=await page.request.put(config.url+'/api/v1/playlist/order',{data:{entry_ids:list.entries.map(x=>x.id).reverse(),expected_revision:list.revision}});assert.equal(response.status(),200)
  await submit.focus();await page.keyboard.press('Enter')
  await order.getByText('Obnovte playlist a ověřte stav před dalším pokusem.',{exact:false}).waitFor()
  await page.waitForFunction(()=>document.activeElement?.matches('[data-playlist-refresh]'))
  let observed=await(await page.request.get(config.url+'/api/v1/playlist')).json();assert.equal(observed.entries.filter(x=>x.artifact_id===target.artifact_id).length,0)
  await page.keyboard.press('Enter');await page.waitForFunction(id=>{
    const select=document.querySelector('#playlist-track')
    return select && !select.disabled && [...select.options].some(x=>x.value===id)
  },target.artifact_id)
  await select.focus();await page.keyboard.press('ArrowDown');await page.keyboard.press('Enter');assert.equal(await select.inputValue(),target.artifact_id)
  await submit.focus();await page.keyboard.press('Enter');await order.getByText('Skladba byla přidána.').waitFor()
  await page.waitForFunction(()=>document.activeElement?.id==='playlist-track')
  observed=await(await page.request.get(config.url+'/api/v1/playlist')).json();assert.equal(observed.entries.filter(x=>x.artifact_id===target.artifact_id).length,1)
  assert.equal(await select.inputValue(),'')
  const added=observed.entries.find(x=>x.artifact_id===target.artifact_id)
  response=await page.request.post(config.url+`/api/v1/playlist/entries/${added.id}/remove`,{data:{expected_revision:observed.revision}});assert.equal(response.status(),200)
  await order.getByRole('button',{name:'Obnovit',exact:true}).click()
  await page.waitForFunction(id=>[...document.querySelector('#playlist-track').options].some(x=>x.value===id),target.artifact_id)
  await select.focus();await page.keyboard.press('ArrowDown');await page.keyboard.press('Enter')
  // The write succeeds, but the subsequent library reload fails.
  await page.route('**/api/v1/tracks?**',route=>route.fulfill({status:503,json:{detail:'synthetic outage'}}))
  await submit.focus();await page.keyboard.press('Enter')
  await order.getByText('Nabídku skladeb se nepodařilo ověřit.',{exact:false}).waitFor()
  await page.waitForFunction(()=>document.activeElement?.id==='playlist-search')
  observed=await(await page.request.get(config.url+'/api/v1/playlist')).json();assert.equal(observed.entries.filter(x=>x.artifact_id===target.artifact_id).length,1)
  await page.unroute('**/api/v1/tracks?**')
  const source=(await(await page.request.get(config.url+'/api/v1/tracks?limit=10')).json())[0]
  const tracks=Array.from({length:101},(_,i)=>({...source,id:randomUUID(),title:`Testovací nabídka ${i+1}`,status:'approved',file_present:true,source_current:true,lyric_current:true}))
  let failPage=false
  await page.route('**/api/v1/tracks?**',route=>{
    const offset=Number(new URL(route.request().url()).searchParams.get('offset'))
    return failPage&&offset===100?route.fulfill({status:503,json:{detail:'synthetic outage'}}):route.fulfill({status:200,json:tracks.slice(offset,offset+101)})
  })
  await order.getByRole('button',{name:'Obnovit',exact:true}).click()
  const older=order.getByRole('button',{name:'Starší skladby'}),newer=order.getByRole('button',{name:'Novější skladby'})
  await older.waitFor({state:'visible'});await page.waitForFunction(()=>!document.querySelector('#playlist-track').disabled&&document.querySelector('#playlist-track').options.length===101)
  await older.focus();await page.keyboard.press('Enter');await order.getByText('Strana 2',{exact:true}).waitFor()
  await page.waitForFunction(()=>document.activeElement?.textContent==='Novější skladby')
  await page.keyboard.press('Enter');await order.getByText('Strana 1',{exact:true}).waitFor()
  await page.waitForFunction(()=>document.activeElement?.textContent==='Starší skladby')
  failPage=true;await page.keyboard.press('Enter')
  await order.getByText('Nabídku skladeb se nepodařilo ověřit.',{exact:false}).waitFor()
  await page.waitForFunction(()=>document.activeElement?.id==='playlist-search')
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth))
  console.log(JSON.stringify({ok:true,real_local_api:true,synthetic_silent_data:true,keyboard_selection:true,stale_revision_rejected:true,conflict_focus_refresh:true,successful_add_focus_selection:true,library_outage_focus_search:true,synthetic_pagination_focus:true,pagination_outage_focus_search:true,no_duplicate:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
