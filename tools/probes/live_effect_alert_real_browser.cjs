#!/usr/bin/env node
// Disposable browser/bridge test with a hash-pinned, deliberately failing VST3 fixture.
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {mkdtempSync,rmSync,readFileSync,realpathSync}=require('node:fs')
const {createHash}=require('node:crypto')
const {tmpdir}=require('node:os')
const {join,resolve,isAbsolute}=require('node:path')
const http=require('node:http')
const assert=require('node:assert/strict')

function arg(name){const i=process.argv.indexOf(name);if(i<0||!process.argv[i+1])throw Error('Missing '+name);return process.argv[i+1]}
function pinned(path,expected){if(!isAbsolute(path)||!/^[a-f0-9]{64}$/.test(expected))throw Error('Absolute path and SHA-256 required');const actual=createHash('sha256').update(readFileSync(path)).digest('hex');if(actual!==expected)throw Error('Test file hash mismatch');return realpathSync(path)}
async function main(){
  if(!process.argv.includes('--run-disposable-browser'))throw Error('Explicit disposable test required')
  const chrome=arg('--chromium'),host=pinned(arg('--host'),arg('--host-sha256')),plugin=realpathSync(arg('--plugin'))
  if(!isAbsolute(chrome)||!isAbsolute(arg('--plugin'))||!plugin.endsWith('/Failure.vst3'))throw Error('Unexpected test inputs')
  pinned(join(plugin,'Contents/x86_64-linux/Failure.so'),arg('--plugin-sha256'))
  const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-overview-player-'))
  const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'overview_player_server.py'),'--disposable-test-data',dir])
  let browser,page,listener,origin,started=false,bytes=0
  try{
    origin=await new Promise((ok,fail)=>{let out='';const timer=setTimeout(()=>fail(Error('Server timeout')),60000)
      server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line).url)}})
      server.stderr.on('data',data=>process.stderr.write(data));server.on('exit',code=>{clearTimeout(timer);fail(Error('Server exit '+code))})})
    browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
    page=await browser.newPage();await page.goto(origin)
    const paths={host_path:host,plugin_path:plugin,confirmed:true}
    const scan=await page.request.post(origin+'/api/v1/vst3/scan',{data:paths,timeout:60000})
    if(!scan.ok())throw Error('Synthetic effect scan failed: '+scan.status())
    const snapshot=(await scan.json()).snapshot_signature
    const effect={...paths,class_id:'4E5253544553544C4154454E43593031',snapshot_signature:snapshot,parameters:[],on_failure:'dry'}
    const start=await page.request.post(origin+'/api/v1/obs/hls-bridge/start',{data:{allow_local_clients:true,ffmpeg_source:'flatpak_runtime',live_vst3:effect},timeout:60000})
    if(!start.ok())throw Error('Bridge start failed: '+start.status()+' '+await start.text())
    const bridge=await start.json();started=true;assert.equal(bridge.status,'running')
    listener=http.get({hostname:'127.0.0.1',port:bridge.port,path:'/live/audio.ts'},res=>{if(res.statusCode===200)res.on('data',chunk=>{bytes+=chunk.length});else res.resume()})
    listener.on('error',()=>{})
    const deadline=Date.now()+30000;let effectState
    while(Date.now()<deadline){effectState=await (await page.request.get(origin+'/api/v1/obs/hls-bridge/live-effect-status')).json();if(effectState.state==='fallback'&&bytes>0)break;await new Promise(done=>setTimeout(done,200))}
    assert.equal(effectState?.state,'fallback');assert(bytes>0)
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await page.getByRole('button',{name:/^Upozornění:/}).click()
    const panel=page.getByRole('region',{name:'Centrum upozornění'})
    await panel.getByText('VST3 efekt selhal a most přešel na přímý zvuk.',{exact:false}).waitFor({timeout:15000})
    let recorded=false;const historyDeadline=Date.now()+25000
    while(Date.now()<historyDeadline){const data=await (await page.request.get(origin+'/api/v1/live-alert-history')).json();if(data.events.some(row=>row.key==='effect'&&row.state==='fallback')){recorded=true;break}await new Promise(done=>setTimeout(done,200))}
    assert(recorded)
    listener.destroy();listener=null
    const stop=await page.request.post(origin+'/api/v1/obs/hls-bridge/stop',{timeout:30000});assert.equal(stop.status(),200);started=false
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await panel.getByText('VST3 efekt selhal a most přešel na přímý zvuk.',{exact:false}).waitFor({state:'hidden',timeout:15000})
    console.log(JSON.stringify({ok:true,real_local_bridge:true,controlled_effect_failure:true,fallback_status:true,alert_shown:true,background_history_recorded:true,stopped_alert_cleared:true,listener_received_bytes:bytes,synthetic_silence:true,obs_used:false,physical_audio_used:false}))
  }finally{
    if(listener)listener.destroy()
    if(started&&page)await page.request.post(origin+'/api/v1/obs/hls-bridge/stop',{timeout:30000}).catch(()=>{})
    if(browser)await browser.close()
    server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)})
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
