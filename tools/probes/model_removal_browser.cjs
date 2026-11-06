#!/usr/bin/env node
// Exercise one removal solely against synthetic files in a disposable directory.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync, writeFileSync, readFileSync, existsSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw new Error('Use --run-disposable-browser --chromium /absolute/path/to/chromium')
  const root = resolve(__dirname, '../..')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-model-removal-'))
  const server = spawn(process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python'), [join(__dirname, 'model_removal_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((resolveOrigin, reject) => {
      let output = ''; const timer = setTimeout(() => reject(new Error('Server timeout')), 60000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); resolveOrigin(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); reject(new Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: process.argv[index + 1], args: ['--no-sandbox'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    let firstCatalog = true, fakeProgress = null, activeSize = 0, expectedRemaining = 0
    await page.route('**/api/v1/models', async route => {
      if (firstCatalog) { firstCatalog = false; await new Promise(resolve => setTimeout(resolve, 3200)) }
      if (fakeProgress) {
        const response = await route.fetch(), data = await response.json()
        const active = data.variants.find(item => item.model === 'yue2-3b-q6_k')
        activeSize = active.expected_size_bytes
        const selected = data.variants.find(item => item.model === 'yue2-3b-q8_0').sources[1]
        Object.assign(selected, { present:false, size_bytes:null, partial_bytes:1073741824, removal_identity:null })
        const vae = data.sources[1].files[1]
        Object.assign(vae, { present:false, size_bytes:null, partial_bytes:512 })
        expectedRemaining = selected.expected_size_bytes - selected.partial_bytes + vae.expected_size_bytes - vae.partial_bytes
        data.disk_free_bytes = 0
        data.download = { running:true, external:false, state:fakeProgress, file:active.name,
          bytes:Math.floor(activeSize / 4), error:null, operation:'download', model:active.model }
        return route.fulfill({ response, json:data })
      }
      return route.continue().catch(() => {})
    })
    await page.goto(origin)
    await page.getByRole('button', { name: 'Modely', exact: true }).click()
    await page.getByText('Načítání modelů trvalo příliš dlouho.', { exact: false }).waitFor()
    await page.getByText('Načítání modelů trvalo příliš dlouho.', { exact: false }).waitFor({ state: 'hidden' })
    await page.getByText('Odhad volného místa v cílovém úložišti modelů:', { exact: false }).waitFor()
    await page.getByText('Odstranit tuto variantu z NewsRS').click()
    const confirmation = page.getByLabel('Chci odstranit uvedenou variantu.')
    const button = page.getByRole('button', { name: 'Odstranit variantu', exact: true })
    assert.equal(await button.isDisabled(), true)
    await confirmation.check()
    assert.equal(await button.isEnabled(), true)
    const folder = join(dir, 'models/yue2-gguf/e630f2b8f6aedf8254c3186438633c1b5eeaf80a')
    const target = join(folder, 'YuE2-3B-Q8_0.gguf')
    writeFileSync(target, 'synthetic replacement')
    await page.getByText('Soubor se změnil; zkontrolujte jej a potvrďte znovu.').waitFor({ timeout: 10000 })
    assert.equal(await button.isDisabled(), true)
    await confirmation.check()
    let removalWrites = 0
    const lostRemoval = async route => { removalWrites++; await route.fetch(); await route.fulfill({status:503,json:{detail:'synteticky ztracena odpoved'}}) }
    await page.route('**/api/v1/models/managed/remove', lostRemoval)
    await button.click()
    await page.getByText('Výsledek nemusí být známý; před dalším pokusem obnovte stav modelů.', {exact:false}).waitFor()
    assert.equal(existsSync(target), false)
    assert.equal(removalWrites, 1)
    assert.equal(await page.getByLabel('Varianta vah').isDisabled(), true)
    await page.waitForTimeout(3000)
    assert.equal(await page.getByLabel('Varianta vah').isDisabled(), true)
    await page.unroute('**/api/v1/models/managed/remove', lostRemoval)
    await page.locator('section').filter({has:page.getByRole('heading',{name:'YuE2 3B'})}).getByRole('button',{name:'Obnovit',exact:true}).click()
    await page.waitForFunction(()=>!document.querySelector('select')?.disabled)
    assert.equal(removalWrites, 1)
    assert.equal(readFileSync(join(folder, 'YuE2-3B-Q6_K.gguf'), 'utf8'), 'synthetic other model')
    assert.equal(readFileSync(join(folder, 'YuE2-Vae-F32.gguf'), 'utf8'), 'synthetic shared vae')
    let acknowledgeWrites=0, releaseAck, observedAck
    const ackStarted=new Promise(done=>{observedAck=done}), ackHeld=new Promise(done=>{releaseAck=done})
    const delayedAck=async route=>{acknowledgeWrites++;const response=await route.fetch();observedAck();await ackHeld;await route.fulfill({response}).catch(()=>{})}
    await page.route('**/api/v1/models/acknowledgment', delayedAck)
    await page.getByLabel('Seznámil/a jsem se s podmínkami této konkrétní verze modelu.').check()
    await page.getByRole('button',{name:'Uložit potvrzení'}).click()
    await ackStarted
    await page.getByText('Výsledek nemusí být známý; před dalším pokusem obnovte stav modelů.',{exact:false}).waitFor({timeout:15000})
    assert.equal(acknowledgeWrites,1)
    assert.equal(await page.getByLabel('Varianta vah').isDisabled(),true)
    releaseAck(); await page.unroute('**/api/v1/models/acknowledgment',delayedAck)
    await page.locator('section').filter({has:page.getByRole('heading',{name:'YuE2 3B'})}).getByRole('button',{name:'Obnovit',exact:true}).click()
    await page.getByText('Seznámení s podmínkami této konkrétní revize je zaznamenáno.').waitFor()
    assert.equal(acknowledgeWrites,1)
    let malformedWrites=0
    const malformedStart=route=>{malformedWrites++;return route.fulfill({status:200,contentType:'application/json',body:'{invalid'})}
    await page.route('**/api/v1/models/download',malformedStart)
    await page.getByRole('button',{name:'Stáhnout nebo pokračovat'}).click()
    await page.getByText('Výsledek nemusí být známý; před dalším pokusem obnovte stav modelů.',{exact:false}).waitFor()
    assert.equal(malformedWrites,1)
    assert.equal(await page.getByLabel('Varianta vah').isDisabled(),true)
    await page.unroute('**/api/v1/models/download',malformedStart)
    await page.locator('section').filter({has:page.getByRole('heading',{name:'YuE2 3B'})}).getByRole('button',{name:'Obnovit',exact:true}).click()
    await page.getByText('Výsledek nemusí být známý; před dalším pokusem obnovte stav modelů.',{exact:false}).waitFor({state:'hidden'})
    assert.equal(malformedWrites,1)
    await page.getByLabel('Varianta vah').selectOption('yue2-3b-q6_k')
    await page.getByText('Odstranit tuto variantu z NewsRS').click()
    await page.getByLabel('Chci odstranit uvedenou variantu.').check()
    await page.getByRole('button',{name:'Odstranit variantu',exact:true}).click()
    await page.getByText('Varianta byla odstraněna z úložiště NewsRS.').waitFor()
    assert.equal(existsSync(join(folder,'YuE2-3B-Q6_K.gguf')),false)
    assert.equal(readFileSync(join(folder,'YuE2-Vae-F32.gguf'),'utf8'),'synthetic shared vae')
    await page.getByLabel('Varianta vah').selectOption('yue2-3b-q8_0')
    fakeProgress = 'downloading'
    const progress = page.getByLabel('Průběh aktuálního souboru')
    await progress.waitFor({ timeout:10000 })
    assert.equal(Number(await progress.getAttribute('max')), activeSize)
    assert.equal(Number(await progress.getAttribute('value')), Math.floor(activeSize / 4))
    const estimated = (expectedRemaining / 1024 ** 3).toLocaleString('cs-CZ', { maximumFractionDigits:2 })
    await page.getByText(`Pro vybranou variantu zbývá přibližně ${estimated} GiB`, { exact:false }).waitFor()
    await page.getByText('Podle poslední kontroly nemusí být v cílovém úložišti dost místa', { exact:false }).waitFor()
    fakeProgress = 'retrying'
    await page.getByText('Spojení se přerušilo, zkouším navázat', { exact:false }).waitFor({ timeout:10000 })
    assert.equal(await progress.count(), 0)
    assert.equal(await page.getByRole('button', { name:'Zastavit přípravu' }).isEnabled(), true)
    fakeProgress = 'verifying'
    await progress.waitFor({ state:'hidden', timeout:10000 })
    await page.getByText('Ověřuji soubor', { exact:false }).waitFor()
    const acePanel = page.locator('section').filter({ has:page.getByRole('heading', { name:'ACE-Step 1.5 Turbo · experimentální' }) })
    await acePanel.getByText('Připravené prostředí nebylo nalezeno.').waitFor()
    await acePanel.getByText('Seznámení s podmínkami této revize modelu zatím není zaznamenáno.').waitFor()
    let aceMode = 'failure'
    const aceRoute = async route => {
      if (aceMode === 'failure') return route.fulfill({ status:503, json:{ detail:'synthetic outage' } })
      const response = await route.fetch(), data = await response.json()
      data.generation_available = aceMode !== 'unsupported'
      data.acestep.detected = aceMode === 'detected'
      data.acestep.external_verifier_required = aceMode === 'external'
      return route.fulfill({ response, json:data })
    }
    await page.route('**/api/v1/music/runtime', aceRoute)
    await acePanel.getByRole('button', { name:'Znovu ověřit ACE-Step' }).click()
    await acePanel.getByText('Stav ACE-Step se nepodařilo načíst.').waitFor()
    aceMode = 'external'; await acePanel.getByRole('button', { name:'Znovu ověřit ACE-Step' }).click()
    await acePanel.getByText('Prostředí se nepodařilo potvrdit;', { exact:false }).waitFor()
    aceMode = 'detected'; await acePanel.getByRole('button', { name:'Znovu ověřit ACE-Step' }).click()
    await acePanel.getByText('Prostředí prošlo základní kontrolou dostupnosti.', { exact:false }).waitFor()
    aceMode = 'unsupported'; await acePanel.getByRole('button', { name:'Znovu ověřit ACE-Step' }).click()
    await acePanel.getByText('Generování hudby není v tomto systému zatím dostupné.').waitFor()
    await page.unroute('**/api/v1/music/runtime', aceRoute)
    await acePanel.getByRole('button', { name:'Nastavit ACE-Step v Generování' }).click()
    await page.getByRole('heading', { name:'Nová hudební úloha' }).waitFor()
    await page.getByLabel('Varianta modelu').locator('option[value="acestep-v15-turbo"]').waitFor({ state:'attached' })
    assert.equal(await page.getByLabel('Varianta modelu').inputValue(), 'acestep-v15-turbo')
    assert.equal(await page.getByLabel('Počet kroků').inputValue(), '8')
    console.log(JSON.stringify({ ok: true, synthetic_files: true, real_backend: true, confirmation_required: true,
      changed_file_requires_reconfirmation: true, selected_variant_removed: true, lost_response_requires_explicit_refresh: true, timeout_after_acknowledgment_requires_explicit_refresh: true, malformed_success_requires_explicit_refresh: true, normal_removal_success: true, other_variant_and_vae_preserved: true, slow_initial_catalog_recovers: true,
      active_variant_file_progress: true, resume_estimate: true, insufficient_space_warning: true, verification_not_misreported_as_progress: true,
      packaged_backend_and_ui: Boolean(process.env.NEWSRS_TEST_WEB_ROOT && process.env.NEWSRS_TEST_BACKEND_ROOT) }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
