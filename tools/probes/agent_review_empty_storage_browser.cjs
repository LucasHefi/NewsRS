// Empty tracking records must not be treated as missing records.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
const panels=[
 ['newsrs-music-start-review-v1','Agentní spuštění hudební úlohy','Spuštění úlohy agentem'],
 ['newsrs-model-selection-review-v1','Agentní výběr zdroje modelu','Změny zdroje navržené agentem'],
 ['newsrs-playlist-rules-review-v1','Agentní změny pravidel playlistu','Změny pravidel navržené agentem'],
 ['newsrs-track-review-tracking-v1','Potvrzování agentních rozhodnutí','Rozhodnutí agenta o skladbách'],
 ['newsrs-obs-sync-review-v1','Agentní synchronizace playlistu do OBS','Synchronizace playlistu agentem'],
 ['newsrs-article-review-tracking-v1','Agentní rozhodnutí o zprávách','Rozhodnutí agenta o zprávách'],
 ['newsrs-obs-vst-review-uncertain-v1','Agentní VST2 filtry v OBS','Přepnutí VST2 agentem'],
 ['newsrs-obs-video-uncertain-review-v1','Agentní změny obrazu OBS','Přenos obrazu agentem'],
 ['newsrs-stream-control-uncertain-v1','Agentní ovládání přenosu OBS','Ovládání přenosu agentem'],
 ['newsrs-scene-control-uncertain-v1','Agentní ovládání scén OBS','Ovládání scén agentem'],
 ['newsrs-hls-review-tracking-v1','Agentní ovládání zvukového mostu','Zastavení mostu'],
 ['newsrs-playlist-entry-review-v1','Agentní změny položek playlistu','Změny položek navržené agentem'],
 ['newsrs-lyric-review-tracking-v1','Agentní schvalování textů','Schvalování textů agentem'],
 ['newsrs-scene-library-review-v1','Agentní změny uložených scén','Změny scén navržené agentem'],
 ['newsrs-obs-scene-create-review-uncertain-v1','Agentní vytvoření scény v OBS','Vytvoření OBS scény agentem'],
]
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Explicit disposable run required')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-track-review-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_track_review_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x)
 let browser
 try{
  const config=await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Fixture timed out: '+stderr)),30000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line))}catch(e){reject(e)}});server.once('exit',()=>reject(Error('Fixture exited: '+stderr)))})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox']})
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.origin)
  await page.evaluate(rows=>rows.forEach(([key])=>sessionStorage.setItem(key,'')),panels)
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Vysílání a OBS'}).click()
  for(const [key,title,label] of panels){
   const panel=page.locator('section').filter({has:page.getByRole('heading',{name:title,exact:true})})
   await panel.getByText(/Uložené sledování.*nelze přečíst/).waitFor();assert(await panel.getByLabel(label).isDisabled(),title)
   page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click()
   assert.equal(await page.evaluate(k=>sessionStorage.getItem(k),key),null)
  }
  await page.addInitScript(()=>{const read=Storage.prototype.getItem;Storage.prototype.getItem=function(key){if(['newsrs-obs-vst-review-uncertain-v1','newsrs-obs-video-uncertain-review-v1'].includes(key))throw new DOMException('synthetic read failure','SecurityError');return read.call(this,key)}})
  await page.reload();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:'Vysílání a OBS'}).click()
  const vst=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní VST2 filtry v OBS',exact:true})})
  await vst.getByText(/Uložené sledování.*nelze přečíst/).waitFor();assert(await vst.getByLabel('Přepnutí VST2 agentem').isDisabled())
  const video=page.locator('section').filter({has:page.getByRole('heading',{name:'Agentní změny obrazu OBS',exact:true})})
  await video.getByText(/Uložené sledování.*nelze přečíst/).waitFor();assert(await video.getByLabel('Přenos obrazu agentem').isDisabled())
  console.log(JSON.stringify({ok:true,empty_record_blocks:true,panels:panels.length,explicit_clear:true,storage_read_failure:true,viewport:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(resolve=>server.once('exit',resolve));rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
