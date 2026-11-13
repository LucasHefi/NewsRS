#!/usr/bin/env node
// Opt-in, synthetic UI workflow with real local text and GPU music models.
const { chromium } = require('playwright')
const { spawn, spawnSync } = require('node:child_process')
const { createHash, randomUUID } = require('node:crypto')
const { mkdtempSync, mkdirSync, rmSync, readFileSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const value = flag => { const index = process.argv.indexOf(flag); return index < 0 ? null : process.argv[index + 1] }
  const chromiumPath = value('--chromium'), install = value('--ollama-install'), models = value('--ollama-models'), model = value('--text-model')
  const deb = value('--deb'), digest = value('--deb-sha256')
  if (Boolean(deb) !== Boolean(digest) || (deb && (!deb.startsWith('/') || !/^[a-f0-9]{64}$/.test(digest))))
    throw new Error('A DEB requires an absolute path and --deb-sha256.')
  if (!process.argv.includes('--run-synthetic-gpu') || ![chromiumPath, install, models].every(x => x?.startsWith('/')) || !model)
    throw new Error('Expected --run-synthetic-gpu --chromium /path --ollama-install /path --ollama-models /path --text-model name')
  if (deb && createHash('sha256').update(readFileSync(deb)).digest('hex') !== digest) throw Error('DEB hash does not match')
  const root = resolve(__dirname, '../..'), temporary = mkdtempSync(join(tmpdir(), 'newsrs-ui-real-'))
  const data = join(temporary, 'data'); mkdirSync(data, {mode:0o700})
  let python = process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python')
  let backend = join(root, 'backend'), web = join(root, 'frontend/dist')
  if (deb) {
    const extracted = join(temporary, 'package'); mkdirSync(extracted, {mode:0o700})
    const unpack = spawnSync('dpkg-deb',['--extract',deb,extracted],{encoding:'utf8'})
    if (unpack.status !== 0) { rmSync(temporary,{recursive:true,force:true}); throw Error('Cannot unpack DEB') }
    python = '/usr/bin/python3.14'
    backend = join(extracted, 'usr/lib/newsrs-prototype/python')
    web = join(extracted, 'usr/share/newsrs-prototype/web')
  }
  const server = spawn(python,
    [join(__dirname, 'ui_real_pipeline_server.py'), '--disposable-test-data', data, '--ollama-install', install,
     '--ollama-models', models, '--text-model', model, '--backend-root', backend, '--web-root', web],
    { stdio: ['ignore', 'pipe', 'pipe'], env:{...process.env,PYTHONPATH:backend,PYTHONNOUSERSITE:'1'} })
  let browser, page, result, stage = 'startup'
  try {
    const config = await new Promise((resolveConfig, reject) => {
      let output = '', errors = ''
      const timeout = setTimeout(() => reject(Error('Test server timeout: ' + errors.slice(-1000))), 60000)
      server.stdout.on('data', value => { output += value; if (output.includes('\n')) { clearTimeout(timeout); try { resolveConfig(JSON.parse(output.split('\n')[0])) } catch (e) { reject(e) } } })
      server.stderr.on('data', value => { errors += value })
      server.on('exit', code => { clearTimeout(timeout); reject(Error('Test server exited: ' + code + ' ' + errors.slice(-1000))) })
    })
    browser = await chromium.launch({headless:true, executablePath:chromiumPath, args:['--no-sandbox','--mute-audio']})
    page = await browser.newPage({viewport:{width:1920,height:1080}})
    page.setDefaultTimeout(15000)
    await page.goto(config.origin)
    stage = 'rss'
    await page.getByRole('button',{name:'Zprávy',exact:true}).click()
    await page.getByLabel('Název zdroje',{exact:true}).fill('Fiktivní UI zdroj')
    await page.getByLabel('Adresa zdroje',{exact:true}).fill('https://example.org/rss')
    await page.getByRole('button',{name:'Přidat zdroj',exact:true}).click()
    await page.getByRole('button',{name:'Načíst zprávy ze zdroje Fiktivní UI zdroj'}).click()
    const article = page.locator('.article-list li').filter({hasText:'Ve městě otevřeli knihovnu'})
    await article.getByRole('button',{name:'Vybrat',exact:true}).click()
    await article.getByRole('button',{name:'Vytvořit text ke zprávě Ve městě otevřeli knihovnu'}).click()
    stage = 'prompt'
    await page.locator('#prompt-name').fill('Fiktivní UI prompt')
    await page.locator('#prompt-instruction').fill('Napiš pouze krátkou českou sloku o zprávě, nejvýše dva řádky. Nepřidávej jiná fakta.')
    await page.locator('#prompt-name').locator('..').getByRole('button',{name:'Uložit prompt',exact:true}).click()
    stage = 'creation set'
    const prompts=await (await page.request.get(config.origin+'/api/v1/prompts')).json()
    const styleResponse=await page.request.post(config.origin+'/api/v1/music/styles',{data:{id:randomUUID(),name:'Fiktivní hudební styl',instruction:'Czech language, melodic pop'}})
    assert.equal(styleResponse.status(),201);const style=await styleResponse.json()
    const setResponse=await page.request.post(config.origin+'/api/v1/creation-sets',{data:{id:randomUUID(),name:'Fiktivní sada',prompt_revision_id:prompts[0].current.id,style_revision_id:style.id,lyric_style:'stručná sloka',duration_seconds:10,steps:8,output_limit:150,timeout_seconds:120}})
    assert.equal(setResponse.status(),201);const creationSet=await setResponse.json()
    const sets=page.locator('section').filter({has:page.getByRole('heading',{name:'Sady pro tvorbu'})})
    await sets.getByRole('button',{name:'Obnovit sady'}).click()
    await sets.locator('#creation-set-select').locator(`option[value="${creationSet.set_id}"]`).waitFor({state:'attached'})
    await sets.locator('#creation-set-select').selectOption(creationSet.set_id)
    await sets.getByRole('button',{name:'Připravit náhled'}).click()
    await sets.getByRole('heading',{name:'Náhled uložené sady'}).waitFor()
    await sets.getByRole('button',{name:'Použít tyto hodnoty ve formulářích'}).click()
    stage = 'lyric generation'
    await page.locator('#local-gen-prompt').selectOption({label:'Fiktivní UI prompt · verze 1'})
    await page.locator('#local-gen-title').fill('Fiktivní UI píseň')
    await page.locator('#local-gen-endpoint').fill(config.model_endpoint)
    await page.locator('#local-gen-model').fill(config.text_model)
    await page.locator('#local-gen-style').fill('krátká sloka')
    await page.locator('#local-gen-limit').fill('150')
    await page.getByRole('button',{name:'Vytvořit návrh',exact:true}).click()
    await page.getByText('Návrh je uložený mezi texty písní.').waitFor({timeout:180000})
    const stop = await page.request.post(config.origin+'/__test/stop-text-service')
    assert.equal(stop.status(),200)
    stage = 'lyric approval'
    const lyric = page.locator('.article-list li').filter({hasText:'Fiktivní UI píseň'})
    await lyric.getByRole('button',{name:'Schválit text',exact:true}).click()
    await lyric.getByRole('button',{name:'Vytvořit hudbu z textu Fiktivní UI píseň'}).click()
    stage = 'music generation'
    await page.getByText('Schválený text byl předvyplněn.',{exact:false}).waitFor()
    await page.locator('#music-duration').fill('10')
    await page.locator('#music-steps').fill('8')
    await page.locator('#music-style').fill('Czech language, melodic pop')
    await page.getByRole('button',{name:'Zařadit generování',exact:true}).click()
    const approve = page.getByRole('button',{name:'Schválit skladbu Fiktivní UI píseň'})
    await approve.waitFor({timeout:240000})
    stage = 'track approval'
    await approve.click()
    await page.getByRole('button',{name:'Přidat skladbu Fiktivní UI píseň do playlistu'}).click()
    stage = 'playlist playback'
    page.once('dialog',dialog=>dialog.accept())
    await page.getByRole('button',{name:'Playlist',exact:true}).click()
    await page.getByRole('heading',{name:'Playlist',exact:true}).waitFor()
    await page.getByText('Fiktivní UI píseň',{exact:false}).first().waitFor()
    await page.getByRole('button',{name:'Přehrát playlist',exact:true}).click()
    await page.waitForFunction(() => [...document.querySelectorAll('audio')].some(a => !a.paused && a.currentTime > .25), null, {timeout:30000})
    const snapshot = await page.evaluate(async () => {
      const [articles, prompts, lyrics, jobs, playlist] = await Promise.all(['/api/v1/articles','/api/v1/prompts','/api/v1/lyrics','/api/v1/music/jobs','/api/v1/playlist'].map(async p => (await fetch(p)).json()))
      return {articles, prompts, lyrics, jobs, playlist, playing:[...document.querySelectorAll('audio')].some(a=>!a.paused&&a.currentTime>.25)}
    })
    assert.equal(snapshot.articles[0].decision,'selected')
    assert.equal(snapshot.lyrics[0].current.status,'approved')
    assert.equal(snapshot.lyrics[0].generation.provider,'local')
    assert.equal(snapshot.lyrics[0].generation.model_requested,config.text_model)
    assert.equal(snapshot.lyrics[0].source.article_revision_id,snapshot.articles[0].current_revision_id)
    assert.equal(snapshot.lyrics[0].generation.prompt_revision_id,snapshot.prompts[0].current.id)
    const generations=await (await page.request.get(config.origin+'/api/v1/lyric-generations')).json()
    const textGeneration=generations.find(value=>value.document_id===snapshot.lyrics[0].id);assert.ok(textGeneration)
    const textInput=await (await page.request.get(config.origin+'/api/v1/lyric-generations/'+textGeneration.id+'/input')).json()
    const musicInput=await (await page.request.get(config.origin+'/api/v1/music/jobs/'+snapshot.jobs[0].id+'/input')).json()
    assert.equal(textInput.creation_set_revision_id,creationSet.id)
    assert.equal(musicInput.creation_set_revision_id,creationSet.id)
    assert.equal(musicInput.style_revision_id,style.id)
    assert.equal(musicInput.style,'Czech language, melodic pop')
    const {id:oldRevision,set_id:localSet,sequence,created_at,...content}=creationSet
    const changedSet=await page.request.put(config.origin+'/api/v1/creation-sets/'+localSet,{data:{...content,name:'Změněná sada',expected_revision_id:oldRevision}})
    assert.equal(changedSet.status(),200)
    const changedStyle=await page.request.put(config.origin+'/api/v1/music/styles/'+style.style_id,{data:{name:'Změněný styl',description:'',instruction:'jiný styl',enabled:false,expected_revision_id:style.id}})
    assert.equal(changedStyle.status(),200)
    assert.deepEqual(await (await page.request.get(config.origin+'/api/v1/lyric-generations/'+textGeneration.id+'/input')).json(),textInput)
    assert.deepEqual(await (await page.request.get(config.origin+'/api/v1/music/jobs/'+snapshot.jobs[0].id+'/input')).json(),musicInput)
    assert.equal(snapshot.jobs[0].status,'succeeded')
    assert.equal(snapshot.jobs[0].engine,'yue2')
    assert.equal(snapshot.jobs[0].model,'yue2-3b-q8_0')
    assert.equal(snapshot.jobs[0].lyric_revision_id,snapshot.lyrics[0].current.id)
    assert.equal(snapshot.playlist.entries.length,1)
    assert.equal(snapshot.playlist.entries[0].artifact_id,snapshot.jobs[0].result_id)
    assert.equal(snapshot.playlist.entries[0].approved,true)
    assert.equal(snapshot.playlist.entries[0].source_current,true)
    assert.equal(snapshot.playing,true)
    const gpu = await (await page.request.get(config.origin+'/__test/gpu-observation')).json()
    assert.ok(gpu.owned_gpu_samples>0 && gpu.max_mib>0, 'The owned YuE2 process was not observed in GPU memory')
    result={ok:true,synthetic_feed:true,actual_local_text_model:config.text_model,actual_yue_gpu_worker:true,
      article_selected:true,creation_set_used_for_both_jobs:true,source_and_prompt_revisions_matched:true,lyric_approved_in_test:true,track_approved_in_test:true,
      artifact_matches_playlist:true,playlist_audio_played_muted:true, actual_duration_seconds:snapshot.jobs[0].actual_duration_seconds,
      owned_gpu_memory_samples:gpu.owned_gpu_samples, owned_gpu_memory_max_mib:gpu.max_mib,
      packaged_deb_backend_and_ui:Boolean(deb), package_sha256:deb ? digest : null,
      obs_started:false,external_stream:false,license_acknowledgment_in_disposable_data_only:true}
  } catch(error) {
    console.error('Pipeline stage: '+stage)
    if (page) console.error((await page.locator('body').innerText()).slice(-3000))
    throw error
  } finally {
    if(browser) await browser.close()
    if(server.exitCode===null && server.signalCode===null) {
      const stopped = new Promise(done=>server.once('exit',done)); server.kill('SIGTERM')
      let timeout; await Promise.race([stopped,new Promise(done=>{timeout=setTimeout(done,45000)})]); clearTimeout(timeout)
      if(server.exitCode===null && server.signalCode===null) { server.kill('SIGKILL'); await stopped; throw Error('Test server did not stop cleanly') }
    }
    if (result) {
      const cleanup = JSON.parse(readFileSync(join(data,'cleanup.json'),'utf8'))
      assert.equal(cleanup.watcher_stopped,true); assert.equal(cleanup.llm_stopped,true); assert.equal(cleanup.watcher_status,'offline')
      result.test_processes_stopped = true
    }
    rmSync(temporary,{recursive:true,force:true})
  }
  console.log(JSON.stringify(result))
}
main().catch(error=>{console.error(error);process.exitCode=1})
