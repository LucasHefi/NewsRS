#!/usr/bin/env node
// Real browser zoom and synthetic style/set against a disposable local database.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync,writeFileSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const index=process.argv.indexOf('--chromium'),chrome=process.argv[index+1]
 if(!process.argv.includes('--run-disposable-browser')||index<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-text-set-')),ext=mkdtempSync(join(tmpdir(),'newsrs-zoom-extension-')),profile=mkdtempSync(join(tmpdir(),'newsrs-zoom-profile-'))
 writeFileSync(join(ext,'manifest.json'),JSON.stringify({manifest_version:3,name:'NewsRS test zoom',version:'1.0',permissions:['tabs'],background:{service_worker:'worker.js'}}))
 writeFileSync(join(ext,'worker.js'),'chrome.runtime.onInstalled.addListener(() => {});')
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'text_set_draft_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('fixture timeout')),90000);server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);bad(Error('fixture exit '+code))})})
  browser=await chromium.launchPersistentContext(profile,{headless:true,executablePath:chrome,viewport:{width:1280,height:850},ignoreDefaultArgs:['--disable-extensions'],args:['--no-sandbox','--mute-audio','--disable-extensions-except='+ext,'--load-extension='+ext]})
  const worker=browser.serviceWorkers()[0]||await browser.waitForEvent('serviceworker',{timeout:15000})
  const page=await browser.newPage()
  const alternative=await page.request.post(config.url+'/api/v1/prompts',{data:{name:'Jednorázově jiný prompt',instruction:'Jiné testovací zadání'}})
  assert.equal(alternative.status(),201);const alternativePrompt=await alternative.json()
  await page.goto(config.url)
  const originalSet=await(await page.request.get(config.url+'/api/v1/creation-sets/'+config.set_id)).json()
  const originalStyle=await(await page.request.get(config.url+'/api/v1/music/styles/'+config.style_id)).json()
  await worker.evaluate(async origin=>{const tabs=await chrome.tabs.query({url:origin+'/*'});if(tabs.length!==1)throw Error('Unexpected tabs');await chrome.tabs.setZoom(tabs[0].id,2)},config.url)
  await page.waitForFunction(()=>devicePixelRatio===2&&innerWidth===640)
  const fit=async()=>{const dimensions=await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth}));assert(dimensions.scroll<=dimensions.width+1,JSON.stringify(dimensions))}
  await page.getByRole('button',{name:'Texty',exact:true}).first().click()
  const sets=page.locator('section').filter({has:page.getByRole('heading',{name:'Sady pro tvorbu',exact:true})})
  const select=sets.locator('#creation-set-select');await select.locator(`option[value="${config.set_id}"]`).waitFor({state:'attached'});await select.selectOption(config.set_id)
  const preview=sets.getByRole('button',{name:'Připravit náhled'});await preview.focus();await page.keyboard.press('Enter')
  const title=sets.getByRole('heading',{name:'Náhled uložené sady: Syntetická sada · verze 1'});await title.waitFor();assert(await title.evaluate(element=>element===document.activeElement))
  await sets.getByText('Původní pokyn',{exact:true}).waitFor();await sets.getByText('ambient',{exact:true}).waitFor();await fit()
  for(const name of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name}).click();await fit()}
  await sets.getByRole('button',{name:'Použít tyto hodnoty ve formulářích'}).click()
  const textStyle=page.locator('#local-gen-style');await page.waitForFunction(()=>document.querySelector('#local-gen-style')?.value==='Klidně')
  await textStyle.fill('Stručně pro tento návrh');assert.equal(await textStyle.inputValue(),'Stručně pro tento návrh')
  assert.equal(await page.locator('#local-gen-prompt').inputValue(),config.prompt_id)
  assert.match(await page.locator('#local-gen-prompt option:checked').innerText(),/Syntetický prompt · verze 1/)
  await page.getByText('Pro návrh je vybrána verze promptu ze sady.',{exact:false}).waitFor()
  await page.locator('#local-gen-prompt').selectOption(alternativePrompt.id)
  await page.getByText('Pro tento návrh je vybrán jiný prompt; sada zůstává výchozím podkladem.',{exact:false}).waitFor()
  await page.locator('#local-gen-prompt').selectOption(config.prompt_id)
  await page.getByText('Pro návrh je vybrána verze promptu ze sady.',{exact:false}).waitFor()
  page.once('dialog',dialog=>dialog.accept())
  await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  const music=page.locator('section').filter({has:page.getByRole('heading',{name:'Nová hudební úloha',exact:true})})
  const jobStyle=music.getByLabel('Hudební styl',{exact:true});await jobStyle.waitFor();assert.equal(await jobStyle.inputValue(),'ambient')
  await jobStyle.fill('ambient s klavírem');assert.equal(await jobStyle.inputValue(),'ambient s klavírem')
  const savedSet=await (await page.request.get(config.url+'/api/v1/creation-sets/'+config.set_id)).json()
  const savedStyle=await(await page.request.get(config.url+'/api/v1/music/styles/'+config.style_id)).json()
  assert.deepEqual(savedSet,originalSet);assert.deepEqual(savedStyle,originalStyle);assert.equal(savedSet.style_revision_id,savedStyle.id)
  const styles=page.locator('section').filter({has:page.getByRole('heading',{name:'Knihovna hudebních stylů',exact:true})})
  const style=styles.locator('#music-style-library');await style.locator(`option[value="${config.style_id}"]`).waitFor({state:'attached'});await style.selectOption(config.style_id)
  const instruction=styles.getByLabel('Zadání pro engine');await instruction.focus();assert(await instruction.evaluate(element=>element===document.activeElement));assert.equal(await instruction.inputValue(),'ambient');await fit()
  for(const name of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name}).click();await fit()}
  console.log(JSON.stringify({ok:true,zoom:200,css_width:640,real_local_api:true,synthetic_set_and_style:true,one_job_override_without_submission:true,alternate_prompt_label:true,keyboard:true,both_themes:true,whole_page_no_horizontal_overflow:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});for(const path of [dir,ext,profile])rmSync(path,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
