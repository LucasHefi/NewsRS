const {chromium}=require('playwright')
const fs=require('node:fs')
const os=require('node:os')
const path=require('node:path')
const assert=require('node:assert/strict')
const profile=fs.mkdtempSync(path.join(os.tmpdir(),'newsrs-browser-zoom-'))
const origin=fs.readFileSync('/tmp/newsrs-20261118-soak/origin','utf8')
;(async()=>{
 let context
 try{
  context=await chromium.launchPersistentContext(profile,{headless:true,executablePath:'/usr/bin/google-chrome',
   args:['--no-sandbox','--window-size=1440,1000','--mute-audio','--lang=en-US'],viewport:null,locale:'en-US'})
  const prefs=context.pages()[0]
  await prefs.goto('chrome://settings/appearance')
  await prefs.waitForFunction(()=>typeof chrome?.settingsPrivate?.setDefaultZoom==='function')
  const selected=await prefs.evaluate(async()=>{
   await new Promise(done=>chrome.settingsPrivate.setDefaultZoom(2,done))
   return await new Promise(done=>chrome.settingsPrivate.getDefaultZoom(done))
  })
  assert.equal(selected,2)
  const page=await context.newPage()
  const web=path.resolve('frontend/dist')
  await page.route(`${origin}/`,r=>r.fulfill({path:path.join(web,'index.html')}))
  await page.route(`${origin}/assets/*`,r=>r.fulfill({path:path.join(web,'assets',path.basename(new URL(r.request().url()).pathname))}))
  await page.goto(origin)
  await page.waitForFunction(()=>Math.abs(devicePixelRatio-2)<.01)
  const samples=[]
  for (const theme of ['dark','light']) {
   if (theme==='light') await page.getByRole('button',{name:'Zapnout světlý motiv'}).click()
   for (const label of ['Přehled','Zprávy','Texty','Generování','Playlist','Stream','Modely','Statistiky','Nastavení']) {
    const nav=page.locator('.nav-item').filter({hasText:new RegExp('^'+label+'$')})
    await nav.focus();await page.keyboard.press('Enter')
    await page.waitForFunction(label=>document.title.startsWith(label),label)
    const state=await page.evaluate(()=>({dpr:devicePixelRatio,width:innerWidth,root:document.documentElement.scrollWidth,
      main:document.querySelector('main').clientWidth,content:document.querySelector('main').scrollWidth,
      focus:document.activeElement.id,theme:document.documentElement.dataset.theme}))
    assert.equal(state.focus,'main')
    assert(state.root<=state.width+1 && state.content<=state.main+1,JSON.stringify({label,...state}))
    samples.push({label,...state})
   }
  }
  console.log(JSON.stringify({ok:true,chrome_default_page_zoom:selected,samples}))
 }finally{
  if(context)await context.close()
  fs.rmSync(profile,{recursive:true,force:true})
 }
})().catch(error=>{console.error(error);process.exitCode=1})
