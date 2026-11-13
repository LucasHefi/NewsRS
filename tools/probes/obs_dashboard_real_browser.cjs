// Runs only inside the launcher's private network, against the real local API.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const url=process.argv[2];if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(url))throw Error('Unexpected fixture')
 const browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/chrome',args:['--no-sandbox','--mute-audio']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(url);await page.getByRole('button',{name:'Stream',exact:true}).first().click()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Historie provozu',exact:true})})
  await panel.getByText('Bod představuje dostupný agregát intervalu',{exact:false}).waitFor()
  const history=await (await page.request.get(url+'/api/v1/obs-metrics?minutes=60&bucket_seconds=60')).json()
  assert(history.samples.some(x=>x.state==='active'&&x.bitrate_kbps>0&&x.fps>0))
  for(const sample of history.samples){
   for(const [field,coverage] of [['bitrate_kbps','bitrate_kbps'],['fps','fps'],['skipped_delta','frame_deltas'],['cpu_percent','cpu_percent'],['memory_percent','memory_percent'],['gpu_percent','gpu_percent'],['gpu_memory_percent','gpu_memory_percent']]){
    const count=sample.coverage[coverage];assert(Number.isInteger(count)&&count>=0&&count<=sample.samples);assert.equal(count===0,sample[field]===null)
   }
  }
  const chart=panel.locator('.metric-history-chart').filter({has:page.getByRole('heading',{name:'Datový tok OBS · odhad'})})
  await chart.getByText('Poslední dostupná:',{exact:false}).waitFor()
  await panel.locator('.metric-history-chart').filter({has:page.getByRole('heading',{name:'Vykreslování OBS'})}).getByText('Poslední dostupná:',{exact:false}).waitFor()
  await panel.locator('summary').focus();await page.keyboard.press('Enter')
  assert((await panel.locator('tbody tr').count())>0)
  const region=panel.getByRole('region',{name:'Vodorovně posouvatelná tabulka historie provozu'})
  await region.focus();assert(await region.evaluate(el=>el===document.activeElement))
  assert(await region.evaluate(el=>el.scrollWidth>el.clientWidth))
  for(const theme of ['light','dark']){
   await page.getByRole('button',{name:theme==='light'?'Zapnout světlý motiv':'Zapnout tmavý motiv'}).click()
   assert.equal(await page.evaluate(()=>document.documentElement.dataset.theme),theme)
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))
  }
  assert.equal((await page.request.post(url+'/__test/stop-broker')).status(),200)
  let unavailable=false
  for(let n=0;n<150;n++){
   const next=await (await page.request.get(url+'/api/v1/obs-metrics?minutes=60&bucket_seconds=60')).json()
   if(next.samples.some(x=>x.state==='unavailable'&&x.bitrate_kbps===null&&x.fps===null)){unavailable=true;break}
   await new Promise(resolve=>setTimeout(resolve,200))
  }
  assert(unavailable,'Broker outage did not produce an unavailable sample')
  const retry=panel.getByRole('button',{name:'Načíst historii znovu'});await retry.focus()
  await Promise.all([page.waitForResponse(r=>r.url().includes('/api/v1/obs-metrics?')&&r.status()===200),page.keyboard.press('Enter')])
  await panel.locator('tbody tr').filter({hasText:'nedostupné'}).waitFor({state:'attached'})
  await panel.locator('summary').focus();if(!await panel.locator('details').evaluate(el=>el.open))await page.keyboard.press('Enter')
  await panel.locator('tbody tr').filter({hasText:'nedostupné'}).waitFor()
  const outage=panel.locator('tbody tr').filter({hasText:'nedostupné'});assert.equal((await outage.locator('td').allTextContents()).slice(2,4).join(','),'—,—')
  assert.equal((await page.request.post(url+'/__test/start-broker')).status(),200)
  let recovered=false,ambiguous=false
  for(let n=0;n<200;n++){
   const next=await (await page.request.get(url+'/api/v1/obs-metrics?minutes=60&bucket_seconds=60')).json()
   const lastOutage=next.samples.findLastIndex(x=>x.state==='unavailable')
   if(lastOutage>=0 && next.samples.slice(lastOutage+1).some(x=>x.state==='active'&&x.bitrate_kbps>0)){recovered=true;ambiguous=new Set(next.samples.map(x=>x.start)).size<next.samples.length;break}
   await new Promise(resolve=>setTimeout(resolve,200))
  }
  assert(recovered,'Broker restart did not produce a new active measurement')
  await retry.focus();await Promise.all([page.waitForResponse(r=>r.url().includes('/api/v1/obs-metrics?')&&r.status()===200),page.keyboard.press('Enter')])
  await panel.locator('tbody tr').filter({hasText:'nedostupné'}).waitFor({state:'attached'})
  await panel.locator('summary').focus();if(!await panel.locator('details').evaluate(el=>el.open))await page.keyboard.press('Enter')
  const rows=await panel.locator('tbody tr').allTextContents(),at=rows.findIndex(x=>x.includes('nedostupné'))
  assert(at>0 && rows.slice(at+1).some(x=>x.includes('aktivní')))
  if(ambiguous)await panel.getByText('Čárkovaná značka:',{exact:false}).first().waitFor()
  assert.equal(await panel.locator('.metric-history-chart svg polyline').count(),0)
  console.log(JSON.stringify({ok:true,real_api:true,active_bitrate:true,active_fps:true,real_broker_outage:true,broker_restarted:true,recovery_shown:true,ambiguous_bucket:ambiguous,unknown_not_zero:true,history_table_keyboard:true,both_themes:true,viewport_width:390}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
