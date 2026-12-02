// Rule-preview lifecycle in Chromium. Driven by tests/test_rule_preview_e2e.py.
// Every scenario uses the real local server and disposable folders.
const fs = require('fs');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');
const { guardNativeDialogs, trackPosts, modalText, cancelModal, confirmModal } = require('./confirm_modal');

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
  await page.waitForTimeout(150);
}

async function apiGet(page, route) {
  return page.evaluate(async (r) => {
    const response = await fetch(r, { headers: { 'X-Clustriva-Token': window.__clustrivaLocalToken } });
    return { status: response.status, body: await response.json() };
  }, route);
}

async function apiPost(page, route, body) {
  return page.evaluate(async ({ r, b }) => {
    const response = await fetch(r, {
      method: 'POST',
      headers: { 'X-Clustriva-Token': window.__clustrivaLocalToken, 'Content-Type': 'application/json' },
      body: JSON.stringify(b),
    });
    return { status: response.status, body: await response.json() };
  }, { r: route, b: body });
}

async function panelText(page) {
  return page.locator('.cl-preview').innerText().catch(() => '');
}

async function openFileList(page) {
  const list = page.locator('details[data-ui-details="rule-preview-files"]');
  if ((await list.getAttribute('open')) === null) {
    await list.locator('summary').click();
  }
}

async function waitForPanel(page, pattern, timeout = 30000) {
  await page.waitForFunction((src) => new RegExp(src).test(document.querySelector('.cl-preview')?.innerText || ''),
    pattern.source, { timeout });
}

