'use strict';

const fs = require('node:fs');
const { chromium } = require(process.argv[2]);

async function run() {
  const origin = process.argv[3];
  const base = process.argv[4];
  const fixture = JSON.parse(fs.readFileSync(process.argv[5], 'utf8')).synthetic;
  const screenshot = process.argv[6];
  const parsed = new URL(origin);
  if (parsed.hostname !== '127.0.0.1' || parsed.protocol !== 'http:') throw Error('Only the local stand is allowed');
  if (Object.keys(fixture).sort().join(',') !== 'deviceMemory,hardwareConcurrency,webgl.renderer,webgl.vendor') throw Error('Invalid test fixture fields');
  for (const field of ['hardwareConcurrency', 'deviceMemory']) {
    if (!Number.isInteger(fixture[field]) || fixture[field] < 1 || fixture[field] > 256) throw Error('Invalid synthetic number');
  }
  for (const field of ['webgl.vendor', 'webgl.renderer']) {
    if (typeof fixture[field] !== 'string' || fixture[field].length > 200) throw Error('Invalid synthetic text');
  }
  const browser = await chromium.launch({ channel: 'chrome', headless: false, timeout: 180000 });
  try {
    const context = await browser.newContext({ viewport: null });
    await context.addInitScript(({ origin, base, fixture }) => {
      if (location.origin !== origin || location.pathname !== base + 'index.html') return;
      Object.defineProperty(window, '__LOCAL_STAND_FIXTURE__', { value: Object.freeze(fixture), configurable: false, writable: false });
    }, { origin, base, fixture });
    const page = await context.newPage();
    const requested = [];
    page.on('request', request => requested.push(request.url()));
    await page.goto(origin + base + 'index.html?mode=playwright', { waitUntil: 'load', timeout: 30000 });
    await page.waitForFunction(() => window.__STAND_REPORT__, undefined, { timeout: 20000 });
    await page.waitForFunction(() => !document.querySelector('#measure').disabled, undefined, { timeout: 10000 });
    const report = await page.evaluate(() => window.__STAND_REPORT__);
    if (report.errors.length) throw Error(JSON.stringify(report.errors));
    if (report.native.hardwareConcurrency !== await page.evaluate(() => navigator.hardwareConcurrency)) throw Error('Native CPU value changed');
    if (report.native.webdriver !== true) throw Error('Stock automation property unexpectedly changed');
    if (report.view.hardwareConcurrency !== fixture.hardwareConcurrency || report.sources['webgl.vendor'] !== 'fixture') throw Error('Fixture not consumed');
    if (requested.some(url => new URL(url).origin !== origin)) throw Error('Page requested an external origin');
    await page.keyboard.press('Tab');
    const focus = await page.evaluate(() => document.activeElement.id);
    if (focus !== 'measure') throw Error('Keyboard focus did not reach the measurement button');
    await page.route('**/collect/playwright', route => route.abort());
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.querySelector('#status').className === 'error' && !document.querySelector('#measure').disabled);
    await page.unroute('**/collect/playwright');
    await page.getByRole('button', { name: 'Повторить измерение' }).click();
    await page.waitForFunction(() => !document.querySelector('#measure').disabled && !document.querySelector('#status').className);
    await page.setViewportSize({ width: 390, height: 844 });
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw Error('Narrow layout overflow');
    if (screenshot) await page.screenshot({ path: screenshot, fullPage: true });
    await page.reload();
    await page.waitForFunction(() => window.__STAND_REPORT__, undefined, { timeout: 20000 });
    if (!await page.evaluate(() => window.__LOCAL_STAND_FIXTURE__)) throw Error('Fixture lost after reload');
    await page.goto('about:blank');
    if (await page.evaluate(() => '__LOCAL_STAND_FIXTURE__' in window)) throw Error('Fixture leaked outside stand');
    console.log(JSON.stringify({ tests: 'PASS', stock_webdriver: report.native.webdriver, local_requests: requested.length,
      external_page_requests: 0, fixture_scoped: true, reload: true, narrow: true, keyboard_focus: focus,
      failed_save_and_retry: true, browser: browser.version() }));
  } finally { await browser.close(); }
}

run().catch(error => { console.error(error.stack); process.exitCode = 1; });
