const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const orca = process.env.NEWSRS_TEXTS_ORCA === '1'
  const root = mkdtempSync(join(tmpdir(), 'newsrs-text-revisions-'))
  const server = spawn(resolve('.venv/bin/python'), [resolve('tools/probes/article_picker_server.py'), '--disposable-test-data', root])
  let browser
  try {
    const origin = await new Promise((done, fail) => {
      const timer = setTimeout(() => fail(Error('Fixture timeout')), 30000)
      let output = ''
      server.stdout.on('data', chunk => {
        output += chunk
        if (output.includes('\n')) {
          clearTimeout(timer)
          done(output.split('\n')[0])
        }
      })
      server.stderr.on('data', chunk => process.stderr.write(chunk))
    })
    browser = await chromium.launch({ headless: !orca,
      executablePath: orca ? '/opt/google/chrome/google-chrome' : '/usr/bin/google-chrome',
      args: ['--no-sandbox', '--mute-audio', '--force-renderer-accessibility', '--disable-background-networking'] })
    const page = await browser.newPage({ viewport: { width: 390, height: 900 } })
    await page.goto(origin)
    if (orca) await page.bringToFront()
    const api = async (path, data) => {
      const response = data === undefined ? await page.request.get(origin + path)
        : await page.request.post(origin + path, { data, headers: { Origin: origin } })
      assert.ok(response.ok(), await response.text())
      return response.json()
    }
    const article = async title => (await api('/api/v1/articles?decision=selected&current_only=true&q=' + encodeURIComponent(title)))[0]
    const a = await article('Archiv A starsi')
    const b = await article('Archiv B druhy')
    const source = item => ({ article_id: item.id, article_revision_id: item.current_revision_id })
    const open = name => page.locator('.nav-item').filter({ hasText: new RegExp('^' + name + '$') }).click()
    await api('/api/v1/lyrics', { ...source(a), title: 'Jen hlavní zdroj', body: 'Jiný text.' })
    await open('Texty')
    const manual = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'Ručně napsat text' }) })
    await manual.getByText('Vyhledat mezi všemi potvrzenými zprávami').click()
    const articleSearch = manual.getByLabel('Název zprávy, souhrn nebo zdroj')
    await articleSearch.fill('Archiv A starsi')
    await articleSearch.press('Enter')
    await manual.getByRole('button', { name: /^Použít jako hlavní:.*Archiv A/ }).click()
    await articleSearch.fill('Archiv B druhy')
    await articleSearch.press('Enter')
    await manual.getByRole('button', { name: /^Přidat jako další:.*Archiv B/ }).click()
    await manual.getByLabel('Název textu').fill('Dva zdroje')
    await manual.getByLabel('Text písně').fill('Výchozí text.')
    const creation = page.waitForResponse(response => response.url().endsWith('/api/v1/lyrics') &&
      response.request().method() === 'POST')
    await manual.getByRole('button', { name: 'Uložit návrh' }).press('Enter')
    const created = await creation
    assert.equal(created.status(), 201, await created.text())
    let lyric = await created.json()
    assert.deepEqual(lyric.sources.map(item => item.article_revision_id), [a.current_revision_id, b.current_revision_id])
    await page.locator('#lyrics-list').getByRole('status').filter({ hasText: 'Návrh je uložený.' }).waitFor()
    const endpoint = '/api/v1/lyrics/' + lyric.id
    for (let revision = 2; revision <= 23; revision++) {
      lyric = await api(endpoint + '/revisions', { expected_revision_id: lyric.current.id, title: 'Dva zdroje', body: `Pracovní znění ${revision}` })
    }
    lyric = await api(endpoint + '/approval', { expected_revision_id: lyric.current.id })

    async function handoffFromNews(query, title, expectedConfirmation = false) {
      await open('Zprávy')
      const search = page.getByLabel('Hledat ve zprávách')
      const back = page.getByRole('button', { name: '← Zpět na zprávy', exact: true })
      if (await back.isVisible()) await back.press('Enter')
      await search.fill(query)
      await search.press('Enter')
      await page.locator('.mail-row').filter({ hasText: title }).press('Enter')
      let confirmed = false
      if (expectedConfirmation) {
        page.once('dialog', async dialog => {
          confirmed = dialog.message().includes('Rozepsané znění zůstane zachované.')
          await dialog.accept()
        })
      }
      await page.getByRole('button', { name: 'Vytvořit text ke zprávě ' + title }).click()
      await page.getByRole('link', { name: 'Zobrazit texty k této zprávě' }).click()
      if (expectedConfirmation) assert.equal(confirmed, true)
    }
    await handoffFromNews('Archiv A starsi', a.title)
    const generationSource = page.locator('#local-gen-article')
    const generationTitle = page.locator('#local-gen-title')
    await page.waitForFunction(id => document.querySelector('#local-gen-article')?.value === id, a.id)
    await generationTitle.fill('Rozepsaný návrh při předání jiné zprávy')
    const generationPanel = page.locator('section.panel').filter({
      has: page.getByRole('heading', { name: 'Navrhnout text pomocí AI' }),
    })
    await generationPanel.getByText('Vyhledat mezi všemi potvrzenými zprávami').click()
    const generationSearch = generationPanel.getByLabel('Název zprávy, souhrn nebo zdroj')
    await generationSearch.fill('Archiv B druhy')
    await generationSearch.press('Enter')
    await generationPanel.getByRole('button', { name: /^Přidat jako další:.*Archiv B/ }).click()
    assert.equal(await generationPanel.getByRole('checkbox', { name: /Archiv B/ }).isChecked(), true)
    await handoffFromNews('Archiv B druhy', b.title, true)
    await page.waitForFunction(id => document.querySelector('#local-gen-article')?.value === id, b.id)
    assert.equal(await generationSource.inputValue(), b.id)
    assert.equal(await generationTitle.inputValue(), 'Rozepsaný návrh při předání jiné zprávy')
    assert.equal(await generationPanel.getByRole('checkbox', { name: /Archiv B/ }).count(), 0)
    const list = page.locator('#lyrics-list')
    assert.equal(await list.getByLabel('Jen texty k předané zprávě').isChecked(), true)
    const titleSearch = list.getByLabel('Hledat podle názvu textu')
    await titleSearch.fill('DVA ZDROJE')
    await titleSearch.press('Enter')
    const matchingRow = list.locator('.lyrics-list-item').filter({ hasText: 'Dva zdroje' })
    await matchingRow.waitFor()
    await list.getByLabel('Stav textu').selectOption('draft')
    await list.getByText('Filtrům neodpovídají žádné texty.').waitFor()
    await list.getByLabel('Stav textu').selectOption('approved')
    await matchingRow.press('Enter')
    assert.equal(await list.locator('.lyrics-list-item').count(), 1)
    await list.getByRole('button', { name: 'Zrušit filtry textů' }).click()

    const detail = page.locator('#lyric-detail')
    const context = page.getByRole('complementary', { name: 'Zdroje a historie textu' })
    await context.locator('summary').filter({ hasText: /^Hlavní zdroj:.*Archiv A/ }).waitFor()
    await context.locator('summary').filter({ hasText: /^Další zdroj 1:.*Archiv B/ }).waitFor()
    const history = context.getByRole('button', { name: 'Historie textu' })
    if (orca) {
      await page.waitForTimeout(700)
      await history.focus()
      await page.keyboard.press('Tab')
      await page.keyboard.press('Shift+Tab')
      await page.waitForFunction(el => el === document.activeElement, await history.elementHandle())
      await page.waitForTimeout(2300)
    }
    await history.press('Enter')
    await context.getByText('Verze 24 · Schváleno · Dva zdroje').waitFor()
    if (orca) await page.waitForTimeout(1800)
    assert.equal(await context.locator('.prompt-history li').count(), 20)
    await context.getByRole('button', { name: 'Starší verze' }).press('Enter')
    await context.getByText('Verze 1 · Návrh · Dva zdroje').waitFor()
    assert.equal(await context.locator('.prompt-history li').count(), 4)

    await detail.getByRole('button', { name: 'Upravit', exact: true }).press('Enter')
    const editor = detail.getByLabel('Text písně', { exact: true })
    await editor.fill('Moje neuložené znění.')
    const competing = await api(endpoint + '/revisions', {
      expected_revision_id: lyric.current.id, title: 'Dva zdroje', body: 'Znění uložené druhým editorem.',
    })
    assert.equal(competing.current.sequence, 25)
    await detail.getByRole('button', { name: 'Uložit změny', exact: true }).press('Enter')
    const conflict = detail.getByRole('region', { name: 'Souběžná úprava textu' })
    await conflict.getByText('Znění uložené druhým editorem.', { exact: true }).waitFor()
    if (orca) await page.waitForTimeout(3500)
    assert.equal(await editor.inputValue(), 'Moje neuložené znění.')
    await open('Playlist')
    await open('Texty')
    await conflict.getByText('Znění uložené druhým editorem.', { exact: true }).waitFor()
    assert.equal(await editor.inputValue(), 'Moje neuložené znění.')
    const rebase = conflict.getByRole('button', { name: 'Použít uloženou verzi jako základ dalšího uložení' })
    if (orca) {
      await rebase.focus()
      await page.waitForTimeout(2400)
    }
    await rebase.press('Enter')
    assert.equal(await detail.getByLabel('Název textu').evaluate(input => input === document.activeElement), true)
    if (orca) await page.waitForTimeout(2200)
    const rebased = page.waitForResponse(response => response.url().endsWith(endpoint + '/revisions') &&
      response.request().method() === 'POST')
    await detail.getByRole('button', { name: 'Uložit změny', exact: true }).press('Enter')
    const saveResult = await rebased
    assert.equal(saveResult.status(), 200, await saveResult.text())
    const saved = await api(endpoint)
    assert.equal(saved.current.sequence, 26)
    assert.equal(saved.current.status, 'draft')
    assert.equal(saved.current.body, 'Moje neuložené znění.')
    assert.deepEqual(saved.sources.map(item => item.article_revision_id), [a.current_revision_id, b.current_revision_id])
    await list.getByRole('status').filter({ hasText: 'Text je uložený.' }).waitFor()
    if (!orca) {
      const articlePath = '/__synthetic_test__/revise/' + b.id
      await api(articlePath, {})
      const stale = await page.request.post(origin + endpoint + '/approval', {
        data: { expected_revision_id: saved.current.id }, headers: { Origin: origin },
      })
      assert.equal(stale.status(), 409, await stale.text())
      await manual.getByRole('button', { name: 'Obnovit', exact: true }).click()
      await detail.getByText('Některý zdroj se změnil', { exact: false }).waitFor()
      assert.equal(await detail.getByRole('button', { name: 'Schválit text' }).getAttribute('aria-disabled'), 'true')
    }
    console.log(JSON.stringify({ ok: true, viewport: 390, two_source_roles: true, manual_creation_with_two_sources: true,
      repeated_handoff_preserves_generation_draft: true, elected_primary_no_longer_additional: true, filter_by_additional_source: true,
      history_pages: [20, 4], real_concurrent_editor: true, draft_kept_across_navigation: true,
      explicit_rebase_and_keyboard_focus: true, edit_of_approval_creates_draft: true, title_and_state_filters: true,
      ...(orca ? {} : { stale_additional_source_blocks_approval: true }) }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => {
      if (server.exitCode !== null) return done()
      server.once('exit', done)
      setTimeout(done, 2000).unref()
    })
    rmSync(root, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
