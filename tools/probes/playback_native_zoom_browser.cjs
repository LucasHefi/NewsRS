#!/usr/bin/env node
// Verify browser-level zoom in a disposable, muted headful Chrome session.
const { chromium } = require('playwright')
const { spawn, execFileSync } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  if (!process.argv.includes('--run-disposable-browser')) throw Error('Disposable browser required')
  const root = resolve(__dirname, '../..')
  const directory = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'playlist_remaining_server.py'), '--disposable-test-data', directory])
  const stopped = new Promise(resolveExit => server.once('exit', resolveExit))
  let browser
  try {
    const config = await new Promise((resolveConfig, reject) => {
      let output = ''
      const timer = setTimeout(() => reject(Error('Fixture timed out')), 60000)
      server.stdout.on('data', data => {
        output += data
        const line = output.split('\n')[0]
        if (line.startsWith('{')) { clearTimeout(timer); resolveConfig(JSON.parse(line)) }
      })
      server.stderr.on('data', data => process.stderr.write(data))
      server.once('exit', code => { clearTimeout(timer); reject(Error(`Fixture exited ${code}`)) })
    })
    browser = await chromium.launch({ headless: false, executablePath: '/usr/bin/google-chrome', args: ['--no-sandbox', '--mute-audio', '--autoplay-policy=no-user-gesture-required', '--ozone-platform=x11', '--window-position=0,0', '--window-size=1280,900'] })
    const page = await browser.newPage({ viewport: null })
    const theme = process.env.NEWSRS_TEST_THEME || 'dark'
    assert(['dark', 'light'].includes(theme), 'Expected dark or light theme')
    await page.addInitScript(value => localStorage.setItem('newsrs-theme', value), theme)
    await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
    const rules = page.waitForResponse(response => response.url().endsWith('/api/v1/playlist/rules') && response.ok())
    await page.goto(config.url); await rules
    const player = page.locator('.persistent-player')
    await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
    await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
    await player.locator('.timeline-bars').first().waitFor()
    const tree = execFileSync('xwininfo', ['-root', '-tree'], { encoding: 'utf8' })
    const match = tree.match(/(0x[0-9a-f]+) "[^\n]* - Google Chrome"/)
    assert(match, 'Chrome X11 window not found')
    // Real X11 accelerators alter Chrome zoom; CSS zoom is never touched.
    execFileSync('python3', ['-c', `import ctypes,sys,time
x=ctypes.CDLL('libX11.so.6');t=ctypes.CDLL('libXtst.so.6')
x.XOpenDisplay.restype=ctypes.c_void_p;d=x.XOpenDisplay(None)
x.XKeysymToKeycode.argtypes=[ctypes.c_void_p,ctypes.c_ulong];x.XFlush.argtypes=[ctypes.c_void_p]
x.XSetInputFocus.argtypes=[ctypes.c_void_p,ctypes.c_ulong,ctypes.c_int,ctypes.c_ulong]
t.XTestFakeKeyEvent.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_int,ctypes.c_ulong]
x.XSetInputFocus(d,int(sys.argv[1],16),1,0);x.XFlush(d);time.sleep(.2)
ctrl=x.XKeysymToKeycode(d,0xffe3);plus=x.XKeysymToKeycode(d,0x2b);shift=x.XKeysymToKeycode(d,0xffe1)
for i in range(5):
 t.XTestFakeKeyEvent(d,ctrl,1,0);t.XTestFakeKeyEvent(d,shift,1,0);t.XTestFakeKeyEvent(d,plus,1,0);t.XTestFakeKeyEvent(d,plus,0,0);t.XTestFakeKeyEvent(d,shift,0,0);t.XTestFakeKeyEvent(d,ctrl,0,0);x.XFlush(d);time.sleep(.25)`, match[1]])
    await page.waitForFunction(() => devicePixelRatio === 2, null, { timeout: 5000 })
    assert.equal(await page.locator('html').getAttribute('data-theme'), theme)
    const slider = player.locator('.playback-timeline input')
    await slider.focus()
    assert(await slider.evaluate(element => element === document.activeElement))
    const before = await page.locator('audio').first().evaluate(audio => audio.currentTime)
    await slider.press('ArrowRight')
    await page.waitForFunction(value => document.querySelector('audio')?.currentTime > value + 4, before)
    await player.getByRole('button', { name: 'Zastavit', exact: true }).click()
    console.log(JSON.stringify({ theme, nativeZoom: '200%', devicePixelRatio: await page.evaluate(() => devicePixelRatio), viewport: await page.evaluate(() => [innerWidth, innerHeight]), keyboardSeek: 'ok', stop: 'ok' }))
  } finally {
    await browser?.close()
    server.kill('SIGTERM')
    await stopped
    rmSync(directory, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
