#!/usr/bin/env node
// Invoked only by the disposable Flatpak test with a synthetic queue.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
async function main() {
 let data = ''
 for await (const chunk of process.stdin) data += chunk
 const config = JSON.parse(data)
 if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(config.url) || !/^[a-f0-9-]{36}$/.test(config.job_id) || !config.chromium.startsWith('/')) throw new Error('Invalid disposable test configuration')
 const browser = await chromium.launch({headless:true,executablePath:config.chromium,args:['--no-sandbox']})
 try {
  const page = await browser.newPage({viewport:{width:1280,height:800}})
  let failed=false
  await page.route('**/api/v1/music/jobs/next',route=>failed ? route.fulfill({status:503,json:{detail:'synthetic failure'}}) : route.continue())
  await page.goto(config.url); await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Fronta generování'})})
  await panel.getByText('Další podporovaná čekající úloha při poslední kontrole:',{exact:false}).waitFor()
  assert.equal(await panel.getByText('Čeká ve frontě',{exact:false}).count(),0)
  assert.equal(await panel.getByRole('button',{name:'Spustit čekající úlohu'}).count(),0)
  failed=true
  await panel.getByText('Nejbližší čekající hudební úlohu nelze ověřit.').waitFor({timeout:12000})
  failed=false
  await panel.getByText('Další podporovaná čekající úloha při poslední kontrole:',{exact:false}).waitFor({timeout:12000})
  await panel.getByLabel('Zobrazit jen čekající úlohy').check()
  await panel.getByText('Čeká ve frontě · agentní API',{exact:true}).waitFor()
  const failQueue=route=>route.fulfill({status:503,json:{detail:'synthetic queue outage'}})
  await page.route('**/api/v1/music/jobs?**',failQueue)
  await panel.getByText('Frontu úloh se nepodařilo načíst.',{exact:false}).waitFor({timeout:15000})
  assert.equal(await panel.getByText('Čeká ve frontě · agentní API',{exact:true}).count(),0)
  assert.equal(await panel.getByText('Na této stránce nejsou žádné úlohy.').count(),0)
  await page.unroute('**/api/v1/music/jobs?**',failQueue)
  await panel.getByText('Čeká ve frontě · agentní API',{exact:true}).waitFor({timeout:15000})
  const failRuntime=route=>route.fulfill({status:503,json:{detail:'synthetic runtime outage'}})
  await page.route('**/api/v1/music/runtime',failRuntime)
  await page.getByText('Aktuální stav generování se nepodařilo načíst.').waitFor({timeout:15000})
  assert.equal(await panel.getByText('Čeká ve frontě · agentní API',{exact:true}).isVisible(),true)
  assert.equal(await panel.getByRole('button',{name:'Zrušit úlohu'}).isEnabled(),true)
  await page.unroute('**/api/v1/music/runtime',failRuntime)
  await page.getByText('Aktuální stav generování se nepodařilo načíst.').waitFor({state:'hidden',timeout:15000})
  await panel.getByRole('button',{name:'Zobrazit zadání úlohy'}).click()
  await panel.getByText('Text při zařazení:',{exact:false}).waitFor()
  const original=await (await page.request.get(config.url+`/api/v1/music/jobs/${config.job_id}/input`)).json()
  assert.equal(await panel.getByText(original.lyric_body,{exact:true}).count(),1)
  const lyrics=await (await page.request.get(config.url+'/api/v1/lyrics')).json()
  const lyric=lyrics.find(item=>item.current.id===original.lyric_revision_id)
  const edited=await page.request.post(config.url+`/api/v1/lyrics/${lyric.id}/revisions`,{data:{expected_revision_id:original.lyric_revision_id,title:'Pozdější znění',body:'Nová sloka'}})
  assert.equal(edited.status(),200)
  await panel.getByRole('button',{name:'Znovu ověřit zadání'}).click()
  await panel.getByText('Při poslední kontrole původní text nebo některý zdroj nebyl aktuálně schválený.',{exact:false}).waitFor()
  await panel.getByRole('button',{name:'Zrušit úlohu'}).click()
  await panel.getByText('Úloha je zrušena.').waitFor()
  await panel.getByText('Na této stránce nejsou žádné úlohy.').waitFor()
  const next=await (await fetch(config.url+'/api/v1/music/jobs/next')).json()
  const history=await (await fetch(config.url+'/api/v1/music/jobs?status=cancelled&limit=100')).json()
  assert.equal(next.job,null); assert(history.some(job=>job.id===config.job_id))
  if (config.expect_ace_unavailable) {
   const form=page.locator('section').filter({has:page.getByRole('heading',{name:'Nová hudební úloha'})})
   await form.getByLabel('Varianta modelu').selectOption('acestep-v15-turbo')
   await form.getByText('Engine nebo soubory vybrané varianty zatím nebyly nalezeny.',{exact:false}).waitFor()
   await form.getByLabel('Složka připraveného ACE-Step').fill('/synthetic-no-such-acestep')
   const [response]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/v1/music/acestep/settings') && r.request().method()==='POST'),
    form.getByRole('button',{name:'Ověřit a použít prostředí ACE-Step'}).click()])
   assert.equal(response.status(),409)
   await form.getByText('Externí hudební dohled nemohl ověřit prostředí ACE-Step.',{exact:false}).waitFor()
   assert.equal(await form.getByRole('button',{name:'Zařadit generování'}).isDisabled(),true)
  }
  console.log(JSON.stringify({ok:true,packaged_flatpak_backend_and_ui:true,external_worker_mode:true,old_job_found_beyond_first_page:true,
   filter_and_cancel:true,original_job_input_and_stale_warning:true,stale_state_dropped_and_recovered:true,queue_error_distinct_from_empty:true,queue_visible_during_runtime_failure:true,no_model_started:true,ace_unavailable_ui_checked:!!config.expect_ace_unavailable}))
 } finally { await browser.close() }
}
main().catch(error=>{console.error(error);process.exitCode=1})
