// Read-only UI check while the caller's disposable VLC is actually playing.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
async function main(){
 const origin=process.argv[2],chrome=process.argv[3]
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||'')||!chrome?.startsWith('/'))throw Error('Expected disposable local fixture')
 const browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(origin)
  await page.getByRole('button',{name:'Playlist',exact:true}).first().click()
  await page.getByText('Jak funguje místní playlist',{exact:true}).click()
  await page.getByText('NewsRS nezná stav ani polohu externího přehrávače.',{exact:false}).waitFor()
  assert.equal(await page.locator('dt').filter({hasText:'Zbývá v tomto průchodu'}).count(),0)
  assert.equal(await page.locator('section.persistent-player').getByRole('button',{name:'Přehrát playlist',exact:true}).count(),1)
  console.log(JSON.stringify({ok:true,external_position_unknown:true,local_player_idle:true,viewport_width:390}))
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
