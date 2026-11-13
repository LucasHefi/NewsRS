#!/usr/bin/env node
// Disposable data; no model inference or network transfer.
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
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.url)
  await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  const duration=page.locator('#music-duration');await duration.waitFor();assert.equal(await duration.inputValue(),'45')
  await duration.fill('61');await page.getByText('Rozepsané zadání hudební úlohy je pouze v tomto formuláři.',{exact:false}).waitFor()
  assert.equal(await page.evaluate(()=>window.dispatchEvent(new Event('beforeunload',{cancelable:true}))),false)
  let text='';page.once('dialog',async dialog=>{text=dialog.message();await dialog.dismiss()})
  await page.getByRole('button',{name:'Playlist',exact:true}).first().click()
  assert(text.includes('rozepsané zadání hudby'));assert.equal(await duration.inputValue(),'61')
  await page.locator('#style-name').fill('Rozepsaný knihovní styl')
  await duration.fill('45');await page.getByText('Rozepsané zadání hudební úlohy je pouze v tomto formuláři.',{exact:false}).waitFor({state:'hidden'})
  let styleWarning=false;page.once('dialog',async dialog=>{styleWarning=true;await dialog.dismiss()})
  await page.getByRole('button',{name:'Playlist',exact:true}).first().click();assert(styleWarning)
  assert.equal(await page.locator('#style-name').inputValue(),'Rozepsaný knihovní styl')
  await page.locator('#style-name').fill('')
  assert.equal(await page.evaluate(()=>window.dispatchEvent(new Event('beforeunload',{cancelable:true}))),true)
  await page.getByRole('button',{name:'Playlist',exact:true}).first().click();await page.getByRole('heading',{name:'Playlist',exact:true}).waitFor()
  await page.getByRole('button',{name:'Generování',exact:true}).first().click();await page.locator('#music-style').fill('Synteticky upravený styl')
  page.once('dialog',dialog=>dialog.accept());await page.getByRole('button',{name:'Playlist',exact:true}).first().click()
  await page.getByRole('heading',{name:'Playlist',exact:true}).waitFor()
  console.log(JSON.stringify({ok:true,form_draft_guard:true,combined_style_guard:true,beforeunload_guard:true,cancel_preserves_draft:true,explicit_discard:true,no_generation:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
