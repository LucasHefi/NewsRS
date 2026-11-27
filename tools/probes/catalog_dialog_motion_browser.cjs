#!/usr/bin/env node
// Cancel a synthetic preset deletion; no destructive action is issued.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const index=process.argv.indexOf('--chromium')
  if(!process.argv.includes('--run-disposable-browser')||index<0||!process.argv[index+1]?.startsWith('/')||!process.env.NEWSRS_TEST_WEB_ROOT)throw Error('Isolated build and browser required')
  const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-text-set-'))
  const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'text_set_draft_browser_server.py'),'--disposable-test-data',dir])
  let browser
  try {
    const config=await new Promise((done,fail)=>{let out='';const timer=setTimeout(()=>fail(Error('Fixture timed out')),60000)
      server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);done(JSON.parse(line))}})
      server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);fail(Error('Fixture exited '+code))})})
    browser=await chromium.launch({headless:true,executablePath:process.argv[index+1],args:['--no-sandbox']})
    for(const reducedMotion of ['no-preference','reduce']) {
      const page=await browser.newPage({viewport:{width:1280,height:900},reducedMotion})
      await page.goto(config.url);await page.getByRole('button',{name:'Nastavení',exact:true}).click()
      await page.getByRole('button',{name:/^Syntetická sada/}).first().click()
      const trigger=page.getByRole('button',{name:'Smazat předvolbu',exact:true})
      await trigger.click()
      const dialog=page.getByRole('alertdialog',{name:'Smazat předvolbu?'})
      const cancel=dialog.getByRole('button',{name:'Zrušit',exact:true});await cancel.waitFor()
      assert(await cancel.evaluate(element=>element===document.activeElement))
      await page.keyboard.press('Escape')
      if(reducedMotion==='no-preference') {
        await page.locator('.song-dialog-closing').waitFor()
        assert.equal(await dialog.evaluate(element=>getComputedStyle(element).animationName),'newsrs-dialog-exit')
        await page.keyboard.press('Enter')
      }
      await dialog.waitFor({state:'hidden'})
      assert(await trigger.evaluate(element=>element===document.activeElement))
      await trigger.click();await cancel.click();await dialog.waitFor({state:'hidden'})
      assert.equal((await page.request.get(config.url+'/api/v1/creation-sets/'+config.set_id)).status(),200)
      const description=page.locator('#set-description')
      await description.fill('Neuložený zkušební popis')
      await page.getByRole('button',{name:'Přehled',exact:true}).click()
      await page.getByRole('button',{name:'Nastavení',exact:true}).click()
      assert.equal(await description.inputValue(),'Neuložený zkušební popis')
      const back=page.getByRole('button',{name:'← Zpět na předvolby'})
      await back.click()
      const discard=page.getByRole('alertdialog',{name:'Neuložené změny'})
      await discard.waitFor();await page.keyboard.press('Escape')
      if(reducedMotion==='no-preference') {
        await page.locator('.song-dialog-closing').waitFor()
        assert.equal(await discard.evaluate(element=>getComputedStyle(element).animationName),'newsrs-dialog-exit')
        await page.keyboard.press('Enter')
      }
      await discard.waitFor({state:'hidden'})
      assert.equal(await description.inputValue(),'Neuložený zkušební popis')
      assert(await back.evaluate(element=>element===document.activeElement))
      await back.click();await discard.getByRole('button',{name:'Pokračovat v úpravách'}).click();await discard.waitFor({state:'hidden'})
      assert.equal(await description.inputValue(),'Neuložený zkušební popis')
      await back.click();await discard.getByRole('button',{name:'Odejít bez uložení'}).click();await discard.waitFor({state:'hidden'})
      await page.getByRole('button',{name:/^Syntetická sada/}).first().click()
      assert.notEqual(await description.inputValue(),'Neuložený zkušební popis')
      let deletes=0
      await page.route('**/api/v1/creation-sets/'+config.set_id,route=>{
        if(route.request().method()!=='DELETE')return route.continue()
        deletes++;return route.fulfill({status:409,json:{detail:'Syntetická kontrola'}})
      })
      await trigger.click()
      const sent=page.waitForResponse(response=>response.request().method()==='DELETE'&&response.url().endsWith(config.set_id))
      await dialog.getByRole('button',{name:'Smazat předvolbu',exact:true}).click();await sent
      await dialog.waitFor({state:'hidden'});assert.equal(deletes,1)
      assert.equal((await page.request.get(config.url+'/api/v1/creation-sets/'+config.set_id)).status(),200)
      await page.close()
    }
    console.log(JSON.stringify({ok:true,normal_and_reduced_motion:true,focus_restored:true,escape_and_button:true,preset_preserved:true,draft_preserved_until_confirm:true,confirm_sent_once:true}))
  }finally{await browser?.close();server.kill('SIGTERM');rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
