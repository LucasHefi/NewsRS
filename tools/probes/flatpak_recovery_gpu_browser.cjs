#!/usr/bin/env node
// Test only the disposable Flatpak and the already interrupted synthetic job.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
async function main() {
  let input = ''; for await (const chunk of process.stdin) input += chunk
  const data = JSON.parse(input)
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(data.origin) || !data.chromium.startsWith('/') || !/^[a-f0-9-]{36}$/.test(data.job_id)) throw Error('Invalid disposable configuration')
  const browser = await chromium.launch({headless:true, executablePath:data.chromium, args:['--no-sandbox']})
  try {
    const page = await browser.newPage(); await page.goto(data.origin)
    await page.getByRole('button', {name:'Generování', exact:true}).click()
    const panel = page.locator('#music-jobs')
    await panel.locator('li').getByText('Přerušeno', {exact:true}).waitFor()
    await panel.getByText('Úloha se sama znovu nespustí.').waitFor()
    const before = await (await page.request.get(data.origin+'/api/v1/music/jobs')).json()
    assert.equal(before.length,1); assert.equal(before[0].id,data.job_id); assert.equal(before[0].retry_job_id,null)
    const original = await (await page.request.get(data.origin+`/api/v1/music/jobs/${data.job_id}/input`)).json()
    assert.equal(original.prevent_early_end, data.expect_prevent_early_end)
    let writes = 0
    await page.route('**/api/v1/music/jobs/*/retry', route => { writes++; return route.continue() })
    await panel.getByRole('button',{name:'Opakovat úlohu Zkušební píseň'}).click()
    await panel.getByText('Opakování je ve frontě; ověřte, že externí hudební proces běží.',{exact:true}).waitFor()
    const after = await (await page.request.get(data.origin+'/api/v1/music/jobs')).json()
    const retry = after.find(item=>item.retry_of_job_id===data.job_id), old=after.find(item=>item.id===data.job_id)
    assert.equal(writes,1); assert.equal(after.length,2); assert.equal(retry.status,'queued'); assert.equal(old.retry_job_id,retry.id)
    const repeated = await (await page.request.get(data.origin+`/api/v1/music/jobs/${retry.id}/input`)).json()
    for (const key of ['lyric_revision_id','lyric_title','lyric_body','style','seed','duration_seconds','steps','model','prevent_early_end']) assert.deepEqual(repeated[key],original[key],key)
    console.log(JSON.stringify({ok:true,retry_id:retry.id,writes,input_preserved:true,prevent_early_end:repeated.prevent_early_end}))
  } finally { await browser.close() }
}
main().catch(error=>{console.error(error);process.exitCode=1})
