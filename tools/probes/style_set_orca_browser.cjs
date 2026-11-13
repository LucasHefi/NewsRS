// Real Orca with private X, private D-Bus, private profile and synthetic data.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{execFileSync}=require('node:child_process')
async function main(){
 const config=JSON.parse(process.argv[2]||'{}'),origin=config.url
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||process.env.NEWSRS_A11Y_ISOLATED!=='1')throw Error('Expected isolated fixture')
 const browser=await chromium.launch({headless:false,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--force-renderer-accessibility','--disable-gpu','--disable-background-networking','--mute-audio']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(origin)
  await page.getByRole('button',{name:'Generování',exact:true}).first().click();await page.bringToFront();await page.waitForTimeout(2500)
  const styles=page.locator('section').filter({has:page.getByRole('heading',{name:'Knihovna hudebních stylů'})})
  await styles.locator(`#music-style-library option[value="${config.style_id}"]`).waitFor({state:'attached'})
  await styles.locator('#music-style-library').selectOption(config.style_id)
  await styles.getByLabel('Název',{exact:true}).focus();await page.waitForTimeout(2500)
  const active=styles.getByRole('checkbox',{name:'Styl je aktivní'});await active.focus();await page.waitForTimeout(2500);assert(await active.isChecked())
  let copyId
  await page.route(`**/api/v1/music/styles/${config.style_id}/duplicate`,async route=>{
   copyId=route.request().postDataJSON().id
   const response=await route.fetch(),body=await response.json();body.description='podvržený popis';await route.fulfill({response,json:body})
  })
  const duplicate=styles.getByRole('button',{name:'Duplikovat uloženou verzi'});await duplicate.focus();await page.keyboard.press('Enter')
  await styles.getByRole('alert').filter({hasText:'Výsledek kopírování není známý.'}).waitFor();await page.waitForTimeout(3500)
  assert(await duplicate.isDisabled());assert.equal((await page.request.get(origin+'/api/v1/music/styles/'+copyId)).status(),200)
  await page.unroute(`**/api/v1/music/styles/${config.style_id}/duplicate`)
  await styles.getByRole('button',{name:'Obnovit knihovnu'}).click()
  await page.waitForFunction(el=>!el.disabled,await duplicate.elementHandle())
  await page.getByRole('button',{name:'Texty',exact:true}).first().click()
  const sets=page.locator('section').filter({has:page.getByRole('heading',{name:'Sady pro tvorbu'})})
  const select=sets.getByLabel('Vybrat sadu');await select.locator(`option[value="${config.set_id}"]`).waitFor({state:'attached'})
  await select.focus();await page.waitForTimeout(2500);await select.selectOption(config.set_id)
  const prepare=sets.getByRole('button',{name:'Připravit náhled'});await prepare.focus();await page.waitForTimeout(2000);await page.keyboard.press('Enter')
  const heading=sets.getByRole('heading',{name:'Náhled uložené sady: Syntetická sada · verze 1'});await heading.waitFor()
  assert(await heading.evaluate(el=>el===document.activeElement));await page.waitForTimeout(3500)
  execFileSync('/usr/bin/python3',['-c',`import ctypes,time
x=ctypes.CDLL('libX11.so.6');t=ctypes.CDLL('libXtst.so.6')
x.XOpenDisplay.restype=ctypes.c_void_p;x.XKeysymToKeycode.argtypes=[ctypes.c_void_p,ctypes.c_ulong]
x.XFlush.argtypes=[ctypes.c_void_p];t.XTestFakeKeyEvent.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_int,ctypes.c_ulong]
d=x.XOpenDisplay(None);assert d;k=x.XKeysymToKeycode(d,0xff54)
for _ in range(8):
 t.XTestFakeKeyEvent(d,k,1,0);t.XTestFakeKeyEvent(d,k,0,0);x.XFlush(d);time.sleep(.7)`])
  await page.waitForTimeout(1000)
  execFileSync('/usr/bin/python3',['-c',`import ctypes
x=ctypes.CDLL('libX11.so.6');t=ctypes.CDLL('libXtst.so.6')
x.XOpenDisplay.restype=ctypes.c_void_p;x.XKeysymToKeycode.argtypes=[ctypes.c_void_p,ctypes.c_ulong]
x.XFlush.argtypes=[ctypes.c_void_p];t.XTestFakeKeyEvent.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_int,ctypes.c_ulong]
d=x.XOpenDisplay(None);assert d;k=x.XKeysymToKeycode(d,0xff09)
t.XTestFakeKeyEvent(d,k,1,0);t.XTestFakeKeyEvent(d,k,0,0);x.XFlush(d)`])
  const use=sets.getByRole('button',{name:'Použít tyto hodnoty ve formulářích'})
  assert(await use.evaluate(el=>el===document.activeElement));await page.waitForTimeout(3000)
  assert.equal(await page.locator('html').getAttribute('data-theme'),'dark')
  const darkOverflow=await sets.evaluate(el=>el.scrollWidth>el.clientWidth+1);assert.equal(darkOverflow,false)
  await page.getByRole('button',{name:'Zapnout světlý motiv'}).click()
  assert.equal(await page.locator('html').getAttribute('data-theme'),'light')
  const lightOverflow=await sets.evaluate(el=>el.scrollWidth>el.clientWidth+1);assert.equal(lightOverflow,false)
  assert(await heading.isVisible());assert(await use.isVisible())
  let setCopyId
  await page.route(`**/api/v1/creation-sets/${config.set_id}/duplicate`,async route=>{
   setCopyId=route.request().postDataJSON().id
   const response=await route.fetch(),body=await response.json();body.seed=body.seed===42?43:42;await route.fulfill({response,json:body})
  })
  const duplicateSet=sets.getByRole('button',{name:'Duplikovat uloženou sadu'});await duplicateSet.focus();await page.keyboard.press('Enter')
  await sets.getByRole('alert').filter({hasText:'Výsledek kopírování není známý.'}).waitFor();await page.waitForTimeout(3500)
  assert(await duplicateSet.isDisabled());assert.equal((await page.request.get(origin+'/api/v1/creation-sets/'+setCopyId)).status(),200)
  console.log(JSON.stringify({ok:true,style_labels:true,uncertain_duplicate_after_commit:true,uncertain_set_copy_after_commit:true,set_preview_keyboard:true,both_themes:true,panel_no_horizontal_overflow:true,synthetic_data:true,viewport_width:390}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
