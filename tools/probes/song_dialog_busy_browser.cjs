#!/usr/bin/env node
// Hold a synthetic request before it reaches any generation service.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index+1]?.startsWith('/') || !process.env.NEWSRS_TEST_WEB_ROOT) throw Error('Isolated build and browser required')
  const root=resolve(__dirname,'../..'), dir=mkdtempSync(join(tmpdir(),'newsrs-text-set-'))
  const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'text_set_draft_browser_server.py'),'--disposable-test-data',dir])
  let browser, release
  try {
    const config=await new Promise((done,fail)=>{let output='';const timer=setTimeout(()=>fail(Error('Fixture timed out')),60000)
      server.stdout.on('data',chunk=>{output+=chunk;const first=output.split('\n')[0];if(first.startsWith('{')){clearTimeout(timer);done(JSON.parse(first))}})
      server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);fail(Error('Fixture exited '+code))})})
    browser=await chromium.launch({headless:true,executablePath:process.argv[index+1],args:['--no-sandbox']})
    const page=await browser.newPage({viewport:{width:1280,height:900}})
    const hold=new Promise(done=>{release=done})
    let sent=0
    await page.route('**/api/v1/song-wizard',async route=>{if(route.request().method()!=='POST')return route.continue();sent++;await hold;await route.fulfill({status:400,json:{detail:'Syntetické odmítnutí'}})})
    await page.goto(config.url)
    await page.getByRole('button',{name:'Nová skladba',exact:true}).click()
    const dialog=page.getByRole('dialog',{name:'Nová skladba'})
    await dialog.locator('.song-source-row').first().click()
    await dialog.getByText('Syntetická sada',{exact:true}).click()
    const endpoint=dialog.getByLabel('Adresa služby')
    if(await endpoint.count()) {await endpoint.fill('http://127.0.0.1:11434');await dialog.getByLabel('Název modelu').fill('synteticky')}
    await dialog.getByRole('button',{name:'Vytvořit skladbu'}).click()
    await dialog.getByRole('button',{name:'Spouštím…'}).waitFor()
    assert.equal(sent,1)
    assert(await dialog.getByRole('button',{name:'Zavřít průvodce'}).isDisabled())
    await page.keyboard.press('Escape')
    assert(await dialog.isVisible())
    assert.equal(await page.locator('.song-dialog-closing').count(),0)
    release();release=null
    await dialog.getByRole('alert').waitFor()
    assert(await dialog.isVisible())
    assert(await dialog.getByRole('button',{name:'Zavřít průvodce'}).isEnabled())
    await dialog.getByRole('button',{name:'Zavřít průvodce'}).click()
    await dialog.waitFor({state:'hidden'})
    console.log(JSON.stringify({ok:true,synthetic_request_held:true,duplicate_requests:sent-1,escape_blocked_while_busy:true,close_reenabled_after_failure:true}))
  } finally {release?.();await browser?.close();server.kill('SIGTERM');rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
