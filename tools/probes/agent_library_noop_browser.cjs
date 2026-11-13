// Actual MCP no-op edits followed by a real UI set preview, on disposable data.
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),assert=require('node:assert/strict'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
async function main(){
 if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected disposable browser')
 const dir=mkdtempSync(path.join(tmpdir(),'newsrs-library-noop-')),server=spawn(path.resolve('.venv/bin/python'),['tools/probes/agent_library_noop_browser_server.py','--disposable-test-data',dir],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x);let browser
 try{
  const c=await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('fixture timeout '+stderr)),60000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line))}catch(e){reject(e)}});server.once('exit',()=>{clearTimeout(timer);reject(Error('fixture exit '+stderr))})})
  browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--mute-audio']});const page=await browser.newPage({viewport:{width:390,height:850}})
  await page.goto(c.url);const style=await(await page.request.get(c.url+'/api/v1/music/styles/'+c.style_id)).json(),set=await(await page.request.get(c.url+'/api/v1/creation-sets/'+c.set_id)).json()
  assert.equal(style.id,c.style_revision);assert.equal(set.id,c.set_revision);assert.equal(set.style_revision_id,style.id)
  await page.getByRole('button',{name:'Texty',exact:true}).first().click();const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Sady pro tvorbu',exact:true})}),select=panel.locator('#creation-set-select')
  await select.locator(`option[value="${c.set_id}"]`).waitFor({state:'attached'});await select.selectOption(c.set_id);const prepare=panel.getByRole('button',{name:'Připravit náhled'});await prepare.focus();await page.keyboard.press('Enter')
  await panel.getByRole('heading',{name:'Náhled uložené sady: sada · verze 1'}).waitFor();await panel.getByText('ambient',{exact:true}).waitFor();await panel.getByText('vstup',{exact:true}).waitFor()
  for(const label of ['Zapnout světlý motiv','Zapnout tmavý motiv']){await page.getByRole('button',{name:label}).click();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+1))}
  console.log(JSON.stringify({ok:true,actual_mcp:true,unchanged_prompt_style_and_set:true,preview_available:true,synthetic_data:true,both_themes:true,keyboard:true,viewport:390}))
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(resolve=>{if(server.exitCode!==null)return resolve();server.once('exit',resolve);setTimeout(resolve,5000)});rmSync(dir,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
