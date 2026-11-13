#!/usr/bin/env node
// Called only by the disposable integration test with its loopback server.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const [flag,origin,id,chrome,action='start']=process.argv.slice(2)
 if(flag!=='--isolated-test-server'||!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||!/^[a-f0-9-]{36}$/.test(id)||!chrome?.startsWith('/')||!['start','stop'].includes(action))throw Error('Expected isolated test server')
 const browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(origin)
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Obrazová média a scény'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní ovládání obrazového mostu'})})
  const row=panel.locator('li').filter({hasText:id});await row.getByText(`${action==='start'?'Aktuální scéna':'Naposledy načtená scéna'}: Test · verze 1.`,{exact:action==='start'}).waitFor()
  if(action==='stop') await row.getByText('Most nyní nabízí scénu',{exact:false}).waitFor()
  const permit=row.getByRole('button',{name:'Povolit',exact:true});await permit.focus();await page.keyboard.press('Enter')
  assert(await row.getByRole('button',{name:'Zpět'}).evaluate(el=>el===document.activeElement))
  await row.getByRole('button',{name:'Potvrdit povolení'}).focus();await page.keyboard.press('Enter')
  await panel.getByText('Návrh byl schválen. Agent jej musí ještě provést.').waitFor()
  const heading=panel.getByRole('heading',{name:'Agentní ovládání obrazového mostu'})
  await page.waitForFunction(el=>el===document.activeElement,await heading.elementHandle())
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
