// Disposable local database: names at the server's Unicode length boundary.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),{randomUUID}=require('node:crypto'),assert=require('node:assert/strict')
const {mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),{join,resolve}=require('node:path')
async function main(){
 const i=process.argv.indexOf('--chromium'),chrome=process.argv[i+1]
 if(!process.argv.includes('--run-disposable-browser')||i<0||!chrome?.startsWith('/'))throw Error('Expected disposable browser')
 const root=resolve(__dirname,'../..'),dir=mkdtempSync(join(tmpdir(),'newsrs-text-set-'))
 const server=spawn(join(root,'.venv/bin/python'),[join(__dirname,'text_set_draft_browser_server.py'),'--disposable-test-data',dir]);let browser
 try{
  const config=await new Promise((ok,bad)=>{let out='';const timer=setTimeout(()=>bad(Error('fixture timeout')),60000);server.stdout.on('data',chunk=>{out+=chunk;const line=out.split('\n')[0];if(line.startsWith('{')){clearTimeout(timer);ok(JSON.parse(line))}});server.stderr.on('data',chunk=>process.stderr.write(chunk));server.on('exit',code=>{clearTimeout(timer);bad(Error('fixture exit '+code))})})
  browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox','--mute-audio']})
  const page=await browser.newPage({viewport:{width:390,height:850}});await page.goto(config.url)
  const name='A'.repeat(151)+'👩‍👩‍👧'+'Z',expected='A'.repeat(151)+' — kopie',styleId=randomUUID(),setId=randomUUID()
  const style=await page.request.post(config.url+'/api/v1/music/styles',{data:{id:styleId,name,description:'syntetický',instruction:'hudba',enabled:true}});assert.equal(style.status(),201)
  const original=await(await page.request.get(config.url+'/api/v1/creation-sets/'+config.set_id)).json()
  const {id,set_id,sequence,created_at,...content}=original
  const set=await page.request.post(config.url+'/api/v1/creation-sets',{data:{...content,id:setId,name}});assert.equal(set.status(),201)
  await page.getByRole('button',{name:'Generování',exact:true}).first().click()
  const styles=page.locator('section').filter({has:page.getByRole('heading',{name:'Knihovna hudebních stylů'})})
  await styles.locator(`#music-style-library option[value="${styleId}"]`).waitFor({state:'attached'});await styles.locator('#music-style-library').selectOption(styleId)
  const styleResponse=page.waitForResponse(r=>r.url().endsWith(`/music/styles/${styleId}/duplicate`)&&r.request().method()==='POST')
  await styles.getByRole('button',{name:'Duplikovat uloženou verzi'}).click();const copiedStyle=await styleResponse;assert.equal(copiedStyle.status(),201)
  assert.equal((await copiedStyle.json()).name,expected);await styles.getByText('Kopie stylu byla vytvořena.').waitFor()
  await page.waitForFunction(el=>!el.disabled,await styles.getByRole('button',{name:'Duplikovat uloženou verzi'}).elementHandle())
  await page.getByRole('button',{name:'Texty',exact:true}).first().click()
  const sets=page.locator('section').filter({has:page.getByRole('heading',{name:'Sady pro tvorbu'})})
  await sets.locator(`#creation-set-select option[value="${setId}"]`).waitFor({state:'attached'});await sets.locator('#creation-set-select').selectOption(setId)
  const setResponse=page.waitForResponse(r=>r.url().endsWith(`/creation-sets/${setId}/duplicate`)&&r.request().method()==='POST')
  await sets.getByRole('button',{name:'Duplikovat uloženou sadu'}).click();const copiedSet=await setResponse;assert.equal(copiedSet.status(),201)
  assert.equal((await copiedSet.json()).name,expected);assert.equal(Array.from(expected).length,159);await sets.getByText('Kopie byla vytvořena.').waitFor()
  console.log(JSON.stringify({ok:true,style_and_set_unicode_names:true,server_created_copies:true,whole_graphemes:true,synthetic_data:true,viewport:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(done=>{if(server.exitCode!==null)return done();server.once('exit',done);setTimeout(done,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
