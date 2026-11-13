// Disposable browser/MCP fixture; never connects to an existing NewsRS instance.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync,readFileSync,writeFileSync,unlinkSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function scenario(browser,action){
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-track-review-'))
 const server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_track_review_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x)
 try{
  const config=await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Fixture timed out: '+stderr)),30000);const lines=readline.createInterface({input:server.stdout});lines.once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line))}catch(e){reject(e)}});server.once('exit',()=>{clearTimeout(timer);reject(Error('Fixture exited: '+stderr))})})
  const {origin,request_id:id,track_id}=config
  const page=await browser.newPage({viewport:{width:390,height:850}})
  try{
   const missingTrack=route=>route.fulfill({status:503,json:{detail:'synthetic unavailable'}})
   if(action==='accept')await page.route(`**/api/v1/tracks?artifact_id=${track_id}`,missingTrack)
   await page.goto(origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
   const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Potvrzování agentních rozhodnutí',exact:true})})
   const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:id})}),button=row.getByRole('button',{name:action==='reject'?'Zamítnout návrh':'Provést návrh'})
   await button.waitFor()
   if(action==='accept'){
    await row.getByText('Podrobnosti skladby se nepodařilo načíst',{exact:false}).waitFor();assert(await button.isDisabled());await page.unroute(`**/api/v1/tracks?artifact_id=${track_id}`,missingTrack)
    const stale=async route=>{const response=await route.fetch(),values=await response.json();values[0].source_current=false;await route.fulfill({json:values})}
    await page.route(`**/api/v1/tracks?artifact_id=${track_id}`,stale);await panel.getByRole('button',{name:'Obnovit stav'}).click();await row.getByText('Rozhodnutí, soubor, zdroj nebo text nejsou',{exact:false}).waitFor();assert(await button.isDisabled());await page.unroute(`**/api/v1/tracks?artifact_id=${track_id}`,stale)
    const file=path.join(dir,'music-artifacts',`${track_id}.wav`),bytes=readFileSync(file);unlinkSync(file)
    await panel.getByRole('button',{name:'Obnovit stav'}).click();await row.getByText('soubor při kontrole nenalezen',{exact:false}).waitFor();assert(await button.isDisabled());writeFileSync(file,bytes)
    await panel.getByRole('button',{name:'Obnovit stav'}).click()
   }
   await button.click({trial:true})
   const duplicateList='**/api/v1/agent-reviews/requests?limit=100'
   const duplicate=async route=>{const response=await route.fetch(),items=await response.json();assert(items.length);await route.fulfill({json:[...items,items[0]]})}
   await page.route(duplicateList,duplicate);await panel.getByRole('button',{name:'Obnovit stav'}).click()
   await panel.getByText('Odpověď serveru není platná.').waitFor()
   assert(await panel.getByLabel('Rozhodnutí agenta o skladbách').isDisabled())
   if(await row.count()){assert(await row.getByRole('button',{name:'Provést návrh'}).isDisabled());assert(await row.getByRole('button',{name:'Zamítnout návrh'}).isDisabled())}
   const pendingRequest=await(await page.request.get(`${origin}/api/v1/agent-reviews/requests/${id}`)).json();assert.equal(pendingRequest.status,'pending')
   await page.unroute(duplicateList,duplicate);await panel.getByRole('button',{name:'Obnovit stav'}).click();await button.click({trial:true})
   for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name:theme}).click();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))}
   const accept=`**/api/v1/agent-reviews/requests/${id}/${action==='reject'?'reject':'accept'}`
   const malformed=route=>route.fulfill({status:200,json:{status:'accepted'}})
   await page.route(accept,malformed);page.once('dialog',d=>d.accept());await button.click();await panel.getByText('Ověřte výsledek žádosti',{exact:false}).waitFor();await page.unroute(accept,malformed)
   await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Žádost stále čeká',{exact:false}).waitFor()
   page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Ukončit sledování'}).click();await panel.getByRole('button',{name:'Obnovit stav'}).click();await button.click({trial:true})
   await page.route(accept,async route=>{const r=await route.fetch();assert.equal(r.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost reply'}})})
   page.once('dialog',d=>d.accept());await button.focus();await page.keyboard.press('Enter');await panel.getByText('Ověřte výsledek žádosti',{exact:false}).waitFor();await page.unroute(accept)
   await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
   assert(await panel.getByLabel('Rozhodnutí agenta o skladbách').isDisabled())
   const lookup=`**/api/v1/agent-reviews/requests/${id}`
   const missing=route=>route.fulfill({status:404,json:{detail:'synthetic missing'}})
   await page.route(lookup,missing);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,missing)
   const forged=async route=>{const r=await route.fetch(),v=await r.json();v.artifact_id='00000000-0000-0000-0000-000000000000';await route.fulfill({json:v})}
   await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
   await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText(action==='reject'?'Návrh byl zamítnut bez změny skladby.':'Návrh byl proveden.',{exact:false}).waitFor()
   const decisions=await(await page.request.get(`${origin}/api/v1/tracks/${track_id}/decisions`)).json();assert.equal(decisions.length,action==='reject'?0:1);if(action!=='reject')assert.equal(decisions[0].decision,'approved')
   await page.evaluate(()=>sessionStorage.setItem('newsrs-track-review-tracking-v1','{invalid'));await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
   await panel.getByText('Uložené sledování nelze přečíst',{exact:false}).waitFor();assert(await panel.getByLabel('Rozhodnutí agenta o skladbách').isDisabled())
   page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
   console.log(JSON.stringify({action,ok:true,real_mcp:true,lost_reply:true,malformed:true,forged:true,reload:true,keyboard:true,viewport:390}))
  }finally{await page.close()}
 }finally{server.kill('SIGTERM');await new Promise(resolve=>server.once('exit',resolve));rmSync(dir,{recursive:true,force:true})}
}
async function main(){if(process.argv[2]!=='--run-disposable-browser')throw Error('Explicit disposable run required');const actions=['accept','reject'];if(process.argv[3]&&!actions.includes(process.argv[3]))throw Error('Invalid action');const browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']});try{for(const action of process.argv[3]?[process.argv[3]]:actions)await scenario(browser,action)}finally{await browser.close()}}
main().catch(e=>{console.error(e);process.exitCode=1})
