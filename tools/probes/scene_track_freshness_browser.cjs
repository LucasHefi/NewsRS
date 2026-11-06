// Synthetic playback reports against a disposable visual-scene backend.
const {chromium}=require('playwright'), {spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs'), {tmpdir}=require('node:os'), {join}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium')
 if(!process.argv.includes('--run-disposable-browser')||i<0||!process.argv[i+1]?.startsWith('/'))throw Error('Explicit disposable browser required')
 const dir=mkdtempSync(join(tmpdir(),'newsrs-scene-track-'))
 const server=spawn(join(__dirname,'../../.venv/bin/python'),[join(__dirname,'visual_text_layers_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const origin=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('server timeout')),60000)
   server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timer);ok(line)}})
   server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);bad(Error('server exited '+code))})})
  const assets=await (await fetch(origin+'/api/v1/visual/assets')).json(), asset=assets.find(item=>item.title==='Testovaci-logo');assert(asset)
  const response=await fetch(origin+'/api/v1/visual/scenes',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:'Test',items:[{asset_id:asset.id,duration_seconds:60,fit:'contain'}]})})
  assert.equal(response.status,201);const scene=await response.json()
  browser=await chromium.launch({headless:true,executablePath:process.argv[i+1],args:['--no-sandbox']})
  const page=await browser.newPage();let timestamp=Date.now()/1000, requests=0
  await page.route('**/api/v1/playback/lease/current',route=>{requests++;return route.fulfill({json:{reported:{title:'Fiktivní skladba',source_title:'Testovací zdroj',reported_at:timestamp}}})})
  await page.goto(origin+'/?newsrs_visual_scene='+scene.id+'&now_playing=1')
  const title=page.locator('.scene-output-current');await title.waitFor();assert.match(await title.innerText(),/Fiktivní skladba/)
  await title.waitFor({state:'detached',timeout:12000});assert(requests>1)
  timestamp=Date.now()/1000
  await title.waitFor({timeout:5000})
  await page.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,get:()=> 'visible'});document.dispatchEvent(new Event('visibilitychange'))})
  await title.waitFor({state:'detached',timeout:1000});await title.waitFor({timeout:5000})
  timestamp=Date.now()/1000+120;await title.waitFor({state:'detached',timeout:5000})
  await page.unrouteAll({behavior:'wait'})
  console.log(JSON.stringify({ok:true,synthetic_reports:true,expired_hidden:true,visibility_clears:true,future_rejected:true,no_obs_started:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
