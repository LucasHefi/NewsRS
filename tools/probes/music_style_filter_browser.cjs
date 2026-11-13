#!/usr/bin/env node
// Disposable style and set; no model is started.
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
  const page=await browser.newPage({viewport:{width:390,height:850}})
  let current=await(await page.request.get(config.url+'/api/v1/music/styles/'+config.style_id)).json()
  for(let n=0;n<20;n++){
   const response=await page.request.put(config.url+'/api/v1/music/styles/'+config.style_id,{data:{name:current.name,description:'Revize '+n,instruction:current.instruction,enabled:current.enabled,expected_revision_id:current.id}})
   assert.equal(response.status(),200);current=await response.json()
  }
  await page.goto(config.url)
  await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Knihovna hudebních stylů'})})
  const styles=panel.locator('#music-style-library');await styles.locator(`option[value="${config.style_id}"]`).waitFor({state:'attached'});await styles.selectOption(config.style_id)
  await panel.getByRole('checkbox',{name:'Styl je aktivní'}).uncheck();await panel.getByRole('button',{name:'Uložit styl',exact:true}).click()
  await panel.getByText('Styl byl uložen.',{exact:true}).waitFor();await styles.selectOption('')
  const filter=panel.locator('#music-style-enabled')
  await filter.selectOption('active');await page.waitForFunction(el=>!el.disabled,await filter.elementHandle())
  assert.equal(await styles.locator(`option[value="${config.style_id}"]`).count(),0)
  await filter.selectOption('paused');await styles.locator(`option[value="${config.style_id}"]`).waitFor({state:'attached'})
  await panel.locator('#music-style-search').fill('SYNTETICKÝ');await panel.getByRole('button',{name:'Hledat styly'}).click()
  await page.waitForFunction(el=>!el.disabled,await filter.elementHandle());assert.equal(await styles.locator(`option[value="${config.style_id}"]`).count(),1)
  await styles.selectOption(config.style_id);assert(await panel.getByRole('button',{name:'Použít uloženou verzi v úloze'}).isDisabled())
  await page.route('**/api/v1/music/styles/*/revisions?*',route=>route.fulfill({status:503,json:{detail:'Testovací výpadek'}}),{times:1})
  await panel.getByRole('button',{name:'Historie stylu',exact:true}).click();await panel.getByRole('alert').waitFor()
  const retry=panel.getByRole('button',{name:'Zkusit historii stylu znovu'});await retry.focus();await page.keyboard.press('Enter')
  assert.equal(await panel.getByRole('button',{name:'Skrýt historii'}).evaluate(el=>el===document.activeElement),true)
  await panel.getByText('Verze 22 · Syntetický styl',{exact:false}).waitFor()
  const older=panel.getByRole('button',{name:'Starší verze',exact:true});await older.focus();await page.keyboard.press('Enter')
  await panel.getByText('Verze 1 · Syntetický styl',{exact:false}).waitFor();assert.equal(await older.evaluate(el=>el===document.activeElement),true)
  assert.equal(await older.getAttribute('aria-disabled'),'true');await page.keyboard.press('Enter')
  assert.equal(await panel.getByRole('navigation',{name:'Stránky historie stylu Syntetický styl'}).getByText('Strana 2').count(),1)
  await panel.getByRole('checkbox',{name:'Styl je aktivní'}).check();await panel.getByRole('button',{name:'Uložit styl',exact:true}).click()
  await panel.getByText('Styl byl uložen.',{exact:true}).waitFor();const response=await page.request.get(config.url+'/api/v1/music/styles/'+config.style_id)
  assert.equal((await response.json()).enabled,true)
  console.log(JSON.stringify({ok:true,pause_filter_search:true,history_preserved:true,reactivation:true,use_blocked_while_paused:true,synthetic_data:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
