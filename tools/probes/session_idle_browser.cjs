// Only the disposable short-idle harness may run this browser scenario.
const {chromium}=require('playwright-core'), assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium')
 if(!process.argv.includes('--run-synthetic-auth')||i<0||!process.argv[i+1]?.startsWith('/'))throw Error('Explicit synthetic authorization required')
 const browser=await chromium.launch({headless:true,executablePath:process.argv[i+1],args:['--no-sandbox']})
 try{
  const page=await browser.newPage(), base='http://newsrs.localhost:18765'
  await page.addInitScript(()=>{const original=performance.now.bind(performance);Object.defineProperty(performance,'now',{value:()=>original()*30})})
  let activity=0
  await page.route('**/auth/activity',route=>{activity++;return route.continue()})
  await page.goto(base);await page.getByLabel('Heslo').fill('synteticke-heslo-2026-xyz');await page.getByRole('button',{name:'Přihlásit se'}).click()
  await page.getByRole('button',{name:'Nastavení'}).click()
  for(let n=0;n<50&&activity===0;n++)await new Promise(resolve=>setTimeout(resolve,50))
  assert.equal(activity,1)
  await page.evaluate(()=>{window.__polls=[];window.__idlePoll=setInterval(async()=>{const r=await fetch('/auth/status',{cache:'no-store'});window.__polls.push(r.status)},400)})
  await new Promise(resolve=>setTimeout(resolve,2300))
  await page.mouse.wheel(0,100)
  for(let n=0;n<50&&activity<2;n++)await new Promise(resolve=>setTimeout(resolve,50))
  assert.equal(activity,2)
  await new Promise(resolve=>setTimeout(resolve,2200))
  assert.equal((await page.request.get(base+'/auth/status')).status(),200)
  await page.waitForFunction(()=>window.__polls?.includes(401),null,{timeout:12000})
  const polls=await page.evaluate(()=>window.__polls);assert(polls.includes(200));assert(polls.includes(401));assert.equal(activity,2)
  await page.getByRole('button',{name:'Zprávy',exact:true}).first().click()
  await page.getByRole('heading',{name:'Přihlášení do NewsRS'}).waitFor({timeout:5000})
  assert.equal(activity,3)
  await page.unrouteAll({behavior:'wait'})
  console.log(JSON.stringify({ok:true,idle_seconds_test_only:4,background_polls_did_not_extend:true,wheel_extends_active_session:true,expired_redirected_on_interaction:true,accelerated_browser_clock:true}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
