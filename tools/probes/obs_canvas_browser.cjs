#!/usr/bin/env node
// Private synthetic application and OBS, no actual broadcasting.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium');if(!process.argv.includes('--run-disposable-browser')||i<0||!process.argv[i+1]?.startsWith('/'))throw Error('Explicit browser required')
 const external=process.argv.includes('--flatpak-fixture'),arg=name=>{const i=process.argv.indexOf(name);return i<0?null:process.argv[i+1]}
 const dir=external?null:mkdtempSync(join(tmpdir(),'newsrs-obs-canvas-')),server=external?null:spawn(join(__dirname,'../../.venv/bin/python'),[join(__dirname,'obs_canvas_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=external?{origin:arg('--url'),testOrigin:arg('--test-url'),port:arg('--obs-port'),scene:arg('--scene'),audio:arg('--audio')}:await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('server timeout')),30000);server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>bad(Error('server exited '+code)))})
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(config.origin)||!/^NewsRS scéna [a-f0-9]{32}$/.test(config.scene)||config.audio!==config.scene.replace('scéna','zvuk')||!/^\d{1,5}$/.test(String(config.port)))throw Error('Invalid synthetic fixture')
  if(external&&!/^http:\/\/127\.0\.0\.1:\d+$/.test(config.testOrigin))throw Error('Invalid synthetic server')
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
  assert.equal((await (await page.request.get((config.testOrigin||config.origin)+'/__test/scene-changes')).json()).count,0)
  await control.getByLabel('Přizpůsobit rozměry obrazového zdroje plátnu').check()
  await control.getByRole('button',{name:'Zkontrolovat scénu v OBS'}).click()
  await control.getByText('Stejný zdroj může být použit i v jiných scénách',{exact:false}).waitFor()
  await control.getByLabel('Potvrzuji tuto změnu v OBS.').check()
  await control.getByRole('button',{name:'Přizpůsobit rozměry',exact:true}).click()
  await control.getByText('OBS potvrdilo změnu a následná kontrola odpovídá.',{exact:false}).waitFor()
  assert.deepEqual(await (await page.request.get((config.testOrigin||config.origin)+'/__test/scene-changes')).json(),{count:0,resizes:1,size:[640,360]})
  console.log(JSON.stringify({ok:true,synthetic_obs:true,mismatch_visible:true,explicit_resize_confirmed:true,scene_not_switched:true,packaged_flatpak:external}))
 }finally{if(browser)await browser.close();if(server){server.kill('SIGTERM');await new Promise(r=>{if(server.exitCode!==null)return r();server.once('exit',r);setTimeout(r,5000)})}if(dir)rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
