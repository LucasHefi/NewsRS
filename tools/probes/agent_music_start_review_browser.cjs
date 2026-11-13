// Disposable browser/MCP fixture; never connects to an existing NewsRS instance.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function scenario(browser,action){
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-music-start-'))
 const server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_music_start_review_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x)
 try{
  const config=await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Fixture timed out: '+stderr)),30000);const lines=readline.createInterface({input:server.stdout});lines.once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line))}catch(e){reject(e)}});server.once('exit',()=>{clearTimeout(timer);reject(Error('Fixture exited: '+stderr))})})
  const {origin,request_id:id}=config
  const page=await browser.newPage({viewport:{width:390,height:850}})
  try{
   await page.goto(origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
   const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní spuštění hudební úlohy',exact:true})})
   const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:id})}),button=row.getByRole('button',{name:action==='reject'?'Zamítnout':'Povolit spuštění'})
   await button.waitFor();await page.waitForFunction(el=>!el.disabled,await button.elementHandle())
   const duplicate=async route=>{const response=await route.fetch(),value=await response.json();assert(value.length);await route.fulfill({json:[...value,value[0]]})}
   await page.route('**/api/v1/agent-music-start/requests',duplicate)
   await panel.getByRole('button',{name:'Obnovit stav'}).click();await panel.getByRole('alert').filter({hasText:'Neplatná odpověď serveru.'}).waitFor()
   assert(await button.count()===0||await button.isDisabled());assert.equal((await(await page.request.get(`${origin}/api/v1/agent-music-start/requests/${id}`)).json()).status,'pending')
   await page.unroute('**/api/v1/agent-music-start/requests',duplicate);await panel.getByRole('button',{name:'Obnovit stav'}).click()
   await button.waitFor();await page.waitForFunction(el=>!el.disabled,await button.elementHandle())
   for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name:theme}).click();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))}
   const accept=`**/api/v1/agent-music-start/requests/${id}/${action==='reject'?'reject':'accept'}`
   const malformed=route=>route.fulfill({status:200,json:{status:'accepted'}})
   await page.route(accept,malformed);await button.click();await panel.getByRole('button',{name:action==='reject'?'Potvrdit zamítnutí':'Potvrdit spuštění'}).click();await panel.getByText('Ověřte výsledek žádosti',{exact:false}).waitFor();await page.unroute(accept,malformed)
   await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Žádost stále čeká',{exact:false}).waitFor()
   page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Ukončit sledování'}).click();await panel.getByRole('button',{name:'Obnovit stav'}).click();await page.waitForFunction(el=>!el.disabled,await button.elementHandle())
   await page.route(accept,async route=>{const r=await route.fetch();assert.equal(r.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost reply'}})})
   await button.focus();await page.keyboard.press('Enter');await panel.getByRole('button',{name:action==='reject'?'Potvrdit zamítnutí':'Potvrdit spuštění'}).click();await panel.getByText('Ověřte výsledek žádosti',{exact:false}).waitFor();await page.unroute(accept)
   await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
   assert(await panel.getByLabel('Spuštění úlohy agentem').isDisabled())
   const lookup=`**/api/v1/agent-music-start/requests/${id}`
   const missing=route=>route.fulfill({status:404,json:{detail:'synthetic missing'}})
   await page.route(lookup,missing);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,missing)
   const forged=async route=>{const r=await route.fetch(),v=await r.json();v.job_id='00000000-0000-0000-0000-000000000000';await route.fulfill({json:v})}
   await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
   if(action==='accept'){
    const saved=await page.evaluate(()=>sessionStorage.getItem('newsrs-music-start-review-v1'))
    for(const [status,result,message] of [['dispatching',null,'Agent předává úlohu; výsledek zatím není známý.'],['launched',null,'Proces byl vytvořen; skutečné spuštění generování sledujte ve frontě.'],['uncertain',null,'Výsledek předání úlohy je nejistý.']]){
     const simulate=async route=>{const response=await route.fetch(),v=await response.json();v.status=status;v.started_at=v.created_at+1;v.deadline=v.created_at+301;v.resolved_at=status==='dispatching'?null:v.created_at+2;await route.fulfill({json:v})}
     await page.route(lookup,simulate);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText(message,{exact:true}).waitFor();await page.unroute(lookup,simulate)
     await page.evaluate(value=>sessionStorage.setItem('newsrs-music-start-review-v1',value),saved);await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
    }
   }
   await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText(action==='reject'?'Žádost byla zamítnuta.':'Návrh byl schválen. Agent jej musí ještě předat.',{exact:false}).waitFor()
   const current=await(await page.request.get(`${origin}/api/v1/agent-music-start/requests/${id}`)).json();assert.equal(current.status,action==='reject'?'rejected':'approved');assert.equal(current.started_at,null)
   await page.evaluate(()=>sessionStorage.setItem('newsrs-music-start-review-v1','{invalid'));await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Skladby, modely a generování'}).click()
   await panel.getByText('Uložené sledování nelze přečíst',{exact:false}).waitFor();assert(await panel.getByLabel('Spuštění úlohy agentem').isDisabled())
   page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
   console.log(JSON.stringify({action,ok:true,real_mcp:true,lost_reply:true,malformed:true,forged:true,reload:true,keyboard:true,viewport:390}))
  }finally{await page.close()}
 }finally{server.kill('SIGTERM');await new Promise(resolve=>server.once('exit',resolve));rmSync(dir,{recursive:true,force:true})}
}
async function main(){if(process.argv[2]!=='--run-disposable-browser')throw Error('Explicit disposable run required');const actions=['accept','reject'];if(process.argv[3]&&!actions.includes(process.argv[3]))throw Error('Invalid action');const browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']});try{for(const action of process.argv[3]?[process.argv[3]]:actions)await scenario(browser,action)}finally{await browser.close()}}
main().catch(e=>{console.error(e);process.exitCode=1})
