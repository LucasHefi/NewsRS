#!/usr/bin/env node
// Connect only to the private, disposable test fixture supplied by pytest.
const {chromium}=require('playwright'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict')
async function main(){
 const [flag,dir,chrome]=process.argv.slice(2),root=fs.realpathSync(dir||'/')
 if(flag!=='--disposable-test-data'||!root.startsWith(fs.realpathSync(os.tmpdir())+path.sep)||!path.basename(root).startsWith('newsrs-session-real-')||!chrome?.startsWith('/'))throw Error('Expected isolated fixture')
 const config=JSON.parse(fs.readFileSync(path.join(root,'fixture.json'),'utf8'))
 if(!Number.isInteger(config.port)||config.port<1024||config.port>65535||!/^[A-Za-z0-9_-]{43}$/.test(config.cookie))throw Error('Invalid fixture')
 const browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
 try{
  const context=await browser.newContext({viewport:{width:390,height:850}})
  await context.addCookies([{name:'__Host-newsrs-session',value:config.cookie,url:'https://newsrs.localhost/',secure:true,httpOnly:true,sameSite:'Strict'}])
  const page=await context.newPage()
  await page.route('http://newsrs.localhost:18765/**',async route=>{
   const original=new URL(route.request().url()),headers={...route.request().headers(),host:'newsrs.localhost:18765'}
   const response=await route.fetch({url:`http://127.0.0.1:${config.port}${original.pathname}${original.search}`,headers})
   await route.fulfill({response})
  })
  await page.goto('http://newsrs.localhost:18765/')
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().click()
  await page.getByRole('button',{name:'Agentní žádosti',exact:true}).click()
  await page.locator('details.agent-review-group > summary').filter({hasText:'Zálohy, přístup a místní nastavení'}).click()
  fs.writeFileSync(path.join(root,'browser-ready'),'ready',{mode:0o600})
  const requestFile=path.join(root,'request-id')
  for(let n=0;n<600&&!fs.existsSync(requestFile);n++)await new Promise(resolve=>setTimeout(resolve,100))
  const id=fs.readFileSync(requestFile,'utf8').trim();if(!/^[a-f0-9-]{36}$/.test(id))throw Error('Invalid request')
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní správa přihlášení'})})
  await panel.getByRole('button',{name:'Obnovit stav'}).click()
  const row=panel.locator('li').filter({hasText:id})
  await row.getByText('Relace a verze při kontrole odpovídají',{exact:false}).waitFor()
  await row.getByRole('button',{name:'Povolit',exact:true}).focus();await page.keyboard.press('Enter')
  assert(await row.getByRole('button',{name:'Zpět'}).evaluate(el=>el===document.activeElement))
  await row.getByRole('button',{name:'Potvrdit'}).focus();await page.keyboard.press('Enter')
  await panel.getByText('Návrh byl povolen',{exact:false}).waitFor()
  await page.waitForTimeout(8000)
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
