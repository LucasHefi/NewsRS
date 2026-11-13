#!/usr/bin/env node
// Verify user confirmation only in a disposable synthetic database.
const {chromium}=require('playwright'),{spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser and Chromium')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-license-agent-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'agent_model_license_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Fixture timeout')),60000)
   server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Fixture exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.url)
  await page.getByRole('button',{name:'Modely',exact:true}).first().click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Žádosti o potvrzení podmínek modelu'})})
  await panel.getByText(config.request_id,{exact:true}).waitFor()
  const link=panel.getByRole('link',{name:'Otevřít podmínky této revize'});assert.match(await link.getAttribute('href'),/^https:\/\/huggingface\.co\/Serveurperso\/YuE2-GGUF\/blob\/[a-f0-9]{40}\/LICENSE$/)
  await panel.getByRole('button',{name:'Seznámit se a potvrdit'}).focus();await page.keyboard.press('Enter')
  const dialog=panel.getByRole('group',{name:'Potvrzení podmínek modelu'});await dialog.waitFor()
  assert.equal(await dialog.getByRole('button',{name:'Zpět k žádosti'}).evaluate(el=>el===document.activeElement),true)
  const save=dialog.getByRole('button',{name:'Uložit potvrzení'});assert.equal(await save.isDisabled(),true)
  assert.equal((await(await page.request.get(config.url+'/api/v1/models')).json()).license_acknowledged,false)
  await dialog.getByRole('checkbox',{name:'Seznámil/a jsem se s podmínkami této konkrétní revize modelu.'}).check()
  await save.click();await panel.getByText('Seznámení s podmínkami je zaznamenáno.').waitFor()
  assert.equal((await(await page.request.get(config.url+'/api/v1/models')).json()).license_acknowledged,true)
  console.log(JSON.stringify({ok:true,keyboard_confirmation:true,checkbox_required:true,real_license_not_accepted:true,synthetic_database:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
