#!/usr/bin/env node
// Runs against temporary data and a synthetic local OBS.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const i = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || i < 0 || !process.argv[i + 1]?.startsWith('/')) throw new Error('Expected --run-disposable-browser --chromium /absolute/path')
  const root = resolve(__dirname, '../..'); const dir = mkdtempSync(join(tmpdir(), 'newsrs-output-ui-'))
  const server = spawn(join(root,'.venv/bin/python'), [join(__dirname,'obs_output_inspect_server.py'),'--disposable-test-data',dir])
  let browser
  try {
    const config = await new Promise((resolveConfig, reject) => {
      let text = ''; const timer=setTimeout(() => reject(new Error('Server timeout')),60000)
      server.stdout.on('data', chunk => { text+=chunk; if (text.includes('\n')) { clearTimeout(timer); resolveConfig(JSON.parse(text.split('\n')[0])) } })
      server.stderr.on('data', data => process.stderr.write(data)); server.on('exit', code => { clearTimeout(timer); reject(new Error('Server exit '+code)) })
    })
    browser = await chromium.launch({headless:true, executablePath:process.argv[i+1], args:['--no-sandbox']})
    const page=await browser.newPage({viewport:{width:1280,height:720}})
    await page.goto(config.origin); await page.getByRole('button',{name:'Stream',exact:true}).first().click()
    const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Porovnat kvalitu s profilem OBS'})})
    await panel.getByText('Při změně hodnot v profilu během vysílání může běžící přenos nadále používat předchozí hodnoty.', {exact: false}).waitFor()
    await panel.getByLabel('Port OBS pro porovnání kvality').fill(String(config.obs_port))
    await panel.getByLabel('Heslo OBS pro porovnání kvality').fill('test-password')
    await panel.getByRole('button',{name:'Načíst kvalitu z OBS'}).click()
    await panel.getByText(/Video datový tok: návrh 6000 kb\/s; profil OBS 6000 kb\/s — Shoda/).waitFor()
    await panel.getByText(/Audio datový tok: návrh 128 kb\/s; profil OBS 160 kb\/s — Liší se/).waitFor()
    await panel.getByText(/Nastavená audio stopa: návrh 1; profil OBS Neznámé — Nelze porovnat/).waitFor()
    assert.equal(await panel.getByLabel('Heslo OBS pro porovnání kvality').inputValue(),'')
    await page.getByLabel('Video bitrate v kb/s').fill('5000')
    await panel.getByText(/Video datový tok: návrh 5000 kb\/s; profil OBS 6000 kb\/s — Liší se/).waitFor()
    await panel.getByLabel('Port OBS pro porovnání kvality').fill('4455')
    assert.equal(await panel.getByText(/Video datový tok: návrh/).count(),0)
    console.log(JSON.stringify({ok:true,actual_backend:true,synthetic_obs:true,match_difference_unknown:true,draft_change_recompared:true,live_profile_warning:true,password_cleared:true,stale_port_cleared:true}))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM'); await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit',done); setTimeout(done,5000) })
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error => { console.error(error); process.exitCode=1 })
