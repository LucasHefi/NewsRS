#!/usr/bin/env node
// Test navigation to an old scene revision using only disposable data.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const index=process.argv.indexOf('--chromium')
  if(!process.argv.includes('--run-disposable-browser') || index<0 || !process.argv[index+1]?.startsWith('/')) throw Error('Explicit disposable browser and Chromium path required')
  const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-scene-pages-'))
  const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'visual_text_layers_server.py'),'--disposable-test-data',dir],{env:{...process.env,NEWSRS_TEST_SCENE_MANY:'1'}})
  let browser
  try {
    const origin=await new Promise((ok,fail)=>{
      let output='';const timer=setTimeout(()=>fail(Error('Server timeout')),60000)
      server.stdout.on('data',chunk=>{output+=chunk;const line=output.split('\n')[0];if(line.startsWith('http://127.0.0.1:')){clearTimeout(timer);ok(line)}})
      server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);fail(Error('Server exited '+code))})
    })
    browser=await chromium.launch({headless:true,executablePath:process.argv[index+1],args:['--no-sandbox']})
    const page=await browser.newPage();await page.goto(origin)
    await page.getByRole('button',{name:'Stream',exact:true}).first().click()
    await page.getByRole('button',{name:'Scény a zvuk',exact:true}).click()
    const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Obrázky, videa a návrhy scén'})})
    await panel.locator('li').filter({hasText:'Dlouhá historie'}).getByRole('button',{name:'Načíst scénu'}).click()
    await panel.getByRole('button',{name:'Historie scény'}).click()
    const older=panel.getByRole('button',{name:'Starší verze'})
    for(let i=0;i<8;i++){
      await older.click()
      await panel.getByText(`Strana ${i+2}`,{exact:true}).last().waitFor()
    }
    await panel.getByRole('button',{name:'Načíst verzi 1 jako návrh'}).click()
    await panel.getByText('Obsah verze 1 je načtený jako neuložený návrh.',{exact:false}).waitFor()
    assert.equal(await panel.locator('#visual-text-0').inputValue(),'Text první verze')
    let scene=(await (await page.request.get(origin+'/api/v1/visual/scenes')).json())[0]
    assert.equal(scene.revision,205)
    page.once('dialog',dialog=>dialog.accept())
    await panel.getByRole('button',{name:'Uložit scénu'}).click()
    await panel.getByText('Scéna je uložená v aplikaci.',{exact:false}).waitFor()
    scene=(await (await page.request.get(origin+'/api/v1/visual/scenes')).json())[0]
    assert.equal(scene.revision,206);assert.equal(scene.text_layers[0].content,'Text první verze')
    console.log(JSON.stringify({ok:true,synthetic_revisions:205,oldest_reached:true,oldest_saved_as_new:true}))
  } finally {
    if(browser)await browser.close()
    server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)})
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
