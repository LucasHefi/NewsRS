#!/usr/bin/env node
// Invoked only with the isolated OBS and disposable packaged application fixture.
const {chromium}=require('playwright'), readline=require('node:readline'),assert=require('node:assert/strict')
async function main(){
 const input=readline.createInterface({input:process.stdin,crlfDelay:Infinity});let line;for await(const item of input){line=item;break}
 const config=JSON.parse(line)
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(config.url)||!/^NewsRS scéna [a-f0-9]{32}$/.test(config.resize_scene)||!Number.isInteger(config.port)||config.port<1||config.port>65535||typeof config.password!=='string'||!config.chromium?.startsWith('/'))throw Error('Invalid isolated test fixture')
 const browser=await chromium.launch({headless:true,executablePath:config.chromium,args:['--no-sandbox']})
 try{
  const page=await browser.newPage();await page.goto(config.url);await page.getByRole('button',{name:'Stream',exact:true}).click()
  const scenes=page.locator('section').filter({has:page.getByRole('heading',{name:'Obrázky, videa a návrhy scén'})})
  await scenes.getByLabel('Název scény',{exact:true}).fill('Syntetická testovací scéna')
  await scenes.getByRole('button',{name:'Uložit scénu',exact:true}).click()
  const control=scenes.locator('div.feed-form').filter({has:page.getByRole('heading',{name:'Ovládání vytvořené OBS scény'})})
  await control.getByLabel('Název vytvořené scény v OBS').fill(config.resize_scene)
  await control.getByLabel('Port OBS pro ovládání scény').fill(String(config.port))
  await control.getByLabel('Heslo OBS pro ovládání scény').fill(config.password)
  await control.getByLabel('Přizpůsobit rozměry obrazového zdroje plátnu').check()
  await control.getByRole('button',{name:'Zkontrolovat scénu v OBS'}).click()
  await control.getByText('Pozor: rozměry zdroje a plátna se liší.',{exact:false}).waitFor()
  assert.match(await control.innerText(),/Zdroj 640 × 360, plátno 640 × 480/)
  await control.getByLabel('Potvrzuji tuto změnu v OBS.').check()
  await control.getByRole('button',{name:'Přizpůsobit rozměry',exact:true}).click()
  await control.getByText('OBS potvrdilo změnu a následná kontrola odpovídá.',{exact:false}).waitFor()
  await control.getByLabel('Heslo OBS pro ovládání scény').fill(config.password)
  await control.getByRole('button',{name:'Zkontrolovat scénu v OBS'}).click()
  await control.getByText('Rozměry obrazového zdroje odpovídají plátnu.',{exact:false}).waitFor()
  assert.match(await control.innerText(),/Zdroj 640 × 480, plátno 640 × 480/)
  await control.getByLabel('Umístit obrazový zdroj přes celé plátno').check()
  for(let attempt=0;attempt<6;attempt++){
   await control.getByRole('button',{name:'Zkontrolovat scénu v OBS'}).click()
   await control.getByText('Její dosavadní umístění, natočení, ořez',{exact:false}).waitFor()
   await control.getByLabel('Potvrzuji tuto změnu v OBS.').check()
   await control.getByRole('button',{name:'Umístit přes celé plátno',exact:true}).click()
   const result=control.getByText(/OBS potvrdilo změnu|Požadovaný stav už v OBS platil|Stav OBS se od náhledu změnil/)
   await result.waitFor();const message=await result.innerText()
   if(message.includes('OBS potvrdilo změnu'))break
   if(!message.includes('Stav OBS se od náhledu změnil'))throw Error('Fit did not perform a change')
   if(attempt===5)throw Error('OBS transform kept changing')
   await control.getByLabel('Heslo OBS pro ovládání scény').fill(config.password)
  }
  await control.getByLabel('Heslo OBS pro ovládání scény').fill(config.password)
  await control.getByRole('button',{name:'Zkontrolovat scénu v OBS'}).click()
  await control.getByLabel('Potvrzuji tuto změnu v OBS.').check()
  await control.getByRole('button',{name:'Umístit přes celé plátno',exact:true}).click()
  await control.getByText('Požadovaný stav už v OBS platil; nic se neměnilo.').waitFor()
  // The resize checks above use actual isolated OBS. Bridge failures below are
  // deliberately simulated in the browser; no synthetic control reaches OBS.
  let slow=false
  await page.route('**/api/v1/obs/hls-bridge**',async route=>{
   const path=new URL(route.request().url()).pathname
   if(path.endsWith('/capabilities'))return route.fulfill({json:{available:true}})
   if(path==='/api/v1/obs/hls-bridge'){
    if(slow)await new Promise(resolve=>setTimeout(resolve,6500))
    return route.fulfill({json:{status:'running',port:12345}}).catch(()=>{})
   }
   return route.fulfill({json:{state:'unavailable'}})
  })
  await scenes.getByLabel('Připravit také vypnutý zvukový zdroj playlistu').check()
  await scenes.getByLabel('Druh zvukového zdroje').selectOption('live')
  const port=scenes.getByLabel('Port zvukového mostu')
  await page.waitForFunction(()=>document.querySelector('#obs-audio-port')?.value==='12345')
  slow=true
  await scenes.getByText('Stav místního mostu není dostupný.').waitFor({timeout:12000})
  assert.equal(await port.inputValue(),'')
  slow=false
  await scenes.getByText('Stav místního mostu není dostupný.').waitFor({state:'hidden',timeout:10000})
  await page.waitForFunction(()=>document.querySelector('#obs-audio-port')?.value==='12345')
  console.log(JSON.stringify({ok:true,real_obs:true,packaged_flatpak:true,confirmed_resize:true,confirmed_fit:true,readback_confirmed:true,simulated_slow_bridge_invalidated_and_recovered:true}))
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
