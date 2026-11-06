#!/usr/bin/env node
// Read an actual NVIDIA temperature with a disposable database and browser.
const { chromium } = require('playwright')
const { spawn, execFileSync } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-real-gpu') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw Error('Explicit disposable GPU test and Chromium required')
  const temperature = () => {
    const lines = execFileSync('/usr/bin/nvidia-smi', ['--query-gpu=temperature.gpu', '--format=csv,noheader,nounits'], {encoding:'utf8', timeout:5000}).trim().split('\n')
    if (lines.length !== 1 || !/^\d+$/.test(lines[0].trim())) throw Error('Expected one measurable NVIDIA GPU')
    return Number(lines[0].trim())
  }
  const before = temperature()
  if (before < 33 || before > 110) throw Error('Cannot choose a safe synthetic threshold for this temperature')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-real-gpu-alert-'))
  const server = spawn(join(__dirname, '../../.venv/bin/python'), [join(__dirname, 'visual_text_layers_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((ok, fail) => {
      let output = ''; const timer = setTimeout(() => fail(Error('Server timeout')), 60000)
      server.stdout.on('data', chunk => { output += chunk; const line = output.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); ok(line) } })
      server.stderr.on('data', chunk => process.stderr.write(chunk)); server.on('exit', code => {clearTimeout(timer); fail(Error('Server exit ' + code))})
    })
    browser = await chromium.launch({headless:true, executablePath:process.argv[index+1], args:['--no-sandbox']})
    const page = await browser.newPage(); await page.goto(origin)
    const initial = await (await page.request.get(origin+'/api/v1/alert-thresholds')).json()
    const warning = Math.max(30, before - 3)
    const set = await page.request.put(origin+'/api/v1/alert-thresholds', {data:{...initial, gpu_warning_c:warning, gpu_critical_c:120}})
    assert.equal(set.status(), 200)
    const response = await page.request.get(origin+'/api/v1/alerts'), snapshot = await response.json()
    assert.equal(snapshot.checks.gpu, 'available')
    const issue = snapshot.issues.find(item => item.key === 'gpu_temperature')
    assert(issue && issue.severity === 'warning' && issue.highest_celsius >= warning)
    const after = temperature()
    assert(Math.abs(issue.highest_celsius-before) <= 5 && Math.abs(issue.highest_celsius-after) <= 5)
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await page.getByRole('button', {name:/^Upozornění:/}).click()
    const panel = page.getByRole('region', {name:'Centrum upozornění'})
    await panel.getByText('Teplota nejteplejší NVIDIA GPU:', {exact:false}).waitFor({timeout:15000})
    const text = await panel.getByText('Teplota nejteplejší NVIDIA GPU:', {exact:false}).textContent()
    const shown = Number(text.match(/GPU: (\d+(?:[.,]\d+)?) °C/)?.[1]?.replace(',', '.'))
    assert(Number.isFinite(shown) && Math.abs(shown - issue.highest_celsius) <= 5)
    console.log(JSON.stringify({ok:true, disposable_database:true, actual_nvidia_sensor:true, independently_read_celsius:[before,after], api_celsius:issue.highest_celsius, synthetic_warning_threshold:warning, ui_warning_visible:true, ui_celsius:shown}))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM'); await new Promise(done => {if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done,5000)})
    rmSync(dir, {recursive:true, force:true})
  }
}
main().catch(error => {console.error(error);process.exitCode=1})
