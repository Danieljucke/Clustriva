// Jobs and Settings in Chromium. Driven by tests/test_jobs_settings_e2e.py.
// A real preview job is held queued by the test-only delay seam. Pause, resume and cancel are exercised through the
// Jobs screen and checked against /api/jobs. Settings must show real preferences and tool status only, and the
// preferences must survive a reload. Disposable state only.
const fs = require('fs');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');

const evidence = { checks: [], started: new Date().toISOString() };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}
async function api(page, method, route, body) {
  return page.evaluate(async ({ method, route, body }) => {
    const options = { method, cache: 'no-store', headers: { 'X-Clustriva-Token': window.__clustrivaLocalToken } };
    if (body !== undefined) { options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body); }
    const response = await fetch(route, options);
    return { status: response.status, body: await response.json().catch(() => ({})) };
  }, { method, route, body });
}
async function nav(page, view) {
  if (['library', 'rules'].includes(view) && !(await page.locator(`[data-nav="${view}"]`).first().isVisible())) {
    await page.locator('[data-act="ux:local:advanced-toggle"]').click();
  }
  await page.locator(`[data-nav="${view}"]`).first().click();
  await page.waitForTimeout(250);
}
async function jobStatus(page, id) {
  const jobs = (await api(page, 'GET', '/api/jobs')).body.jobs;
  return (jobs.find((j) => j.id === id) || {}).status;
}
async function waitStatus(page, id, wanted, timeoutMs = 15000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const status = await jobStatus(page, id);
    if (status === wanted) return status;
    await page.waitForTimeout(150);
  }
  return jobStatus(page, id);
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

    // Jobs: a real completed scan is listed with its real counts.
    const completed = (await api(page, 'GET', '/api/jobs')).body.jobs.find((j) => j.kind === 'organize' && j.status === 'completed');
    check('a completed organizer job exists in the backend', Boolean(completed));
    await nav(page, 'jobs');
    await page.locator('.cl-job-technical summary').first().click();
    const jobsText = await page.evaluate(() => document.body.innerText);
    check('Activity lists the real completed job with its real counts', jobsText.includes(completed.id) && /Scan complete/.test(jobsText) && /3 files checked/.test(jobsText), jobsText.slice(0, 500));
    check('Jobs shows no demonstration rows', !/Demonstration|Sample dataset|Demo dataset/.test(jobsText));

    // A held preview job is active; pause, resume and cancel go through the real backend.
    const started = await api(page, 'POST', '/api/rule/preview', { rule: process.env.CLUSTRIVA_RULE, wait: 0 });
    check('a rule preview job is started for the control test', started.status === 200, JSON.stringify(started.body).slice(0, 200));
    const previewJob = started.body.preview.job_id;
    await nav(page, 'jobs');
    const row = page.locator(`.cl-job[data-job-id="${previewJob}"]`);
    await row.waitFor({ state: 'visible', timeout: 15000 });
    check('the active job row offers Pause and Cancel', (await row.getByRole('button', { name: 'Pause' }).count()) === 1 && (await row.getByRole('button', { name: 'Cancel' }).count()) === 1);

    await row.getByRole('button', { name: 'Pause' }).click();
    check('Pause is accepted by the backend', (await waitStatus(page, previewJob, 'paused')) === 'paused');
    await page.waitForFunction((id) => /Paused/.test(document.querySelector(`.cl-job[data-job-id="${id}"]`)?.innerText || ''), previewJob, { timeout: 15000 });
    await page.locator(`.cl-job[data-job-id="${previewJob}"]`).getByRole('button', { name: 'Resume' }).click();
    check('Resume is accepted by the backend', (await waitStatus(page, previewJob, 'running')) === 'running');
    await page.locator(`.cl-job[data-job-id="${previewJob}"]`).getByRole('button', { name: 'Cancel' }).click();
    check('Cancel is accepted and the job settles as cancelled', (await waitStatus(page, previewJob, 'cancelled', 30000)) === 'cancelled');

    // Settings: real preferences and real tool status only.
    await nav(page, 'settings');
    const settingsText = await page.evaluate(() => document.body.innerText);
    check('Settings shows no demonstration controls or disclaimers',
      !/Set up|Not checked|visual prototype|Include subfolders|Quarantine instead of permanent deletion|Demonstration/.test(settingsText), settingsText.slice(0, 400));
    check('Settings shows organizing defaults', /Organizing defaults/.test(settingsText));
    await page.locator('[data-act="ux:local:video-duration"]').click();
    check('Settings shows the real short-video threshold (60 by default)', (await page.locator('#org-short-input').inputValue()) === '60');
    check('Settings states that nothing is permanently deleted', /Nothing is permanently deleted/.test(settingsText));

    // Preferences persist across a reload.
    await page.locator('#org-short-input').fill('45');
    await page.locator('#org-short-input').press('Tab');
    await page.waitForTimeout(300);
    await page.locator('#org-accept-fs').check();
    const dateHelp = page.locator('label:has(#org-accept-fs) small');
    check('the filesystem date help updates immediately', /use the filesystem modified date/.test(await dateHelp.innerText()));
    check('the checkbox retains keyboard focus', await page.locator('#org-accept-fs').evaluate(el => el === document.activeElement));
    await page.reload({ waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await nav(page, 'settings');
    check('the threshold survives a reload', (await page.locator('#org-short-input').inputValue()) === '45');
    check('the date fallback survives a reload', await page.locator('#org-accept-fs').isChecked());
    await page.locator('#org-short-input').fill('60');
    await page.locator('#org-short-input').press('Tab');
    await page.waitForTimeout(200);
    await page.locator('#org-accept-fs').uncheck();
    await page.waitForTimeout(200);
    check('no page errors during the Jobs and Settings journey', errors.length === 0, errors.join(' | '));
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
