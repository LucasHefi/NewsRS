#!/usr/bin/env node
// Real local bridge and browser with empty disposable data; no OBS or physical audio.
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {mkdtempSync,rmSync}=require('node:fs')
const {tmpdir}=require('node:os')
const {join,resolve}=require('node:path')
const http=require('node:http')
const assert=require('node:assert/strict')

async function main() {
  const index=process.argv.indexOf('--chromium'),chrome=process.argv[index+1]
  if(!process.argv.includes('--run-disposable-browser') || index<0 || !chrome?.startsWith('/')) throw Error('Explicit disposable browser and Chromium required')
  const invalid=process.argv.includes('--invalid-track')
  const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),invalid?'newsrs-overview-player-':'newsrs-live-alert-'))
  const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,invalid?'overview_player_server.py':'visual_text_layers_server.py'),'--disposable-test-data',dir])
  let browser, page, listener, origin, started=false
  let trackId=null
  try {
    origin=await new Promise((accept,reject)=>{
      let output='';const timer=setTimeout(()=>reject(Error('Server timeout')),60000)
      server.stdout.on('data',chunk=>{output+=chunk;const line=output.split('\n')[0];if(invalid&&line.startsWith('{')){const value=JSON.parse(line);trackId=value.track_id;clearTimeout(timer);accept(value.url)}else if(!invalid&&line.startsWith('http://127.0.0.1:')){clearTimeout(timer);accept(line)}})
      server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);reject(Error('Server exited '+code))})
    })
    browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox']})
    page=await browser.newPage();await page.goto(origin)
    if(invalid){
      assert.match(trackId,/^[a-f0-9-]{36}$/)
      const rules=await page.request.put(origin+'/api/v1/playlist/rules',{data:{repeat:false,skip_invalid:true,expected_revision:0}})
      assert.equal(rules.status(),200)
      const rejection=await page.request.post(origin+`/api/v1/tracks/${trackId}/decisions`,{data:{decision:'rejected',expected_sequence:1}})
      assert.equal(rejection.status(),201)
    }
    const start=await page.request.post(origin+'/api/v1/obs/hls-bridge/start',{data:{allow_local_clients:true,ffmpeg_source:'flatpak_runtime'},timeout:60000})
    if(!start.ok())throw Error('Bridge start failed: '+start.status()+' '+await start.text())
    const bridge=await start.json();started=true
    assert.equal(bridge.status,'running');assert(Number.isInteger(bridge.port)&&bridge.port>0&&bridge.port<=65535)
    let bytes=0
    listener=http.get({hostname:'127.0.0.1',port:bridge.port,path:'/live/audio.ts'},res=>{
      if(res.statusCode!==200){res.resume();return}
      res.on('data',chunk=>{bytes+=chunk.length})
    })
    listener.on('error',()=>{})
    let state
    const deadline=Date.now()+30000
    while(Date.now()<deadline){
      const response=await page.request.get(origin+'/api/v1/obs/hls-bridge/live-status')
      state=await response.json()
      if(state.state==='ready'&&state.phase===(invalid?'waiting_invalid':'waiting')&&bytes>0)break
      await new Promise(done=>setTimeout(done,200))
    }
    assert.equal(state?.state,'ready');assert.equal(state.phase,invalid?'waiting_invalid':'waiting');assert(bytes>0)
    await page.getByRole('button',{name:/^Upozornění:/}).click()
    const panel=page.getByRole('region',{name:'Centrum upozornění'})
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    const warning=invalid?'Průběžný zvukový tok čeká: žádnou položku playlistu nyní nelze přehrát.':'Průběžný zvukový tok čeká na další skladbu a připravuje ticho.'
    await panel.getByText(warning).waitFor({timeout:15000})
    assert.match(await page.getByRole('button',{name:/^Upozornění:/}).getAttribute('aria-label'),/průběžný zvukový tok/)
    async function waitForHistory(expected){
      const until=Date.now()+25000
      while(Date.now()<until){
        const response=await page.request.get(origin+'/api/v1/live-alert-history')
        if(!response.ok())throw Error('Live alert history unavailable')
        const data=await response.json()
        if(invalid)assert(!JSON.stringify(data).includes(trackId))
        if(data.events.some(event=>event.key==='audio'&&event.state===expected))return
        await new Promise(done=>setTimeout(done,200))
      }
      throw Error('Live history did not record '+expected)
    }
    if(invalid){
      await waitForHistory('waiting_invalid')
      await panel.getByText('Historie průběžného zvuku',{exact:true}).click()
      await panel.getByText('Zvukový tok: Nedostupné skladby',{exact:true}).waitFor()
      await panel.getByRole('button',{name:'Zavřít',exact:true}).click()
      const approve=await page.request.post(origin+`/api/v1/tracks/${trackId}/decisions`,{data:{decision:'approved',expected_sequence:2}})
      assert.equal(approve.status(),201)
      const until=Date.now()+25000
      while(Date.now()<until){state=await (await page.request.get(origin+'/api/v1/obs/hls-bridge/live-status')).json();if(state.state==='ready'&&state.phase==='sending')break;await new Promise(done=>setTimeout(done,200))}
      assert.equal(state?.phase,'sending');assert.equal(state.entry_id!==null,true);assert(state.skipped>0)
      await waitForHistory('skipped')
      await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
      await page.getByRole('button',{name:/^Upozornění:/}).click()
      await panel.getByText('Během tohoto připojení most přeskočil nedostupné položky.',{exact:false}).waitFor({timeout:15000})
      await panel.getByText('Historie průběžného zvuku',{exact:true}).click()
      await panel.getByRole('button',{name:'Obnovit historii zvuku'}).click()
      await panel.getByText('Zvukový tok: Přeskočené položky',{exact:true}).waitFor()
    }
    listener.destroy();listener=null
    const stop=await page.request.post(origin+'/api/v1/obs/hls-bridge/stop',{timeout:30000})
    assert.equal(stop.status(),200);assert.equal((await stop.json()).status,'stopped');started=false
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText(invalid?'Během tohoto připojení most přeskočil nedostupné položky.':warning,{exact:!invalid}).waitFor({state:'hidden',timeout:15000})
    assert.equal((await (await page.request.get(origin+'/api/v1/obs/hls-bridge/live-status')).json()).state,'stopped')
    console.log(JSON.stringify({ok:true,real_local_bridge:true,empty_disposable_playlist:!invalid,invalid_track_test:invalid,
      invalid_track_reapproved_and_sent:invalid,background_history_tested:invalid,listener_received_bytes:bytes,waiting_alert_shown:true,stopped_alert_cleared:true,
      synthetic_silence:true,obs_used:false,physical_audio_used:false}))
  } finally {
    if(listener)listener.destroy()
    if(started && page)await page.request.post(origin+'/api/v1/obs/hls-bridge/stop',{timeout:30000}).catch(()=>{})
    if(browser)await browser.close()
    server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)})
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
