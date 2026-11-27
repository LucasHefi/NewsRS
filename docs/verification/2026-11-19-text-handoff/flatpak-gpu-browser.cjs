const {chromium}=require('playwright')
const assert=require('node:assert/strict')
const {randomUUID}=require('node:crypto')
;(async()=>{
 let input=''
 for await (const chunk of process.stdin) input+=chunk
 const config=JSON.parse(input)
 assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(config.origin)&&/^http:\/\/127\.0\.0\.1:\d+$/.test(config.model_endpoint))
 const browser=await chromium.launch({headless:true,executablePath:config.chromium,args:['--mute-audio','--no-sandbox']})
 process.once('SIGTERM',()=>void browser.close().finally(()=>process.exit(143)))
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}})
  const call=async(path,data=null,status=200)=>{
   const response=await (data===null?page.request.get(config.origin+path):page.request.post(config.origin+path,{data,timeout:190000}))
   assert.equal(response.status(),status,(await response.text()).slice(0,400))
   return response.json()
  }
  await page.goto(config.origin)
  const [article]=await call('/api/v1/articles')
  assert.equal(article.decision,'selected')
  const prompt=await call('/api/v1/prompts',{name:'Syntetický Flatpak prompt',instruction:'Napiš krátkou českou sloku a drž se podkladů.'},201)
  const generation=await call('/api/v1/lyric-generations',{request_key:randomUUID(),article_id:article.id,article_revision_id:article.current_revision_id,
   prompt_id:prompt.id,prompt_revision_id:prompt.current.id,title:'Zkouška Flatpak',endpoint:config.model_endpoint,model:config.text_model,
   style:'Krátká sloka',output_limit:256,timeout_seconds:120})
  assert.equal(generation.status,'completed',JSON.stringify({status:generation.status,failure_code:generation.failure_code}))
  const lyric=await call('/api/v1/lyrics/'+generation.document_id)
  assert.equal(lyric.generation.prompt_revision_id,prompt.current.id)
  const approved=await call('/api/v1/lyrics/'+lyric.id+'/approval',{expected_revision_id:lyric.current.id})
  const job=await call('/api/v1/music/jobs',{request_key:randomUUID(),lyric_document_id:approved.id,lyric_revision_id:approved.current.id,
   style:'Czech language, melodic pop',duration_seconds:12,steps:8,seed:42})
  assert.equal(job.worker_mode,'external')
  assert.equal(job.worker_started,false)
  let result
  const deadline=Date.now()+200000
  while(Date.now()<deadline){
   result=(await call('/api/v1/music/jobs')).find(j=>j.id===job.job_id)
   if(result.status==='succeeded')break
   assert(['queued','running'].includes(result.status),JSON.stringify(result))
   await page.waitForTimeout(400)
  }
  assert.equal(result.status,'succeeded')
  const track=(await call('/api/v1/tracks')).find(t=>t.id===job.job_id)
  await call('/api/v1/tracks/'+track.id+'/decisions',{decision:'approved',expected_sequence:track.decision_sequence},201)
  const playlist=await call('/api/v1/playlist')
  const updated=await call('/api/v1/playlist/entries',{artifact_id:track.id,expected_revision:playlist.revision},201)
  const [entry]=updated.entries
  assert.equal(entry.artifact_id,track.id)
  await page.getByRole('button',{name:'Playlist',exact:true}).click()
  await page.getByRole('button',{name:'Přehrát playlist od 1. skladby Zkouška Flatpak'}).click()
  await page.waitForFunction(()=>[...document.querySelectorAll('audio')].some(a=>!a.paused&&a.currentTime>.25))
  console.log(JSON.stringify({ok:true,synthetic_rss:true,actual_local_text_model:config.text_model,
   external_worker_mode:true,job_id:job.job_id,playlist_entry_id:entry.id,article_id:article.id,
   muted_playback:true,actual_duration_seconds:result.actual_duration_seconds}))
 } finally {await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1})
