#!/usr/bin/env node
// Real UI and backend with two synthetic archives in a disposable directory.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join}=require('node:path'),assert=require('node:assert/strict')
async function main(){
 const i=process.argv.indexOf('--chromium');if(!process.argv.includes('--run-disposable-browser')||i<0||!process.argv[i+1]?.startsWith('/'))throw Error('Explicit browser required')
 const external=process.argv.includes('--flatpak-fixture'),arg=name=>{const i=process.argv.indexOf(name);return i<0?null:process.argv[i+1]}
 const dir=external?null:mkdtempSync(join(tmpdir(),'newsrs-backup-check-')),server=external?null:spawn(join(__dirname,'../../.venv/bin/python'),[join(__dirname,'backup_verification_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=external?{origin:arg('--url'),good:arg('--good'),bad:arg('--bad')}:await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('server timeout')),30000);server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>bad(Error('server exited '+code)))})
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(config.origin)||![config.good,config.bad].every(x=>/^[a-f0-9-]{36}$/.test(x)))throw Error('Invalid synthetic fixture')
  browser=await chromium.launch({headless:true,executablePath:process.argv[i+1],args:['--no-sandbox']});const page=await browser.newPage()
  const listUnavailable=route=>route.fulfill({status:503,json:{detail:'Testovací výpadek záloh'}})
  await page.route('**/api/v1/backups',listUnavailable);await page.goto(config.origin)
  await page.getByRole('button',{name:'Nastavení',exact:true}).click()
  await page.getByRole('button',{name:'Zálohy a obnova',exact:true}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Záloha a obnova'})})
  await panel.getByText('Testovací výpadek záloh').waitFor()
  assert.equal(await panel.getByText('Zatím nejsou žádné zálohy.').count(),0)
  assert.equal(await panel.getByRole('button',{name:'Vytvořit zálohu'}).count(),0)
  await page.unroute('**/api/v1/backups',listUnavailable)
  await panel.getByRole('button',{name:'Obnovit seznam'}).click()
  await panel.getByRole('button',{name:`Zkontrolovat zálohu ${config.good.slice(0,8)}`}).waitFor()
  if(!external){
   const restore=panel.getByRole('button',{name:`Obnovit místní zálohu ${config.good.slice(0,8)}`})
   const dialog=page.getByRole('dialog',{name:'Obnovit místní zálohu?'})
   for(const reducedMotion of ['no-preference','reduce']){
    await page.emulateMedia({reducedMotion});await restore.click()
    assert(await dialog.getByRole('button',{name:'Zrušit'}).evaluate(element=>element===document.activeElement))
    await page.keyboard.press('Escape')
    if(reducedMotion==='no-preference'){
     await page.locator('.restore-dialog-closing').waitFor()
     assert.equal(await dialog.evaluate(element=>getComputedStyle(element).animationName),'newsrs-dialog-exit')
     await page.keyboard.press('Enter')
    }
    await dialog.waitFor({state:'hidden'})
    assert(await restore.evaluate(element=>element===document.activeElement))
    assert.equal((await (await page.request.get(config.origin+'/api/v1/backups')).json()).restores.length,0)
   }
   await page.emulateMedia({reducedMotion:'no-preference'})
  }
  let requests=0, releaseSlow, observedSlow
  const slowReady=new Promise(done=>{observedSlow=done}), heldSlow=new Promise(done=>{releaseSlow=done})
  const slowList=async route=>{requests++;observedSlow();await heldSlow;await route.continue().catch(()=>{})}
  await page.route('**/api/v1/backups',slowList)
  await slowReady
  await page.waitForTimeout(4000)
  assert.equal(requests,1,'background requests must not overlap')
  await panel.getByText('Stav záloh se nyní nedaří aktualizovat.',{exact:false}).waitFor({timeout:10000})
  assert.equal(await panel.getByRole('button',{name:'Vytvořit zálohu'}).isDisabled(),true)
  assert.equal(await panel.getByRole('button',{name:`Zkontrolovat zálohu ${config.good.slice(0,8)}`}).isDisabled(),true)
  assert.equal(await panel.getByLabel('Soubor zálohy NewsRS').isDisabled(),true)
  releaseSlow();await page.unroute('**/api/v1/backups',slowList)
  await panel.getByRole('button',{name:'Obnovit seznam'}).click()
  await panel.getByText('Stav záloh se nyní nedaří aktualizovat.',{exact:false}).waitFor({state:'hidden'})
  assert.equal(await panel.getByRole('button',{name:'Vytvořit zálohu'}).isEnabled(),true)
  await panel.getByRole('button',{name:`Zkontrolovat zálohu ${config.good.slice(0,8)}`}).click()
  await panel.getByText(`Zkušební obnova zálohy ${config.good.slice(0,8)} byla úspěšná.`,{exact:false}).waitFor({timeout:30000})
  assert.equal((await (await page.request.get(config.origin+'/api/v1/backups')).json()).restores.length,0)
  await panel.getByRole('button',{name:`Zkontrolovat zálohu ${config.bad.slice(0,8)}`}).click()
  await panel.getByText(`Kontrola zálohy ${config.bad.slice(0,8)} se nezdařila:`,{exact:false}).waitFor({timeout:30000})
  const state=await (await page.request.get(config.origin+'/api/v1/backups/verification')).json();assert.equal(state.state,'failed');assert.equal(state.backup_id,config.bad)
  await panel.getByRole('button',{name:'Zkontrolovat dočasné kopie'}).click()
  await panel.getByText('.newsrs-verify-12345678',{exact:true}).waitFor()
  await panel.getByText('Nelze bezpečně určit původ nebo obsah; zkontrolujte ručně ve složce záloh.').waitFor()
  page.once('dialog',dialog=>dialog.dismiss());await panel.getByRole('button',{name:'Odstranit dočasnou kopii'}).click()
  assert.equal((await (await page.request.get(config.origin+'/api/v1/backups/verification/leftovers')).json()).items.length,2)
  const failRemove=route=>route.fulfill({status:409,json:{detail:'Testovací chyba'}})
  await page.route('**/api/v1/backups/verification/leftovers/remove',failRemove)
  page.once('dialog',dialog=>dialog.accept());await panel.getByRole('button',{name:'Odstranit dočasnou kopii'}).click()
  await panel.getByText('Část obsahu už mohla být odstraněna; před opakováním zkontrolujte seznam.',{exact:false}).waitFor()
  await page.unroute('**/api/v1/backups/verification/leftovers/remove',failRemove)
  await panel.getByRole('button',{name:'Zkontrolovat dočasné kopie'}).click()
  await panel.getByText('.newsrs-verify-12345678',{exact:true}).waitFor()
  page.once('dialog',dialog=>dialog.accept());await panel.getByRole('button',{name:'Odstranit dočasnou kopii'}).click()
  await panel.getByText('Dočasná kopie byla odstraněna. Zkontrolujte seznam znovu.').waitFor()
  const remaining=await (await page.request.get(config.origin+'/api/v1/backups/verification/leftovers')).json()
  assert.equal(remaining.items.length,1);assert.equal(remaining.items[0].state,'manual')
  assert.equal((await (await page.request.get(config.origin+'/api/v1/backups')).json()).backups.length,2)
  if(!external){
   const fs=require('node:fs')
   const localRestore=panel.getByRole('button',{name:`Obnovit místní zálohu ${config.good.slice(0,8)}`})
   const restoreDialog=page.getByRole('dialog',{name:'Obnovit místní zálohu?'})
   const confirmRestore=restoreDialog.getByRole('button',{name:'Obnovit do nové složky'})
   await localRestore.click()
   await restoreDialog.getByRole('button',{name:'Zrušit'}).click()
   assert.equal((await (await page.request.get(config.origin+'/api/v1/backups')).json()).restores.length,0)
   await localRestore.click()
   await confirmRestore.click()
   await panel.getByText('Obnova do nové složky je dokončena.').waitFor({timeout:30000})
   const restored=(await (await page.request.get(config.origin+'/api/v1/backups')).json()).restores
   assert.equal(restored.length,1)
   const names=fs.readdirSync(join(dir,'music-artifacts'));assert.equal(names.length,1)
   assert.deepEqual(fs.readFileSync(join(restored[0].directory,'music-artifacts',names[0])),fs.readFileSync(join(dir,'music-artifacts',names[0])))
   assert.equal(fs.existsSync(join(dir,'backup-incoming')),false)
   let restoreRequests=0, releaseReply, markCommitted
   const heldReply=new Promise(resolve=>{releaseReply=resolve})
   const committed=new Promise(resolve=>{markCommitted=resolve})
   const restoreRoute='**/api/v1/backups/*/restore-local'
   const lostReply=async route=>{
    restoreRequests++
    const response=await route.fetch()
    markCommitted(response.status())
    await heldReply
    await route.abort().catch(()=>{})
   }
   await page.route(restoreRoute,lostReply)
   try {
    await localRestore.click()
    await confirmRestore.click()
    assert.equal(await committed,200)
    assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-restore-needs-review')),'1')
    const reloaded=page.reload({waitUntil:'domcontentloaded'})
    releaseReply()
    await reloaded
   } finally { releaseReply() }
   await page.unroute(restoreRoute,lostReply)
   await page.getByRole('button',{name:'Nastavení',exact:true}).click()
  await page.getByRole('button',{name:'Zálohy a obnova',exact:true}).click()
   await panel.getByText('Předchozí obnova může ještě dobíhat.',{exact:false}).waitFor()
   assert.equal(await localRestore.isDisabled(),true)
   await panel.getByRole('button',{name:'Obnovit seznam'}).click()
   assert.equal((await (await page.request.get(config.origin+'/api/v1/backups')).json()).restores.length,2)
   assert.equal(restoreRequests,1)
   await panel.getByRole('button',{name:'Zkontroloval(a) jsem obnovené složky'}).click()
   assert.equal(await page.evaluate(()=>sessionStorage.getItem('newsrs-restore-needs-review')),null)
   for(let n=1;n<=201;n++){
    const id=`00000000-0000-4000-8000-${n.toString(16).padStart(12,'0')}`
    const path=join(dir,'backups',id+'.zip');fs.writeFileSync(path,'syntetický archiv',{mode:0o600});fs.utimesSync(path,100000+n,100000+n)
   }
   await panel.getByRole('button',{name:'Obnovit seznam'}).click()
   await panel.getByRole('button',{name:'Starší zálohy'}).waitFor({state:'visible'})
   await panel.getByRole('button',{name:'Starší zálohy'}).click()
   await panel.getByText('Strana 2;',{exact:false}).waitFor()
   await panel.getByRole('link',{name:'Stáhnout zálohu'}).first().waitFor()
   assert.equal(await panel.getByRole('link',{name:'Stáhnout zálohu'}).count(),3)
   await panel.getByRole('button',{name:'Novější zálohy'}).click()
   await panel.getByText('Strana 1;',{exact:false}).waitFor()
   await page.waitForFunction(()=>document.querySelectorAll('a[download][href^="/api/v1/backups/"]').length===200)
   assert.equal(await panel.getByRole('link',{name:'Stáhnout zálohu'}).count(),200)
   for(let n=1;n<=203;n++){
    const id=`00000000-0000-4000-8000-${n.toString(16).padStart(12,'0')}`
    const folder=join(dir,'restores',id);fs.mkdirSync(folder,{recursive:true,mode:0o700})
    fs.writeFileSync(join(folder,'newsrs.sqlite3'),'syntetická databáze',{mode:0o600});fs.utimesSync(folder,200000+n,200000+n)
   }
   await panel.getByRole('button',{name:'Obnovit seznam'}).click()
   const nextRestores=panel.getByRole('button',{name:'Starší obnovené složky'})
   await nextRestores.waitFor(); await page.waitForFunction(()=>!Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Starší obnovené složky')?.disabled)
   await nextRestores.click()
   await panel.getByText('Strana 2',{exact:true}).waitFor()
   await panel.locator('code').filter({hasText:'00000000-0000-4000-8000-000000000001'}).waitFor()
   await panel.getByRole('button',{name:'Novější obnovené složky'}).click()
   await panel.getByText('Strana 1',{exact:true}).waitFor()
   await panel.locator('code').filter({hasText:'00000000-0000-4000-8000-0000000000cb'}).waitFor()

  }
  console.log(JSON.stringify({ok:true,failed_list_not_shown_as_empty:true,retry_succeeded:true,slow_poll_does_not_overlap:true,unknown_state_blocks_changes_and_recovers:true,synthetic_archives:true,good_test_restore_passed:true,corrupt_rejected:true,verification_did_not_publish_restore:true,local_restore_from_saved_archive:!external,restore_review_survives_reload:!external,local_restore_uncertain_result_not_retried:!external,cleanup_requires_confirmation:true,partial_failure_warning:true,marked_removed:true,unmarked_preserved:true,archives_preserved:true,restored_folders_pagination:!external,packaged_flatpak:external,packaged_backend_and_ui:external||!!process.env.NEWSRS_TEST_BACKEND_ROOT}))
 }finally{if(browser)await browser.close();if(server){server.kill('SIGTERM');await new Promise(r=>{if(server.exitCode!==null)return r();server.once('exit',r);setTimeout(r,5000)})}if(dir)rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
