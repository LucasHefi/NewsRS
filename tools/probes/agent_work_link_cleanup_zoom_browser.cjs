// Actual Chromium zoom against disposable local data; no user files.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
const {spawn}=require('node:child_process'),{mkdtempSync,rmSync,writeFileSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable run')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-work-link-browser-')),ext=mkdtempSync(path.join(tmpdir(),'newsrs-zoom-extension-')),profile=mkdtempSync(path.join(tmpdir(),'newsrs-zoom-profile-'))
 writeFileSync(path.join(ext,'manifest.json'),JSON.stringify({manifest_version:3,name:'NewsRS test zoom',version:'1.0',permissions:['tabs'],background:{service_worker:'worker.js'}}))
 writeFileSync(path.join(ext,'worker.js'),'chrome.runtime.onInstalled.addListener(() => {});')
 const server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_work_link_cleanup_browser_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x);let browser
 try{
  const c=await new Promise((ok,bad)=>{const timer=setTimeout(()=>bad(Error('fixture timeout '+stderr)),60000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{ok(JSON.parse(line))}catch(e){bad(e)}});server.once('exit',()=>{clearTimeout(timer);bad(Error('fixture exit '+stderr))})})
  browser=await chromium.launchPersistentContext(profile,{headless:true,executablePath:'/home/jolanda/.cache/ms-playwright/chromium-1248/chrome-linux64/chrome',viewport:{width:1280,height:850},ignoreDefaultArgs:['--disable-extensions'],args:['--no-sandbox','--disable-extensions-except='+ext,'--load-extension='+ext]})
  const worker=browser.serviceWorkers()[0]||await browser.waitForEvent('serviceworker',{timeout:15000}),page=await browser.newPage();await page.goto(c.url)
  await worker.evaluate(async origin=>{const tabs=await chrome.tabs.query({url:origin+'/*'});if(tabs.length!==1)throw Error('Unexpected tabs');await chrome.tabs.setZoom(tabs[0].id,2)},c.url)
  await page.waitForFunction(()=>devicePixelRatio===2&&innerWidth===640);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní úklid pracovních odkazů skladeb',exact:true})})
  const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:c.request_id})});await row.waitFor()
  const fit=async()=>assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))
  await fit();const action=row.getByRole('button',{name:'Odstranit pracovní odkaz'});await action.focus();await page.keyboard.press('Enter')
  const group=panel.getByRole('group',{name:'Potvrzení odstranění pracovního odkazu'});await group.waitFor()
  assert(await group.getByRole('button',{name:'Zpět k návrhu'}).evaluate(el=>el===document.activeElement));await fit()
  for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name:theme}).click();await fit()}
  await group.getByRole('button',{name:'Potvrdit odstranění'}).focus();await page.keyboard.press('Enter')
  await panel.getByText('Pracovní odkaz byl odstraněn.').waitFor();await fit()
  console.log(JSON.stringify({ok:true,zoom:200,css_width:640,synthetic_data:true,keyboard:true,both_themes:true,no_horizontal_overflow:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(ok=>{if(server.exitCode!==null)return ok();server.once('exit',ok);setTimeout(ok,5000)});for(const p of [dir,ext,profile])rmSync(p,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
