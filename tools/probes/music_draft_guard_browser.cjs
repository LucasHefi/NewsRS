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
  const open = name => page.locator('.nav-item').filter({hasText:new RegExp('^'+name+'$')}).click()
  const playlist = page.getByRole('heading',{name:'Playlist',exact:true})
  const draftNotice = page.getByText('Rozepsané zadání zůstane při přechodu mezi stránkami',{exact:false})
  const beforeunloadBlocked = () => page.evaluate(() => !window.dispatchEvent(new Event('beforeunload',{cancelable:true})))
  await open('Generování')
  const duration = page.locator('#music-duration')
  const style = page.locator('#music-style')
  const selector = page.locator('#music-lyric')
  const steps = page.locator('#music-steps')
  const advanced = page.locator('.music-advanced summary')
  await page.waitForFunction(() => document.querySelector('#music-lyric')?.options.length > 1)
  const documentId = await selector.locator('option').nth(1).getAttribute('value')
  const lyricPath = '/api/v1/lyrics/' + documentId
  await selector.selectOption(documentId)
  await duration.fill('61')
  await style.fill('Synteticky upravený styl')
  await advanced.click()
  await steps.fill('29')
  await draftNotice.waitFor()
  assert.equal(await beforeunloadBlocked(),true)
  await open('Playlist')
  await playlist.waitFor()
  assert.equal(await beforeunloadBlocked(),true)
  await page.route('**' + lyricPath, route => route.fulfill({status:503,json:{detail:'Testovací výpadek'}}))
  await open('Generování')
  await page.getByRole('alert').filter({hasText:'Vybraný text se nepodařilo ověřit'}).waitFor()
  assert.equal(await duration.inputValue(),'61')
  assert.equal(await style.inputValue(),'Synteticky upravený styl')
  assert.equal(await steps.inputValue(),'29')
  assert.equal(await page.getByRole('button',{name:'Zařadit generování'}).isDisabled(),true)
  await page.unroute('**' + lyricPath)
  await page.getByRole('button',{name:'Obnovit',exact:true}).click()
  await page.getByText('Původní schválený text rozepsaného zadání je stále aktuální.',{exact:false}).waitFor()
  assert.equal(await selector.inputValue(),documentId)

  await page.locator('#style-name').fill('Rozepsaný knihovní styl')
  let warning = ''
  page.once('dialog',async dialog=>{warning=dialog.message();await dialog.dismiss()})
  await open('Playlist')
  assert(warning.includes('neuložený styl'))
  assert.equal(await page.locator('#style-name').inputValue(),'Rozepsaný knihovní styl')
  await page.locator('#style-name').fill('')
  await open('Playlist')
  await playlist.waitFor()
  const previous = await (await page.request.get(config.url + lyricPath)).json()
  const edited = await page.request.post(config.url + lyricPath + '/revisions', {
    headers:{origin:config.url},
    data:{expected_revision_id:previous.current.id,title:previous.current.title,body:'Nové znění od druhého editora.'},
  })
  assert.equal(edited.status(),200,await edited.text())
  const revision = (await edited.json()).current.id
  const approved = await page.request.post(config.url + lyricPath + '/approval', {
    headers:{origin:config.url},data:{expected_revision_id:revision},
  })
  assert.equal(approved.status(),200,await approved.text())
  await open('Generování')
  await page.getByRole('alert').filter({hasText:'Text nebo jeho zdroj se změnil'}).waitFor()
  assert.equal(await selector.inputValue(),'')
  assert.equal(await duration.inputValue(),'61')
  assert.equal(await style.inputValue(),'Synteticky upravený styl')
  assert.equal(await page.getByRole('button',{name:'Zařadit generování'}).isDisabled(),true)
  console.log(JSON.stringify({ok:true,draft_retained_between_pages:true,revalidated_after_outage:true,
    beforeunload_guard_on_both_pages:true,style_discard_guard:true,changed_revision_requires_selection:true,
    other_fields_preserved:true,no_generation:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
