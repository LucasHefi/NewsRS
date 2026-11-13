#!/usr/bin/env node
// Exercise local review against a disposable actual database and marker.
const {chromium}=require('playwright'),{spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser and Chromium')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-dataset-agent-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'agent_dataset_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Fixture timeout')),60000)
   server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Fixture exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.url)
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zálohy, přístup a místní nastavení'}).click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní výběr dat pro další spuštění'})})
  await panel.getByText(config.request_id,{exact:true}).waitFor();await panel.getByText(`obnovená sada ${config.target}`,{exact:true}).waitFor()
  const ace=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní nastavení ACE-Step'})})
  for(let n=0;n<3;n++){
   const done=page.waitForResponse(response=>response.url().endsWith('/api/v1/agent-acestep-settings/requests')&&response.status()===200)
   await ace.getByRole('button',{name:'Obnovit stav'}).click();await done
  }
  assert.equal(await ace.getByRole('alert').count(),0)
  const permit=panel.getByRole('button',{name:'Povolit změnu'});await permit.focus();await page.keyboard.press('Enter')
  const dialog=panel.getByRole('group',{name:'Potvrzení výběru dat'});await dialog.waitFor()
  assert.equal(await dialog.getByRole('button',{name:'Zpět k žádosti'}).evaluate(el=>el===document.activeElement),true)
  assert.equal((await(await page.request.get(config.url+'/api/v1/backups/selection')).json()).next,'')
  await dialog.getByRole('button',{name:'Potvrdit žádost'}).click()
  await panel.getByText('Žádost byla schválena; agent ji musí ještě předat.').waitFor()
  assert.equal((await(await page.request.get(config.url+'/api/v1/backups/selection')).json()).next,'')
  const dispatched=await page.request.post(config.url+'/api/v1/agent-dataset-selection/bridge',{data:{dataset_tag:config.tag,operation:'execute',identifier:config.request_id,proposal:null}})
  assert.equal(dispatched.status(),200);assert.equal((await dispatched.json()).status,'completed')
  const selected=await(await page.request.get(config.url+'/api/v1/backups/selection')).json()
  assert.equal(selected.active,'');assert.equal(selected.next,'restores/'+config.target);assert.equal(selected.revision,config.request_id)
  console.log(JSON.stringify({ok:true,keyboard_confirmation:true,approval_does_not_execute:true,next_launch_only:true,viewport_width:390,synthetic_dataset:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
