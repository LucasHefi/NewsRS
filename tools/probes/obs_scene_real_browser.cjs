const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const [origin,id,action]=process.argv.slice(2)
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||!/^[-a-f0-9]{36}$/.test(id||'')||!['accept','reject'].includes(action))throw Error('Expected isolated fixture')
 const browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--disable-background-networking']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(origin)
  const open=async()=>{await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.getByRole('button',{name:'Agentní žádosti',exact:true}).click();await page.locator('details.agent-review-group > summary').filter({hasText:'Vysílání a OBS'}).click();return page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní ovládání scén OBS',exact:true})})}
  let panel=await open();const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:id})});try{await row.waitFor({timeout:10000})}catch{throw Error('Request not visible: '+(await panel.innerText()).slice(0,1200))}
  let calls=0
  await page.route(`**/api/v1/agent-scene-control/requests/${id}/${action}`,async route=>{calls++;const response=await route.fetch();const data=await response.json();data.id='00000000-0000-4000-8000-000000000000';await route.fulfill({response,json:data})})
  page.once('dialog',d=>d.accept());const button=row.getByRole('button',{name:action==='accept'?'Povolit agentovi změnu':'Zamítnout návrh'});await button.focus();await page.keyboard.press('Enter')
  await panel.getByText('Odpověď žádosti nelze ověřit.',{exact:false}).waitFor();assert.equal(calls,1)
  await page.reload();panel=await open();await panel.getByText('Sledování zůstane po obnovení této karty.',{exact:false}).waitFor()
  const lookup=panel.getByRole('button',{name:'Ověřit výsledek žádosti'});await page.waitForFunction(el=>!el.disabled,await lookup.elementHandle());await lookup.focus();await page.keyboard.press('Enter')
  await panel.getByText(action==='accept'?'schválena; agent ji musí provést':'zamítnuta',{exact:false}).waitFor()
  await page.waitForFunction(()=>document.activeElement?.id==='agent-scene-heading')
  console.log(JSON.stringify({ok:true,action,corrupt_response_detected:true,reload_recovered:true,keyboard:true,focus_restored:true,viewport_width:390}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
