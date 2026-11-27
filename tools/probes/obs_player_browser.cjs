// Runs only in the private OBS fixture, with synthetic local data and audio.
const { chromium } = require('playwright')
async function main() {
  const origin = process.argv[2]
  const sampleMs = Number(process.argv[3] || 3000)
  if (process.env.NEWSRS_OBS_ISOLATED !== '1' || !/^http:\/\/127\.0\.0\.1:\d+$/.test(origin || '')) throw Error('Isolated local origin required')
  if (!Number.isInteger(sampleMs) || sampleMs < 3000 || sampleMs > 10000) throw Error('Invalid sample duration')
  const browser = await chromium.launch({ headless: false, executablePath: '/opt/google/chrome/google-chrome', ignoreDefaultArgs: ['--mute-audio'], args: ['--no-sandbox', '--autoplay-policy=no-user-gesture-required'] })
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    const rules = page.waitForResponse(response => response.url().endsWith('/api/v1/playlist/rules') && response.ok())
    await page.goto(origin); await rules
    const player = page.locator('.persistent-player')
    await player.getByText('Načítám nebo ukládám pravidla…', { exact: true }).waitFor({ state:'hidden' })
    await player.getByRole('button', { name:'Přehrát playlist', exact:true }).click()
    await player.getByRole('button', { name:'Pozastavit', exact:true }).waitFor({ timeout:20000 })
    const baseline = await player.locator('.playback-timeline').count() === 0
    if (!baseline) await player.locator('.timeline-bars').first().waitFor()
    await player.getByRole('button', { name:'Fronta', exact:true }).click()
    const rows = page.locator('#queue-drawer [data-playlist-entry]')
    await page.waitForFunction(() => document.querySelectorAll('#queue-drawer [data-playlist-entry]').length >= 20)
    const firstId = await rows.first().getAttribute('data-playlist-entry')
    const grip = rows.first().locator('.queue-grip')
    await page.waitForFunction(() => { const grip=document.querySelector('#queue-drawer .queue-grip'); return grip && !grip.disabled && grip.getAttribute('aria-disabled') !== 'true' })
    await grip.focus()
    const moveStarted = performance.now()
    await page.keyboard.press('ArrowDown')
    await page.waitForFunction(id => document.querySelectorAll('#queue-drawer [data-playlist-entry]')[1]?.getAttribute('data-playlist-entry') === id, firstId)
    const moveMs = performance.now() - moveStarted
    const focusPreserved = await rows.nth(1).locator('.queue-grip').evaluate(element => element === document.activeElement)
    await player.locator('summary').click()
    const cdp = await page.context().newCDPSession(page); await cdp.send('Performance.enable')
    const metric = async () => Object.fromEntries((await cdp.send('Performance.getMetrics')).metrics.map(x => [x.name, x.value]))
    await page.evaluate(() => {
      window.newsrsFrameProbe = { frames: [], longTasks: [] }
      const tick = time => { window.newsrsFrameProbe.frames.push(time); requestAnimationFrame(tick) }
      requestAnimationFrame(tick)
      new PerformanceObserver(list => { for (const entry of list.getEntries()) window.newsrsFrameProbe.longTasks.push({start:entry.startTime,duration:entry.duration}) }).observe({entryTypes:['longtask']})
    })
    const clock = () => page.evaluate(() => performance.now())
    const monotonic = () => Number(process.hrtime.bigint()) / 1e9
    const before = await page.locator('audio').first().evaluate(audio => audio.currentTime)
    const started = monotonic(), m0 = await metric(), frameStart = await clock()
    await page.waitForTimeout(sampleMs)
    const middle = monotonic(), m1 = await metric(), frameMiddle = await clock()
    if (!baseline) {
      await player.getByRole('button', { name:'Živé spektrum vypnuto', exact:true }).click()
      await player.locator('.spectrum-bars > span').first().waitFor()
      await page.waitForFunction(() => [...document.querySelectorAll('.spectrum-bars > span')].some(element => Number(element.style.transform.match(/scaleY\(([^)]+)\)/)?.[1] || 0) > .2))
    }
    await page.waitForTimeout(sampleMs)
    const ended = monotonic(), m2 = await metric(), frameEnd = await clock()
    const after = await page.locator('audio').first().evaluate(audio => audio.currentTime)
    if (after-before < 5) throw Error('Audio clock did not advance')
    const samples = await page.evaluate(() => window.newsrsFrameProbe)
    const summarize = (start, end) => {
      const frames = samples.frames.filter(value => value >= start && value <= end)
      const intervals = frames.slice(1).map((value, index) => value - frames[index]).sort((a,b) => a-b)
      if (intervals.length < 30) throw Error('Insufficient frame samples')
      const longTasks = samples.longTasks.filter(item => item.start >= start && item.start < end)
      return {count:intervals.length, p95_ms:intervals[Math.ceil(intervals.length*.95)-1], max_ms:intervals.at(-1), over_25ms:intervals.filter(value=>value>25).length, long_tasks:longTasks.length}
    }
    console.log(JSON.stringify({ok:true, audio_before:before, audio_after:after, started, middle, ended,
      baseline, spectrum_signal:!baseline, focus_preserved:focusPreserved, rendered_queue_rows:await rows.count(), queue_move_ms:moveMs,
      task_without:m1.TaskDuration-m0.TaskDuration, task_with:m2.TaskDuration-m1.TaskDuration,
      frames_without:summarize(frameStart,frameMiddle),frames_with:summarize(frameMiddle,frameEnd)}))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode=1 })
