const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const [origin,id,focusMode]=process.argv.slice(2)
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||!/^[-a-f0-9]{36}$/.test(id||''))throw Error('Expected isolated fixture')
 const browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--disable-background-networking']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}})
  if(focusMode==='reject')await page.addInitScript(()=>sessionStorage.setItem('newsrs-obs-video-uncertain-review-v1','{poškozený záznam'))
  await page.goto(origin)
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Vysílání a OBS'}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní změny obrazu OBS',exact:true})})
  await panel.getByText('Základní plátno OBS zůstane beze změny.',{exact:false}).waitFor()
  const row=panel.locator('li').filter({has:page.locator('code').filter({hasText:id})});await row.waitFor()
  assert((await row.innerText()).includes('1280'));assert((await row.innerText()).includes('640'))
  const listRoute='**/api/v1/agent-obs-video-reviews/requests?limit=100'
  const duplicate=async route=>{const response=await route.fetch(),items=await response.json();assert(items.length);const other={...items[0],target:{...items[0].target,width:items[0].target.width+1}};await route.fulfill({json:[...items,other]})}
  await page.route(listRoute,duplicate);await panel.getByRole('button',{name:'Obnovit stav'}).click()
  await panel.getByText('Neplatná odpověď serveru.').waitFor()
  assert.equal(await row.count(),0);assert(await panel.getByLabel('Přenos obrazu agentem').isDisabled())
  const pending=await(await page.request.get(`${origin}/api/v1/agent-obs-video-reviews/requests/${id}`)).json();assert.equal(pending.status,'pending')
  await page.unroute(listRoute,duplicate);await panel.getByRole('button',{name:'Obnovit stav'}).click();await row.waitFor()
  const rejecting=focusMode==='reject',approve=row.getByRole('button',{name:rejecting?'Zamítnout návrh':'Povolit agentovi přenos'})
  if(rejecting){
   await panel.getByText('Uložené sledování žádosti nelze přečíst.',{exact:false}).waitFor();assert(await approve.isDisabled());assert(await panel.getByLabel('Přenos obrazu agentem').isDisabled())
   const clear=panel.getByRole('button',{name:'Odstranit nečitelný záznam'});await page.waitForFunction(()=>[...document.querySelectorAll('button')].some(b=>b.textContent==='Odstranit nečitelný záznam'&&!b.disabled))
   let cancelled='';page.once('dialog',async dialog=>{cancelled=dialog.message();await dialog.dismiss()});await clear.focus();await page.keyboard.press('Enter');assert.match(cancelled,/mohla být schválena/);assert(await approve.isDisabled())
   await page.evaluate(()=>{const original=Storage.prototype.removeItem;window.__newsrsRestoreRemove=()=>{Storage.prototype.removeItem=original};Storage.prototype.removeItem=function(key){if(key==='newsrs-obs-video-uncertain-review-v1')throw new DOMException('Unavailable','SecurityError');return original.call(this,key)}})
   page.once('dialog',dialog=>dialog.accept());await clear.focus();await page.keyboard.press('Enter');await panel.getByText('Poškozený záznam nelze odstranit.').waitFor();assert(await approve.isDisabled())
   await page.evaluate(()=>window.__newsrsRestoreRemove());page.once('dialog',dialog=>dialog.accept());await clear.focus();await page.keyboard.press('Enter')
   await panel.getByText('Uložené sledování žádosti nelze přečíst.',{exact:false}).waitFor({state:'detached'});assert(await approve.isEnabled())
  }
  let acceptCalls=0;page.on('request',request=>{if(request.method()==='POST'&&request.url().endsWith(`/requests/${id}/${rejecting?'reject':'accept'}`))acceptCalls++})
  if(focusMode!=='focus-away'){
   let cancelled='';page.once('dialog',async dialog=>{cancelled=dialog.message();await dialog.dismiss()})
   await approve.focus();await page.keyboard.press('Enter');assert.match(cancelled,rejecting?/Zamítnout tento návrh/:/jednorázově přenést/)
   assert(await row.isVisible());assert.equal(acceptCalls,0)
  }
  if(focusMode==='focus-away'){
   await page.evaluate(()=>{window.__videoOriginalSet=Storage.prototype.setItem;Storage.prototype.setItem=function(key,value){if(key==='newsrs-obs-video-uncertain-review-v1')throw new DOMException('Unavailable','SecurityError');return window.__videoOriginalSet.call(this,key,value)}})
   page.once('dialog',dialog=>dialog.accept());await approve.click();await panel.getByText('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.').waitFor();assert.equal(acceptCalls,0)
   await page.evaluate(()=>{Storage.prototype.setItem=window.__videoOriginalSet;delete window.__videoOriginalSet});page.once('dialog',dialog=>dialog.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
   await page.route('**/api/v1/agent-obs-video-reviews/requests/*/accept',async route=>{const response=await route.fetch();await page.evaluate(()=>{window.__videoOriginalRemove=Storage.prototype.removeItem;Storage.prototype.removeItem=function(key){if(key==='newsrs-obs-video-uncertain-review-v1')throw new DOMException('Unavailable','SecurityError');return window.__videoOriginalRemove.call(this,key)}});await new Promise(done=>setTimeout(done,800));await route.fulfill({response})})
  }
  let warning='';page.once('dialog',async dialog=>{warning=dialog.message();await dialog.accept()})
  let committed=()=>{},release=()=>{};const committedPromise=new Promise(resolve=>{committed=resolve}),releasePromise=new Promise(resolve=>{release=resolve})
  if(focusMode==='inflight')await page.route('**/api/v1/agent-obs-video-reviews/requests/*/accept',async route=>{const response=await route.fetch();committed();await releasePromise;try{await route.fulfill({response})}catch{}})
  if(focusMode==='corrupt') await page.route('**/api/v1/agent-obs-video-reviews/requests/*/accept',async route=>{const response=await route.fetch();const json=await response.json();json.id='00000000-0000-4000-8000-000000000000';await route.fulfill({response,json})})
  await approve.focus();await page.keyboard.press('Enter')
  const overview=page.getByRole('button',{name:'Přehled',exact:true}).first()
  if(focusMode==='focus-away'){
   await panel.getByText('Sledování nelze odstranit.',{exact:false}).waitFor();assert(await page.evaluate(()=>sessionStorage.getItem('newsrs-obs-video-uncertain-review-v1')!==null))
   await page.evaluate(()=>{Storage.prototype.removeItem=window.__videoOriginalRemove;delete window.__videoOriginalRemove});await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await overview.focus()
  }
  if(focusMode==='corrupt'||focusMode==='inflight'){
   if(focusMode==='corrupt'){
    await panel.getByText('Odpověď žádosti nelze ověřit.',{exact:false}).waitFor()
    assert.equal(await panel.getByText('Návrh byl potvrzen.',{exact:false}).count(),0)
   }else await committedPromise
   await page.reload();release();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Vysílání a OBS'}).click()
   await panel.getByText('Žádost zůstane k dohledání po obnovení této karty.',{exact:false}).waitFor()
   assert((await panel.innerText()).includes(id))
   const lookup=panel.getByRole('button',{name:'Ověřit výsledek žádosti'});await page.waitForFunction(()=>[...document.querySelectorAll('button')].some(b=>b.textContent==='Ověřit výsledek žádosti'&&!b.disabled))
   assert(await panel.getByLabel('Přenos obrazu agentem').isDisabled())
   const path=`**/api/v1/agent-obs-video-reviews/requests/${id}`
   await page.route(path,route=>route.fulfill({status:404,json:{detail:'Nenalezeno'}}))
   await lookup.focus();await page.keyboard.press('Enter');await panel.getByText('Stav žádosti zůstává neznámý.',{exact:false}).waitFor();assert(await lookup.isVisible())
   await page.unroute(path)
   await page.route(path,async route=>{const response=await route.fetch();const json=await response.json();json.id='00000000-0000-4000-8000-000000000000';await route.fulfill({response,json})})
   await lookup.focus();await page.keyboard.press('Enter');await panel.getByText('Odpověď žádosti nelze ověřit.',{exact:false}).waitFor();assert(await lookup.isVisible())
   await page.unroute(path)
   await page.route(path,async route=>{const response=await route.fetch();const json=await response.json();json.status='pending';await route.fulfill({response,json})})
   await lookup.focus();await page.keyboard.press('Enter');await panel.getByText('původní požadavek může ještě doběhnout',{exact:false}).waitFor();assert(await lookup.isVisible())
   await page.unroute(path);await lookup.focus();await page.keyboard.press('Enter')
   try{await panel.getByText('Žádost byla schválena; agent ji ještě musí provést.',{exact:false}).waitFor({timeout:10000})}
   catch(error){console.error('Stav panelu:',await panel.innerText());throw error}
  }
  await row.waitFor({state:'detached'});assert.match(warning,rejecting?/Zamítnout tento návrh/:/jednorázově přenést/)
  assert.equal(acceptCalls,1)
  if(focusMode!=='corrupt'&&focusMode!=='inflight'&&focusMode!=='focus-away')await panel.getByText(rejecting?'Návrh byl zamítnut.':'Návrh byl potvrzen.',{exact:false}).waitFor()
  await page.waitForFunction(()=>{const section=document.getElementById('agent-obs-video-heading')?.closest('section');const button=section?.querySelector('button');return button&&!button.disabled})
  if(focusMode==='focus-away'){await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));assert(await overview.evaluate(element=>element===document.activeElement))}
  else if(focusMode!=='corrupt'&&focusMode!=='inflight')await page.waitForFunction(()=>document.activeElement?.id==='agent-obs-video-heading')
  await page.getByRole('button',{name:'Stream',exact:true}).first().click()
  await page.getByRole('button',{name:'Profily',exact:true}).click()
  await page.getByText('Základní plátno OBS, kodek, datový tok, zvuk, cíl ani klíč nemění.',{exact:false}).waitFor()
  console.log(JSON.stringify({ok:true,keyboard:true,preview_visible:true,viewport_width:390}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
