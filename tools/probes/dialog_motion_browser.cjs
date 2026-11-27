#!/usr/bin/env node
// Use an isolated build and disposable RSS database; never touch the running UI.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/') || !process.env.NEWSRS_TEST_WEB_ROOT) throw Error('Isolated build and browser required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-dialog-motion-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'feed_selection_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((done, fail) => {
      let output = ''
      const timer = setTimeout(() => fail(Error('Fixture timed out')), 60000)
      server.stdout.on('data', chunk => { output += chunk; const first = output.split('\n')[0]; if (first.startsWith('http://127.0.0.1:')) { clearTimeout(timer); done(first) } })
      server.stderr.on('data', chunk => process.stderr.write(chunk))
      server.on('exit', code => { clearTimeout(timer); fail(Error('Fixture exited ' + code)) })
    })
    browser = await chromium.launch({headless:true, executablePath:process.argv[index + 1], args:['--no-sandbox']})
    for (const reducedMotion of ['no-preference','reduce']) {
      const page = await browser.newPage({viewport:{width:390,height:900},reducedMotion})
      await page.goto(origin)
      const trigger = page.getByRole('button',{name:'Nová skladba',exact:true})
      await trigger.focus()
      assert(await trigger.evaluate(element => element === document.activeElement))
      const outline = await trigger.evaluate(element => ({style:getComputedStyle(element).outlineStyle,width:parseFloat(getComputedStyle(element).outlineWidth)}))
      assert(outline.style !== 'none' && outline.width > 0, 'Focused action must have a visible outline')
      const icon = trigger.locator('svg')
      const transition = await icon.evaluate(element => getComputedStyle(element).transitionProperty)
      assert(reducedMotion === 'reduce' ? !transition.includes('transform') : transition.includes('transform'))
      const before = await trigger.boundingBox()
      await page.mouse.move(before.x + before.width / 2, before.y + before.height / 2)
      await page.mouse.down(); await page.waitForTimeout(120)
      const during = await trigger.boundingBox()
      assert.equal(during.width, before.width); assert.equal(during.height, before.height)
      const transform = await icon.evaluate(element => getComputedStyle(element).transform)
      assert(reducedMotion === 'reduce' ? transform === 'none' : transform !== 'none')
      await page.mouse.move(1, 1); await page.mouse.up()
      await trigger.click()
      const dialog = page.getByRole('dialog',{name:'Nová skladba'})
      await dialog.waitFor()
      const name = await dialog.evaluate(element => getComputedStyle(element).animationName)
      assert.equal(name, reducedMotion === 'reduce' ? 'none' : 'newsrs-dialog-enter')
      assert(await dialog.evaluate(element => element.contains(document.activeElement)), 'Focus must enter the dialog')
      await page.keyboard.press('Escape')
      if (reducedMotion === 'no-preference') {
        await page.locator('.song-dialog-closing').waitFor()
        assert.equal(await dialog.evaluate(element => getComputedStyle(element).animationName), 'newsrs-dialog-exit')
        await page.keyboard.press('Escape')
      }
      await dialog.waitFor({state:'hidden'})
      await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Nová skladba' || document.activeElement?.textContent?.trim() === 'Nová skladba')
      await trigger.click()
      await page.getByRole('button',{name:'Zavřít průvodce'}).click()
      await dialog.waitFor({state:'hidden'})
      await page.close()
    }
    console.log(JSON.stringify({ok:true, normal_motion:true, reduced_motion:true, stable_button_size:true, button_focus:true, dialog_focus:true, escape_and_return:true}))
  } finally { await browser?.close(); server.kill('SIGTERM'); rmSync(dir,{recursive:true,force:true}) }
}
main().catch(error => {console.error(error);process.exitCode=1})
