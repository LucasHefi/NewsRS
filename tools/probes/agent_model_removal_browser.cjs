#!/usr/bin/env node
// Synthetic responses only; no model file or deletion is touched.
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
  const proposal={request_id:'11111111-1111-4111-8111-111111111111',model:'yue2-3b-q8_0',expected_identity:'a'.repeat(64),expected_size_bytes:12345}
  const row={proposal,policy_revision:0,status:'pending',expires_at:Date.now()/1000+300}
  let active=true,identity=proposal.expected_identity,accepted=0
  await page.route('**/api/v1/agent-model-removal/**',route=>{
   const request=route.request(),path=new URL(request.url()).pathname
   if(request.method()==='GET'&&path.endsWith('/settings'))return route.fulfill({json:{revision:0,mode:'review'}})
   if(request.method()==='GET'&&path.endsWith('/requests'))return route.fulfill({json:[row]})
   if(request.method()==='GET'&&path.includes('/context/'))return route.fulfill({json:{model:proposal.model,state:'present',identity,size_bytes:12345,active_jobs:active,observed_at:Date.now()/1000}})
   if(request.method()==='POST'&&path.endsWith('/accept')){accepted++;return route.fulfill({json:{proposal:{...proposal,expected_size_bytes:1},policy_revision:0,status:'approved'}})}
   return route.fulfill({status:500,json:{detail:'Unexpected test request'}})
  })
  await page.goto(config.url);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní odstranění modelu'})})
  const permit=panel.getByRole('button',{name:'Povolit',exact:true});await permit.waitFor();assert(await permit.isDisabled())
  active=false;identity='b'.repeat(64);await page.waitForTimeout(5500);assert(await permit.isDisabled())
  identity=proposal.expected_identity;await page.waitForTimeout(5500);assert(await permit.isEnabled())
  await permit.focus();await page.keyboard.press('Enter');assert(await panel.getByRole('button',{name:'Potvrdit povolení'}).isEnabled())
  active=true;await page.waitForTimeout(5500);assert(await panel.getByRole('button',{name:'Potvrdit povolení'}).isDisabled())
  active=false;await page.waitForTimeout(5500);await panel.getByRole('button',{name:'Potvrdit povolení'}).click()
  await panel.getByRole('alert').getByText('Výsledek vyřízení není známý.',{exact:false}).waitFor()
  assert.equal(accepted,1);assert.equal(await panel.getByText('Návrh byl schválen. Agent jej musí ještě provést.').count(),0)
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))
  console.log(JSON.stringify({ok:true,active_jobs_block:true,changed_identity_block:true,confirmation_rechecks:true,forged_response_rejected:true,synthetic_data:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
