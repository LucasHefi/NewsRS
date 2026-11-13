// Headful browser with a real isolated OBS history; no synthetic metric interception.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{execFileSync}=require('node:child_process')
async function main(){
 const origin=process.argv[2]
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||process.env.NEWSRS_A11Y_ISOLATED!=='1')throw Error('Expected isolated OBS fixture')
 const browser=await chromium.launch({headless:false,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--force-renderer-accessibility','--disable-gpu','--disable-background-networking']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(origin);await page.getByRole('button',{name:'Stream',exact:true}).first().click();await page.bringToFront()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Historie provozu',exact:true})})
  await panel.getByText('Bod představuje dostupný agregát intervalu',{exact:false}).waitFor()
  await page.waitForTimeout(3000)
  const button=panel.getByRole('button',{name:'Načíst historii znovu'}),summary=panel.locator('details summary')
  await button.focus();assert(await button.evaluate(el=>el===document.activeElement));await page.waitForTimeout(1500)
  await page.keyboard.press('Tab');assert(await summary.evaluate(el=>el===document.activeElement));await page.waitForTimeout(3000)
  await page.keyboard.press('Enter');await page.waitForTimeout(3000)
  const region=panel.getByRole('region',{name:'Vodorovně posouvatelná tabulka historie provozu'})
  await page.keyboard.press('Tab');assert(await region.evaluate(el=>el===document.activeElement));await page.waitForTimeout(4000)
  assert((await region.locator('tbody tr').count())>0)
  const cells=await region.locator('tbody tr').first().locator('td').allTextContents()
  const expected=cells.slice(2).filter(value=>/\(\d+\/\d+\)$/.test(value))
  assert(expected.length>=2,`Fewer than two available real metrics in first interval: ${cells}`)
  execFileSync('/usr/bin/python3',['-c',`import ctypes,time
x=ctypes.CDLL('libX11.so.6');t=ctypes.CDLL('libXtst.so.6')
x.XOpenDisplay.restype=ctypes.c_void_p;x.XKeysymToKeycode.argtypes=[ctypes.c_void_p,ctypes.c_ulong]
x.XFlush.argtypes=[ctypes.c_void_p];t.XTestFakeKeyEvent.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_int,ctypes.c_ulong]
d=x.XOpenDisplay(None);assert d;k=x.XKeysymToKeycode(d,0xff54)
for _ in range(30):
 t.XTestFakeKeyEvent(d,k,1,0);t.XTestFakeKeyEvent(d,k,0,0);x.XFlush(d);time.sleep(.25)`])
  await page.waitForTimeout(2000)
  console.log(JSON.stringify({ok:true,real_history:true,keyboard_focus:true,expected_first_row_metrics:expected}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
