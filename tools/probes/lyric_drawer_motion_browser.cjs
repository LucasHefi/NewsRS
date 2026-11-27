#!/usr/bin/env node
// Real overview UI with an isolated synthetic playlist and build.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/') || !process.env.NEWSRS_TEST_WEB_ROOT) throw Error('Isolated build and browser required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'playlist_load_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const config = await new Promise((done, fail) => {
      let output = ''
      const timer = setTimeout(() => fail(Error('Fixture timed out')), 60000)
      server.stdout.on('data', chunk => { output += chunk; const first = output.split('\n')[0]; if (first.startsWith('{')) { clearTimeout(timer); done(JSON.parse(first)) } })
      server.stderr.on('data', chunk => process.stderr.write(chunk))
      server.on('exit', code => { clearTimeout(timer); fail(Error('Fixture exited ' + code)) })
    })
    browser = await chromium.launch({headless:true, executablePath:process.argv[index+1], args:['--no-sandbox']})
    for (const reducedMotion of ['no-preference','reduce']) {
      const page = await browser.newPage({viewport:{width:1280,height:900},reducedMotion})
      await page.goto(config.url)
      const trigger = page.locator('.deck-now').getByRole('button',{name:/^Text skladby/})
      await trigger.click()
      const dialog = page.getByRole('dialog',{name:'Text skladby'})
      const button = dialog.getByRole('button',{name:'Zavřít text skladby'})
      await button.waitFor()
      assert(await button.evaluate(element => element === document.activeElement))
      await page.keyboard.press('Escape')
      if (reducedMotion === 'no-preference') {
        await page.locator('.deck-drawer-closing').waitFor()
        assert.equal(await dialog.evaluate(element => getComputedStyle(element).animationName), 'newsrs-queue-exit')
      }
      await dialog.waitFor({state:'hidden'})
      try { await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label')?.startsWith('Text skladby '), null, {timeout:3000}) }
      catch (error) { console.error('Focus after close:', await page.evaluate(() => document.activeElement?.outerHTML)); throw error }
      await trigger.click(); await button.waitFor(); await button.click(); await dialog.waitFor({state:'hidden'})
      await page.close()
    }
    console.log(JSON.stringify({ok:true, normal_motion:true, reduced_motion:true, focus_and_escape:true, button_close:true}))
  } finally {await browser?.close();server.kill('SIGTERM');rmSync(dir,{recursive:true,force:true})}
}
main().catch(error => {console.error(error);process.exitCode=1})
