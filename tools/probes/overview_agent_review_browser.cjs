#!/usr/bin/env node
// Real local API and real MCP-created proposals, isolated synthetic data.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-scene-review-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'agent_scene_library_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('fixture timeout')),90000);server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);bad(Error('fixture exit '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox']})
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.origin)
  const priority=page.locator('section.overview-priority'),entry=priority.locator('li').filter({hasText:'Agentní žádosti – Změny uložených scén: 2'})
  const action=entry.getByRole('button',{name:'Zkontrolovat žádosti: Změny uložených scén',exact:true});await action.waitFor();await action.focus();await page.keyboard.press('Enter')
  const heading=page.getByRole('heading',{name:'Agentní změny uložených scén',exact:true})
  await heading.waitFor();await page.waitForFunction(()=>document.activeElement?.id==='agent-scene-library')
  const reviewPanel=page.locator('section').filter({has:heading});await reviewPanel.getByText(config.request_id,{exact:true}).waitFor()
  await page.getByRole('button',{name:'Přehled',exact:true}).first().click();await action.waitFor()
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().click()
  await page.waitForFunction(()=>document.activeElement?.id==='main')
  assert.equal(await heading.count(),0)
  await page.locator('details.agent-review-group > summary').filter({hasText:'Obrazová média a scény'}).click();await heading.waitFor()
  assert.notEqual(await heading.evaluate(element=>element===document.activeElement),true)
  await page.getByRole('button',{name:'Přehled',exact:true}).first().click();await action.waitFor()
  for(const id of [config.request_id,config.invalid_id])assert.equal((await page.request.post(`${config.origin}/api/v1/agent-scene-library/requests/${id}/reject`)).status(),200)
  await action.click();await heading.waitFor();await reviewPanel.getByText('Žádné čekající návrhy.',{exact:true}).waitFor()
  await page.getByRole('button',{name:'Přehled',exact:true}).first().click()
  await page.route('**/api/v1/agent-review-summary',route=>route.fulfill({json:{observed_at:new Date().toISOString(),coverage:'database_only',counts:[{kind:'unknown',count:1}]}}))
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await priority.getByText('Nelze ověřit:',{exact:false}).waitFor();assert((await priority.innerText()).includes('agentní žádosti'))
  await page.unroute('**/api/v1/agent-review-summary')
  let offset=-31000
  await page.route('**/api/v1/agent-review-summary',route=>route.fulfill({json:{observed_at:new Date(Date.now()+offset).toISOString(),coverage:'database_only',counts:[{kind:'agent-scene-library',count:1}]}}))
  for(const milliseconds of [-31000,3000]) {
   offset=milliseconds;const received=page.waitForResponse(response=>response.url().endsWith('/api/v1/agent-review-summary'));await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));await received
   await priority.getByText('Nelze ověřit:',{exact:false}).waitFor()
   assert.equal(await priority.getByRole('button',{name:'Zkontrolovat žádosti: Změny uložených scén',exact:true}).count(),0)
  }
  await page.unroute('**/api/v1/agent-review-summary')
  let counts=[{kind:'agent-scene-library',count:1}]
  await page.route('**/api/v1/agent-review-summary',route=>route.fulfill({json:{observed_at:new Date().toISOString(),coverage:'database_only',counts}}))
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  const retained=priority.getByRole('button',{name:'Zkontrolovat žádosti: Změny uložených scén',exact:true})
  await retained.waitFor();await retained.focus();counts=[]
  const refreshed=page.waitForResponse(response=>response.url().endsWith('/api/v1/agent-review-summary'))
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));await refreshed
  await priority.getByRole('status').filter({hasText:'Stav se změnil nebo jej nelze ověřit.'}).waitFor()
  assert(await retained.evaluate(element=>element===document.activeElement))
  assert.equal(await retained.getAttribute('aria-describedby'),'agent-scene-library-status')
  await page.keyboard.press('Tab');await retained.waitFor({state:'detached'})
  console.log(JSON.stringify({ok:true,real_mcp_proposals:true,keyboard_navigation:true,focus_review_heading:true,ordinary_navigation_focus:true,stale_summary_empty:true,malformed_summary_unknown:true,old_and_future_summary_unknown:true,focused_changed_item_retained:true,viewport_width:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
