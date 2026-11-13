#!/usr/bin/env node
// Real local API, synthetic inputs, and a rejected request before any provider call.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1],storageFails=process.argv.includes('--storage-fails'),unknown=process.argv.includes('--unknown-response')
 if(storageFails&&unknown)throw Error('Choose one scenario')
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-text-set-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'text_set_draft_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Fixture timeout')),60000)
   server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Fixture exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}})
  if(storageFails)await page.addInitScript(()=>{const original=Storage.prototype.removeItem;Storage.prototype.removeItem=function(key){if(key==='newsrs-last-local-text-request')throw new Error('synthetic failure');return original.call(this,key)}})
  await page.goto(config.url);await page.getByRole('button',{name:'Texty',exact:true}).first().click()
  const sets=page.locator('section').filter({has:page.getByRole('heading',{name:'Sady pro tvorbu',exact:true})})
  const select=sets.locator('#creation-set-select');await select.locator(`option[value="${config.set_id}"]`).waitFor({state:'attached'});await select.selectOption(config.set_id)
  await sets.getByRole('button',{name:'Připravit náhled'}).click();await sets.getByRole('button',{name:'Použít tyto hodnoty ve formulářích'}).click()
  const form=page.locator('section').filter({has:page.getByRole('heading',{name:'Navrhnout text pomocí AI',exact:true})})
  await form.getByText('jejího původního promptu a hudebního stylu',{exact:false}).waitFor()
  const articles=await(await page.request.get(config.url+'/api/v1/articles?decision=selected')).json()
  assert(articles.length);await form.locator('#local-gen-article').selectOption(articles[0].id)
  await form.locator('#local-gen-title').fill('Rozpracovaný návrh');await form.locator('#local-gen-model').fill('syntetický-model')
  await form.locator('#local-gen-style').fill('Jednorázová úprava')
  const style=await(await page.request.get(config.url+'/api/v1/music/styles/'+config.style_id)).json()
  const changed=await page.request.put(config.url+'/api/v1/music/styles/'+config.style_id,{data:{name:style.name,description:style.description,instruction:'Změněný styl',enabled:true,expected_revision_id:style.id}})
  assert.equal(changed.status(),200)
  if(unknown)await page.route('**/api/v1/lyric-generations',route=>route.request().method()==='POST'?route.fulfill({status:503,json:{detail:'synthetic outage'}}):route.continue())
  const response=page.waitForResponse(r=>r.url().endsWith('/api/v1/lyric-generations')&&r.request().method()==='POST')
  await form.getByRole('button',{name:'Vytvořit návrh'}).click();assert.equal((await response).status(),unknown?503:409)
  await form.getByRole('alert').filter({hasText:unknown?'Výsledek požadavku není známý':'Prompt nebo hudební styl sady se změnil'}).waitFor()
  assert.equal(await form.locator('#local-gen-style').inputValue(),'Jednorázová úprava')
  assert.deepEqual(await(await page.request.get(config.url+'/api/v1/lyric-generations')).json(),[])
  const key=await page.evaluate(()=>sessionStorage.getItem('newsrs-last-local-text-request'))
  if(storageFails||unknown){assert(key);if(storageFails)await form.getByText('Uložené sledování nelze bezpečně odstranit',{exact:false}).waitFor();assert(await form.getByRole('button',{name:'Vytvořit návrh'}).isDisabled())}
  else {assert.equal(key,null);assert(await form.getByRole('button',{name:'Vytvořit návrh'}).isEnabled());assert.equal(await form.getByText('Identifikátor posledního pokusu:',{exact:false}).count(),0)}
  page.once('dialog',dialog=>dialog.accept());await page.reload();await page.getByRole('button',{name:'Texty',exact:true}).first().click()
  const restored=page.locator('section').filter({has:page.getByRole('heading',{name:'Navrhnout text pomocí AI',exact:true})})
  if(storageFails||unknown)await restored.getByText('Předchozí pokus ještě nemá ověřený konečný výsledek.',{exact:false}).waitFor()
  else assert.equal(await restored.getByText('Předchozí pokus ještě nemá ověřený konečný výsledek.',{exact:false}).count(),0)
  console.log(JSON.stringify({ok:true,real_api:true,changed_style_rejected:!unknown,synthetic_unknown_response:unknown,no_generation_created:true,draft_preserved_before_reload:true,reload_checked:true,storage_failure:storageFails,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
