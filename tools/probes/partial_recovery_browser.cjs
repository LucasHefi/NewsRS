#!/usr/bin/env node
// Use only a private synthetic database and synthetic PCM WAV files.
const {chromium}=require('playwright'), {spawn}=require('node:child_process')
const {mkdtempSync,rmSync,readFileSync}=require('node:fs'), {tmpdir}=require('node:os'), {join}=require('node:path'), {createHash}=require('node:crypto')
const assert=require('node:assert/strict')
async function main(){
 const index=process.argv.indexOf('--chromium'), chrome=process.argv[index+1]
 if(!process.argv.includes('--run-disposable-browser')||index<0||!chrome?.startsWith('/'))throw Error('Explicit disposable browser required')
 const external=process.argv.includes('--flatpak-fixture'),getArg=name=>{const i=process.argv.indexOf(name);return i<0?null:process.argv[i+1]}
 const withFinal=process.argv.includes('--with-final')
 const dir=external?null:mkdtempSync(join(tmpdir(),'newsrs-partial-recovery-')),server=external?null:spawn(join(__dirname,'../../.venv/bin/python'),[join(__dirname,'partial_recovery_server.py'),'--disposable-test-data',dir,...(withFinal?['--with-final']:[])]);let browser
 try{
  const config=external?{url:getArg('--url'),job_id:getArg('--job-id'),expected_sha256:getArg('--expected-sha256'),completed_id:getArg('--completed-id')}:await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('server timeout')),30000);server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>bad(Error('server exited '+code)))})
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(config.url)||!/^[a-f0-9-]{36}$/.test(config.job_id)||!/^[a-f0-9]{64}$/.test(config.expected_sha256))throw Error('Invalid synthetic fixture')
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']});const page=await browser.newPage({acceptDownloads:true})
  await page.goto(config.url);await page.getByRole('button',{name:'Generování',exact:true}).click()
  const section=page.locator('section').filter({has:page.getByRole('heading',{name:'Výsledky k ruční kontrole'})})
  if (config.completed_id) {
   await section.getByRole('button',{name:'Zkontrolovat pracovní odkazy'}).click()
   await section.getByText('Nalezeno pracovních odkazů: 1.').waitFor()
   page.once('dialog', dialog => dialog.accept())
   await section.getByRole('button',{name:'Odstranit pracovní odkazy'}).click()
   await section.getByText('Odstraněno pracovních odkazů: 1.').waitFor()
   await section.getByRole('button',{name:'Zkontrolovat pracovní odkazy'}).click()
   await section.getByText('Nalezeno pracovních odkazů: 0.').waitFor()
   const tracks = await (await page.request.get(config.url+'/api/v1/tracks')).json()
   assert.equal(tracks.find(x => x.id === config.completed_id)?.file_present, true)
  }
  await section.getByRole('button',{name:'Zkontrolovat výsledky'}).click()
  if(withFinal){
   const [download]=await Promise.all([page.waitForEvent('download'),section.getByRole('link',{name:'Stáhnout soubor k ruční kontrole'}).click()])
   assert.equal(createHash('sha256').update(readFileSync(await download.path())).digest('hex'),config.expected_sha256)
  }else await section.getByText('Konečný soubor nebyl nalezen.',{exact:false}).waitFor()
  await section.getByRole('button',{name:'Zkontrolovat nedokončené soubory'}).click()
  await section.getByText('Kontrola formátu nedokazuje dokončení generování',{exact:false}).waitFor()
  const links=section.getByRole('link',{name:'Stáhnout po kontrole úplnosti WAV'});assert.equal(await links.count(),2)
  let good=null, failures=0
  for(let i=0;i<2;i++){
   const href=await links.nth(i).getAttribute('href'), response=await page.request.get(new URL(href,config.url).href)
   if(response.status()===200){assert.equal(createHash('sha256').update(await response.body()).digest('hex'),config.expected_sha256);good=i}
   else {assert.equal(response.status(),409);failures++}
  }
  assert.notEqual(good,null);assert.equal(failures,1)
  const [download]=await Promise.all([page.waitForEvent('download'),links.nth(good).click()])
  assert.equal(createHash('sha256').update(readFileSync(await download.path())).digest('hex'),config.expected_sha256)
  const jobs=await(await page.request.get(config.url+'/api/v1/music/jobs')).json();assert.equal(jobs.find(job=>job.id===config.job_id)?.status,'failed')
  console.log(JSON.stringify({ok:true,synthetic_data:true,final_downloaded:withFinal,complete_downloaded:true,incomplete_rejected:true,job_unchanged:true,completed_link_cleanup:!!config.completed_id,packaged_flatpak:external,packaged_backend_and_ui:external||!!process.env.NEWSRS_TEST_BACKEND_ROOT}))
 }finally{if(browser)await browser.close();if(server){server.kill('SIGTERM');await new Promise(r=>{if(server.exitCode!==null)return r();server.once('exit',r);setTimeout(r,5000)})}if(dir)rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
