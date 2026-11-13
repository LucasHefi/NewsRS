#!/usr/bin/env node
// Synthetic responses only; does not access or revoke a real login.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser and Chromium')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-remaining-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'playlist_remaining_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Fixture timeout')),60000)
   server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Fixture exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}}),id='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',session='b'.repeat(32),instance='c'.repeat(32)
  let status='pending',revision=1
  const proposal={request_id:id,action:'revoke',session_id:session,instance_id:instance,revision:1}
  const review=()=>({proposal,status,policy_revision:0,expires_at:Date.now()/1000+300})
  await page.route('**/auth/status',r=>r.fulfill({json:{enabled:true}}))
  await page.route('**/api/v1/agent-sessions/**',async r=>{
   const url=new URL(r.request().url()),path=url.pathname
   if(path.endsWith('/settings'))return r.fulfill({json:{revision:0,mode:'review'}})
   if(path.endsWith('/current'))return r.fulfill({json:{instance_id:instance,revision,sessions:[{id:session,age_seconds:10,idle_seconds:2}],observed_at:Date.now()/1000}})
   if(path.endsWith('/requests'))return r.fulfill({json:url.searchParams.get('status')===status?[review()]:[]})
   if(path.endsWith('/accept')){status='approved';return r.fulfill({json:review()})}
   if(path.endsWith('/dispatch')){status='completed';return r.fulfill({json:review()})}
   return r.fulfill({status:404,json:{detail:'test'}})
  })
  await page.goto(config.url);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Zálohy, přístup a místní nastavení'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní správa přihlášení'})})
  const row=panel.locator('li').filter({hasText:id});await row.getByText('Relace a verze při kontrole odpovídají',{exact:false}).waitFor()
  await row.getByRole('button',{name:'Povolit',exact:true}).focus();await page.keyboard.press('Enter')
  assert(await row.getByRole('button',{name:'Zpět'}).evaluate(el=>el===document.activeElement))
  revision=2;await row.getByText('Stav se změnil nebo zastaral',{exact:false}).waitFor({timeout:10000})
  assert(await row.getByRole('button',{name:'Potvrdit'}).isDisabled())
  revision=1;await row.getByText('Relace a verze při kontrole odpovídají',{exact:false}).waitFor({timeout:10000})
  await row.getByRole('button',{name:'Potvrdit'}).focus();await page.keyboard.press('Enter')
  await panel.getByText('Návrh byl povolen',{exact:false}).waitFor()
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth))
  console.log(JSON.stringify({ok:true,keyboard:true,stale_confirmation_disabled:true,viewport_width:390,synthetic:true}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
