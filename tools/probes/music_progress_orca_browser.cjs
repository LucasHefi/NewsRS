// Called only in the private Orca/AT-SPI session with synthetic responses.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
async function main() {
  const origin=process.argv[2]
  if(process.env.NEWSRS_A11Y_ISOLATED!=='1'||!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin||''))throw Error('Private fixture required')
  const browser=await chromium.launch({headless:false,executablePath:'/opt/google/chrome/google-chrome',args:['--no-sandbox','--force-renderer-accessibility','--disable-gpu','--disable-background-networking']})
  try {
    const page=await browser.newPage({viewport:{width:1024,height:768}})
    const job={id:'00000000-0000-4000-8000-000000000001',lyric_revision_id:'00000000-0000-4000-8000-000000000002',title:'Zkušební skladba',status:'running',engine:'yue2',model:'yue2-3b-q8_0',duration_seconds:45,steps:64,progress:.5,progress_stage:'nar_steps',failure_code:null,result_id:null,retry_of_job_id:null,retry_job_id:null}
    const second={...job,id:'00000000-0000-4000-8000-000000000003',title:'Druhá skladba',engine:'acestep',model:'acestep-v15-turbo',progress:null,progress_stage:'ace_preparing'}
    await page.route('**/api/v1/music/jobs**',async route=>{
      const path=new URL(route.request().url()).pathname
      if(path==='/api/v1/music/jobs/active')return route.fulfill({json:{active:[job,second].filter(item=>item.status==='running'),waiting:0}})
      if(path==='/api/v1/music/jobs')return route.fulfill({json:[job,second]})
      return route.continue()
    })
    await page.goto(origin)
    await page.getByRole('button',{name:'Tvorba',exact:true}).click()
    await page.getByText('Ruční tvorba a fronta generování',{exact:true}).click()
    await page.getByRole('button',{name:'Generování a skladby',exact:true}).click()
    const row=page.locator('#music-jobs li').filter({hasText:'Zkušební skladba'})
    await row.getByText('32 z 64',{exact:false}).waitFor()
    const description=row.locator('p[tabindex="0"]').first()
    await page.bringToFront();await page.waitForTimeout(1500)
    const initialStart=Date.now();await description.focus();await page.waitForTimeout(3000);const initialEnd=Date.now()
    await row.getByRole('button',{name:/Zrušit 1\. úlohu/}).focus();await page.waitForTimeout(1000)
    const growthStart=Date.now();job.progress=.75
    await page.waitForFunction(()=>document.querySelector('#music-jobs progress')?.getAttribute('value')==='0.75',null,{timeout:12000})
    await page.waitForTimeout(3000);const growthEnd=Date.now()
    const updatedStart=Date.now();await description.focus();await page.waitForTimeout(3000);const updatedEnd=Date.now()
    assert(await description.evaluate(element=>element===document.activeElement))
    await row.getByRole('button',{name:/Zrušit 1\. úlohu/}).focus();await page.waitForTimeout(500)
    const secondRow=page.locator('#music-jobs li').filter({hasText:'Druhá skladba'})
    const phaseStart=Date.now();job.progress_stage=null;second.progress_stage='ace_generating'
    await secondRow.locator('p[tabindex="0"]').filter({hasText:'generování hudby'}).waitFor({timeout:12000})
    await page.waitForTimeout(3000);const phaseEnd=Date.now()
    const doneStart=Date.now();job.status='succeeded';job.progress=null;job.progress_stage=null
    await row.locator('.tag').getByText('Dokončeno').waitFor({timeout:12000})
    await page.waitForTimeout(3000);const doneEnd=Date.now()
    console.log(JSON.stringify({ok:true,initial_focus:[initialStart,initialEnd],growth_window:[growthStart,growthEnd],updated_focus:[updatedStart,updatedEnd],phase_window:[phaseStart,phaseEnd],done_window:[doneStart,doneEnd]}))
  }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
