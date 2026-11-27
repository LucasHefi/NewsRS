const {chromium}=require('playwright')
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
const origin=process.env.NEWSRS_TEST_ORIGIN
;(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:'/usr/bin/google-chrome',args:['--no-sandbox']})
 try{
  const page=await browser.newPage({viewport:{width:390,height:850},reducedMotion:'reduce'})
  const web=path.resolve('frontend/dist')
  await page.route(`${origin}/`,r=>r.fulfill({path:path.join(web,'index.html')}))
  await page.route(`${origin}/assets/*`,r=>r.fulfill({path:path.join(web,'assets',path.basename(new URL(r.request().url()).pathname))}))
  await page.route('**/api/v1/backups', r=>r.fulfill({status:503,json:{detail:'Testovací nedostupnost záloh.'}}))
  await page.goto(origin)
  const result=[]
  for(const theme of ['dark','light']){
   if(theme==='light')await page.getByRole('button',{name:'Zapnout světlý motiv'}).click()
   await page.getByRole('button',{name:'Nastavení',exact:true}).click()
   await page.getByRole('button',{name:'Zálohy a obnova',exact:true}).click()
   const error=page.getByRole('alert').filter({hasText:'Testovací nedostupnost záloh.'})
   await error.waitFor()
   const button=page.getByRole('button',{name:'Obnovit seznam',exact:true})
   await button.focus();await page.keyboard.press('Tab');await page.keyboard.press('Shift+Tab')
   assert(await button.evaluate(el=>el===document.activeElement))
   const measure=await page.evaluate(()=>{
    const parse=color=>Array.from(color.matchAll(/[\d.]+/g),x=>Number(x[0]))
    const over=(back,front)=>[0,1,2].map(i=>front[i]*(front[3]??1)+back[i]*(1-(front[3]??1)))
    const luminance=color=>color.slice(0,3).reduce((sum,c,i)=>{
     c=c/255
     const channel=c<=.04045?c/12.92:((c+.055)/1.055)**2.4
     return sum + [0.2126,0.7152,0.0722][i]*channel
    },0)
    const ratio=(front,back)=>{
     const a=luminance(over(back,front)),b=luminance(back)
     return Number(((Math.max(a,b)+.05)/(Math.min(a,b)+.05)).toFixed(2))
    }
    const target=document.activeElement
    const error=Array.from(document.querySelectorAll('[role=alert]')).find(el=>el.textContent.includes('Testovací nedostupnost záloh.'))
    const ancestors=[]
    for(let el=error;el;el=el.parentElement)ancestors.push(getComputedStyle(el))
    const errorBackground=ancestors.reverse().reduce((back,css)=>over(back,parse(css.backgroundColor)),[255,255,255])
    const panel=getComputedStyle(target.closest('section.panel'))
    const style=getComputedStyle(target)
    const color=getComputedStyle(error).color
    return {theme:document.documentElement.dataset.theme,
      errorTextColor:color,errorBackground,errorContrast:ratio(parse(color),errorBackground),
      focusVisible:target.matches(':focus-visible'),focusOutline:style.outlineColor,focusWidth:style.outlineWidth,
      focusAgainstPanel:ratio(parse(style.outlineColor),over(errorBackground,parse(panel.backgroundColor))),
      reducedMotion:matchMedia('(prefers-reduced-motion: reduce)').matches,transitionDuration:style.transitionDuration}
   })
   assert.equal(measure.theme,theme)
   assert(measure.focusVisible)
   result.push(measure)
   await page.getByRole('button',{name:'Přehled',exact:true}).click()
  }
  console.log(JSON.stringify({ok:true,method:'computed solid color and alpha only',results:result}))
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1})
