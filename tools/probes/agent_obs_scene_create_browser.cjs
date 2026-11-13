#!/usr/bin/env node
// Disposable application data and synthetic OBS; no actual broadcast.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-scene-create-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'agent_obs_scene_create_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('fixture timeout')),90000);server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);bad(Error('fixture exit '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.origin)
  const attention=page.getByRole('button',{name:'Zkontrolovat žádosti: Vytvoření scény v OBS'});await attention.waitFor();await attention.focus();await page.keyboard.press('Enter')
  await page.waitForFunction(()=>document.activeElement?.id==='agent-obs-scene-create-title')
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní vytvoření scény v OBS'})})
  const row=panel.locator('li').filter({hasText:config.request});await row.waitFor()
  assert.match(await row.innerText(),/revize 1/);assert.match(await row.innerText(),/vysílání neaktivní/)
  assert.equal(await panel.getByLabel('Vytvoření OBS scény agentem').inputValue(),'review')
  await page.route(`**/api/v1/agent-obs-scene-create/requests/${config.request}/accept`,async route=>{const real=await route.fetch();assert.equal(real.status(),200);await route.fulfill({status:200,json:{status:'wrong'}})},{times:1})
  page.once('dialog',dialog=>dialog.accept());const approve=row.getByRole('button',{name:'Povolit vytvoření scény'});await approve.focus();await page.keyboard.press('Enter')
  await panel.getByText('Výsledek rozhodnutí není známý.',{exact:false}).waitFor()
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Vysílání a OBS'}).click()
  await panel.getByText('Další rozhodování je pozastaveno.',{exact:false}).waitFor()
  const lookup=panel.getByRole('button',{name:'Ověřit výsledek žádosti'});await page.waitForFunction(el=>!el.disabled,await lookup.elementHandle());await lookup.focus();await page.keyboard.press('Enter')
  await panel.getByText('schválena, agent ji ještě musí provést',{exact:false}).waitFor()
  const result=await page.request.post(`${config.agent}/api/v1/obs-scene-creation/requests/${config.request}/execute`,{headers:{Authorization:`Bearer ${config.write}`}})
  assert.equal(result.status(),200);assert.equal((await result.json()).result,'created')
  assert.equal(await panel.evaluate(el=>el.scrollWidth>el.clientWidth+1),false)
  await page.getByRole('button',{name:'Zapnout světlý motiv'}).click();assert.equal(await panel.evaluate(el=>el.scrollWidth>el.clientWidth+1),false)
  console.log(JSON.stringify({ok:true,synthetic_obs:true,overview_navigation:true,keyboard_approval:true,corrupt_response_recovered_after_reload:true,agent_execution:true,both_themes:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