async function lifecycle(browser) {
  const ruleId = process.env.CLUSTRIVA_RULE;
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const nativeDialogs = [];
  guardNativeDialogs(page, nativeDialogs);
  await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
  await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
  await nav(page, 'rules');
  const schedulePanel = page.locator(`[data-ui-details="schedule-${ruleId}"]`);
  await schedulePanel.locator('summary').click();
  const scheduleMotion = () => schedulePanel.locator(':scope > .mq-stack-8')
    .evaluate(node => getComputedStyle(node).animationName);
  check('the schedule disclosure uses the short entrance transition', (await scheduleMotion()) === 'cl-routine-appear');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  check('the schedule disclosure respects reduced motion', (await scheduleMotion()) === 'none');
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await schedulePanel.getByRole('button', { name: 'Open scheduled preview' }).click();
  await waitForPanel(page, /Ready for review/);
  check('an overdue schedule prepares a review without moving any files',
    fs.readdirSync(process.env.CLUSTRIVA_DST).length === 0);
  await page.getByRole('button', { name: 'Close preview' }).click();
  const scheduleTime = schedulePanel.locator('input[data-schedule-time]');
  await scheduleTime.fill('18:30');
  const repeat = schedulePanel.getByRole('combobox', { name: 'Repeat on' });
  await repeat.click();
  const menu = schedulePanel.getByRole('listbox');
  const [triggerBounds, menuBounds] = await Promise.all([repeat.boundingBox(), menu.boundingBox()]);
  check('schedule popover aligns with and follows the selector width',
    Math.abs(triggerBounds.x - menuBounds.x) <= 1 && Math.abs(triggerBounds.width - menuBounds.width) <= 1);
  await schedulePanel.getByRole('option', { name: 'Friday' }).click();
  check('choosing a weekday preserves the draft time', (await scheduleTime.inputValue()) === '18:30');
  const [saved] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/schedules/save') && response.request().method() === 'POST'),
    schedulePanel.getByRole('button', { name: 'Save schedule' }).click(),
  ]);
  check('the weekly schedule save succeeds', saved.ok());
  await schedulePanel.getByRole('button', { name: 'Pause schedule' }).waitFor();
  const scheduleList = await apiGet(page, '/api/schedules');
  const schedule = scheduleList.body.schedules.find(item => item.rule_id === ruleId);
  check('weekly schedule stores the chosen day and time',
    schedule?.cadence.type === 'weekly' && schedule.cadence.weekday === 4 && schedule.cadence.at === '18:30');
  await schedulePanel.getByRole('button', { name: 'Pause schedule' }).click();
  await schedulePanel.getByRole('button', { name: 'Enable schedule' }).waitFor();
  const paused = (await apiGet(page, '/api/schedules')).body.schedules.find(item => item.id === schedule.id);
  check('pausing preserves the newly saved weekly cadence',
    !paused?.enabled && paused?.cadence.weekday === 4 && paused?.cadence.at === '18:30');
  await schedulePanel.getByRole('button', { name: 'Remove schedule' }).click();
  await schedulePanel.getByRole('button', { name: 'Remove schedule' }).waitFor({ state: 'detached' });

  // 1. Building state with a real cancel control, and no automatic run.
  // Previews create scan jobs too, so executions are counted by their applying or applied state.
  const organizeCount = async () => (await apiGet(page, '/api/jobs')).body.jobs.filter((j) => j.status === 'applying' || j.status === 'applied').length;
  const jobsBefore = await organizeCount();
  await page.locator(`[data-act="ux:local:rulepreview:${ruleId}"]`).click();
  await waitForPanel(page, /Building preview/);
  check('building state shows a progress message', /Building preview/.test(await panelText(page)));
  check('building state offers cancel', await page.getByRole('button', { name: 'Cancel preview' }).count() === 1);
  check('building state has no run control', await page.getByRole('button', { name: 'Run reviewed plan' }).count() === 0);

  // 2. Navigate away and back while building: the workflow survives.
  await nav(page, 'home');
  await nav(page, 'rules');
  check('preview panel survives navigation while building', /Building preview|Ready for review/.test(await panelText(page)));

  // 3. Cancel while building.
  await waitForPanel(page, /Building preview/);
  await page.getByRole('button', { name: 'Cancel preview' }).click();
  await waitForPanel(page, /Cancelled/, 20000);
  check('cancel settles the preview as cancelled', /Cancelled/.test(await panelText(page)));
  check('cancelled preview cannot be run', await page.getByRole('button', { name: 'Run reviewed plan' }).count() === 0);
  check('cancel did not start any job', (await organizeCount()) === jobsBefore);

  // 4. Successful preview: summary, risks, paginated operations, exact confirmation.
  await page.getByRole('button', { name: 'Close preview' }).click().catch(() => {});
  await page.locator(`[data-act="ux:local:rulepreview:${ruleId}"]`).click();
  await waitForPanel(page, /Ready for review/, 60000);
  const text = await panelText(page);
  check('plan summary reports 40 operations', /40/.test(text), text.slice(0, 200));
  const expected = `RUN ${ruleId} 40`; // backend contract: the app still sends it; direct API checks below reuse it
  check('the review shows no typed confirmation field or phrase', (await page.locator('#cl-run-confirm').count()) === 0 && !text.includes(expected), text.slice(0, 200));
  await openFileList(page);
  check('operations are paginated: first page shows exactly 25 of 40 rows',
    (await page.locator('.cl-plan-table tbody tr').count()) === 25);
  check('no job was started by preview completion', (await organizeCount()) === jobsBefore);
  const runButton = page.getByRole('button', { name: 'Run reviewed plan' });
  check('run is available for a reviewed, open preview without typing anything', await runButton.isEnabled());
  const runPosts = trackPosts(page, /\/api\/rule\/run$/);
  await runButton.click();
  const runModal = await modalText(page);
  check('the run modal names the rule, the operation count and the consequences',
    runModal.includes(ruleId) && /40/.test(runModal) && /Run authorized rule\?/.test(runModal) && /changes files on your disk/i.test(runModal), runModal);
  check('opening the run modal started nothing', runPosts.length === 0 && (await organizeCount()) === jobsBefore);
  await cancelModal(page);
  check('cancelling the run modal started nothing', runPosts.length === 0 && (await organizeCount()) === jobsBefore);
  await page.screenshot({ path: path.join(process.env.CLUSTRIVA_OUT || '.', 'rule_preview_open.png') });

  // Responsive and theme check of the open preview at the required widths (no horizontal overflow).
  const overflow = [];
  for (const theme of ['dark', 'light']) {
    for (const width of [375, 390, 768, 1024, 1440]) {
      await page.setViewportSize({ width, height: 844 });
      await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme);
      await page.waitForTimeout(120);
      const r = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
      if (r.sw > r.cw + 1) overflow.push({ theme, width, scrollWidth: r.sw, clientWidth: r.cw });
      if (width === 375 || width === 1440) {
        await page.screenshot({ path: path.join(process.env.CLUSTRIVA_OUT || '.', `rule_preview_${width}_${theme}.png`) });
      }
    }
  }
  check('open preview has no horizontal overflow at 375 to 1440 px in both themes', overflow.length === 0, JSON.stringify(overflow));
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'));
  await page.waitForTimeout(120);

  // 6b. An open preview whose expiry has passed is shown as expired and cannot be run.
  await page.getByRole('button', { name: 'Close preview' }).click().catch(() => {});
  await page.locator(`[data-act="ux:local:rulepreview:${ruleId}"]`).click();
  await waitForPanel(page, /Ready for review/, 60000);
  await page.route('**/api/rule/preview?*', async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.preview.expires = Math.floor(Date.now() / 1000) - 60;
    await route.fulfill({ response, json: body });
  });
  await openFileList(page);
  await page.locator('[data-act="ux:local:rulepreview:page:1"]').click();
  await waitForPanel(page, /Expired/, 20000);
  check('an expired open preview is shown as expired', /Expired/.test(await panelText(page)));
  check('an expired preview cannot be run', await page.getByRole('button', { name: 'Run reviewed plan' }).count() === 0
    || await page.getByRole('button', { name: 'Run reviewed plan' }).isDisabled());
  await page.unroute('**/api/rule/preview?*');
  await page.getByRole('button', { name: 'Close preview' }).click().catch(() => {});

  // Regenerate the 40-operation preview for execution (the expiry check above used a temporary response).
  await page.getByRole('button', { name: 'Close preview' }).click().catch(() => {});
  await page.locator(`[data-act="ux:local:rulepreview:${ruleId}"]`).click();
  await waitForPanel(page, /Ready for review/, 60000);
  check('regenerated preview is ready to run', await runButton.isEnabled());

  // 5. Execute once. Repeated clicks must not create a second job.
  await runButton.click();
  await confirmModal(page, { dblclick: true });
  await page.waitForTimeout(600);
  check('the run endpoint received exactly one request', runPosts.length === 1, String(runPosts.length));
  const jobsAfter = await organizeCount();
  check('a double click starts exactly one job', jobsAfter === jobsBefore + 1, `before ${jobsBefore}, after ${jobsAfter}`);
  const previewId = await page.evaluate(() => window.ClustrivaLocal.getStatus().previewId);
  check('UI exposes the consumed preview id for the API check', Boolean(previewId), String(previewId));
  const second = await apiPost(page, '/api/rule/run', { rule: ruleId, preview: previewId, confirmation: expected });
  check('a consumed preview cannot be executed again through the API', second.status === 400, JSON.stringify(second.body).slice(0, 160));
  await page.waitForFunction(() => {
    const job = window.ClustrivaLocal.getStatus().organizationJob;
    return job && ['applied', 'failed', 'needs_recovery', 'cancelled'].includes(job.status);
  }, null, { timeout: 120000 });
  const finalJob = await page.evaluate(() => window.ClustrivaLocal.getStatus().organizationJob);
  check('the UI follows the real execution job to its applied state', finalJob && finalJob.status === 'applied', finalJob && finalJob.status);

  // 6. Revocation during building invalidates the preview.
  await nav(page, 'rules');
  await page.locator(`[data-act="ux:local:rulepreview:${ruleId}"]`).click();
  await waitForPanel(page, /Building preview/);
  const revokePosts = trackPosts(page, /\/api\/rule\/revoke$/);
  await page.locator(`[data-act="ux:local:rule:revoke:${ruleId}"]`).click();
  const revokeModal = await modalText(page);
  check('the revoke modal names the rule and its consequence', revokeModal.includes(ruleId) && /Revoke rule\?/.test(revokeModal), revokeModal);
  await cancelModal(page);
  check('cancelling the revoke modal revoked nothing', revokePosts.length === 0);
  await page.locator(`[data-act="ux:local:rule:revoke:${ruleId}"]`).click();
  await confirmModal(page);
  await waitForPanel(page, /Invalidated/, 20000);
  check('revocation during building invalidates the preview', /Invalidated/.test(await panelText(page)));
  check('revoked rule cannot be run from the panel', await page.getByRole('button', { name: 'Run reviewed plan' }).count() === 0);

  // 7. Backend error: a source that vanished before its preview is reported accurately.
  await page.getByRole('button', { name: 'Close preview' }).click().catch(() => {});
  await page.evaluate(() => window.ClustrivaLocal.getStatus());
  const brokenResponse = await apiPost(page, '/api/rule/preview', { rule: process.env.CLUSTRIVA_BROKEN_RULE, wait: 0 });
  check('preview of a vanished source is refused with a message by the API',
    brokenResponse.status === 400 && typeof brokenResponse.body.error === 'string' && brokenResponse.body.error.length > 0, JSON.stringify(brokenResponse.body).slice(0, 200));
  check('no page errors during the lifecycle', errors.length === 0, errors.join(' | '));
  await page.close();
}

(async () => {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, headless: true, args: ['--no-sandbox'] });
  try {
    await lifecycle(browser);
    evidence.ok = true;
  } catch (err) {
    evidence.ok = false;
    evidence.error = String((err && err.message) || err);
  } finally {
    evidence.finished = new Date().toISOString();
    fs.writeFileSync(process.env.CLUSTRIVA_EVIDENCE, JSON.stringify(evidence, null, 2), 'utf8');
    await browser.close();
  }
  process.exit(evidence.ok ? 0 : 1);
})();
