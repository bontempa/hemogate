// CHROMIUM=/path/to/chrome node tests/ui.cjs PAGE.html [ESCAPED.html EMPTY.html]
// PAGE.html: hemogate dashboard gate.test:443 127.0.0.1:9122
// Optional renderer fixtures (see constants below) cover raw input and the non-TLS branch.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const {chromium} = require('playwright-core');

const specialAuthority = `edge<&>"'例</code><img src=/unexpected>`;
const specialDestination = `127.0.0.1:9122<&>"'😀</bdi><iframe src=/unexpected></iframe>${'a'.repeat(512)}`;
const scenarios = [
  ['/', 'gate.test:443', '127.0.0.1:9122', 'HTTPS'],
  ['/escaped', specialAuthority, specialDestination, 'HTTP'],
  ['/empty', 'Not specified', 'Not specified', 'HTTPS'],
];
const widths = [320, 390, 559, 560, 561, 799, 800, 801, 1000, 1440];

async function geometry(page, width) {
  await page.setViewportSize({width, height: 780});
  const rects = await page.evaluate(() => {
    const rect = selector => document.querySelector(selector).getBoundingClientRect().toJSON();
    return {page: document.documentElement.scrollWidth, brand: rect('.hc-brand'), theme: rect('#theme'),
      incoming: rect('.gate-endpoint:first-child'), arrow: rect('.gate-arrow'), upstream: rect('.gate-endpoint:last-child')};
  });
  assert.ok(rects.page <= width, `${width}: page overflow`);
  assert.ok(rects.brand.right <= rects.theme.left, `${width}: header overlap`);
  assert.ok(rects.theme.width >= 42 && rects.theme.height >= 42, 'theme touch target');
  const a = width <= 560 ? 'bottom' : 'right', b = width <= 560 ? 'top' : 'left';
  assert.ok(rects.incoming[a] <= rects.arrow[b] && rects.arrow[a] <= rects.upstream[b], `${width}: route overlap`);
}

async function verify() {
  const files = process.argv.slice(2);
  assert.ok(files.length === 1 || files.length === 3, 'usage: node tests/ui.cjs PAGE.html [ESCAPED.html EMPTY.html]');
  const fixtures = new Map(files.map((file, i) => [scenarios[i][0], fs.readFileSync(file)]));
  const server = http.createServer((req, res) => {
    const fixture = fixtures.get(req.url);
    if (req.method !== 'GET' || !fixture) return res.writeHead(404).end();
    res.writeHead(200, {'content-type': 'text/html; charset=utf-8'}).end(fixture);
  });
  await new Promise(done => server.listen(0, '127.0.0.1', done));
  let browser;
  try {
    const origin = `http://127.0.0.1:${server.address().port}`;
    browser = await chromium.launch({executablePath: process.env.CHROMIUM});
    const context = await browser.newContext({colorScheme: 'dark', reducedMotion: 'reduce'});
    const unexpected = [], errors = [];
    await context.route('**/*', route => {
      const request = route.request(), url = new URL(request.url());
      if (url.origin === origin && fixtures.has(url.pathname) && request.isNavigationRequest() && request.method() === 'GET') return route.continue();
      unexpected.push(request.url());
      return route.abort();
    });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    const field = id => page.locator(id).textContent();
    const theme = () => page.locator('html').getAttribute('data-theme');
    const themeControl = page.getByRole('button', {name: /^Theme:/});
    for (const [route, authority, destination, protocol] of scenarios.slice(0, files.length)) {
      await page.goto(origin + route);
      assert.equal(await page.getByRole('heading', {level: 1, name: 'Reverse proxy'}).count(), 1);
      assert.equal(await field('#authority'), authority);
      assert.equal(await field('#destination'), destination);
      assert.equal(await field('#protocol'), protocol);
      assert.equal(await page.locator('img, iframe, form, .hc-status, [role=status]').count(), 0);
      assert.equal(await page.locator('head > :is(style,script)').evaluateAll(nodes => nodes.map(n => n.tagName).join(',')), 'STYLE,SCRIPT,STYLE');
      assert.equal(await page.getByText('This page does not check the proxy or the upstream.').isVisible(), true);
      assert.equal(await themeControl.count(), 1);
      for (const width of widths) await geometry(page, width);
    }
    await page.setViewportSize({width: 390, height: 844});
    await page.goto(origin);
    assert.equal(await theme(), 'dark');
    await page.keyboard.press('Tab');
    assert.equal(await page.locator(':focus').textContent(), 'Skip to content');
    await page.keyboard.press('Enter');
    assert.equal(await page.locator(':focus').getAttribute('id'), 'main');
    await themeControl.focus();
    await page.keyboard.press('Enter');
    assert.match(await themeControl.getAttribute('aria-label'), /Theme: dark/);
    await page.keyboard.press('Space');
    assert.equal(await theme(), 'light');
    await page.reload();
    assert.equal(await theme(), 'light');
    for (const width of widths) await geometry(page, width);
    await themeControl.click();
    assert.equal(await theme(), 'dark');
    await page.emulateMedia({colorScheme: 'light'});
    await page.waitForFunction(() => document.documentElement.dataset.theme === 'light');
    assert.deepEqual(unexpected, [], 'unexpected network requests');
    assert.deepEqual(errors, [], 'browser errors');
    console.log(`UI: ${files.length} fixture(s), ${widths.length} widths, keyboard, theme persistence and no remote requests passed`);
    if (process.env.SHOTS) {
      for (const [mode, width] of [['dark', 1440], ['light', 390]]) {
        await page.emulateMedia({colorScheme: mode});
        await page.waitForFunction(mode => document.documentElement.dataset.theme === mode, mode);
        await page.setViewportSize({width, height: 780});
        await page.screenshot({path: `${process.env.SHOTS}/hemogate-${mode}-${width}.png`});
      }
    }
  } finally {
    await browser?.close();
    server.close();
  }
}

verify().catch(error => { console.error(error); process.exitCode = 1; });
