const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable run')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-upload-browser-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_backup_upload_browser_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x);let browser
 try{
  const c=await new Promise((ok,bad)=>{const timer=setTimeout(()=>bad(Error('fixture timeout '+stderr)),60000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{ok(JSON.parse(line))}catch(e){bad(e)}});server.once('exit',()=>{clearTimeout(timer);bad(Error('fixture exit '+stderr))})})
  browser=await chromium.launch({headless:true,executablePath:'/usr/bin/google-chrome',args:['--no-sandbox']});const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(c.url);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní nahrávání záloh',exact:true})}).last()
  await panel.getByText(c.id,{exact:false}).waitFor();assert.match(await panel.innerText(),new RegExp('5 / '+c.size+' bajtů'))
  const inspectId=panel.getByLabel('UUID přenosu pro kontrolu souborů');await inspectId.fill(c.id);await panel.getByRole('button',{name:'Zkontrolovat soubory přenosu'}).click();await panel.getByText('Přenos ještě probíhá; soubory nebyly posuzovány.').waitFor()
  await panel.getByRole('button',{name:'Zrušit přenos'}).focus();await page.keyboard.press('Enter');const confirm=panel.getByRole('group',{name:'Potvrzení zrušení přenosu'});await confirm.waitFor()
  await page.evaluate(()=>{window.__uploadStorage=Storage.prototype.setItem;Storage.prototype.setItem=function(){throw Error('synthetic storage failure')}})
  await confirm.getByRole('button',{name:'Potvrdit zrušení'}).click();await panel.getByText('Sledování nelze uložit; zrušení nebylo odesláno.').waitFor()
  assert.equal((await(await page.request.get(c.url+'/api/v1/backups/agent-uploads/'+c.id)).json()).status,'receiving')
  await page.evaluate(()=>{Storage.prototype.setItem=window.__uploadStorage});page.once('dialog',dialog=>dialog.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
  await page.route('**/api/v1/backups/agent-uploads/*/cancel',async route=>{await route.fetch();await route.abort()})
  await confirm.getByRole('button',{name:'Potvrdit zrušení'}).focus();await page.keyboard.press('Enter');await panel.getByRole('button',{name:'Ověřit zrušení'}).waitFor()
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();const lookup=panel.getByRole('button',{name:'Ověřit zrušení'});await lookup.waitFor();await page.waitForFunction(()=>[...document.querySelectorAll('button')].some(b=>b.textContent==='Ověřit zrušení'&&!b.disabled));await lookup.focus();await page.keyboard.press('Enter')
  await panel.getByText('Přenos byl zrušen.').waitFor();assert.equal((await(await page.request.get(c.url+'/api/v1/backups/agent-uploads/'+c.id)).json()).status,'cancelled')
  await panel.getByLabel('UUID přenosu pro kontrolu souborů').fill(c.id);await panel.getByRole('button',{name:'Zkontrolovat soubory přenosu'}).focus();await page.keyboard.press('Enter')
  await panel.getByText('Rozpracovaný soubor: soubor nebyl nalezen.').waitFor();await panel.getByText('Archiv: soubor nebyl nalezen.').waitFor()
  await panel.getByText('Jde o aktuální metadata a porovnání identity',{exact:false}).waitFor()
  await page.evaluate(()=>{window.__uploadRealNow=Date.now;Date.now=()=>window.__uploadRealNow()+60000;window.dispatchEvent(new Event('focus'))})
  await panel.getByText('Údaj zastaral nebo má neplatný čas.',{exact:false}).waitFor();assert.equal(await panel.getByText('Archiv: soubor nebyl nalezen.').count(),0)
  await page.evaluate(()=>{Date.now=window.__uploadRealNow;window.dispatchEvent(new Event('focus'))});await panel.getByText('Archiv: soubor nebyl nalezen.').waitFor()
  for(const theme of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name:theme}).click();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))}
  console.log(JSON.stringify({ok:true,synthetic_data:true,actual_api:true,progress:true,storage_failure_did_not_submit:true,keyboard_confirmation:true,lost_response_and_reload:true,cancelled:true,metadata_inspection:true,stale_hidden:true,content_not_claimed:true,both_themes:true,viewport:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(ok=>{if(server.exitCode!==null)return ok();server.once('exit',ok);setTimeout(ok,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
