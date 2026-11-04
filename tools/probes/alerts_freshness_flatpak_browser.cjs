#!/usr/bin/env node
// Read-only browser test for an explicitly provided disposable Flatpak instance.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const arg=name=>{const i=process.argv.indexOf(name);return i<0?null:process.argv[i+1]},url=arg('--url'),chrome=arg('--chromium')
 if(!process.argv.includes('--run-disposable-browser')||!/^http:\/\/127\.0\.0\.1:\d+$/.test(url)||!chrome?.startsWith('/'))throw Error('Disposable Flatpak and browser required')
 const browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox']})
 try{
  const page=await browser.newPage();await page.goto(url)
  await page.getByRole('button',{name:/^Upozornění:/}).click()
  const panel=page.getByRole('region',{name:'Centrum upozornění'})
  const response=await page.request.get(url+'/api/v1/alerts');assert.equal(response.status(),200)
  const alerts=await response.json(),stale={...alerts,observed_at:'2000-01-01T00:00:00Z'}
  const route=handler=>handler.fulfill({status:200,json:stale})
  await page.route('**/api/v1/alerts',route);await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await panel.getByText('Poslední kontrola zastarala nebo má neplatný čas. Aktuální stav není známý.').waitFor()
  assert.equal(await panel.getByText('Ve sledovaných oblastech nejsou aktuální upozornění.').count(),0)
  await page.unroute('**/api/v1/alerts',route);await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await panel.getByText('Poslední kontrola zastarala nebo má neplatný čas. Aktuální stav není známý.').waitFor({state:'hidden'})
  await panel.getByRole('button',{name:'Zavřít',exact:true}).click()
  await page.route('**/api/v1/obs/check',r=>r.fulfill({status:200,json:{port:4455,obs_version:'test',websocket_version:'test',active:true,reconnecting:false,duration_ms:1000,output_bytes:0,skipped_frames:0,total_frames:0,current_scene:null,scenes:[],scenes_truncated:false,width:640,height:360,fps_numerator:30,fps_denominator:1,checked_at:'2000-01-01T00:00:00Z',render_stats:null}}))
  await page.getByRole('button',{name:'Stream',exact:true}).click()
  const obs=page.locator('section.panel').filter({has:page.getByRole('heading',{name:'Stav OBS',exact:true})})
  await obs.getByLabel('Heslo WebSocketu OBS').fill('syntetické-heslo')
  await obs.getByRole('button',{name:'Zjistit stav jednorázově'}).click()
  await obs.getByRole('heading',{name:'Údaje z poslední kontroly'}).waitFor()
  await page.getByRole('button',{name:/^Upozornění:/}).click()
  await panel.getByText('Poslední kontrola OBS není aktuální nebo nesouhlasí systémový čas; současný stav vysílání není známý.',{exact:false}).waitFor()
  console.log(JSON.stringify({ok:true,packaged_flatpak:true,stale_snapshot_unknown:true,stale_direct_obs_unknown:true,focus_refresh_recovers:true}))
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
