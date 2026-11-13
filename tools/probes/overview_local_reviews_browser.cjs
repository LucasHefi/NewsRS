// Disposable local data; ACE request created by actual MCP; all three journals and local API are real.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable fixture')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-ace-review-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/overview_local_reviews_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='',browser;server.stderr.on('data',x=>stderr+=x)
 try{
  const config=await new Promise((ok,bad)=>{const timer=setTimeout(()=>bad(Error('Fixture timed out: '+stderr)),30000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{ok(JSON.parse(line))}catch(e){bad(e)}});server.once('exit',()=>{clearTimeout(timer);bad(Error('Fixture exited: '+stderr))})})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']});const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(config.origin);const panel=page.locator('section.overview-priority')
  const ace=panel.getByRole('button',{name:'Zkontrolovat žádosti: Nastavení ACE-Step'}),dataset=panel.getByRole('button',{name:'Zkontrolovat žádosti: Výběr dat pro další spuštění'}),plugin=panel.getByRole('button',{name:'Zkontrolovat žádosti: Správa textových pluginů'})
  await Promise.all([ace.waitFor(),dataset.waitFor(),plugin.waitFor()]);assert.match(await dataset.locator('..').innerText(),/Výběr dat pro další spuštění: 1/)
  assert.match(await ace.locator('..').innerText(),/místní evidence této instance/)
  await ace.focus();await page.keyboard.press('Enter');await page.waitForFunction(()=>document.activeElement?.id==='agent-ace-settings');await page.getByText(config.request_id,{exact:true}).waitFor({timeout:8000}).catch(async e=>{throw Error(e.message+' panel='+await page.locator('section').filter({has:page.locator('#agent-ace-settings')}).innerText())})
  await page.getByRole('button',{name:'Přehled',exact:true}).first().click();await dataset.waitFor();await dataset.focus();await page.keyboard.press('Enter');await page.waitForFunction(()=>document.activeElement?.id==='agent-dataset-heading');await page.getByText(config.dataset_id,{exact:true}).waitFor({timeout:10000})
  await page.getByRole('button',{name:'Přehled',exact:true}).first().click();await plugin.waitFor();await plugin.focus();await page.keyboard.press('Enter');await page.waitForFunction(()=>document.activeElement?.id==='agent-plugin-heading');await page.getByText(config.plugin_id,{exact:true}).waitFor({timeout:10000})
  await page.getByRole('button',{name:'Přehled',exact:true}).first().click();await dataset.waitFor();await dataset.focus()
  const actual=await(await page.request.get(config.origin+'/api/v1/agent-dataset-selection/requests')).json();assert.equal(actual.length,2);const one=actual.find(x=>x.status==='pending');await page.route('**/api/v1/agent-dataset-selection/requests',route=>route.fulfill({json:[one,one]}));await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await panel.getByText('místní žádosti: výběr dat',{exact:false}).waitFor();await panel.getByRole('status').filter({hasText:'Stav se změnil nebo jej nelze ověřit.'}).waitFor();assert(await dataset.evaluate(el=>el===document.activeElement))
  await page.keyboard.press('Tab');await dataset.waitFor({state:'detached'})
  await page.unroute('**/api/v1/agent-dataset-selection/requests');await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));await dataset.waitFor()
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))
  console.log(JSON.stringify({ok:true,real_mcp_ace_proposal:true,real_three_journals:true,pending_only:true,focus_navigation:true,malformed_list_unknown:true,focused_entry_retained:true,recovery:true,viewport:390}))
 }finally{if(browser)await browser.close();if(server.exitCode===null&&server.signalCode===null){const stopped=new Promise(ok=>server.once('exit',ok));server.kill('SIGTERM');await stopped}rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
