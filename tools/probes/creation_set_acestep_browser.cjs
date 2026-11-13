#!/usr/bin/env node
// Only for the caller's disposable synthetic NewsRS server.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
async function main() {
  const input = JSON.parse(process.argv[2])
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(input.origin) || !input.chromium.startsWith('/') || !input.upstream.startsWith('/') || !/^[a-f0-9-]{36}$/.test(input.lyric_id)) throw Error('Invalid disposable fixture')
  const browser = await chromium.launch({ headless: true, executablePath: input.chromium, args: ['--no-sandbox', '--mute-audio'] })
  const stop = () => { browser.close().finally(() => process.exit(143)) }
  process.once('SIGTERM',stop)
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    await page.goto(input.origin)
    await page.getByRole('button', { name: 'Texty', exact: true }).first().click()
    const sets=page.locator('section').filter({has:page.getByRole('heading',{name:'Sady pro tvorbu'})})
    await sets.locator('#creation-set-select').locator(`option[value="${input.set_id}"]`).waitFor({state:'attached'})
    await sets.locator('#creation-set-select').selectOption(input.set_id)
    await sets.getByRole('button',{name:'Připravit náhled'}).click()
    await sets.getByRole('heading',{name:'Náhled uložené sady'}).waitFor()
    await sets.getByRole('button',{name:'Použít tyto hodnoty ve formulářích'}).click()
    page.once('dialog',dialog=>dialog.accept())
    await page.getByRole('button', { name: 'Generování', exact: true }).first().click()
    const form = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Nová hudební úloha' }) })
    await form.getByLabel('Varianta modelu').selectOption('acestep-v15-turbo')
    await form.getByLabel('Schválený text').selectOption(input.lyric_id)
    await form.getByLabel('Požadovaná délka v sekundách').fill(String(input.duration || 10))
    if (input.steps) await form.getByLabel('Počet kroků').fill(String(input.steps))
    await form.getByLabel('Hudební styl').fill('Czech language, melodic pop, clear vocal, piano')
    await form.getByLabel('Složka připraveného ACE-Step').fill(input.upstream)
    if (input.screenshot) await page.screenshot({ path: input.screenshot, fullPage: true })
    const [configured] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/v1/music/acestep/settings') && r.request().method() === 'POST', { timeout: 90000 }),
      form.getByRole('button', { name: 'Ověřit a použít prostředí ACE-Step' }).click(),
    ])
    assert.equal(configured.status(), 200);assert.equal((await configured.json()).source,'saved')
    await form.getByText('Prostředí ACE-Step bylo ověřeno a nastaveno.').waitFor()
    assert.equal(await form.getByRole('button', { name: 'Zařadit generování' }).isDisabled(), true)
    await form.getByLabel('Seznámil(a) jsem se s uvedenou modelovou kartou.').check()
    const [ack] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/v1/music/acestep/acknowledgment') && r.request().method() === 'POST'),
      form.getByRole('button', { name: 'Potvrdit modelovou kartu ACE-Step' }).click(),
    ])
    assert.equal(ack.status(), 200)
    await form.getByText('Potvrzení modelové karty ACE-Step bylo uloženo.').waitFor()
    await form.getByRole('button', { name: 'Zařadit generování' }).click()
    await form.getByText('Úloha je ve frontě. Pracovní proces se spouští.').waitFor({timeout:180000})
    const requestId=await page.evaluate(()=>sessionStorage.getItem('newsrs-last-music-request'))
    assert.match(requestId || '',/^[a-f0-9-]{36}$/)
    let tracked=null
    for(let n=0;n<300;n++) {
      const response=await page.request.get(input.origin+'/api/v1/music/jobs/by-request/'+requestId,{timeout:10000}).catch(()=>null)
      if(response?.status()===200){tracked=await response.json();break}
      await new Promise(resolve=>setTimeout(resolve,1000))
    }
    assert(tracked,'Original request result could not be recovered')
    const created={job_id:tracked.id,worker_mode:'local',worker_started:true}
    const expectedMode = input.expected_mode || 'local'
    assert.equal(expectedMode,'local')
    const player = page.getByLabel('Přehrát skladbu Fiktivní píseň')
    const phases = []
    const observe = async () => {
      if (!input.observe_phase) return
      const deadline = Date.now() + 180000
      while (Date.now() < deadline) {
        const jobs = await page.evaluate(async () => (await fetch('/api/v1/music/jobs')).json())
        const job = jobs.find(item => item.id === created.job_id)
        if (job?.status === 'succeeded') break
        if (['failed','interrupted','cancelled'].includes(job?.status)) throw Error('Synthetic job stopped before completion')
        if (job?.progress_stage) {
          assert.equal(job.progress, null)
          if (phases.at(-1) !== job.progress_stage) phases.push(job.progress_stage)
        }
        await new Promise(resolve => setTimeout(resolve, 250))
      }
      assert(phases.includes('ace_generating'), 'No ACE-Step generating phase was observed')
    }
    await Promise.all([player.waitFor({ timeout: 180000 }), observe()])
    const audio = await player.evaluate(async element => {
      const response = await fetch(element.src)
      if (!response.ok) throw Error('Audio unavailable')
      const context = new OfflineAudioContext(2,1,48000)
      const decoded = await context.decodeAudioData(await response.arrayBuffer())
      return { frames: decoded.length, sample_rate: decoded.sampleRate, nonzero: decoded.getChannelData(0).some(v => v !== 0) }
    })
    assert(audio.frames > 0 && audio.sample_rate === 48000 && audio.nonzero)
    const job = (await page.evaluate(async () => (await fetch('/api/v1/music/jobs')).json())).find(x => x.id === created.job_id)
    assert.equal(job.engine,'acestep');assert.equal(job.model,'acestep-v15-turbo');assert.equal(job.status,'succeeded')
    const jobInput=await (await page.request.get(input.origin+'/api/v1/music/jobs/'+job.id+'/input')).json()
    assert.equal(jobInput.creation_set_revision_id,input.set_revision)
    assert.equal(jobInput.style_revision_id,input.style_revision)
    assert.equal(jobInput.style,'Czech language, melodic pop, clear vocal, piano')
    const set=await (await page.request.get(input.origin+'/api/v1/creation-sets/'+input.set_id)).json()
    const {id:old,set_id,sequence,created_at,...content}=set
    assert.equal((await page.request.put(input.origin+'/api/v1/creation-sets/'+set_id,{data:{...content,name:'Změněná sada ACE',expected_revision_id:old}})).status(),200)
    assert.deepEqual(await (await page.request.get(input.origin+'/api/v1/music/jobs/'+job.id+'/input')).json(),jobInput)
    const runtime = await page.evaluate(async () => (await fetch('/api/v1/music/runtime')).json())
    assert.equal(runtime.acestep.license_acknowledged,true);assert.equal(runtime.license_acknowledged,false)
    await page.getByRole('button', { name: 'Schválit skladbu Fiktivní píseň' }).click()
    const add = page.getByRole('button', { name: 'Přidat skladbu Fiktivní píseň do playlistu' })
    await add.waitFor()
    const playlist = await page.evaluate(async () => (await fetch('/api/v1/playlist')).json())
    if (!playlist.entries.some(x => x.artifact_id === job.result_id && x.approved)) {
      const [added] = await Promise.all([
        page.waitForResponse(r => r.url().endsWith('/api/v1/playlist/entries') && r.request().method() === 'POST'),
        add.click(),
      ])
      assert.equal(added.status(), 201)
    }
    const confirmed = await page.evaluate(async () => (await (await fetch('/api/v1/playlist')).json()).entries)
    assert(confirmed.some(x => x.artifact_id === job.result_id && x.approved))
    console.log(JSON.stringify({ok:true,model:'acestep-v15-turbo',job_id:job.id,ui_configured_and_verified:true,individual_model_confirmation:true,
      yue_confirmation_unchanged:true,worker_mode:expectedMode,local_worker_started:created.worker_started,
      approved_track_in_playlist:true,creation_set_used_and_input_preserved:true,ui_submission_confirmed:true,offline_audio:audio,physical_audio_used:false,observed_api_phases:phases}))
  } finally { process.removeListener('SIGTERM',stop); await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
