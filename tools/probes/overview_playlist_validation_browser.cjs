// Disposable overview, malformed preview responses and recovery.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected explicit disposable run')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-overview-empty-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/overview_empty_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x);let browser
 try{
  const c=await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Fixture timeout '+stderr)),60000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line))}catch(e){reject(e)}});server.once('exit',()=>{clearTimeout(timer);reject(Error('Fixture exited '+stderr))})})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']});const page=await browser.newPage({viewport:{width:390,height:850}})
  const entry=id=>({id,title:'Testovací skladba',duration_seconds:10,approved:true,file_present:true,source_current:true,lyric_current:true}),a=entry('00000000-0000-4000-8000-000000000001'),b=entry('00000000-0000-4000-8000-000000000002')
  let preview={total:2,current_found:true,entries:[a,b]};await page.route('**/api/v1/playlist/preview?**',route=>route.fulfill({json:preview}))
  await page.goto(c.url);const panel=page.locator('section.player-panel'),queue=panel.locator('.queue-empty');await queue.getByText('Testovací skladba',{exact:false}).first().waitFor()
  const refresh=async value=>{preview=value;const response=page.waitForResponse(r=>r.url().includes('/api/v1/playlist/preview?'));await page.evaluate(()=>window.dispatchEvent(new Event('focus')));await response;await page.waitForTimeout(100)}
  await refresh({total:0,current_found:true,entries:[a]});await queue.getByText('Playlist nelze načíst.').waitFor();assert.equal(await queue.getByText('Testovací skladba',{exact:false}).count(),0)
  await refresh({total:2,current_found:true,entries:[a,a]});await queue.getByText('Playlist nelze načíst.').waitFor()
  await refresh({total:0,current_found:false,entries:[]});await queue.getByText('Playlist nelze načíst.').waitFor();assert.equal(await queue.getByText('Aktuální skladba byla z playlistu odebrána.').count(),0)
  await refresh({total:2,current_found:true,entries:[a,b]});await queue.getByText('Testovací skladba',{exact:false}).first().waitFor();assert.equal(await queue.locator('li').count(),2)
  let workflow={selected_articles:0,approved_lyrics:1,lyric_documents:0,track_records:0,playlist_entries:0}
  await page.route('**/api/v1/workflow/status',route=>route.fulfill({json:workflow}))
  const workflowPanel=page.locator('section').filter({has:page.getByRole('heading',{name:'Průběh tvorby',exact:true})})
  const updateWorkflow=async()=>{const response=page.waitForResponse(r=>r.url().endsWith('/api/v1/workflow/status'));await page.evaluate(()=>window.dispatchEvent(new Event('focus')));await response}
  await updateWorkflow();await workflowPanel.getByText('Stav není dostupný',{exact:true}).first().waitFor();assert.equal(await workflowPanel.getByText('Začněte výběrem zprávy.',{exact:false}).count(),0);assert.equal(await workflowPanel.getByText('Zdroj počtů:',{exact:false}).count(),0)
  workflow={...workflow,lyric_documents:1};await updateWorkflow();await workflowPanel.getByText('Schválených textů: 1',{exact:true}).waitFor()
  await workflowPanel.getByText('Zdroj počtů: místní aplikace',{exact:false}).waitFor()
  workflow={...workflow,approved_lyrics:2};await updateWorkflow();await workflowPanel.getByText('Stav není dostupný',{exact:true}).first().waitFor();assert.equal(await workflowPanel.getByText('Zdroj počtů:',{exact:false}).count(),0)
  workflow={...workflow,approved_lyrics:1};await updateWorkflow();await workflowPanel.getByText('Zdroj počtů: místní aplikace',{exact:false}).waitFor()
  for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name:theme}).click();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))}
  const button=queue.getByRole('button',{name:'Otevřít playlist'});await button.focus();await page.keyboard.press('Enter');await page.getByRole('heading',{name:'Pořadí skladeb'}).waitFor()
  console.log(JSON.stringify({ok:true,actual_local_api:true,synthetic_preview:true,inconsistent_count_rejected:true,duplicate_rejected:true,invalid_missing_current_rejected:true,impossible_workflow_rejected:true,workflow_source_time_and_failure:true,recovered:true,keyboard:true,both_themes:true,viewport:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(resolve=>{if(server.exitCode!==null)return resolve();server.once('exit',resolve);setTimeout(resolve,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
