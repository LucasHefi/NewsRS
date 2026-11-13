#!/usr/bin/env node
// Inspect explanatory text only; never query the operating-system keyring.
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
  const page=await browser.newPage({viewport:{width:390,height:850}});let checks=0
  page.on('request',req=>{if(req.url().includes('/provider-credentials/'))checks++})
  await page.goto(config.url);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Poskytovatelé textů a přístupové klíče'})})
  await panel.getByText('Agent se zvláštním oprávněním může ověřit',{exact:false}).waitFor()
  assert.equal(await panel.locator('input[type=password]').count(),2);assert.equal(checks,0)
  const history=page.locator('section').filter({has:page.getByRole('heading',{name:'Historie přístupu',exact:true})})
  await history.getByRole('button',{name:'Zobrazit historii přístupu'}).focus();await page.keyboard.press('Enter')
  await history.getByText('Agent s oprávněním k historii přístupů ji může číst',{exact:false}).waitFor()
  await history.getByText('Zatím nejsou zaznamenány žádné přístupy.').waitFor()
  console.log(JSON.stringify({ok:true,explanation_visible:true,access_history_keyboard:true,no_keyring_access:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
