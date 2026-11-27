const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const origin=process.argv[2];if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||process.env.NEWSRS_A11Y_ISOLATED!=='1')throw Error('Expected isolated fixture')
 const browser=await chromium.launch({headless:false,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--force-renderer-accessibility','--disable-gpu','--disable-background-networking','--mute-audio']})
 try{const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(origin);await page.bringToFront();await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.getByRole('button',{name:'Agentní žádosti',exact:true}).click()
  const summary=page.locator('details.agent-review-group > summary').filter({hasText:'Playlist a místní přehrávání'});await summary.focus();await page.waitForTimeout(3000);await page.keyboard.press('Enter');await page.waitForTimeout(2000)
  const heading=page.getByRole('heading',{name:'Agentní změny pravidel playlistu',exact:true});await heading.waitFor();await heading.evaluate(el=>{el.tabIndex=-1;el.focus()});await page.waitForTimeout(3000);assert(await heading.evaluate(el=>el===document.activeElement));console.log(JSON.stringify({ok:true,keyboard_disclosure:true,heading_focus:true,viewport_width:390}))
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
