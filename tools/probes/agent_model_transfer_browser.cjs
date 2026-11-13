#!/usr/bin/env node
// Review a simulated transfer; never access network or actual model files.
const {chromium}=require('playwright'),{spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser and Chromium')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-model-agent-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'agent_model_transfer_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Fixture timeout')),60000)
   server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Fixture exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.url)
  await page.getByRole('button',{name:'Modely',exact:true}).first().click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní příprava modelů'})})
  try{await panel.getByText(config.request_id,{exact:true}).waitFor({timeout:10000})}catch(error){throw Error('Panel: '+await panel.innerText()+'; '+error.message)}
  await panel.getByText('Stáhnout: yue2-3b-q8_0',{exact:false}).waitFor()
  await panel.getByText('Stažení používá síť a místo na disku',{exact:false}).waitFor()
  await panel.getByRole('button',{name:'Povolit přípravu'}).focus();await page.keyboard.press('Enter')
  const dialog=panel.getByRole('group',{name:'Potvrzení přípravy modelu'});await dialog.waitFor()
  assert.equal(await dialog.getByRole('button',{name:'Zpět k žádosti'}).evaluate(el=>el===document.activeElement),true)
  await dialog.getByRole('button',{name:'Potvrdit žádost'}).click();await panel.getByText('Žádost byla schválena; agent ji musí ještě předat.').waitFor()
  const before=await page.request.post(config.url+'/api/v1/agent-model-transfer/bridge',{data:{dataset_tag:config.tag,operation:'get',identifier:config.request_id,proposal:null}})
  assert.equal((await before.json()).status,'approved')
  const response=await page.request.post(config.url+'/api/v1/agent-model-transfer/bridge',{data:{dataset_tag:config.tag,operation:'execute',identifier:config.request_id,proposal:null}})
  assert.equal(response.status(),200);assert.equal((await response.json()).status,'running')
  const cancel=await page.request.post(config.url+'/api/v1/agent-model-transfer/bridge',{data:{dataset_tag:config.tag,operation:'cancel',identifier:config.request_id,proposal:null}})
  assert.equal(cancel.status(),200);const result=await cancel.json();assert.equal(result.status,'running');assert.equal(result.cancel_requested,true)
  await panel.getByRole('button',{name:'Obnovit stav'}).click();await panel.getByText('požadováno zastavení',{exact:false}).waitFor()
  console.log(JSON.stringify({ok:true,keyboard_confirmation:true,approval_does_not_start:true,cancel_requested_visible:true,simulated_manager:true,no_model_transfer:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
