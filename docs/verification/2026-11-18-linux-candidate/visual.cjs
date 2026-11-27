const { chromium } = require('playwright')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = process.argv[2]
const origin = fs.readFileSync('/tmp/newsrs-20261118-soak/origin','utf8')
const pages = {
  'Přehled':'prehled','Zprávy':'zpravy','Texty':'texty','Generování':'generovani',
  'Playlist':'playlist','Stream':'stream','Modely':'modely','Statistiky':'statistiky','Nastavení':'nastaveni',
}
;(async () => {
  fs.mkdirSync(root,{recursive:true})
  const browser = await chromium.launch({executablePath:'/usr/bin/google-chrome',args:['--no-sandbox']})
  const samples = [], pageErrors = []
  try {
    for (const width of [1440,390,320,720]) {
      for (const theme of ['dark','light']) {
        const context = await browser.newContext({viewport:{width,height:width===1440?1000:900},
          reducedMotion:'reduce',deviceScaleFactor:1})
        await context.addInitScript(theme => localStorage.setItem('newsrs-theme',theme),theme)
        const page = await context.newPage()
        page.on('pageerror',e=>pageErrors.push(String(e)))
        const web = path.resolve('frontend/dist')
        await page.route(`${origin}/`,r=>r.fulfill({path:path.join(web,'index.html')}))
        await page.route(`${origin}/assets/*`,r=>{
          const name=path.basename(new URL(r.request().url()).pathname)
          return r.fulfill({path:path.join(web,'assets',name)})
        })
        await page.goto(origin)
        await page.waitForFunction(theme=>document.documentElement.dataset.theme===theme,theme)
        const nav = page.getByRole('navigation').filter({has:page.getByRole('button',{name:'Přehled',exact:true})})
        for (const [label, slug] of Object.entries(pages)) {
          const item = nav.getByRole('button',{name:label,exact:true})
          await item.focus()
          await page.keyboard.press('Enter')
          await page.waitForFunction(label=>document.title.startsWith(label),label)
          assert.equal(await item.getAttribute('aria-current'),'page')
          await page.waitForTimeout(220)
          const sample = await page.evaluate(() => {
            const main = document.querySelector('main')
            const headings = Array.from(main.querySelectorAll('h1')).filter(el=>el.getClientRects().length).map(el=>el.textContent)
            return { rootWidth:document.documentElement.clientWidth,rootScrollWidth:document.documentElement.scrollWidth,
              mainWidth:main.clientWidth,mainScrollWidth:main.scrollWidth,mainFocused:document.activeElement===main,
              headings, reducedMotion:matchMedia('(prefers-reduced-motion:reduce)').matches,
              overflows:Array.from(main.querySelectorAll('input,select,button,textarea')).filter(el=>{
                if (!el.getClientRects().length || el.closest('[hidden]')) return false
                const rect=el.getBoundingClientRect()
                return rect.right>innerWidth+1 && getComputedStyle(el).visibility==='visible'
              }).slice(0,8).map(el=>(el.getAttribute('aria-label')||el.id||el.textContent||el.tagName).trim().slice(0,120))
            }
          })
          samples.push({width,theme,page:label,...sample})
          if (width===1440 || width===390) await page.screenshot({path:path.join(root,`${width}-${theme}-${slug}.png`),animations:'disabled'})
        }
        await context.close()
      }
    }
    fs.writeFileSync(path.join(root,'results.json'),JSON.stringify({samples,pageErrors},null,2))
    console.log(JSON.stringify({samples:samples.length,screenshots:36,pageErrors,
      overflow:samples.filter(s=>s.rootScrollWidth>s.rootWidth+1 || s.mainScrollWidth>s.mainWidth+1 || s.overflows.length),
      focusFailures:samples.filter(s=>!s.mainFocused).map(({width,theme,page})=>({width,theme,page}))}))
  } finally { await browser.close() }
})().catch(error=>{console.error(error);process.exitCode=1})
