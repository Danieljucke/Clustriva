// Music live-scan pause, resume and cancel in Chromium.
// Driven by tests/test_music_control_e2e.py. The scan is paced by a test-only seam so Chromium can act on it while it runs.
// Every displayed state is compared with /api/jobs, and the source files must be unchanged after cancellation.
const fs = require('fs');
const crypto = require('crypto');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');

const evidence = { checks: [], started: new Date().toISOString() };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}
function digest(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}
async function api(page, route) {
  return page.evaluate(async (r) => {
    const response = await fetch(r, { headers: { 'X-Clustriva-Token': window.__clustrivaLocalToken } });
    return { status: response.status, body: await response.json() };
  }, route);
}
async function jobState(page, id) {
  const jobs = (await api(page, '/api/jobs')).body.jobs;
  return (jobs.find((j) => j.id === id) || {}).status;
}
async function waitState(page, id, wanted, timeoutMs = 60000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const status = await jobState(page, id);
    if (status === wanted) return status;
    await page.waitForTimeout(150);
  }
  return jobState(page, id);
}
async function jobLine(page) {
  return page.locator('.cl-live-progress').innerText().catch(() => '');
}

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  const src = process.env.CLUSTRIVA_SRC;
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('dialog', (d) => d.accept());
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await page.locator('[data-nav="music"]').first().click();
    await page.waitForTimeout(250);
    const pathOptions = page.locator('#cl-live-holder [data-ui-details="scan-options"]');
    check('manual folder entry uses the maquette path disclosure', (await pathOptions.locator('summary').innerText()) === 'Type a folder path instead');
    await pathOptions.locator('summary').click();

    const before = Object.fromEntries(fs.readdirSync(src).map((n) => [n, digest(path.join(src, n))]));
    await page.locator('#cl-source').fill(src);
    await page.getByRole('button', { name: 'Scan acoustic duplicates' }).first().click();
    await page.waitForFunction(() => /checking files|waiting to start/i.test(document.querySelector('.cl-live-progress')?.textContent || ''), null, { timeout: 30000 });
    const job = (await api(page, '/api/jobs')).body.jobs.find((j) => j.kind === 'audio');
    check('a live audio job is running', Boolean(job));

    const line = await jobLine(page);
    check('the running job offers Pause and Cancel', (await page.getByRole('button', { name: 'Pause' }).count()) >= 1 && (await page.getByRole('button', { name: 'Cancel' }).count()) >= 1, line);
    check('the running job does not offer Resume', (await page.getByRole('button', { name: 'Resume' }).count()) === 0);

    await page.getByRole('button', { name: 'Pause' }).first().click();
    check('the backend reports the scan as paused', (await waitState(page, job.id, 'paused', 30000)) === 'paused');
    await page.waitForFunction(() => /paused/i.test(document.querySelector('.cl-live-progress')?.textContent || ''), null, { timeout: 15000 });
    check('the UI reports the paused state from the backend', /paused/i.test(await jobLine(page)), await jobLine(page));
    check('a paused job offers Resume and Cancel, not Pause', (await page.getByRole('button', { name: 'Resume' }).count()) >= 1 && (await page.getByRole('button', { name: 'Pause' }).count()) === 0);

    await page.getByRole('button', { name: 'Resume' }).first().click();
    check('the backend reports the scan as running again', (await waitState(page, job.id, 'running', 30000)) === 'running');

    await page.getByRole('button', { name: 'Cancel' }).first().click();
    check('the backend reports the scan as cancelled', (await waitState(page, job.id, 'cancelled', 60000)) === 'cancelled');
    await page.waitForFunction(() => /cancelled/i.test(document.querySelector('#cl-live-holder')?.textContent || ''), null, { timeout: 15000 });
    check('the UI reports the cancelled state', /cancelled/i.test(await page.locator('#cl-live-holder').innerText()), await page.locator('#cl-live-holder').innerText());
    check('a cancelled job offers no Pause, Resume or Cancel', (await page.getByRole('button', { name: /^(Pause|Resume|Cancel)$/ }).count()) === 0);

    const after = Object.fromEntries(fs.readdirSync(src).map((n) => [n, digest(path.join(src, n))]));
    check('cancellation leaves every source file present', JSON.stringify(Object.keys(after).sort()) === JSON.stringify(Object.keys(before).sort()));
    check('cancellation leaves every source file byte-identical', Object.keys(before).every((n) => after[n] === before[n]));
    check('no page errors during pause, resume and cancel', errors.length === 0, errors.join(' | '));
  } finally {
    await browser.close();
  }
  return evidence;
}

run().then((result) => {
  fs.writeFileSync(process.env.CLUSTRIVA_EVIDENCE, JSON.stringify(result, null, 2));
  process.exit(0);
}).catch((error) => {
  evidence.error = String((error && error.message) || error);
  fs.writeFileSync(process.env.CLUSTRIVA_EVIDENCE, JSON.stringify(evidence, null, 2));
  console.error(evidence.error);
  process.exit(1);
});
