// Disposable fixture; proves lazy loading, focus, section navigation and preservation of an unsaved selection.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable fixture')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-ace-review-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/overview_local_reviews_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='',browser;server.stderr.on('data',x=>stderr+=x)
 try{
  const config=await new Promise((ok,bad)=>{const timer=setTimeout(()=>bad(Error('Fixture timeout '+stderr)),30000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);ok(JSON.parse(line))});server.once('exit',()=>bad(Error('Fixture exited '+stderr)))})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']});const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.origin)
  let calls=[];page.on('request',r=>{if(new URL(r.url()).pathname.startsWith('/api/v1/'))calls.push(new URL(r.url()).pathname)})
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.getByRole('button',{name:'Agentní žádosti',exact:true}).click();await page.waitForTimeout(3000)
  assert(!calls.some(x=>x.startsWith('/api/v1/agent-vst3-render/')));assert(!calls.includes('/api/v1/agent-acestep-settings/settings'))
  const group=page.locator('details.agent-review-group').filter({has:page.locator('summary').filter({hasText:'Skladby, modely a generování'})}),summary=group.locator('summary')
  assert.equal(await group.getAttribute('open'),null);await summary.focus();await page.keyboard.press('Enter');await page.waitForFunction(el=>el.open,await group.elementHandle())
  const ace=group.locator('section').filter({has:page.getByRole('heading',{name:'Agentní nastavení ACE-Step',exact:true})}),policy=ace.getByLabel('Změny nastavení agentem')
  await policy.waitFor();await ace.getByText(config.request_id,{exact:true}).waitFor();await policy.selectOption('direct');assert.equal(await policy.inputValue(),'direct')
  await page.getByRole('button',{name:'Přehled',exact:true}).first().press('Enter')
  await page.getByRole('heading',{name:'Vítejte ve studiu'}).waitFor()
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().press('Enter')
  await policy.waitFor()
  assert.equal(await policy.inputValue(),'direct')
  const jump=page.getByLabel('Přejít na část stránky');await page.waitForFunction(()=>[...document.querySelectorAll('.section-jump option')].some(x=>x.textContent==='Agentní nastavení ACE-Step'))
  await summary.focus();await page.keyboard.press('Enter');await page.waitForFunction(el=>!el.open,await group.elementHandle());assert(await summary.evaluate(el=>el===document.activeElement))
  await page.waitForFunction(()=>![...document.querySelectorAll('.section-jump option')].some(x=>x.textContent==='Agentní nastavení ACE-Step'))
  await page.keyboard.press('Enter');await policy.waitFor();assert.equal(await policy.inputValue(),'direct');assert.equal((await (await page.request.get(config.origin+'/api/v1/agent-acestep-settings/settings')).json()).mode,'review')
  for(const theme of ['light','dark']){await page.evaluate(t=>document.documentElement.dataset.theme=t,theme);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))}
  assert(await jump.count())
  const targets = [
    ['Zprávy a texty', 'agent-feed-updates'],
    ['Playlist a místní přehrávání', 'agent-playlist-heading'],
    ['Skladby, modely a generování', 'agent-ace-settings'],
    ['Zpracování a náhledy VST3', 'agent-vst3-scan'],
    ['Vysílání a OBS', 'agent-scene-heading'],
    ['Obrazová média a scény', 'agent-visual-deletes'],
    ['Zálohy, přístup a místní nastavení', 'agent-backup-cleanup'],
  ]
  await summary.focus();await page.keyboard.press('Enter')
  for (const [title, id] of targets) {
    const tab=page.locator('details.agent-review-group > summary').filter({hasText:title})
    await tab.focus();await page.keyboard.press('Enter')
    const heading=page.locator('#'+id)
    await heading.waitFor()
    assert(await heading.isVisible(),title)
    await tab.focus();await page.keyboard.press('Enter')
    await heading.waitFor({state:'hidden'})
    assert(await tab.evaluate(el=>el===document.activeElement),title)
  }
  console.log(JSON.stringify({ok:true,lazy_requests:true,keyboard_disclosure:true,unsaved_selection_preserved:true,preserved_across_navigation:true,section_navigation_updates:true,reachable_review_groups:targets.length,themes:['light','dark'],viewport:390}))

 }finally{if(browser)await browser.close();if(server.exitCode===null&&server.signalCode===null){const stopped=new Promise(ok=>server.once('exit',ok));server.kill('SIGTERM');await stopped}rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
