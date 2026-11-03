#!/usr/bin/env node
// The server and its data belong solely to the disposable Flatpak probe.
const { chromium } = require('playwright')

async function main() {
  let raw = ''
  for await (const part of process.stdin) raw += part
  const input = JSON.parse(raw)
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(input.origin) || !input.chromium.startsWith('/') || typeof input.gpuName !== 'string' || !Number.isSafeInteger(input.gpuIndex)) throw new Error('Invalid test configuration')
  const browser = await chromium.launch({ headless: true, executablePath: input.chromium, args: ['--no-sandbox'] })
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    await page.goto(input.origin)
    const hardware = page.locator('.hardware')
    await hardware.getByRole('heading', { name: 'Stav počítače' }).waitFor({ timeout: 30000 })
    await hardware.getByText(`GPU ${input.gpuIndex} · ${input.gpuName}`, { exact: true }).waitFor({ timeout: 30000 })
    await hardware.getByText('GPU měření z hudebního dohledu:', { exact: false }).waitFor({ timeout: 30000 })
    await hardware.getByText('Zdroj měření, síť a čidla').click()
    await hardware.getByText('samostatný hudební dohled · nvidia-smi', { exact: false }).waitFor({ timeout: 30000 })
    console.log(JSON.stringify({ gpu_name_and_source_visible: true, gpu_sample_time_visible: true }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
