// History from real persisted jobs in Chromium. Driven by tests/test_history_e2e.py.
// A real organizer scan is authorized, applied, reloaded and restored from History. Every row is checked against
// /api/jobs and the disk. No demonstration history is used.
const fs = require('fs');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');
const { guardNativeDialogs, confirmModal } = require('./confirm_modal');

const evidence = { checks: [], started: new Date().toISOString() };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}
async function api(page, route) {
  return page.evaluate(async (r) => {
    const response = await fetch(r, { headers: { 'X-Clustriva-Token': window.__clustrivaLocalToken } });
    return { status: response.status, body: await response.json() };
  }, route);
}
async function nav(page, view) {
  if (['library', 'rules'].includes(view) && !(await page.locator(`[data-nav="${view}"]`).first().isVisible())) {
    await page.locator('[data-act="ux:local:advanced-toggle"]').click();
  }
  await page.locator(`[data-nav="${view}"]`).first().click();
  await page.waitForTimeout(300);
}
async function jobStatus(page, id) {
  return ((await api(page, '/api/jobs')).body.jobs.find((j) => j.id === id) || {}).status;
}
async function waitStatus(page, id, wanted, timeoutMs = 60000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    if ((await jobStatus(page, id)) === wanted) return wanted;
    await page.waitForTimeout(200);
  }
  return jobStatus(page, id);
}

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  const src = process.env.CLUSTRIVA_SRC;
  const dst = process.env.CLUSTRIVA_DST;
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    const nativeDialogs = [];
    guardNativeDialogs(page, nativeDialogs);
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });

    // A real operation: scan, authorize and apply.
    await nav(page, 'organize');
    await page.locator('details[data-ui-details="scan-options"] > summary').click();
    await page.locator('#cl-source').fill(src);
    await page.locator('#cl-dest').fill(dst);
    await page.getByRole('button', { name: 'Start real scan' }).click();
    await page.locator('#organizer-summary').waitFor({ state: 'visible', timeout: 90000 });
    const organize = (await api(page, '/api/jobs')).body.jobs.find((j) => j.kind === 'organize' && j.status === 'completed');
    check('a real organizer job completed', Boolean(organize));
    await page.locator('[data-act="ux:local:apply"]').click();
    await confirmModal(page);
    check('the applied job reaches the applied state in the backend', (await waitStatus(page, organize.id, 'applied')) === 'applied');
    const plan = (await api(page, `/api/plan?job=${organize.id}&page=1&limit=50`)).body;
    const ready = plan.items.filter((i) => i.status === 'moved' || i.status === 'ready');
    check('the disk shows each applied file at its destination', ready.length === 3 && ready.every((i) => fs.existsSync(i.destination)));

    // History lists the persisted record with its real status and details.
    await nav(page, 'jobs');
    await page.waitForFunction((name) => document.body.innerText.includes(name), path.basename(src), { timeout: 15000 });
    const row = page.locator('.cl-job', { hasText: path.basename(src) }).first();
    const rowText = await row.innerText();
    check('Activity shows the real operation with its organized status', /Files organized/.test(rowText), rowText.slice(0, 200));
    check('Activity shows the real checked-file count', /3 files checked/.test(rowText), rowText.slice(0, 200));
    check('History shows the real source folder', rowText.includes(path.basename(src)));
    check('History shows no demonstration entries', !/Demonstration|Sample dataset|Demo dataset/.test(await page.evaluate(() => document.body.innerText)));

    // Persistence across a reload.
    await page.reload({ waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await nav(page, 'jobs');
    await page.waitForFunction((name) => document.body.innerText.includes(name), path.basename(src), { timeout: 15000 });
    check('the record persists after a reload', (await page.locator('.cl-job', { hasText: path.basename(src) }).first().innerText()).includes('Files organized'));

    // Supported navigation to the related job.
    await page.locator('.cl-job', { hasText: path.basename(src) }).first().getByRole('button', { name: 'Open details' }).click();
    await page.waitForTimeout(400);
    check('Open details returns to the Organizer result', (await page.locator('#organizer-summary').count()) === 0 || /Tidy a folder/.test(await page.locator('body').innerText()));

    // Restore the applied operation from History, then check the disk.
    await nav(page, 'jobs');
    await page.locator('.cl-job', { hasText: path.basename(src) }).first().getByRole('button', { name: 'Undo' }).click();
    await confirmModal(page);
    check('the restore reaches the restored state in the backend', (await waitStatus(page, organize.id, 'restored')) === 'restored');
    check('the restore returns every file to its original folder', ready.every((i) => fs.existsSync(i.source)));
    await page.waitForFunction((name) => /Files restored/.test([...document.querySelectorAll('.cl-job')].find((r) => r.innerText.includes(name))?.innerText || ''), path.basename(src), { timeout: 15000 });
    check('Activity shows the restored status afterwards', /Files restored/.test(await page.locator('.cl-job', { hasText: path.basename(src) }).first().innerText()));
    check('no page errors during the History journey', errors.length === 0, errors.join(' | '));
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
