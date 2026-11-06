#!/usr/bin/env node
// Verify scene history origin using only disposable synthetic data.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw Error('Explicit disposable browser and Chromium path required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-scene-origin-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'visual_text_layers_server.py'), '--disposable-test-data', dir],
    { env: { ...process.env, NEWSRS_TEST_SCENE_AGENT_ORIGIN:'1' } })
  let browser
  try {
    const origin = await new Promise((ok, fail) => {
      let output=''; const timer=setTimeout(()=>fail(Error('Server timeout')),60000)
      server.stdout.on('data',chunk=>{output+=chunk;const line=output.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timer);ok(line)}})
      server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);fail(Error('Server exited '+code))})
    })
    browser=await chromium.launch({headless:true,executablePath:process.argv[index+1],args:['--no-sandbox']})
    const page=await browser.newPage();await page.goto(origin)
    await page.getByRole('button',{name:'Stream',exact:true}).first().click()
    const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Obrázky, videa a návrhy scén'})})
    await panel.locator('li').filter({hasText:'Agentní test'}).getByRole('button',{name:'Načíst scénu'}).click()
    await panel.getByRole('button',{name:'Historie scény'}).click()
    const history=panel.locator('li').filter({hasText:/^Verze \d/})
    await history.first().waitFor()
    assert.match(await history.nth(0).innerText(), /Verze 2.*původ nezaznamenán/)
    assert.match(await history.nth(1).innerText(), /Verze 1.*agentní API/)
    await panel.getByLabel('Název scény').fill('Rozpracovaný název')
    page.once('dialog', dialog=>dialog.dismiss())
    await panel.getByRole('button',{name:'Načíst verzi 1 jako návrh'}).click()
    assert.equal(await panel.getByLabel('Název scény').inputValue(), 'Rozpracovaný název')
    page.once('dialog', dialog=>dialog.accept())
    await panel.getByRole('button',{name:'Načíst verzi 1 jako návrh'}).click()
    await panel.getByText('Obsah verze 1 je načtený jako neuložený návrh.',{exact:false}).waitFor()
    let saved=(await (await page.request.get(origin+'/api/v1/visual/scenes')).json())[0]
    assert.equal(saved.revision,2);assert.equal(saved.text_layers[0].content,'Novější text')
    page.once('dialog', dialog=>dialog.dismiss())
    await panel.getByRole('button',{name:'Uložit scénu'}).click()
    saved=(await (await page.request.get(origin+'/api/v1/visual/scenes')).json())[0]
    assert.equal(saved.revision,2)
    page.once('dialog', dialog=>dialog.accept())
    await panel.getByRole('button',{name:'Uložit scénu'}).click()
    await panel.getByText('Scéna je uložená v aplikaci.',{exact:false}).waitFor()
    saved=(await (await page.request.get(origin+'/api/v1/visual/scenes')).json())[0]
    assert.equal(saved.revision,3);assert.equal(saved.text_layers.length,0)
    assert.equal((await (await page.request.get(origin+`/api/v1/visual/scenes/${saved.id}/revisions/2`)).json()).text_layers[0].content,'Novější text')
    await panel.getByRole('button',{name:'Historie scény'}).click()
    await panel.getByRole('button',{name:'Načíst verzi 2 jako návrh'}).click()
    await panel.getByText('Obsah verze 2 je načtený jako neuložený návrh.',{exact:false}).waitFor()
    const external=await page.request.put(origin+`/api/v1/visual/scenes/${saved.id}`,{data:{name:'Souběžná změna',items:[],overlays:[],text_layers:[],transition:'cut',expected_revision:3}})
    assert.equal(external.status(),200)
    page.once('dialog',dialog=>dialog.accept())
    await panel.getByRole('button',{name:'Uložit scénu'}).click()
    await panel.getByText('Scéna byla změněna. Načtěte aktuální verzi.').waitFor()
    assert.equal(await panel.getByLabel('Název scény').inputValue(),'Agentní test')
    saved=(await (await page.request.get(origin+`/api/v1/visual/scenes/${saved.id}`)).json())
    assert.equal(saved.revision,4);assert.equal(saved.name,'Souběžná změna')
    console.log(JSON.stringify({ok:true,actual_agent_write:true,ordinary_revision_unknown:true,restore_requires_save:true,declined_changes_preserved:true,concurrent_update_rejected:true,synthetic_data:true}))
  } finally {
    if(browser)await browser.close()
    server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)})
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
