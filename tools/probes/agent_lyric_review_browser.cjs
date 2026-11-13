// Run only against the disposable fixture; the lost response follows a real approval.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const [origin,id,lyric]=process.argv.slice(2)
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||![id,lyric].every(x=>/^[a-f0-9-]{36}$/.test(x||'')))throw Error('Invalid fixture')
 const browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(origin)
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zprávy a texty'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní schvalování textů',exact:true})})
  const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:id})})
  const button=row.getByRole('button',{name:'Schválit text'});await button.waitFor();await expectEnabled(button)
  assert(await row.getByText('Zdroje:',{exact:false}).count())
  for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name:theme}).click();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))}
  const accept=`**/api/v1/agent-lyric-reviews/requests/${id}/accept`
  const malformed=route=>route.fulfill({status:200,json:{status:'accepted'}})
  await page.route(accept,malformed);page.once('dialog',d=>d.accept());await button.click()
  await panel.getByText('Ověřte výsledek žádosti',{exact:false}).waitFor();await page.unroute(accept,malformed)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click()
  await panel.getByText('Žádost stále čeká',{exact:false}).waitFor()
  page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Ukončit sledování'}).click()
  await panel.getByRole('button',{name:'Obnovit stav'}).click();await expectEnabled(button)
  await page.route(accept,async route=>{const r=await route.fetch();assert.equal(r.status(),200);await route.fulfill({status:503,json:{detail:'synthetic lost reply'}})})
  page.once('dialog',d=>d.accept());await button.focus();await page.keyboard.press('Enter')
  await panel.getByText('Ověřte výsledek žádosti',{exact:false}).waitFor();await page.unroute(accept)
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zprávy a texty'}).click()
  await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
  assert(await panel.getByLabel('Schvalování textů agentem').isDisabled())
  const lookup=`**/api/v1/agent-lyric-reviews/requests/${id}`
  const missing=route=>route.fulfill({status:404,json:{detail:'synthetic missing'}})
  await page.route(lookup,missing);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click()
  await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,missing)
  const forged=async route=>{const r=await route.fetch(),v=await r.json();v.document_id='00000000-0000-0000-0000-000000000000';await route.fulfill({json:v})}
  await page.route(lookup,forged);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click()
  await panel.getByText('Výsledek žádosti nelze ověřit; sledování pokračuje.').waitFor();await page.unroute(lookup,forged)
  await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await panel.getByText('text byl schválen',{exact:false}).waitFor()
  const current=await (await page.request.get(`${origin}/api/v1/lyrics/${lyric}`)).json();assert.equal(current.current.status,'approved')
  await page.evaluate(()=>sessionStorage.setItem('newsrs-lyric-review-tracking-v1','{invalid'))
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zprávy a texty'}).click()
  await panel.getByText('Uložené sledování nelze přečíst',{exact:false}).waitFor();assert(await panel.getByLabel('Schvalování textů agentem').isDisabled())
  page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  console.log(JSON.stringify({ok:true,mcp_request:true,keyboard:true,viewport:390,malformed_reply:true,lost_reply:true,reload:true,forged_result:true}))
 }finally{await browser.close()}
}
async function expectEnabled(button){await button.waitFor({state:'visible'});await button.page().waitForFunction(el=>!el.disabled,await button.elementHandle())}
main().catch(e=>{console.error(e);process.exitCode=1})
