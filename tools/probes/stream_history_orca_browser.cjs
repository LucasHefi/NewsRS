// The isolated launcher supplies a disposable origin and private X/AT-SPI session.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{execFileSync}=require('node:child_process')
async function main(){
 const origin=process.argv[2]
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||process.env.NEWSRS_A11Y_ISOLATED!=='1')throw Error('Expected isolated fixture')
 const browser=await chromium.launch({headless:false,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--force-renderer-accessibility','--disable-gpu','--disable-background-networking']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.addInitScript(()=>{const original=window.setInterval;window.setInterval=function(callback,delay,...args){if(delay===30000)window.__newsrsHistoryRefresh=callback;return original(callback,delay,...args)}})
  let failHistory=false,invalidCount=false,historyOffset=0,holdHistory=false,releaseHistory
  await page.route('**/api/v1/obs-metrics?*',async route=>{if(holdHistory)await new Promise(done=>{releaseHistory=done});if(failHistory)return route.fulfill({status:503,json:{detail:'synthetic outage'}});const now=Date.now()+historyOffset,start=new Date(Math.floor(now/60000)*60000-60000).toISOString();return route.fulfill({status:200,json:{retention_days:7,max_samples:invalidCount?1:65000,bucket_seconds:60,observed_until:new Date(now).toISOString(),source:'OBS broker a místní systém',samples:[{start,segment:'00000000-0000-0000-0000-000000000001',state:'active',samples:2,bitrate_kbps:1200,fps:30,skipped_delta:0,frames_delta:300,cpu_percent:12,memory_percent:30,gpu_percent:null,gpu_memory_percent:null,coverage:{bitrate_kbps:1,fps:2,frame_deltas:1,cpu_percent:2,memory_percent:2,gpu_percent:0,gpu_memory_percent:0}}]}}).catch(()=>{})})
  await page.goto(origin);await page.getByRole('button',{name:'Stream',exact:true}).first().click();await page.bringToFront()
  const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Historie provozu',exact:true})})
  await panel.getByText('Bod představuje dostupný agregát intervalu',{exact:false}).waitFor()
  await page.waitForTimeout(3000)
  const summary=panel.locator('details summary'),button=panel.getByRole('button',{name:'Načíst historii znovu'})
  await button.focus();assert(await button.evaluate(el=>el===document.activeElement));await page.waitForTimeout(1500)
  const loadingWindows=[];holdHistory=true;let loadingStarted=Date.now();await page.keyboard.press('Enter')
  for(let i=0;i<100&&!releaseHistory;i++)await page.waitForTimeout(20)
  assert(releaseHistory);await page.waitForFunction(el=>el.getAttribute('aria-disabled')==='true',await button.elementHandle())
  assert(await button.evaluate(el=>el===document.activeElement));await page.waitForTimeout(3000);loadingWindows.push([loadingStarted,Date.now()])
  holdHistory=false;releaseHistory();await panel.getByText('Bod představuje dostupný agregát intervalu',{exact:false}).waitFor()
  assert(await button.evaluate(el=>el===document.activeElement));await page.waitForTimeout(2000)
  await page.keyboard.press('Tab');assert(await summary.evaluate(el=>el===document.activeElement),`Unexpected focus: ${await page.evaluate(()=>document.activeElement?.outerHTML?.slice(0,500))}`);await page.waitForTimeout(3000)
  await page.keyboard.press('Enter');await page.waitForTimeout(3000)
  const region=panel.getByRole('region',{name:'Vodorovně posouvatelná tabulka historie provozu'})
  await page.keyboard.press('Tab');assert(await region.evaluate(el=>el===document.activeElement));await page.waitForTimeout(4000)
  execFileSync('/usr/bin/python3',['-c',`import ctypes,time
x=ctypes.CDLL('libX11.so.6');t=ctypes.CDLL('libXtst.so.6')
x.XOpenDisplay.restype=ctypes.c_void_p;x.XKeysymToKeycode.argtypes=[ctypes.c_void_p,ctypes.c_ulong]
x.XFlush.argtypes=[ctypes.c_void_p];t.XTestFakeKeyEvent.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_int,ctypes.c_ulong]
d=x.XOpenDisplay(None);assert d;k=x.XKeysymToKeycode(d,0xff54)
for _ in range(20):
 t.XTestFakeKeyEvent(d,k,1,0);t.XTestFakeKeyEvent(d,k,0,0);x.XFlush(d);time.sleep(.25)`])
  // Return from the table with real Shift+Tab key events, as a keyboard user would.
  await region.focus()
  execFileSync('/usr/bin/python3',['-c',`import ctypes,time
x=ctypes.CDLL('libX11.so.6');t=ctypes.CDLL('libXtst.so.6')
x.XOpenDisplay.restype=ctypes.c_void_p;x.XKeysymToKeycode.argtypes=[ctypes.c_void_p,ctypes.c_ulong]
x.XFlush.argtypes=[ctypes.c_void_p];t.XTestFakeKeyEvent.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_int,ctypes.c_ulong]
d=x.XOpenDisplay(None);assert d;s=x.XKeysymToKeycode(d,0xffe1);k=x.XKeysymToKeycode(d,0xff09)
for _ in range(2):
 t.XTestFakeKeyEvent(d,s,1,0);t.XTestFakeKeyEvent(d,k,1,0);t.XTestFakeKeyEvent(d,k,0,0);t.XTestFakeKeyEvent(d,s,0,0);x.XFlush(d);time.sleep(.7)`])
  assert(await button.evaluate(el=>el===document.activeElement),'Expected keyboard return to retry button')
  await page.waitForTimeout(2000);holdHistory=true;releaseHistory=null;loadingStarted=Date.now();await page.keyboard.press('Enter')
  for(let i=0;i<100&&!releaseHistory;i++)await page.waitForTimeout(20)
  assert(releaseHistory);await page.waitForTimeout(3000);loadingWindows.push([loadingStarted,Date.now()])
  assert(await button.evaluate(el=>el===document.activeElement));holdHistory=false;releaseHistory()
  await panel.getByText('Bod představuje dostupný agregát intervalu',{exact:false}).waitFor();await page.waitForTimeout(2000)
  await page.keyboard.press('Tab');assert(await summary.evaluate(el=>el===document.activeElement))
  assert(await summary.evaluate(el=>el.parentElement.open),'Open table must stay open after retry')
  await page.keyboard.press('Tab');assert(await region.evaluate(el=>el===document.activeElement))
  await region.focus();failHistory=true;await page.evaluate(()=>window.__newsrsHistoryRefresh())
  await panel.getByRole('alert').getByText('Historii se nepodařilo načíst',{exact:false}).waitFor()
  await page.waitForFunction(el=>el===document.activeElement,await button.elementHandle());await page.waitForTimeout(4000)
  failHistory=false;await page.keyboard.press('Enter');await panel.getByText('Bod představuje dostupný agregát intervalu',{exact:false}).waitFor()
  assert(await button.evaluate(el=>el===document.activeElement));await page.waitForTimeout(4000)
  invalidCount=true;await page.evaluate(()=>window.__newsrsHistoryRefresh())
  await panel.getByRole('alert').getByText('Historii se nepodařilo načíst',{exact:false}).waitFor();await page.waitForTimeout(3500)
  assert(await button.evaluate(el=>el===document.activeElement));invalidCount=false;await page.keyboard.press('Enter')
  await panel.getByText('Bod představuje dostupný agregát intervalu',{exact:false}).waitFor()
  historyOffset=-120000;await page.evaluate(()=>window.__newsrsHistoryRefresh());await panel.getByRole('alert').filter({hasText:'Zobrazený časový rozsah historie je zastaralý'}).waitFor();await page.waitForTimeout(4000)
  console.log(JSON.stringify({ok:true,keyboard_focused:true,synthetic_history:true,outage_retry:true,invalid_count_retry:true,stale_warning:true,loading_focus:true,keyboard_return_after_table:true,loading_windows:loadingWindows}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
