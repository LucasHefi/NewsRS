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
  browser=await chromium.launch({headless:true,executablePath:process.argv[i+1],args:['--no-sandbox']});const page=await browser.newPage();await page.goto(config.origin)
  await page.getByRole('button',{name:'Nastavení',exact:true}).click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Záloha a obnova'})})
  await panel.getByRole('button',{name:`Zkontrolovat zálohu ${config.good.slice(0,8)}`}).click()
  await panel.getByText(`Zkušební obnova zálohy ${config.good.slice(0,8)} byla úspěšná.`,{exact:false}).waitFor({timeout:30000})
  assert.equal((await (await page.request.get(config.origin+'/api/v1/backups')).json()).restores.length,0)
  await panel.getByRole('button',{name:`Zkontrolovat zálohu ${config.bad.slice(0,8)}`}).click()
  await panel.getByText(`Kontrola zálohy ${config.bad.slice(0,8)} se nezdařila:`,{exact:false}).waitFor({timeout:30000})
  const state=await (await page.request.get(config.origin+'/api/v1/backups/verification')).json();assert.equal(state.state,'failed');assert.equal(state.backup_id,config.bad)
  console.log(JSON.stringify({ok:true,synthetic_archives:true,good_test_restore_passed:true,corrupt_rejected:true,no_user_restore_published:true,packaged_flatpak:external,packaged_backend_and_ui:external||!!process.env.NEWSRS_TEST_BACKEND_ROOT}))
 }finally{if(browser)await browser.close();if(server){server.kill('SIGTERM');await new Promise(r=>{if(server.exitCode!==null)return r();server.once('exit',r);setTimeout(r,5000)})}if(dir)rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
