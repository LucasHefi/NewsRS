#!/usr/bin/env node
// One disposable browser drives only the isolated test OBS via NewsRS.
const {chromium} = require('playwright')
const readline = require('node:readline')
const assert = require('node:assert/strict')
async function main() {
  const lines=readline.createInterface({input:process.stdin,crlfDelay:Infinity})
  const input=lines[Symbol.asyncIterator]()
  const first=await input.next()
  const config=JSON.parse(first.value)
  if (!/^http:\/\/127\.0\.0\.1:\d{1,5}$/.test(config.origin) || !Number.isInteger(config.port) || config.port<1 || config.port>65535 ||
      typeof config.password!=='string' || !config.password || typeof config.chromium!=='string' || !config.chromium.startsWith('/')) throw Error('Invalid isolated browser configuration')
  const browser=await chromium.launch({headless:true,executablePath:config.chromium,args:['--no-sandbox','--mute-audio']})
  try {
    const page=await browser.newPage({viewport:{width:1280,height:900}})
    const writes=[]
    page.on('request',request=>{if(request.url().endsWith('/api/v1/obs/stream-control/execute')) writes.push(JSON.parse(request.postData()||'{}').action)})
    await page.goto(config.origin)
    await page.getByRole('button',{name:'Stream',exact:true}).click()
    const panel=page.locator('section').filter({has:page.getByRole('heading',{name:'Ovládání vysílání OBS',exact:true})})
    await panel.getByLabel('Port OBS pro vysílání').fill(String(config.port))
    await panel.getByLabel('Heslo OBS pro vysílání').fill(config.password)
    await panel.getByRole('button',{name:'Zkontrolovat před akcí'}).click()
    await panel.getByText('Zjištěná změna nastavení cíle zruší tento náhled.',{exact:false}).waitFor()
    await panel.getByLabel('Potvrzuji zahájení skutečného vysílání podle nastavení OBS.').check()
    await panel.getByRole('button',{name:'Zahájit vysílání',exact:true}).click()
    await panel.getByText('OBS nyní hlásí aktivní vysílání.',{exact:false}).waitFor()
    assert.deepEqual(writes,['start'])
    assert.equal(await panel.getByLabel('Heslo OBS pro vysílání').inputValue(),'')
    process.stdout.write('started\n')
    const next=await input.next()
    if (next.value!=='stop') throw Error('Invalid stop coordination')
    await panel.getByLabel('Zastavit vysílání',{exact:true}).check()
    await panel.getByLabel('Heslo OBS pro vysílání').fill(config.password)
    await panel.getByRole('button',{name:'Zkontrolovat před akcí'}).click()
    await panel.getByLabel('Potvrzuji zastavení aktuálního vysílání v OBS.').check()
    await panel.getByRole('button',{name:'Zastavit vysílání',exact:true}).click()
    await panel.getByText('OBS nyní hlásí zastavené vysílání.').waitFor()
    assert.deepEqual(writes,['start','stop'])
    assert.equal(await panel.getByLabel('Heslo OBS pro vysílání').inputValue(),'')
    process.stdout.write('stopped\n')
  } finally {await browser.close();lines.close()}
}
main().catch(error=>{console.error(error.message);process.exitCode=1})
