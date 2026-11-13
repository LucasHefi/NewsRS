#!/usr/bin/env node
// Isolated synthetic data; delayed network responses, no provider or model.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser and Chromium')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-text-set-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'text_set_draft_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Fixture timeout')),60000)
   server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Fixture exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.url)
  await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  const styles=page.locator('section').filter({has:page.getByRole('heading',{name:'Knihovna hudebních stylů'})})
  await styles.locator(`#music-style-library option[value="${config.style_id}"]`).waitFor({state:'attached'})
  await styles.locator('#music-style-library').selectOption(config.style_id)
  await styles.locator('#style-description').fill('Uložený popis')
  let release,seen; const seenStyle=new Promise(r=>seen=r);const gate=new Promise(r=>release=r)
  await page.route(`**/api/v1/music/styles/${config.style_id}`,async route=>{if(route.request().method()==='PUT'){seen();await gate}await route.continue()})
  await styles.getByRole('button',{name:'Uložit styl'}).click();await seenStyle
  assert(await styles.locator('#style-description').isDisabled());assert(await styles.locator('#style-name').isDisabled())
  release();await styles.getByText('Styl byl uložen.',{exact:true}).waitFor();assert.equal(await styles.locator('#style-description').inputValue(),'Uložený popis')
  await page.unroute(`**/api/v1/music/styles/${config.style_id}`)
  await page.getByRole('button',{name:'Texty',exact:true}).first().click()
  const sets=page.locator('section').filter({has:page.getByRole('heading',{name:'Sady pro tvorbu'})})
  await sets.locator(`#creation-set-select option[value="${config.set_id}"]`).waitFor({state:'attached'})
  await sets.locator('#creation-set-select').selectOption(config.set_id)
  // The old set references style revision 1, still current for the server's set prepare check only
  // if we restore a valid set with the newly saved style revision.
  const style=await(await page.request.get(config.url+'/api/v1/music/styles/'+config.style_id)).json()
  const current=await(await page.request.get(config.url+'/api/v1/creation-sets/'+config.set_id)).json()
  const {id,set_id,sequence,created_at,...body}=current
  assert.equal((await page.request.put(config.url+'/api/v1/creation-sets/'+config.set_id,{data:{...body,style_revision_id:style.id,expected_revision_id:id}})).status(),200)
  await sets.getByRole('button',{name:'Obnovit sady'}).click()
  await sets.getByRole('button',{name:'Načíst aktuální verzi sady'}).click()
  let release2,seen2;const seenSet=new Promise(r=>seen2=r);const gate2=new Promise(r=>release2=r)
  await page.route(`**/api/v1/creation-sets/${config.set_id}/prepare`,async route=>{seen2();await gate2;await route.continue()})
  const prepare=sets.getByRole('button',{name:'Připravit náhled'});await prepare.focus();await page.keyboard.press('Enter');await seenSet
  assert(await sets.locator('#set-name').isDisabled());assert(await sets.locator('#set-prompt').isDisabled());assert(await sets.locator('#set-style').isDisabled())
  release2();const heading=sets.getByRole('heading',{name:'Náhled uložené sady: Syntetická sada · verze 2'})
  await heading.waitFor();assert.equal(await heading.evaluate(el=>el===document.activeElement),true)
  assert(await sets.getByText('Prompt: Syntetický prompt · verze 1').isVisible())
  assert(await sets.getByText('Hudební styl: Syntetický styl · verze 2').isVisible())
  await page.keyboard.press('Tab');assert.equal(await sets.getByRole('button',{name:'Použít tyto hodnoty ve formulářích'}).evaluate(el=>el===document.activeElement),true)
  // Moving focus elsewhere while preparing must not steal it on completion.
  await page.unroute(`**/api/v1/creation-sets/${config.set_id}/prepare`)
  let release3,seen3;const seenAgain=new Promise(r=>seen3=r);const gate3=new Promise(r=>release3=r)
  await page.route(`**/api/v1/creation-sets/${config.set_id}/prepare`,async route=>{seen3();await gate3;await route.continue()})
  await prepare.focus();await page.keyboard.press('Enter');await seenAgain
  const other=page.getByRole('button',{name:'Playlist',exact:true}).first();await other.focus();assert.equal(await other.evaluate(el=>el===document.activeElement),true)
  release3();await heading.waitFor();assert.equal(await other.evaluate(el=>el===document.activeElement),true)
  await sets.locator('#set-description').fill('Uložený popis sady')
  let release4,seen4;const seenSave=new Promise(r=>seen4=r);const gate4=new Promise(r=>release4=r)
  await page.route(`**/api/v1/creation-sets/${config.set_id}`,async route=>{if(route.request().method()==='PUT'){seen4();await gate4}await route.continue()})
  await sets.getByRole('button',{name:'Uložit sadu',exact:true}).click();await seenSave
  assert(await sets.locator('#set-description').isDisabled());assert(await sets.locator('#set-model').isDisabled())
  release4();await sets.getByText('Sada byla uložena.',{exact:true}).waitFor();assert.equal(await sets.locator('#set-description').inputValue(),'Uložený popis sady')
  console.log(JSON.stringify({ok:true,style_save_blocks_edits:true,set_save_blocks_edits:true,set_prepare_blocks_edits:true,keyboard_preview_focus:true,no_focus_stealing:true,version_identified:true,synthetic_data:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
