#!/usr/bin/env node
// Real backend and synthetic, disposable queue; never launches a model.
const { chromium }=require('playwright')
const { spawn }=require('node:child_process')
const { mkdtempSync,rmSync }=require('node:fs')
const { tmpdir }=require('node:os')
const { join,resolve }=require('node:path')
const assert=require('node:assert/strict')
async function main(){
 const index=process.argv.indexOf('--chromium')
 if(!process.argv.includes('--run-disposable-browser') || index<0 || !process.argv[index+1]?.startsWith('/')) throw new Error('Expected --run-disposable-browser --chromium /absolute/path')
 const root=resolve(__dirname,'../..'), dir=mkdtempSync(join(tmpdir(),'newsrs-queue-ui-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'music_queue_visibility_server.py'),'--disposable-test-data',dir])
 let browser
 try{
  const config=await new Promise((resolveConfig,reject)=>{
   let text='';const timer=setTimeout(()=>reject(new Error('Server timeout')),60000)
   server.stdout.on('data', chunk=>{text+=chunk;if(text.includes('\n')){clearTimeout(timer);resolveConfig(JSON.parse(text.split('\n')[0]))}})
   server.stderr.on('data', data=>process.stderr.write(data));server.on('exit', code=>{clearTimeout(timer);reject(new Error('Server exit '+code))})
  })
  browser=await chromium.launch({headless:true,executablePath:process.argv[index+1],args:['--no-sandbox']})
  const page=await browser.newPage({viewport:{width:1280,height:800}})
  let started=0, failNext=false, failStart=true
  await page.route('**/api/v1/music/jobs/next',route=>failNext ? route.fulfill({status:503,json:{detail:'test unavailable'}}) : route.continue())
  await page.route('**/api/v1/music/worker/start',route=>{started++;return failStart ? route.abort() : route.fulfill({json:{started:true}})})
  await page.goto(config.origin);await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  const library=page.locator('section').filter({has:page.getByRole('heading',{name:'Knihovna skladeb'})})
  await library.getByText('Rozhodnutí přes agentní API.',{exact:true}).waitFor()
  await library.getByRole('button',{name:'Historie rozhodnutí'}).click()
  await library.getByText('Schváleno · agentní API',{exact:false}).waitFor()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Fronta generování'})})
  await panel.getByText('Další podporovaná čekající úloha při poslední kontrole:',{exact:false}).waitFor()
  const start=panel.getByRole('button',{name:'Spustit čekající úlohu'})
  await start.waitFor();assert.equal(await panel.getByText('Čeká ve frontě',{exact:false}).count(),0)
  await start.click()
  await panel.getByText('Požadavek mohl proběhnout; ověřte stav ve frontě.',{exact:false}).waitFor()
  failStart=false
  await start.click();assert.equal(started,2)
  await panel.getByText('Požádali jste o spuštění pracovního procesu.',{exact:false}).waitFor()
  failNext=true
  await panel.getByText('Nejbližší čekající hudební úlohu nelze ověřit.').waitFor({timeout:12000})
  assert.equal(await start.count(),0)
  failNext=false
  await start.waitFor({timeout:12000})
  await panel.getByLabel('Zobrazit jen čekající úlohy').check()
  await panel.getByText('Čeká ve frontě · agentní API',{exact:true}).waitFor()
  assert.equal(await panel.getByText('Zrušeno',{exact:true}).count(),0)
  await panel.getByRole('button',{name:'Zrušit úlohu'}).click()
  await panel.getByText('Úloha je zrušena.').waitFor()
  await panel.getByText('Na této stránce nejsou žádné úlohy.').waitFor()
  assert.equal(await start.count(),0)
  const state=await (await fetch(config.origin+'/api/v1/music/jobs/next')).json()
  assert.equal(state.job,null)
  const history=await (await fetch(config.origin+'/api/v1/music/jobs?status=cancelled&limit=100')).json()
  assert(history.some(job=>job.id===config.job_id))
  await page.getByRole('button',{name:'Nastavení',exact:true}).first().click()
  const audit=page.locator('section').filter({has:page.getByRole('heading',{name:'Historie práce'})})
  await audit.getByRole('button',{name:'Zobrazit',exact:true}).click()
  await audit.getByText('Hudební úloha zařazena přes agentní API',{exact:true}).waitFor()
  await audit.getByText('Hudební úloha zrušena přes agentní API',{exact:true}).waitFor()
  await audit.getByText('Skladba schválena přes agentní API',{exact:true}).waitFor()
  console.log(JSON.stringify({ok:true,actual_backend:true,old_job_found_beyond_first_page:true,filter_and_cancel:true,action_feedback:true,agent_origin_and_history_visible:true,agent_track_decision_visible:true,uncertain_start_not_retried:true,failure_drops_stale_state_and_recovers:true,worker_start_simulated:true,no_model_started:true,packaged_backend_and_ui:Boolean(process.env.NEWSRS_TEST_BACKEND_ROOT && process.env.NEWSRS_TEST_WEB_ROOT)}))
 }finally{
  if(browser)await browser.close();server.kill('SIGTERM')
  await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)})
  rmSync(dir,{recursive:true,force:true})
 }
}
main().catch(error=>{console.error(error);process.exitCode=1})
