#!/usr/bin/env node
// Private synthetic application and OBS, no actual broadcasting.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium');if(!process.argv.includes('--run-disposable-browser')||i<0||!process.argv[i+1]?.startsWith('/'))throw Error('Explicit browser required')
 const dir=mkdtempSync(join(tmpdir(),'newsrs-obs-canvas-')),server=spawn(join(__dirname,'../../.venv/bin/python'),[join(__dirname,'obs_canvas_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('server timeout')),30000);server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>bad(Error('server exited '+code)))})
  browser=await chromium.launch({headless:true,executablePath:process.argv[i+1],args:['--no-sandbox']});const page=await browser.newPage()
  await page.goto(config.origin);await page.getByRole('button',{name:'Stream',exact:true}).click()
  const scenes=page.locator('section').filter({has:page.getByRole('heading',{name:'Obrázky, videa a návrhy scén'})})
  await scenes.getByRole('button',{name:'Načíst scénu'}).first().click()
  const control=scenes.locator('div.feed-form').filter({has:page.getByRole('heading',{name:'Ovládání vytvořené OBS scény'})})
  await control.getByLabel('Název vytvořené scény v OBS').fill(config.scene)
  await control.getByLabel('Název jejího zvukového zdroje').fill(config.audio)
  await control.getByLabel('Port zvukového mostu').fill('19321')
  await control.getByLabel('Port OBS pro ovládání scény').fill(String(config.port))
  await control.getByLabel('Heslo OBS pro ovládání scény').fill('test-password')
  await control.getByRole('button',{name:'Zkontrolovat scénu v OBS'}).click()
  await control.getByText('Pozor: rozměry zdroje a plátna se liší.',{exact:false}).waitFor()
  assert.match(await control.innerText(),/Zdroj 640 × 480, plátno 640 × 360/)
  assert.equal((await (await page.request.get(config.origin+'/__test/scene-changes')).json()).count,0)
  console.log(JSON.stringify({ok:true,synthetic_obs:true,mismatch_visible:true,scene_not_switched:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(r=>{if(server.exitCode!==null)return r();server.once('exit',r);setTimeout(r,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
