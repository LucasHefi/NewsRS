#!/usr/bin/env node
// Disposable text draft and versioned set; no provider is called.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser and Chromium')
 const root=process.cwd(),dir=mkdtempSync(join(tmpdir(),'newsrs-text-set-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(root,'tools/probes/text_set_draft_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let output='';const timer=setTimeout(()=>bad(Error('Fixture timeout')),60000)
   server.stdout.on('data',data=>{output+=data;const line=output.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}})
   server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);bad(Error('Fixture exited '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:Number(process.env.NEWSRS_TEST_WIDTH ?? 390),height:850}});await page.goto(config.url)
  // Simulate a lost response and a reload; never contact a text provider.
  const requestKey='61ddf658-8a88-4f26-a4b7-df6843e0d320'
  await page.evaluate(key=>sessionStorage.setItem('newsrs-last-local-text-request',key),requestKey)
  let status='running'
  await page.route(`**/api/v1/lyric-generations/by-request/${requestKey}`,route=>route.fulfill({json:{id:requestKey,status,failure_code:null,document_id:status==='completed'?'a56e8c2f-03da-4d20-9fb8-1ac4e21ef41c':null}}))
  await page.reload()
  await page.getByRole('button',{name:'Texty',exact:true}).first().click()
  const generate=page.getByRole('button',{name:'Vytvořit návrh'})
  assert(await generate.isDisabled())
  await page.getByRole('button',{name:'Zjistit stav posledního pokusu'}).click()
  await page.getByText('Požadavek se zpracovává.').waitFor()
  await page.getByText('Předchozí pokus ještě nemá ověřený konečný výsledek.',{exact:false}).waitFor()
  await page.getByText('Dohledat jiný pokus podle identifikátoru').click()
  const alternate='a56e8c2f-03da-4d20-9fb8-1ac4e21ef41c'
  await page.route(`**/api/v1/lyric-generations/by-request/${alternate}`,route=>route.fulfill({json:{id:alternate,status:'completed',failure_code:null,document_id:alternate}}))
  await page.getByLabel('Identifikátor pokusu',{exact:true}).fill(alternate)
  await page.getByRole('button',{name:'Dohledat pokus',exact:true}).click()
  await page.getByText(`Pokus ${alternate}: Návrh byl uložen.`,{exact:false}).waitFor()
  assert(await page.getByText('Předchozí pokus ještě nemá ověřený konečný výsledek.',{exact:false}).isVisible())
  status='completed'
  await page.getByRole('button',{name:'Zjistit stav posledního pokusu'}).click()
  await page.getByText('Návrh je uložený mezi texty písní.').waitFor()
  assert.equal(await page.getByText('Předchozí pokus ještě nemá ověřený konečný výsledek.',{exact:false}).count(),0)
  const sets=page.locator('section').filter({has:page.getByRole('heading',{name:'Sady pro tvorbu'})})
  const select=sets.locator('#creation-set-select');await select.locator(`option[value="${config.set_id}"]`).waitFor({state:"attached"});await select.selectOption(config.set_id)
  await sets.getByRole('button',{name:'Připravit náhled'}).click();await sets.getByRole('button',{name:'Použít tyto hodnoty ve formulářích'}).click()
  const chosen=page.locator('#local-gen-prompt');await page.waitForFunction(([el,id])=>el.value===id,[await chosen.elementHandle(),config.prompt_id])
  await page.locator('#local-gen-title').fill('Rozepsaný návrh')
  await page.getByText('Rozepsané zadání návrhu textu je pouze v tomto formuláři.',{exact:false}).waitFor()
  await page.locator('#prompt-search').fill('nenalezený syntetický prompt')
  const filtered=page.waitForResponse(r=>r.url().includes('/api/v1/prompts?')&&r.url().includes('nenalezen%C3%BD')&&r.status()===200)
  await page.locator('#prompt-search').press('Enter');await filtered
  await page.waitForFunction(([el,id])=>el.value===id,[await chosen.elementHandle(),config.prompt_id])
  const update=await page.request.post(config.url+`/api/v1/prompts/${config.prompt_id}/revisions`,{data:{expected_revision_id:config.revision_id,instruction:'Novější pokyn'}})
  assert.equal(update.status(),200)
  await page.locator('#prompt-search').fill('')
  const refreshed=page.waitForResponse(r=>r.url().includes('/api/v1/prompts?')&&r.url().endsWith('&q=')&&r.status()===200)
  await page.locator('#prompt-search').press('Enter')
  const actual=await (await refreshed).json();assert(actual.some(p=>p.id===config.prompt_id&&p.current.sequence===2))
  await page.waitForFunction(el=>!el.disabled,await page.locator('#prompt-enabled').elementHandle())
  await page.waitForFunction(([el,id])=>el.value===id && el.selectedOptions[0]?.textContent?.includes('verze 1'),[await chosen.elementHandle(),config.prompt_id])
  assert.equal(await page.evaluate(()=>window.dispatchEvent(new Event('beforeunload',{cancelable:true}))),false)
  await page.getByRole('button',{name:'Playlist',exact:true}).first().click()
  await page.getByRole('heading',{name:'Playlist',exact:true}).waitFor()
  await page.getByRole('button',{name:'Texty',exact:true}).first().click()
  assert.equal(await page.locator('#local-gen-title').inputValue(),'Rozepsaný návrh')
  assert.equal(await chosen.inputValue(),config.prompt_id)
  const detail=page.getByRole('region',{name:'Detail vybraného textu'})
  await detail.getByRole('button',{name:'Upravit',exact:true}).click()
  const body=detail.getByLabel("Text písně",{exact:true})
  await body.fill('Moje rozepsaná sloka')
  const lyricPath=`/api/v1/lyrics/${config.lyric_id}`
  const secondEdit=await page.request.post(config.url+lyricPath+'/revisions',{data:{
   expected_revision_id:config.lyric_revision,title:'Píseň',body:'Souběžná sloka od druhého klienta'
  }})
  assert.equal(secondEdit.status(),200)
  const save=detail.getByRole('button',{name:'Uložit změny'})
  await save.click()
  await detail.getByText('Souběžná sloka od druhého klienta',{exact:true}).waitFor()
  assert.equal(await body.inputValue(),'Moje rozepsaná sloka')
  assert(await save.isDisabled())
  await detail.getByRole('button',{name:'Použít uloženou verzi jako základ dalšího uložení'}).click()
  assert.equal(await body.inputValue(),'Moje rozepsaná sloka')
  let releaseReply
  const holdReply=new Promise(resolve=>{releaseReply=resolve})
  let notifyCommitted
  const committed=new Promise(resolve=>{notifyCommitted=resolve})
  await page.route('**'+lyricPath+'/revisions',async route=>{
   const response=await route.fetch()
   notifyCommitted(response.status())
   await holdReply
   await route.fulfill({response})
  })
  try {
   await save.click()
   assert.equal(await committed,200)
   await page.getByRole('button',{name:'Playlist',exact:true}).first().click()
   await page.getByRole('heading',{name:'Playlist',exact:true}).waitFor()
  } finally { releaseReply() }
  await page.getByRole('button',{name:'Texty',exact:true}).first().click()
  assert.equal(await detail.locator('.lyric-editor-column > p.prompt-instruction').textContent(),'Moje rozepsaná sloka')
  await page.getByRole('status').filter({hasText:'Text je uložený.'}).waitFor()
  await page.unroute('**'+lyricPath+'/revisions')
  const receipts = []
  async function loseReplyAndRecover(endpoint, submit, expectedStatus, leaveWhilePending = false) {
   let requestId, writeCount = 0
   let reportCommit, releaseLostReply
   const committed = new Promise(resolve => { reportCommit = resolve })
   const holdLostReply = new Promise(resolve => { releaseLostReply = resolve })
   const loseReply = async route => {
    if (route.request().method() !== 'POST') return route.continue()
    writeCount++
    requestId = route.request().headers()['x-newsrs-request-id']
    assert.match(requestId,/^[0-9a-f-]{36}$/)
    const response = await route.fetch()
    assert.equal(response.status(),expectedStatus,(await response.text()).slice(0,500))
    reportCommit()
    if (leaveWhilePending) await holdLostReply
    await route.fulfill({status:503,json:{detail:'Zkušební ztráta odpovědi'}})
   }
   await page.route(endpoint,loseReply)
   await submit()
   if (leaveWhilePending) {
    try {
     await committed
     await page.getByRole('button',{name:'Playlist',exact:true}).first().click()
     await page.getByRole('heading',{name:'Playlist',exact:true}).waitFor()
    } finally { releaseLostReply() }
    await page.getByRole('button',{name:'Texty',exact:true}).first().click()
   }
   const find = page.getByRole('button',{name:'Dohledat potvrzení zápisu'})
   await find.waitFor()
   await page.reload()
   await page.getByRole('button',{name:'Texty',exact:true}).first().click()
   if (receipts.length === 0) {
    const lookup = '**/api/v1/lyrics/mutation-receipts/' + requestId
    const notReady = route => route.fulfill({status:404,json:{detail:'Zkušební prodleva potvrzení'}})
    await page.route(lookup,notReady)
    await find.click()
    await page.getByText('Potvrzení zatím není dostupné.',{exact:false}).waitFor()
    assert(await find.evaluate(button=>button===document.activeElement))
    await find.focus()
    await page.screenshot({path:join(process.env.NEWSRS_TEST_VISUAL,'texty-ceka-na-potvrzeni-tmavy.png')})
    await page.getByRole('button',{name:'Zapnout světlý motiv'}).click()
    await find.focus()
    await page.screenshot({path:join(process.env.NEWSRS_TEST_VISUAL,'texty-ceka-na-potvrzeni-svetly.png')})

    assert.equal(await page.getByRole('button',{name:'Uložit návrh',exact:true}).getAttribute('aria-disabled'),'true')
    await page.unroute(lookup,notReady)
   }
   await find.focus()
   await page.keyboard.press('Enter')
   await page.getByRole('status').filter({hasText:'Server potvrdil uložení předchozí změny textu.'}).waitFor()
   assert.equal(await page.evaluate(()=>document.activeElement?.id),'lyrics-list')
   const response = await page.request.get(config.url + '/api/v1/lyrics/mutation-receipts/' + requestId)
   assert.equal(response.status(),200)
   receipts.push(await response.json())
   assert.equal(writeCount,1)
   await page.unroute(endpoint,loseReply)
  }
  const source=page.locator('#lyric-article')
  await source.locator('option[value]:not([value=""])').first().waitFor({state:'attached'})
  await source.selectOption({index:1})
  await page.locator('#lyric-title').fill('Ruční návrh po reloadu')
  await page.locator('#lyric-body').fill('První znění')
  await loseReplyAndRecover('**/api/v1/lyrics',()=>page.getByRole('button',{name:'Uložit návrh',exact:true}).click(),201)
  const createdPath='/api/v1/lyrics/'+receipts[0].document_id
  await detail.getByRole('button',{name:'Upravit',exact:true}).click()
  await body.fill('Druhé znění')
  await loseReplyAndRecover('**'+createdPath+'/revisions',()=>save.click(),200)
  await loseReplyAndRecover('**'+createdPath+'/approval',
    ()=>detail.getByRole('button',{name:'Schválit text',exact:true}).click(),200,true)
  const history = await (await page.request.get(config.url+createdPath+'/revisions')).json()
  assert.deepEqual(receipts.map(receipt=>receipt.operation),['create','edit','approve'])
  assert.deepEqual(history.map(revision=>revision.id),receipts.map(receipt=>receipt.result_revision_id).reverse())
  const unavailable=await browser.newPage({viewport:{width:Number(process.env.NEWSRS_TEST_WIDTH ?? 390),height:850}})
  await unavailable.addInitScript(()=>{const get=Storage.prototype.getItem;Storage.prototype.getItem=function(key){if(key==='newsrs-last-local-text-request')throw new DOMException('blocked','SecurityError');return get.call(this,key)}})
  await unavailable.goto(config.url);await unavailable.getByRole('button',{name:'Texty',exact:true}).first().click()
  await unavailable.getByRole('alert').filter({hasText:'Prohlížeč neumožňuje uložit identifikátor pokusu'}).waitFor()
  await unavailable.getByText('Dohledat jiný pokus podle identifikátoru').click()
  await unavailable.getByLabel('Identifikátor pokusu',{exact:true}).fill('neplatné')
  await unavailable.getByRole('button',{name:'Dohledat pokus',exact:true}).click()
  await unavailable.getByRole('alert').filter({hasText:'Zadejte platný identifikátor'}).waitFor()
  await unavailable.route(`**/api/v1/lyric-generations/by-request/${requestKey}`,route=>route.fulfill({status:404,json:{detail:'not found'}}))
  await unavailable.getByLabel('Identifikátor pokusu',{exact:true}).fill(requestKey)
  await unavailable.getByRole('button',{name:'Dohledat pokus',exact:true}).click()
  await unavailable.getByRole('alert').filter({hasText:'Pokus nebyl nalezen.'}).waitFor()
  await unavailable.unroute(`**/api/v1/lyric-generations/by-request/${requestKey}`)
  await unavailable.route(`**/api/v1/lyric-generations/by-request/${requestKey}`,route=>route.fulfill({json:{id:requestKey,status:'completed',failure_code:null,document_id:alternate}}))
  await unavailable.getByRole('button',{name:'Dohledat pokus',exact:true}).click()
  await unavailable.getByText(`Pokus ${requestKey}: Návrh byl uložen.`,{exact:false}).waitFor()
  await unavailable.close()
  console.log(JSON.stringify({ok:true,unresolved_request_survives_reload:true,running_stays_blocked:true,completed_unlocks:true,storage_unavailable_warned:true,prepared_prompt_pinned:true,scope_change_preserves:true,new_revision_not_silently_selected:true,draft_guard:true,navigation_preserves_draft:true,edit_conflict_preserves_draft:true,inflight_edit_survives_navigation:true,inflight_approval_lost_reply_survives_navigation:true,manual_create_edit_approval_recovered_after_reload:true,focus_restored_to_library:true,missing_manual_receipt_keeps_write_blocked:true,synthetic_data:true,no_generation:true,viewport_width:Number(process.env.NEWSRS_TEST_WIDTH ?? 390)}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
