#!/usr/bin/env node
// Disposable UI check; requires Playwright and an explicitly supplied Chromium binary.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const flag = process.argv.indexOf('--run-disposable-browser')
  const chromeIndex = process.argv.indexOf('--chromium')
  if (flag < 0 || chromeIndex < 0 || !process.argv[chromeIndex + 1]) {
    throw new Error('Use --run-disposable-browser --chromium /absolute/path/to/chromium')
  }
  const browserBinary = process.argv[chromeIndex + 1]
  if (!browserBinary.startsWith('/')) throw new Error('Chromium path must be absolute.')
  const root = resolve(__dirname, '../..')
  const python = process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-article-ui-'))
  const server = spawn(python, [join(__dirname, 'article_picker_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((resolveOrigin, reject) => {
      let text = ''
      const timeout = setTimeout(() => reject(new Error('Server timeout')), 60000)
      server.stdout.on('data', data => {
        text += data
        const line = text.split('\n')[0]
        if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timeout); resolveOrigin(line) }
      })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timeout); reject(new Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: browserBinary, args: ['--no-sandbox'] })
    const page = await browser.newPage()
    await page.goto(origin)
    await page.getByRole('button', { name: 'Texty', exact: true }).first().click()
    const section = name => page.locator('section.panel').filter({ has: page.getByRole('heading', { name }) })
    const manual = section('Ručně napsat text')
    const ai = section('Navrhnout text pomocí AI')
    const preview = section('Náhled vstupu')
    async function search(container, term, pressEnter = false) {
      const picker = container.locator('details.article-search')
      if (!await picker.evaluate(element => element.open)) await picker.locator('summary').click()
      const input = picker.getByLabel('Název zprávy, souhrn nebo zdroj')
      await input.fill(term)
      if (pressEnter) await input.press('Enter')
      else await picker.getByRole('button', { name: 'Hledat zprávy' }).click()
      await picker.getByText('Vyhledávám zprávy…').waitFor({ state: 'hidden' })
      return picker
    }
    const pendingPicker = manual.locator('details.article-search')
    await pendingPicker.locator('summary').click()
    let releaseDelayed, notifyStarted
    const delayed = new Promise(resolve => { releaseDelayed = resolve })
    const started = new Promise(resolve => { notifyStarted = resolve })
    const hold = async route => { notifyStarted(); await delayed; await route.fulfill({ status: 200, json: [] }).catch(() => {}) }
    await page.route('**/api/v1/articles?decision=selected**', hold)
    await pendingPicker.getByLabel('Název zprávy, souhrn nebo zdroj').fill('odložené')
    await pendingPicker.getByRole('button', { name: 'Hledat zprávy' }).click()
    await started
    await pendingPicker.getByRole('button', { name: 'Zrušit hledání' }).click()
    await pendingPicker.getByText('Hledání bylo zrušeno.', { exact: false }).waitFor()
    releaseDelayed(); await page.unroute('**/api/v1/articles?decision=selected**', hold)
    let releaseTimeout
    const waitForTimeout = new Promise(resolve => { releaseTimeout = resolve })
    const slow = async route => { await waitForTimeout; await route.fulfill({ status: 200, json: [] }).catch(() => {}) }
    await page.route('**/api/v1/articles?decision=selected**', slow)
    await pendingPicker.getByRole('button', { name: 'Hledat zprávy' }).click()
    await pendingPicker.getByText('Hledání trvalo příliš dlouho.', { exact: false }).waitFor({ timeout: 15000 })
    releaseTimeout(); await page.unroute('**/api/v1/articles?decision=selected**', slow)
    let picker = await search(manual, 'Archiv A starsi', true)
    await picker.getByRole('button', { name: 'Použít jako hlavní' }).click()
    assert.match(await manual.locator('#lyric-article option:checked').textContent(), /Archiv A/)
    picker = await search(manual, 'Archiv B druhy')
    await picker.getByRole('button', { name: 'Přidat jako další' }).click()
    await manual.getByRole('button', { name: 'Obnovit', exact: true }).click()
    await manual.locator('#lyric-article').waitFor({ state: 'visible' })
    await page.waitForTimeout(1000)
    assert.match(await manual.locator('#lyric-article option:checked').textContent(), /Archiv A/)
    assert(await manual.getByRole('checkbox', { name: /Archiv B druhy zdroj/ }).isChecked())
    await manual.getByLabel('Název textu').fill('Rucni archiv')
    await manual.getByLabel('Text písně').fill('Rucni text')
    await search(manual, 'Archiv A starsi', true)
    assert(!(await (await fetch(origin + '/api/v1/lyrics')).json()).some(value => value.current.title === 'Rucni archiv'))
    await manual.getByRole('button', { name: 'Uložit návrh' }).click()
    await page.getByText('Návrh je uložený.').waitFor()
    let lyrics = await (await fetch(origin + '/api/v1/lyrics')).json()
    let item = lyrics.find(value => value.current.title === 'Rucni archiv')
    assert.deepEqual(item.sources.map(value => value.title), ['Archiv A starsi zdroj', 'Archiv B druhy zdroj'])

    picker = await search(ai, 'Archiv A starsi')
    await picker.getByRole('button', { name: 'Použít jako hlavní' }).click()
    picker = await search(ai, 'Archiv B druhy')
    await picker.getByRole('button', { name: 'Přidat jako další' }).click()
    await preview.getByRole('button', { name: 'Obnovit', exact: true }).click()
    await ai.locator('#local-gen-article').waitFor({ state: 'visible' })
    await page.waitForTimeout(1000)
    assert.match(await ai.locator('#local-gen-article option:checked').textContent(), /Archiv A/)
    assert(await ai.getByRole('checkbox', { name: /Archiv B druhy zdroj/ }).isChecked())
    await ai.getByLabel('Prompt', { exact: true }).selectOption({ label: 'Zkusebni prompt · verze 1' })
    await ai.getByLabel('Název návrhu').fill('AI archiv')
    await ai.getByLabel('Název modelu ve službě').fill('fake')
    await ai.getByLabel('Časový limit v sekundách').fill('37')
    let sent = 0, requestKey = '', savedId = ''
    const loseReply = async route => {
      if (route.request().method() !== 'POST') return route.continue()
      sent++; const body = route.request().postDataJSON(); requestKey = body.request_key
      assert.equal(body.timeout_seconds, 37)
      const upstream = await route.fetch(); assert.equal(upstream.status(), 200)
      savedId = (await upstream.json()).document_id
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{' })
    }
    await page.route('**/api/v1/lyric-generations', loseReply)
    await ai.getByRole('button', { name: 'Vytvořit návrh' }).click()
    await ai.getByText('Výsledek požadavku není známý.', { exact: false }).waitFor()
    assert.equal(sent, 1)
    const generation = await (await fetch(origin + '/api/v1/lyric-generations/by-request/' + requestKey)).json()
    assert.equal(generation.document_id, savedId)
    await ai.getByRole('button', { name: 'Zjistit stav posledního pokusu' }).click()
    await ai.getByText('Návrh je uložený mezi texty písní.').waitFor()
    assert.equal(sent, 1); await page.unroute('**/api/v1/lyric-generations', loseReply)
    lyrics = await (await fetch(origin + '/api/v1/lyrics')).json()
    item = lyrics.find(value => value.current.title === 'AI archiv')
    assert.deepEqual(item.sources.map(value => value.title), ['Archiv A starsi zdroj', 'Archiv B druhy zdroj'])
    assert.equal((await (await fetch(origin + `/api/v1/lyrics/${item.id}/generation-input`)).json()).timeout_seconds, 37)

    picker = await search(preview, 'Archiv A starsi')
    await picker.getByRole('button', { name: 'Použít jako hlavní' }).click()
    const promptRow = page.locator('li').filter({ hasText: 'Zkusebni prompt' })
      .filter({ has: page.getByRole('button', { name: 'Náhled', exact: true }) }).first()
    await promptRow.getByRole('button', { name: 'Náhled', exact: true }).click()
    await promptRow.getByText('Oddělená zpráva a styl').waitFor()
    assert.match(await promptRow.textContent(), /Archiv A starsi zdroj/)

    picker = await search(manual, 'Archiv B druhy')
    await picker.getByRole('button', { name: 'Přidat jako další' }).click()
    await manual.getByLabel('Název textu').fill('Rozepsaný návrh')
    await manual.getByLabel('Text písně').fill('Rozepsaná sloka')
    const targets = await (await fetch(origin + '/api/v1/articles?decision=selected&current_only=true&q=Archiv%20B%20druhy')).json()
    assert.equal(targets.length, 1)
    const sourceFailure = route => route.fulfill({ status: 503, json: { detail: 'synthetic source outage' } })
    await page.route('**/api/v1/articles?decision=selected**', sourceFailure)
    await manual.getByRole('button', { name: 'Obnovit', exact: true }).click()
    await manual.getByText('Potvrzené zprávy se nepodařilo načíst.', { exact: false }).waitFor()
    assert.equal(await manual.getByLabel('Název textu').inputValue(), 'Rozepsaný návrh')
    assert.equal(await manual.getByLabel('Text písně').inputValue(), 'Rozepsaná sloka')
    assert(await manual.getByRole('button', { name: 'Uložit návrh' }).isDisabled())
    await page.evaluate(async id => {
      const response = await fetch('/__synthetic_test__/revise/' + id, { method: 'POST' })
      if (!response.ok) throw new Error('Synthetic revision failed')
    }, targets[0].id)
    await page.unroute('**/api/v1/articles?decision=selected**', sourceFailure)
    await manual.getByRole('button', { name: 'Obnovit', exact: true }).click()
    await manual.getByText('Některá další zpráva se změnila nebo není dostupná.', { exact: false }).waitFor()
    assert(await manual.getByRole('checkbox', { name: /Archiv B druhy zdroj/ }).isChecked())
    assert(await manual.getByRole('button', { name: 'Uložit návrh' }).isDisabled())
    await preview.getByRole('button', { name: 'Obnovit', exact: true }).click()
    await ai.getByText('Některá další zpráva se změnila nebo není dostupná.', { exact: false }).waitFor()
    assert(await ai.getByRole('button', { name: 'Vytvořit návrh' }).isDisabled())
    picker = await search(manual, 'Archiv B druhy')
    await picker.getByRole('button', { name: 'Přidat jako další' }).click()
    assert(await manual.getByRole('button', { name: 'Uložit návrh' }).isEnabled())
    await page.evaluate(async id => {
      const response = await fetch('/api/v1/articles/' + id + '/decision', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ decision: 'rejected' }),
      })
      if (!response.ok) throw new Error('Synthetic rejection failed')
    }, targets[0].id)
    await manual.getByRole('button', { name: 'Obnovit', exact: true }).click()
    await manual.getByText('Některá další zpráva se změnila nebo není dostupná.', { exact: false }).waitFor()
    assert(await manual.getByRole('button', { name: 'Uložit návrh' }).isDisabled())

    picker = await search(manual, '')
    for (let i = 0; i < 8; i++) {
      await picker.getByRole('button', { name: 'Další zprávy' }).click()
      await picker.getByText('Vyhledávám zprávy…').waitFor({ state: 'hidden' })
    }
    assert.match(await picker.textContent(), /Strana 9/)
    if (process.env.NEWSRS_TEST_SCREENSHOT) await picker.screenshot({ path: process.env.NEWSRS_TEST_SCREENSHOT })
    page.once('dialog', dialog => dialog.accept())
    await page.getByRole('button', { name: 'Zprávy', exact: true }).first().click()
    const inbox = page.locator('section[aria-labelledby="articles-title"]')
    await inbox.getByLabel('Hledat ve zprávách').fill('Archiv A starsi')
    await inbox.getByRole('button', { name: 'Hledat', exact: true }).click()
    await inbox.getByRole('button', { name: 'Vytvořit text ke zprávě Archiv A starsi zdroj' }).click()
    await page.getByText('Vybraná zpráva byla ověřena.', { exact: false }).waitFor()
    await page.waitForFunction(() => ['lyric-article', 'local-gen-article'].every(id => {
      const select = document.getElementById(id)
      return select && select.selectedOptions[0]?.textContent?.includes('Archiv A')
    }))
    assert.match(await section('Ručně napsat text').locator('#lyric-article option:checked').textContent(), /Archiv A/)
    assert.match(await section('Navrhnout text pomocí AI').locator('#local-gen-article option:checked').textContent(), /Archiv A/)
    const finalAI = section('Navrhnout text pomocí AI')
    await finalAI.getByLabel('Prompt', { exact: true }).selectOption({ label: 'Zkusebni prompt · verze 1' })
    await finalAI.getByLabel('Název návrhu').fill('Návrh se změněným zdrojem')
    await finalAI.getByLabel('Název modelu ve službě').fill('fake')
    const target = (await (await page.request.get(origin + '/api/v1/articles?decision=selected&current_only=true&q=Archiv%20A%20starsi')).json())[0]
    assert(target)
    assert.equal((await page.request.post(origin + '/__synthetic_test__/generation-arm')).status(), 200)
    await finalAI.getByRole('button', { name: 'Vytvořit návrh' }).click()
    await page.waitForFunction(async () => (await (await fetch('/__synthetic_test__/generation-status')).json()).started, null, { timeout: 10000 })
    assert.equal((await page.request.post(origin + '/api/v1/articles/' + target.id + '/decision', { data: { decision: 'rejected' } })).status(), 200)
    assert.equal((await page.request.post(origin + '/__synthetic_test__/generation-release')).status(), 200)
    await finalAI.getByText('Některý zdroj se změnil, byl odmítnut nebo odložen;', { exact: false }).waitFor({ timeout: 15000 })
    assert(!(await (await page.request.get(origin + '/api/v1/lyrics')).json()).some(value => value.current.title === 'Návrh se změněným zdrojem'))
    console.log(JSON.stringify({ ok: true, real_backend: true, synthetic_articles: 260,
      cancellable_search_and_timeout: true,
      manual_and_mock_ai_sources_preserved: true, changed_source_during_ai_generation_rejected_in_ui: true, uncertain_ai_reply_recovered_by_key: true, old_article_prompt_preview: true,
      selection_survives_refresh: true, stale_additional_blocked: true,
      draft_preserved_during_source_outage:true, source_changed_during_outage_blocked:true,
      reselected_source_revision_requires_explicit_reselection: true, stale_ai_source_blocked: true,
      pagination_reaches_page: 9, enter_search_does_not_submit_form: true,
      old_article_handoff_to_both_forms: true, no_external_ai_called: true,
      packaged_backend_and_ui: Boolean(process.env.NEWSRS_TEST_BACKEND_ROOT && process.env.NEWSRS_TEST_WEB_ROOT) }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(resolveExit => {
      if (server.exitCode !== null) return resolveExit()
      server.once('exit', resolveExit)
      setTimeout(resolveExit, 5000)
    })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
