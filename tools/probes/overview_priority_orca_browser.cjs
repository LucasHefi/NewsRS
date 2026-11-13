// Run only with a disposable fixture and an isolated Orca/X session.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const origin=process.argv[2]
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||process.env.NEWSRS_A11Y_ISOLATED!=='1')throw Error('Expected isolated fixture')
 const browser=await chromium.launch({headless:false,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--force-renderer-accessibility','--disable-gpu','--disable-background-networking','--mute-audio']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}})
  assert.equal((await page.request.post(origin+'/__test/start-queued')).status(),200)
  await page.goto(origin);await page.bringToFront();await page.waitForTimeout(3000)
  const priority=page.locator('section.overview-priority'),active=priority.locator('li').filter({hasText:'Fronta hlásí rozpracovanou úlohu'})
  const button=active.getByRole('button',{name:'Otevřít generování'});await button.waitFor();await button.focus();await page.waitForTimeout(3000)
  const original=await (await page.request.get(origin+'/api/v1/music/jobs/active')).json()
  const changed={...original,active:[{...original.active[0],status:'cancel_requested',title:'Změněná testovací úloha'},...original.active.slice(1)]}
  await page.route('**/api/v1/music/jobs/active',route=>route.fulfill({json:changed}))
  const response=page.waitForResponse(r=>r.url().endsWith('/api/v1/music/jobs/active'))
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));await response
  await priority.getByText('Načítání kontrol…').waitFor({state:'hidden'})
  await active.getByRole('status').filter({hasText:'Stav se změnil nebo jej nelze ověřit.'}).waitFor().catch(async error=>{throw Error(`${error.message}; focus=${await page.evaluate(()=>document.activeElement?.outerHTML)}; priority=${await priority.innerText()}`)})
  assert(await button.evaluate(el=>el===document.activeElement));assert(!(await active.innerText()).includes('Změněná testovací úloha'))
  await page.waitForTimeout(4000)
  await page.keyboard.press('Enter')
  assert.equal(await page.locator('#music-jobs').getByLabel('Stav úlohy').inputValue(),'running')
  await page.getByRole('button',{name:'Přehled',exact:true}).first().click();await priority.getByText('Změněná testovací úloha',{exact:false}).waitFor()
  const outage=route=>route.fulfill({status:503,json:{detail:'synthetic outage'}})
  await page.route('**/api/v1/alerts',outage);await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await priority.getByText('Nelze ověřit: upozornění',{exact:false}).waitFor()
  const retry=priority.getByRole('button',{name:'Obnovit kontroly'})
  await page.waitForFunction(el=>el.getAttribute('aria-disabled')==='false',await retry.elementHandle())
  await retry.focus();await page.waitForTimeout(2500)
  await page.unroute('**/api/v1/alerts',outage)
  let release
  const hold=async route=>{await new Promise(done=>{release=done});return route.continue().catch(()=>{})}
  await page.route('**/api/v1/alerts',hold);await page.keyboard.press('Enter')
  for(let i=0;i<100&&!release;i++)await page.waitForTimeout(20)
  assert(release);await page.waitForFunction(el=>el.getAttribute('aria-disabled')==='true',await retry.elementHandle())
  assert(await retry.evaluate(el=>el===document.activeElement));await page.waitForTimeout(3000)
  release();await page.unroute('**/api/v1/alerts',hold)
  await page.waitForFunction(el=>el.getAttribute('aria-disabled')==='false',await retry.elementHandle())
  assert(await retry.evaluate(el=>el===document.activeElement));await page.waitForTimeout(2500)
  console.log(JSON.stringify({ok:true,focus_retained:true,original_target:true,new_state_after_blur:true,retry_focus_retained:true,synthetic_alert_outage:true,viewport_width:390}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
