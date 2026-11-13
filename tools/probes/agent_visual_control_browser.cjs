#!/usr/bin/env node
// Isolated browser with synthetic review responses; no bridge or OBS action.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser and Chromium')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-remaining-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'playlist_remaining_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Fixture timeout')),60000)
   server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Fixture exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}})
  const proposal={request_id:'11111111-1111-4111-8111-111111111111',action:'start',epoch:'a'.repeat(32),scene_id:'22222222-2222-4222-8222-222222222222',expected_scene_revision:7,allow_local_clients:true,allow_current:false}
  const row={proposal,policy_revision:0,status:'pending',expires_at:Date.now()/1000+300}
  const stopProposal={request_id:'33333333-3333-4333-8333-333333333333',action:'stop',epoch:'c'.repeat(32),scene_id:null,expected_scene_revision:null,allow_local_clients:null,allow_current:null}
  const stopRow={proposal:stopProposal,policy_revision:0,status:'pending',expires_at:Date.now()/1000+300}
  let pending=true,accepted=0,tamper=false,stopPhase=false,contextEpoch='d'.repeat(32),age=0,contextChecks=0
  await page.route('**/api/v1/visual/scenes/22222222-2222-4222-8222-222222222222',route=>route.fulfill({json:{id:proposal.scene_id,name:'Testovací scéna',revision:7}}))
  await page.route('**/api/v1/obs/visual-bridge/agent-context',route=>{contextChecks++;return route.fulfill({json:{status:'running',port:1234,epoch:contextEpoch,scene_id:proposal.scene_id,allow_current:false,observed_at:Date.now()/1000-age,dataset_tag:'e'.repeat(64)}})})
  await page.route('**/api/v1/agent-visual-control/**',route=>{
   const request=route.request(),path=new URL(request.url()).pathname
   if(request.method()==='GET'&&path.includes('/settings/'))return route.fulfill({json:{revision:0,mode:'review'}})
   if(request.method()==='GET'&&path.endsWith('/requests'))return route.fulfill({json:pending?[stopPhase?stopRow:row]:[]})
   if(request.method()==='POST'&&path.endsWith('/accept')){pending=false;accepted++;return route.fulfill({json:{proposal:tamper?{...proposal,allow_current:true}:proposal,policy_revision:0,status:'approved'}})}
   return route.fulfill({status:500,json:{detail:'Unexpected test request'}})
  })
  await page.goto(config.url);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Obrazová média a scény'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní ovládání obrazového mostu'})})
  await panel.getByText('Aktuální scéna: Testovací scéna · verze 7.',{exact:true}).waitFor();assert.equal(accepted,0)
  const permit=panel.getByRole('button',{name:'Povolit',exact:true});await permit.focus();await page.keyboard.press('Enter')
  const back=panel.getByRole('button',{name:'Zpět'});await back.waitFor();assert(await back.evaluate(el=>el===document.activeElement))
  await page.keyboard.press('Enter');assert(await permit.evaluate(el=>el===document.activeElement));assert.equal(accepted,0)
  await page.keyboard.press('Enter');await panel.getByRole('button',{name:'Potvrdit povolení'}).focus();await page.keyboard.press('Enter')
  await panel.getByText('Návrh byl schválen. Agent jej musí ještě provést.').waitFor()
  assert.equal(accepted,1);assert.equal(await panel.getByText('Žádné čekající návrhy.').count(),1)
  assert(await panel.getByRole('heading',{name:'Agentní ovládání obrazového mostu'}).evaluate(el=>el===document.activeElement))
  pending=true;tamper=true;await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await panel.getByRole('button',{name:'Povolit',exact:true}).click()
  await panel.getByRole('button',{name:'Potvrdit povolení'}).click()
  await panel.getByRole('alert').getByText('Výsledek vyřízení není známý.',{exact:false}).waitFor()
  assert.equal(await panel.getByText('Návrh byl schválen. Agent jej musí ještě provést.').count(),0)
  stopPhase=true;pending=true;tamper=false;await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await panel.getByText('Aktuální instanci a scénu mostu nelze ověřit',{exact:false}).waitFor()
  const stopPermit=panel.getByRole('button',{name:'Povolit',exact:true});assert(await stopPermit.isDisabled())
  contextEpoch=stopProposal.epoch;age=0;await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await panel.getByText('Naposledy načtená scéna: Testovací scéna · verze 7.',{exact:false}).waitFor();assert(await stopPermit.isEnabled())
  const beforeChecks=contextChecks;await page.waitForTimeout(10500);assert(contextChecks>=beforeChecks+2);assert(await stopPermit.isEnabled())
  await stopPermit.click();assert(await panel.getByRole('button',{name:'Potvrdit povolení'}).isEnabled())
  contextEpoch='d'.repeat(32)
  await panel.getByText('Aktuální instanci a scénu mostu nelze ověřit',{exact:false}).waitFor({timeout:8000})
  assert(await panel.getByRole('button',{name:'Potvrdit povolení'}).isDisabled())
  await panel.getByRole('button',{name:'Zpět'}).click()
  contextEpoch=stopProposal.epoch;age=10;await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await panel.getByText('Aktuální instanci a scénu mostu nelze ověřit',{exact:false}).waitFor();assert(await stopPermit.isDisabled())
  console.log(JSON.stringify({ok:true,keyboard_confirmation:true,cancel_focus:true,synthetic_response:true,no_bridge_action:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
