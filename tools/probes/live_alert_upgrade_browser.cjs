#!/usr/bin/env node
// Read only the disposable package instance owned by packaged_upgrade_smoke.py.
const {chromium}=require('playwright')
const {realpathSync}=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
async function main(){
  const [flag,origin,data,chrome]=process.argv.slice(2)
  if(flag!=='--disposable-upgrade'||!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||!path.isAbsolute(chrome))throw Error('Explicit disposable origin and Chromium required')
  if(!/^\/tmp\/newsrs-packaged-upgrade-[^/]+\/(deb|flatpak)\/data$/.test(realpathSync(data)))throw Error('Expected disposable package data')
  const browser=await chromium.launch({headless:true,executablePath:chrome,args:['--no-sandbox']})
  try{
    const page=await browser.newPage();await page.goto(origin)
    await page.getByRole('button',{name:/^Upozornění:/}).click()
    const panel=page.getByRole('region',{name:'Centrum upozornění'})
    await panel.getByText('Historie průběžného zvuku',{exact:true}).click()
    await panel.getByText('Zvukový tok: Most zastaven',{exact:true}).waitFor({timeout:15000})
    await panel.getByText('VST3 efekt: Most zastaven',{exact:true}).waitFor()
    const history=await (await page.request.get(origin+'/api/v1/live-alert-history')).json()
    assert.equal(history.events.length,2);assert(history.last_observed_at)
    console.log(JSON.stringify({ok:true,actual_history_api:true,read_only:true}))
  }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
