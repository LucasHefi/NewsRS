#!/usr/bin/env node
// Disposable versioned set and prompt; no external service or generation.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict'),{randomUUID}=require('node:crypto')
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
  const page=await browser.newPage({viewport:{width:390,height:850}})
  let current=await(await page.request.get(config.url+'/api/v1/creation-sets/'+config.set_id)).json()
  for(let n=0;n<20;n++){
   const {id,set_id,sequence,created_at,...body}=current
   const response=await page.request.put(config.url+'/api/v1/creation-sets/'+config.set_id,{data:{...body,description:'Revize '+n,expected_revision_id:id}})
   assert.equal(response.status(),200);current=await response.json()
  }
  for(let n=0;n<51;n++){
   const name=`A podklad ${String(n).padStart(2,'0')}`
   assert.equal((await page.request.post(config.url+'/api/v1/prompts',{data:{name,instruction:'syntetický pokyn'}})).status(),201)
   assert.equal((await page.request.post(config.url+'/api/v1/music/styles',{data:{id:randomUUID(),name,instruction:'syntetický styl'}})).status(),201)
  }
  await page.goto(config.url)
  await page.getByRole('button',{name:'Texty',exact:true}).first().click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Sady pro tvorbu'})})
  const sets=panel.locator('#creation-set-select');await sets.locator(`option[value="${config.set_id}"]`).waitFor({state:'attached'});await sets.selectOption(config.set_id)
  const before=(await(await page.request.get(config.url+'/api/v1/creation-sets/'+config.set_id)).json())
  const prompt=panel.locator('#set-prompt'),style=panel.locator('#set-style')
  assert.equal(await prompt.inputValue(),before.prompt_revision_id);assert.equal(await style.inputValue(),before.style_revision_id)
  assert(await panel.getByRole('button',{name:'Další prompty pro sadu'}).isEnabled())
  assert(await panel.getByRole('button',{name:'Další styly pro sadu'}).isEnabled())
  await panel.locator('#set-prompt-search').fill('Syntetický prompt')
  const findPrompt=page.waitForResponse(r=>r.url().includes('/api/v1/prompts?')&&r.url().includes('Syntetick%C3%BD')&&r.status()===200)
  await panel.getByRole('button',{name:'Hledat prompty pro sadu'}).click();await findPrompt
  await page.waitForFunction(el=>el.selectedOptions[0]?.textContent?.includes('Syntetický prompt · verze 1'),await prompt.elementHandle())
  await panel.locator('#set-style-search').fill('Syntetický styl')
  const findStyle=page.waitForResponse(r=>r.url().includes('/api/v1/music/styles?')&&r.url().includes('Syntetick%C3%BD')&&r.status()===200)
  await panel.getByRole('button',{name:'Hledat styly pro sadu'}).click();await findStyle
  await page.waitForFunction(el=>el.selectedOptions[0]?.textContent?.includes('Syntetický styl · verze 1'),await style.elementHandle())
  await panel.locator('#set-description').fill('Rozepsaný popis')
  await panel.locator('#set-prompt-search').fill('záměrně nenalezený prompt')
  const promptSearch=page.waitForResponse(r=>r.url().includes('/api/v1/prompts?')&&r.url().includes('z%C3%A1m%C4%9Brn%C4%9B')&&r.status()===200)
  await panel.locator('#set-prompt-search').press('Enter');await promptSearch
  await panel.getByText('Žádný aktivní prompt na této stránce neodpovídá hledání.').waitFor()
  assert.equal(await prompt.inputValue(),before.prompt_revision_id);assert.equal(await panel.locator('#set-description').inputValue(),'Rozepsaný popis')
  await panel.locator('#set-style-search').fill('záměrně nenalezený styl')
  const styleSearch=page.waitForResponse(r=>r.url().includes('/api/v1/music/styles?')&&r.url().includes('z%C3%A1m%C4%9Brn%C4%9B')&&r.status()===200)
  await panel.locator('#set-style-search').press('Enter');await styleSearch
  await panel.getByText('Žádný aktivní styl na této stránce neodpovídá hledání.').waitFor()
  assert.equal(await style.inputValue(),before.style_revision_id)
  assert.equal((await(await page.request.get(config.url+'/api/v1/creation-sets/'+config.set_id)).json()).id,before.id)
  await panel.locator('#set-description').fill(before.description)
  await panel.getByRole('checkbox',{name:'Sada je aktivní'}).uncheck();await panel.getByRole('button',{name:'Uložit sadu',exact:true}).click()
  await panel.getByText('Sada byla uložena.',{exact:true}).waitFor();await sets.selectOption('')
  const filter=panel.locator('#creation-set-enabled')
  await filter.selectOption('active');await page.waitForFunction(el=>!el.disabled,await filter.elementHandle())
  assert.equal(await sets.locator(`option[value="${config.set_id}"]`).count(),0)
  await filter.selectOption('paused');await sets.locator(`option[value="${config.set_id}"]`).waitFor({state:'attached'})
  await panel.locator('#creation-set-search').fill('SYNTETICKÁ');await panel.getByRole('button',{name:'Hledat sady'}).click()
  await page.waitForFunction(el=>!el.disabled,await filter.elementHandle())
  assert.equal(await sets.locator(`option[value="${config.set_id}"]`).count(),1)
  await sets.selectOption(config.set_id);assert(await panel.getByRole('button',{name:'Připravit náhled'}).isDisabled())
  await page.route('**/api/v1/creation-sets/*/revisions?*',route=>route.fulfill({status:503,json:{detail:'Testovací výpadek'}}),{times:1})
  await panel.getByRole('button',{name:'Historie',exact:true}).click();await panel.getByRole('alert').waitFor()
  const retry=panel.getByRole('button',{name:'Zkusit historii sady znovu'});await retry.focus();await page.keyboard.press('Enter')
  assert.equal(await panel.getByRole('button',{name:'Skrýt historii'}).evaluate(el=>el===document.activeElement),true)
  await panel.getByText('Verze 22 · Syntetická sada',{exact:false}).waitFor()
  const older=panel.getByRole('button',{name:'Starší verze sady'});await older.focus();await page.keyboard.press('Enter')
  await panel.getByText('Verze 1 · Syntetická sada',{exact:false}).waitFor();assert.equal(await older.evaluate(el=>el===document.activeElement),true)
  assert.equal(await older.getAttribute('aria-disabled'),'true');await page.keyboard.press('Enter')
  assert.equal(await panel.getByRole('navigation',{name:'Stránky historie sady Syntetická sada'}).getByText('Strana 2').count(),1)
  await panel.getByRole('checkbox',{name:'Sada je aktivní'}).check();await panel.getByRole('button',{name:'Uložit sadu',exact:true}).click()
  await panel.getByText('Sada byla uložena.',{exact:true}).waitFor();const response=await page.request.get(config.url+'/api/v1/creation-sets/'+config.set_id)
  assert.equal((await response.json()).enabled,true)
  console.log(JSON.stringify({ok:true,pause_filter_search:true,search_beyond_first_page:true,search_inputs_preserve_versions_and_draft:true,enter_does_not_save:true,history_preserved:true,reactivation:true,preview_blocked_while_paused:true,synthetic_data:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
