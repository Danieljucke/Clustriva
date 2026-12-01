// Exit Clustriva in Settings. Driven by tests/test_exit_control_e2e.py.
// Phase 1: a real rule preview (held by the test-only delay seam) keeps a job active; exit is refused and the UI
// names that job and offers Jobs. Phase 2: the preview is cancelled through the API, the job finishes, and exit is
// accepted; the UI reports the session stopped. Only disposable folders and state are used.
const fs = require('fs');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');

const evidence = { checks: [], started: new Date().toISOString() };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}
async function nav(page, view) {
  if (['library', 'rules'].includes(view) && !(await page.locator(`[data-nav="${view}"]`).first().isVisible())) {
    await page.locator('[data-act="ux:local:advanced-toggle"]').click();
  }
  await page.locator(`[data-nav="${view}"]`).first().click();
  await page.waitForTimeout(200);
}
async function api(page, method, route, body) {
  return page.evaluate(async ({ method, route, body }) => {
    const options = { method, cache: 'no-store', headers: { 'X-Clustriva-Token': window.__clustrivaLocalToken } };
    if (body !== undefined) { options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body); }
    const response = await fetch(route, options);
    return { status: response.status, body: await response.json().catch(() => ({})) };
  }, { method, route, body });
}

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('dialog', (d) => d.accept());
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });

    // Hold a real preview job active (the test seam keeps it queued until it is cancelled).
    const started = await api(page, 'POST', '/api/rule/preview', { rule: process.env.CLUSTRIVA_RULE, wait: 0 });
    check('a rule preview job is active before the exit attempt', started.status === 200 && started.body.preview, JSON.stringify(started).slice(0, 200));
    const previewId = started.body.preview.id;

    await nav(page, 'settings');
    check('Quit control is present in Settings', (await page.getByRole('button', { name: 'Quit', exact: true }).count()) === 1);
    await page.getByRole('button', { name: 'Quit', exact: true }).click();
    await page.waitForFunction(() => /Exit is blocked/.test(document.body.innerText), null, { timeout: 15000 });
    const blocked = await page.locator('.cl-exit').innerText();
    check('blocked exit explains that running work is not interrupted', /does not interrupt running work/.test(blocked), blocked.slice(0, 200));
    check('blocked exit names the active job kind and status', /Organize files/.test(blocked) && /Waiting to start|Checking files/.test(blocked), blocked.slice(0, 200));
    check('blocked exit offers Open Jobs', (await page.getByRole('button', { name: 'Open Jobs' }).count()) === 1);
    const alive = await api(page, 'GET', '/api/status');
    check('the server keeps running after a refused exit', alive.status === 200);

    await page.getByRole('button', { name: 'Open Jobs' }).first().click();
    await page.waitForTimeout(300);
    check('Open Jobs navigates to Recent activity', /Recent activity/.test(await page.evaluate(() => document.body.innerText)));

    // Phase 2: cancel the preview, wait until no job is active, then exit.
    const cancelled = await api(page, 'POST', '/api/rule/preview/cancel', { preview: previewId });
    check('the preview cancel is accepted', cancelled.status === 200, JSON.stringify(cancelled).slice(0, 200));
    let active = true;
    for (let i = 0; i < 300 && active; i++) {
      const jobs = (await api(page, 'GET', '/api/jobs')).body.jobs;
      active = jobs.some((j) => ['queued', 'running', 'paused', 'applying', 'quarantining'].includes(j.status));
      if (active) await page.waitForTimeout(200);
    }
    check('no job is active once the preview is cancelled', !active);

    await nav(page, 'settings');
    await page.getByRole('button', { name: 'Quit', exact: true }).click();
    await page.waitForFunction(() => /Clustriva has stopped/.test(document.body.innerText), null, { timeout: 20000 });
    check('accepted exit tells the user the session stopped', true);
    check('no page errors during the exit flow', errors.length === 0, errors.join(' | '));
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
