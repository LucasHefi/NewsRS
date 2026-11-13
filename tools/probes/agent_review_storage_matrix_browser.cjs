// Exercise playlist, content approval, and OBS review using isolated fixtures.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),{spawn}=require('node:child_process'),{mkdtempSync,rmSync}=require('node:fs'),{tmpdir}=require('node:os'),path=require('node:path'),readline=require('node:readline')
const cases=[
 {name:'playlist',prefix:'newsrs-playlist-rules-',server:'agent_playlist_rules_server.py',key:'newsrs-playlist-rules-review-v1',heading:'Agentní změny pravidel playlistu',button:'Provést návrh',path:'agent-playlist-rules'},
 {name:'article',prefix:'newsrs-article-review-',server:'agent_article_review_server.py',extra:['accept'],key:'newsrs-article-review-tracking-v1',heading:'Agentní rozhodnutí o zprávách',button:'Provést návrh',path:'agent-article-reviews'},
 {name:'obs',prefix:'newsrs-scene-create-',server:'agent_obs_scene_create_browser_server.py',key:'newsrs-obs-scene-create-review-uncertain-v1',heading:'Agentní vytvoření scény v OBS',button:'Povolit vytvoření scény',path:'agent-obs-scene-create'}
]
async function run(browser,t){
 const dir=mkdtempSync(path.join(tmpdir(),t.prefix)),server=spawn(path.resolve('.venv/bin/python'),[`tools/probes/${t.server}`,'--disposable-test-data',dir,...(t.extra||[])],{stdio:['ignore','pipe','pipe']});let stderr='';server.stderr.on('data',x=>stderr+=x)
 try{
  const c=await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Fixture timeout '+stderr)),90000);readline.createInterface({input:server.stdout}).once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line))}catch(e){reject(e)}});server.once('exit',()=>{clearTimeout(timer);reject(Error('Fixture exited '+stderr))})}),id=c.request_id||c.request,page=await browser.newPage({viewport:{width:390,height:850}})
  try{
   await page.addInitScript(key=>{const set=Storage.prototype.setItem,remove=Storage.prototype.removeItem;window.__failWrite=false;window.__failRemove=false;Storage.prototype.setItem=function(k,v){if(k===key&&window.__failWrite)throw Error('blocked');return set.call(this,k,v)};Storage.prototype.removeItem=function(k){if(k===key&&window.__failRemove)throw Error('blocked');return remove.call(this,k)}},t.key)
   await page.goto(c.origin);await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();await page.locator('details.agent-review-group > summary').filter({hasText:t.name==='playlist'?'Playlist a místní přehrávání':t.name==='article'?'Zprávy a texty':'Vysílání a OBS'}).click();const panel=page.locator('section').filter({has:page.getByRole('heading',{name:t.heading,exact:true})}),row=panel.locator('li').filter({hasText:id}),button=row.getByRole('button',{name:t.button})
   await button.waitFor();await page.waitForFunction(el=>!el.disabled,await button.elementHandle());let posts=0;const endpoint=`**/api/v1/${t.path}/requests/${id}/accept`,count=route=>{posts++;return route.continue()};await page.route(endpoint,count)
   await page.evaluate(()=>window.__failWrite=true);page.once('dialog',d=>d.accept());await button.click();await panel.getByText('Sledování nelze uložit a ověřit; rozhodnutí nebylo odesláno.').waitFor();assert.equal(posts,0)
   const pending=await page.request.get(`${c.origin}/api/v1/${t.path}/requests/${id}`);assert.equal(pending.status(),200);assert.equal((await pending.json()).status,'pending')
   await page.evaluate(()=>window.__failWrite=false);page.once('dialog',d=>d.accept());await panel.getByRole('button',{name:'Odstranit nečitelný záznam'}).click();await page.waitForFunction(el=>!el.disabled,await button.elementHandle())
   await page.evaluate(()=>window.__failRemove=true);page.once('dialog',d=>d.accept());await button.click();await panel.getByText(t.name==='obs'?'Výsledek rozhodnutí není známý.':'Ověřte výsledek žádosti',{exact:false}).waitFor();assert.equal(posts,1);assert(await page.evaluate(key=>sessionStorage.getItem(key)!==null,t.key));assert.equal(await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).count(),1)
   await page.evaluate(()=>window.__failRemove=false);await panel.getByRole('button',{name:'Ověřit výsledek žádosti'}).click();await page.waitForFunction(key=>sessionStorage.getItem(key)===null,t.key)
   await page.unroute(endpoint,count);console.log(JSON.stringify({case:t.name,ok:true,no_post_without_storage:true,pending_verified:true,remove_failure_retained:true,recovered:true,synthetic_data:true,real_api:true}))
  }finally{await page.close()}
 }finally{server.kill('SIGTERM');await new Promise(resolve=>{if(server.exitCode!==null)return resolve();server.once('exit',resolve);setTimeout(resolve,5000)});rmSync(dir,{recursive:true,force:true})}
}
async function main(){if(process.argv[2]!=='--run-disposable-browser')throw Error('Expected explicit disposable run');const browser=await chromium.launch({headless:true,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--mute-audio']});try{for(const t of cases)await run(browser,t)}finally{await browser.close()}}
main().catch(e=>{console.error(e);process.exitCode=1})
