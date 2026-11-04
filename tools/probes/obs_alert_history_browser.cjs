// Disposable backend and simulated OBS observations; never connects to OBS.
const { chromium }=require('playwright'), { spawn }=require('node:child_process')
const { mkdtempSync,rmSync }=require('node:fs'), { tmpdir }=require('node:os'), { join,resolve }=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const index=process.argv.indexOf('--chromium'); if(!process.argv.includes('--run-disposable-browser')||index<0||!process.argv[index+1]?.startsWith('/'))throw Error('Explicit disposable browser required')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-obs-alert-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'alert_history_browser_server.py'),'--disposable-test-data',dir],{env:{...process.env,NEWSRS_TEST_OBS_ALERTS:'1'}});let browser
 try{
  const origin=await new Promise((ok,bad)=>{let b='';const timer=setTimeout(()=>bad(Error('server timeout')),30000);server.stdout.on('data',x=>{b+=x;const line=b.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timer);ok(line)}});server.on('exit',c=>bad(Error('server exited '+c)));server.stderr.on('data',x=>process.stderr.write(x))})
  browser=await chromium.launch({headless:true,executablePath:process.argv[index+1],args:['--no-sandbox']});const page=await browser.newPage()
  await page.addInitScript(() => { window.__newsrsNotices=[]; class FakeNotification { static permission='granted'; static async requestPermission(){return 'granted'}; constructor(_title,options){window.__newsrsNotices.push(options.body)} }; Object.defineProperty(window,'Notification',{value:FakeNotification}) })
  const unavailablePage=await browser.newPage();await unavailablePage.route('**/api/v1/obs-alert-history?*',route=>route.fulfill({status:503,body:'unavailable'}));await unavailablePage.goto(origin)
  await unavailablePage.getByRole('button',{name:/stav sledování OBS na pozadí není známý/}).waitFor();await unavailablePage.close()
  const stalePage=await browser.newPage();await stalePage.route('**/api/v1/obs-alert-history?*',route=>route.fulfill({json:{enabled:true,revision:1,state:'starting',broker_configured:true,last_attempt_at:null,last_success_at:null,next_before:null,events:[{id:1,state:'starting',observed_at:'2020-01-01T00:00:00Z'}]}}));await stalePage.goto(origin)
  await stalePage.getByRole('button',{name:/upozornění: sledování OBS/}).waitFor();await stalePage.close()
  await page.goto(origin)
  await page.getByRole('button',{name:/^Upozornění:/}).click();const panel=page.getByRole('region',{name:'Centrum upozornění'})
  await panel.getByText('Historie sledování OBS',{exact:true}).click();await panel.getByRole('button',{name:'Zapnout sledování OBS'}).click()
  async function wait(state){for(let i=0;i<150;i++){const v=await(await page.request.get(origin+'/api/v1/obs-alert-history')).json();if(v.state===state)return v;await new Promise(r=>setTimeout(r,100))}throw Error('Missing state '+state)}
  await wait('active');await page.reload();await page.getByRole('button',{name:/^Upozornění:/}).click();await panel.getByText('Historie sledování OBS',{exact:true}).click();await panel.getByText('OBS hlásí aktivní výstup',{exact:false}).first().waitFor()
  await panel.getByRole('button',{name:'Zapnout systémová upozornění'}).click()
  await page.request.post(origin+'/test-only/obs/fail');await wait('unavailable')
  await page.getByRole('button',{name:/upozornění: sledování OBS/}).waitFor({timeout:30000})
  await panel.getByText('Sledování OBS na pozadí se přerušilo; stav vysílání není známý.').waitFor()
  await page.waitForFunction(()=>window.__newsrsNotices.some(text=>text.includes('sledování OBS')))
  await page.reload();await page.getByRole('button',{name:/^Upozornění:/}).click();await panel.getByText('Historie sledování OBS',{exact:true}).click();await panel.getByText('Stav OBS není dostupný',{exact:false}).first().waitFor()
  const deny=async route=>route.request().method()==='PUT'?route.fulfill({status:503,body:'unavailable'}):route.continue()
  await page.route('**/api/v1/obs-alert-history/settings',deny)
  const refreshed=page.waitForResponse(r=>r.url().includes('/api/v1/obs-alert-history?')&&r.status()===200)
  await panel.getByRole('button',{name:'Vypnout sledování OBS'}).click();await refreshed
  await panel.getByRole('alert').filter({hasText:'Změnu se nepodařilo potvrdit'}).waitFor()
  await page.unroute('**/api/v1/obs-alert-history/settings',deny)
  await panel.getByRole('button',{name:'Vypnout sledování OBS'}).click();assert.equal((await wait('disabled')).enabled,false)
  await page.getByRole('button',{name:/upozornění: sledování OBS/}).waitFor({state:'detached',timeout:30000})
  console.log(JSON.stringify({ok:true,synthetic_obs:true,actual_backend:true,enable_failure_disable:true,persisted_after_reload:true,failed_change_remains_visible:true,background_alert_in_bell:true,notification_api_simulated:true,unknown_when_initial_read_fails:true,stale_first_check_warning:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(r=>{if(server.exitCode!==null)return r();server.once('exit',r);setTimeout(r,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
