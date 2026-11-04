#!/usr/bin/env node
// The browser and app are real; lyrics/runtime/queue are synthetic, with no GPU task.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const i = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || i < 0 || !process.argv[i+1]?.startsWith('/')) throw Error('Use --run-disposable-browser --chromium /absolute/path')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-yue-length-ui-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'visual_text_layers_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((ok,bad) => {
      let buffer = ''; const timeout = setTimeout(() => bad(Error('server timeout')), 60000)
      server.stdout.on('data', chunk => { buffer += chunk; const line=buffer.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) {clearTimeout(timeout);ok(line)} })
      server.stderr.on('data', chunk => process.stderr.write(chunk))
      server.on('exit', code => {clearTimeout(timeout);bad(Error('server exited: '+code))})
    })
    browser=await chromium.launch({headless:true, executablePath:process.argv[i+1], args:['--no-sandbox']})
    const page=await browser.newPage(), jobs=[], sent=[]
    const document='00000000-0000-4000-8000-000000000001', revision='00000000-0000-4000-8000-000000000002'
    await page.route('**/api/v1/lyrics?**', route => route.fulfill({json:[{id:document,current:{id:revision,title:'Fiktivní text',status:'approved'},sources_current:true}]}))
    await page.route('**/api/v1/music/runtime', route => route.fulfill({json:{detected:true,variants:[{model:'yue2-3b-q8_0',variant:'Q8_0',detected:true}], engine_location:'local_studio',model:'yue2-3b-q8_0',message:'test',source:'local_studio',license_acknowledged:true,worker_mode:'external',external_worker:{state:'offline',phase:null,age_seconds:null}}}))
    await page.route('**/api/v1/music/jobs**', route => {
      const request=route.request(), path=new URL(request.url()).pathname
      if (path.endsWith('/active')) return route.fulfill({json:{active:[],waiting:jobs.length}})
      if (path.endsWith('/next')) return route.fulfill({json:{job:null}})
      if (path === '/api/v1/music/jobs' && request.method()==='POST') {
        const payload=request.postDataJSON();sent.push(payload)
        jobs.unshift({id:payload.request_key,title:'Fiktivní text',engine:'yue2',status:'queued',model:payload.model,duration_seconds:payload.duration_seconds,steps:payload.steps,prevent_early_end:payload.prevent_early_end,progress:null,failure_code:null,result_id:null,retry_of_job_id:null,retry_job_id:null})
        return route.fulfill({json:{job_id:payload.request_key,status:'queued',created:true,worker_started:false,worker_mode:'external'}})
      }
      if (path === '/api/v1/music/jobs') return route.fulfill({json:jobs})
      return route.continue()
    })
    await page.goto(origin); await page.getByRole('button',{name:'Generování',exact:true}).first().click()
    await page.getByLabel('Schválený text').selectOption(document)
    const checkbox=page.getByLabel('Experimentálně potlačit předčasné ukončení')
    assert.equal(await checkbox.isChecked(),false)
    await page.getByText('Model se pokusí tvořit až do požadované délky.',{exact:false}).waitFor()
    await page.getByRole('button',{name:'Zařadit generování'}).click()
    await page.getByText('Úloha je ve frontě; ověřte, že externí pracovní proces na hostiteli běží.').waitFor()
    await checkbox.check(); await page.getByRole('button',{name:'Zařadit generování'}).click()
    await page.getByText('potlačení předčasného ukončení',{exact:false}).last().waitFor()
    assert.deepEqual(sent.map(p=>p.prevent_early_end),[false,true])
    assert(sent.every(p=>p.lyric_revision_id===revision && p.duration_seconds===45))
    console.log(JSON.stringify({ok:true,synthetic_api:true,default_off:true,warning_visible:true,explicit_true_sent:true,job_option_visible:true,no_gpu_task:true}))
  } finally {if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
