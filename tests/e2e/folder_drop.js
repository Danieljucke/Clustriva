'use strict';

const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLUSTRIVA_PW);

async function drop(page, name, names, target = '#view', failReader = false) {
  await page.locator(target).evaluate((zone, { name, names, failReader }) => {
    const entry = {
      name,
      isDirectory: true,
      createReader() {
        let pending = names.map(name => ({ name }));
        return { readEntries(callback, onError) {
          const batch = pending;
          pending = [];
          queueMicrotask(() => {
            if (failReader && batch.length === 0) onError(new Error('Incomplete mock directory'));
            else callback(batch);
          });
        }};
      },
    };
    const event = new DragEvent('drop', { bubbles: true, cancelable: true });
    Object.defineProperty(event, 'dataTransfer', { value: {
      types: ['Files'], items: [{ webkitGetAsEntry: () => entry }],
    }});
    zone.dispatchEvent(event);
  }, { name, names, failReader });
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, headless: true, args: ['--no-sandbox'] });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    const failures = [];
    page.on('pageerror', error => errors.push(error.message));
    const locateURL = '**/api/locate-folder';
    const waitLookup = () => page.waitForResponse(response => response.url().endsWith('/api/locate-folder'));
    async function check(label, run) {
      await page.goto(process.env.CLUSTRIVA_DROP_URL);
      await page.waitForSelector('[data-connected=true]');
      try { await run(); } catch (error) { failures.push(`${label}: ${error.message}`); }
    }
    await check('Desktop root', async () => {
      const lookup = waitLookup();
      await drop(page, 'Desktop', ['desktop-report.pdf']);
      const { folder } = await (await lookup).json();
      assert.match(folder || '', /[\\/]Desktop$/);
      await page.getByRole('dialog', { name: 'What should Clustriva do with this folder?' }).waitFor();
      await page.getByRole('button', { name: 'Tidy it', exact: true }).click();
      await page.locator('#organizer-summary').waitFor();
    });
    await check('Timed-out search after a possible match', async () => {
      await page.locator('[data-nav=groups]').click();
      const lookup = waitLookup();
      await drop(page, 'Budget', ['same.txt'], '[data-cl-folder-drop=dupes]');
      assert.equal((await (await lookup).json()).folder, null);
      await page.locator('#cl-folder-dialog').waitFor();
      assert.equal(await page.evaluate(() => window.ClustrivaLocal.getStatus().duplicateJob), null);
    });
    await check('Incomplete browser directory listing', async () => {
      await page.locator('[data-nav=organize]').click();
      await drop(page, 'Unique', ['report.pdf'], '[data-cl-folder-drop=organize]', true);
      await page.locator('#cl-folder-dialog').waitFor({ timeout: 5000 });
      assert.equal(await page.evaluate(() => window.ClustrivaLocal.getStatus().organizationJob), null);
    });
    await check('Delayed lookup after navigation', async () => {
      let release;
      let requestArrived;
      const held = new Promise(resolve => { release = resolve; });
      const arrived = new Promise(resolve => { requestArrived = resolve; });
      await page.route(locateURL, async route => {
        requestArrived();
        await held;
        await route.continue();
      });
      const lookup = waitLookup();
      try {
        await drop(page, 'Unique', ['report.pdf']);
        await arrived;
        await page.locator('[data-nav=organize]').click();
      } finally { release(); }
      await (await lookup).finished();
      await page.waitForFunction(() => performance.getEntriesByType('resource').some(entry => entry.name.endsWith('/api/locate-folder')));
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      assert.equal(await page.evaluate(() => window.ClustrivaLocal.getStatus().organizationJob), null);
      assert.equal(await page.locator('#ft-pick').count(), 0);
      await page.unroute(locateURL);
    });
    assert.deepEqual([...failures, ...errors], []);
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error.stack || error); process.exitCode = 1; });
