// Runs only against a disposable local fixture; response corruption is synthetic.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable browser')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-lyric-review-'))
 const server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_lyric_review_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x)
 let browser
 try{
  const config=await new Promise((ok,bad)=>{const timer=setTimeout(()=>bad(Error('Fixture timed out: '+stderr)),30000);const lines=readline.createInterface({input:server.stdout});lines.once('line',line=>{clearTimeout(timer);try{ok(JSON.parse(line))}catch(e){bad(e)}});server.once('exit',()=>{clearTimeout(timer);bad(Error('Fixture exited: '+stderr))})})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']})
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zprávy a texty'}).click()
  const cases=[['Agentní změny zdrojů','Změny zdrojů navržené agentem','agent-feed-updates'],['Agentní pravidla výběru zpráv','Změny pravidel výběru navržené agentem','agent-feed-rules'],['Agentní načítání zdrojů','Agentní načítání zdrojů','agent-feed-refresh'],['Agentní odstranění zdrojů','Odstraňování zdrojů navržené agentem','agent-feed-deletes'],['Agentní rozhodnutí o sporných položkách','Rozhodnutí o sporných položkách navržená agentem','agent-feed-conflicts']]
  for(const [title,label,endpoint] of cases){
   const panel=page.locator('section').filter({has:page.getByRole('heading',{name:title,exact:true})}),select=panel.getByLabel(label),save=panel.getByRole('button',{name:'Uložit pravidlo'});await select.waitFor()
   assert.equal(await select.inputValue(),'review');await select.selectOption('direct')
   const route=`**/api/v1/${endpoint}/settings`,corrupt=async route=>{const response=await route.fetch(),value=await response.json();assert.equal(value.mode,'direct');value.revision--;await route.fulfill({json:value})}
   await page.route(route,corrupt);await save.click();await panel.getByText('Výsledek nastavení nelze ověřit.',{exact:false}).waitFor();assert(await select.isDisabled())
   const actual=await(await page.request.get(`${config.origin}/api/v1/${endpoint}/settings`)).json();assert.equal(actual.mode,'direct');assert.equal(actual.revision,1)
   await page.unroute(route,corrupt);await panel.getByRole('button',{name:'Obnovit stav'}).click();await page.waitForFunction(el=>!el.disabled,await select.elementHandle());assert.equal(await select.inputValue(),'direct')
   await select.selectOption('review');await save.click();await panel.getByText('Nastavení uloženo.').waitFor();const restored=await(await page.request.get(`${config.origin}/api/v1/${endpoint}/settings`)).json();assert.equal(restored.mode,'review');assert.equal(restored.revision,2)
   const id='10000000-0000-4000-8000-000000000001',feed='20000000-0000-4000-8000-000000000002',conflict='30000000-0000-4000-8000-000000000003',token='a'.repeat(64)
   const base={id,feed_id:feed,expected_version:0,expected_rule_revision:0,policy_revision:2,status:'pending'}
   const snapshot={title:'Testovací zdroj',url:'https://example.invalid/rss',enabled:true,rule_enabled:false,rule_terms:[],rule_max_age_hours:null}
   const items={
    'agent-feed-updates':{...base,title:'Testovací návrh',url:snapshot.url,enabled:true,refresh_interval_minutes:null},
    'agent-feed-rules':{...base,enabled:false,terms:[],max_age_hours:null},
    'agent-feed-refresh':{...base,snapshot,expires_at:new Date(Date.now()+60000).toISOString()},
    'agent-feed-deletes':{...base,snapshot:{...snapshot,source_created_at:new Date().toISOString()}},
    'agent-feed-conflicts':{id,feed_id:feed,conflict_id:conflict,action:'skip',expected_token:token,article_id:null,expected_revision_id:null,policy_revision:2,status:'pending',comparison:null,context:{feed_id:feed,conflict_id:conflict,feed_title:snapshot.title,feed_url:snapshot.url,state:'pending',token,snapshot:{item:{title:'Zpráva',summary:null,url:null,external_id:null,published_at:null},candidates:[]}}}
   }
   let state='single';const listRoute=endpoint==='agent-feed-refresh'?`**/api/v1/${endpoint}/requests?status=*`:`**/api/v1/${endpoint}/requests?limit=100`
   const synthetic=route=>{const approved=route.request().url().includes('status=approved');let rows=approved?[]:[items[endpoint]];if(state==='duplicate'&&!approved)rows=[items[endpoint],items[endpoint]];if(state==='cross'&&approved)rows=[{...items[endpoint],status:'approved'}];return route.fulfill({json:rows})}
   await page.route(listRoute,synthetic);await panel.getByRole('button',{name:'Obnovit stav'}).click();const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:id})});await row.waitFor();assert(await select.isEnabled())
   state='duplicate';await panel.getByRole('button',{name:'Obnovit stav'}).click();await panel.getByText('Odpověď serveru není platná.').waitFor();assert(await select.isDisabled())
   if(endpoint==='agent-feed-refresh'){
    state='single';await panel.getByRole('button',{name:'Obnovit stav'}).click();await row.waitFor();await page.waitForFunction(el=>!el.disabled,await select.elementHandle())
    state='cross';await panel.getByRole('button',{name:'Obnovit stav'}).click();await panel.getByText('Odpověď serveru není platná.').waitFor();assert(await select.isDisabled())
   }
   await page.unroute(listRoute,synthetic);await panel.getByRole('button',{name:'Obnovit stav'}).click();await page.waitForFunction(el=>!el.disabled,await select.elementHandle());assert.equal(await row.count(),0)
   console.log(JSON.stringify({endpoint,stale_response_rejected:true,actual_state_recovered:true,valid_change:true}))
  }
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(ok=>server.once('exit',ok));rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
