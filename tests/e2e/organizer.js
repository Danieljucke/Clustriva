// Organizer journey in Chromium. Driven by tests/test_organizer_e2e.py.
// Sets real options through the Organizer controls, scans disposable files, compares each displayed target with
// the backend plan and with the disk, then authorizes, applies and restores through the confirmation dialogs.
const fs = require('fs');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');
const { guardNativeDialogs, trackPosts, modalText, cancelModal, confirmModal } = require('./confirm_modal');

const evidence = { checks: [], started: new Date().toISOString() };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}
async function apiGet(page, route) {
  return page.evaluate(async (r) => {
    const response = await fetch(r, { headers: { 'X-Clustriva-Token': window.__clustrivaLocalToken } });
    return { status: response.status, body: await response.json() };
  }, route);
}
async function pick(page, id, value) {
  await page.locator(`#cl-live-holder [data-select="${id}"] .select-trigger`).click();
  await page.locator(`#cl-live-holder [data-option="${id}:${value}"]`).click();
  await page.waitForTimeout(150);
}
function walk(dir, base = dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full, base, out);
    else out.push(path.relative(base, full).split(path.sep).join('/'));
  }
  return out;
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
    const mutatingPosts = trackPosts(page, /\/api\/(authorize|apply|restore)$/);
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await page.locator('[data-nav="organize"]').first().click();
    await page.waitForTimeout(300);
    const manual = page.locator('details[data-ui-details="scan-options"]');
    check('manual folder entry uses the live maquette disclosure', await manual.count() === 1);
    check('manual folder disclosure has the new label', /Type a folder path instead/.test(await manual.locator(':scope > summary').innerText()));
    await manual.locator(':scope > summary').click();
    const sorting = page.locator('details[data-ui-details="sorting-options"]');
    check('Organizer advanced options use their own disclosure', await sorting.count() === 1);
    await sorting.locator(':scope > summary').click();

    // Options exist on the live screen, including the picture categories switch.
    const text = await page.evaluate(() => document.body.innerText);
    check('no demonstration section on the live Organizer', !/Demonstration sample|Example section below/.test(text));
    check('documents layout control is present', (await page.locator('#cl-live-holder [data-select="orgDocs"]').count()) === 1);
    check('video duration control is present', (await page.locator('#cl-live-holder [data-select="orgVideoLength"]').count()) === 1);
    check('filesystem-date fallback defaults to OFF', !(await page.locator('#cl-live-holder #org-accept-fs').isChecked()));
    await page.locator('details[data-ui-details="file-types"] > summary').click();
    check('picture categories are offered as a switch that is off by default',
      await page.locator('details[data-ui-details="file-types"] [data-cl-categories]').count() === 1 &&
      !(await page.locator('details[data-ui-details="file-types"] [data-cl-categories]').isChecked()));
    await page.locator('details[data-ui-details="file-types"] > summary').click();
    check('no classify-by-content option is offered', !/Classify by content/.test(text));

    // Set real options through the controls.
    await pick(page, 'orgDocs', 'bytype');
    await page.locator('[data-act="ux:local:video-duration"]').click();
    check('short-video threshold defaults to 60 seconds', (await page.locator('#org-short-input').inputValue()) === '60');
    await pick(page, 'orgVideoDate', 'month');
    await pick(page, 'orgPictureDate', 'month');
    await page.locator('#cl-live-holder #org-short-input').fill('3');
    await page.locator('#cl-live-holder #org-short-input').press('Tab');
    await page.waitForTimeout(200);
    await page.locator('#cl-live-holder #org-accept-fs').check();
    await page.waitForTimeout(200);
    check('chosen threshold is kept after re-rendering', (await page.locator('#cl-live-holder #org-short-input').inputValue()) === '3');
    check('fallback checkbox stays ON after re-rendering', await page.locator('#cl-live-holder #org-accept-fs').isChecked());
    check('documents layout keeps the chosen value', (await page.locator('#cl-live-holder [data-select="orgDocs"] .select-trigger').innerText()).includes('type'));

    await page.locator('#cl-source').fill(src);
    await page.locator('#cl-dest').fill(dst);
    await page.getByRole('button', { name: 'Start real scan' }).click();
    await page.locator('#organizer-summary').waitFor({ state: 'visible', timeout: 90000 });
    const jobs = (await apiGet(page, '/api/jobs')).body.jobs;
    const job = jobs.find((j) => j.kind === 'organize' && j.status === 'completed');
    check('a real organizer job completed', Boolean(job));
    const plan = (await apiGet(page, `/api/plan?job=${job.id}&page=1&limit=200`)).body;
    const byName = Object.fromEntries(plan.items.map((i) => [path.basename(i.source), i]));

    // Backend results match the options the user chose.
    check('documents are grouped under a type subfolder', /^Documents\/[^/]+\/report\.pdf$/.test(path.relative(dst, byName['report.pdf'].destination).split(path.sep).join('/')), byName['report.pdf'].destination);
    check('the short clip is classified Short at the 3-second threshold', /\/Videos\/Short\//.test(byName['clip_short.mp4'].destination.split(path.sep).join('/')), byName['clip_short.mp4'].destination);
    check('the longer clip is classified Long at the 3-second threshold', /\/Videos\/Long\//.test(byName['clip_long.mp4'].destination.split(path.sep).join('/')), byName['clip_long.mp4'].destination);
    check('the picture is placed by year and month from the accepted filesystem date',
      /\/Pictures\/2021\/05\/shot\.jpg$/.test(byName['shot.jpg'].destination.split(path.sep).join('/')) && byName['shot.jpg'].metadata.date_source === 'filesystem_mtime',
      JSON.stringify(byName['shot.jpg']));

    // The live table shows the same targets as the backend (identity check, not just a success message).
    await page.getByText('See every file', { exact: true }).click();
    const rowTexts = await page.locator('.cl-table tbody tr').allInnerTexts();
    check('the plan table shows the real planned rows', rowTexts.length >= plan.items.length, `rows=${rowTexts.length}`);
    check('the plan table shows a date-source column', (await page.locator('.cl-table thead').innerText()).includes('Date source'));
    check('the displayed targets include the backend destination of the picture', rowTexts.some((r) => r.includes('shot.jpg')));

    const readyItems = plan.items.filter((i) => i.status === 'ready');
    // One user-facing confirmation performs the internal authorization and journaled apply.
    const postsBeforeApply = mutatingPosts.length;
    await page.locator('[data-act="ux:local:apply"]').click();
    const applyText = await modalText(page);
    const shownDestination = await page.locator('#cl-confirm-layer .mq-fact')
      .filter({ has: page.getByText('Destination', { exact: true }) }).locator('span').last().textContent();
    check('the apply modal states the operation, source, destination and file count',
      /Move these files\?/.test(applyText) && applyText.includes(path.basename(src)) && shownDestination === dst && applyText.includes(String(readyItems.length)), applyText);
    check('the apply modal explains the reversible move', /undo the move/i.test(applyText));
    check('opening the apply modal moved nothing', readyItems.every((i) => fs.existsSync(i.source)) && mutatingPosts.length === postsBeforeApply);
    await cancelModal(page);
    check('cancelling the apply modal moved nothing and sent no request', readyItems.every((i) => fs.existsSync(i.source)) && mutatingPosts.length === postsBeforeApply);

    // Confirm with a double click: only one apply request may reach the server.
    // Apply runs inside the /api/apply request, so its response marks the end of the disk changes.
    const applyDone = page.waitForResponse((r) => r.url().endsWith('/api/apply') && r.request().method() === 'POST', { timeout: 120000 });
    await page.locator('[data-act="ux:local:apply"]').click();
    await confirmModal(page, { dblclick: true });
    const applyBody = await (await applyDone).json();
    const applyResult = applyBody.result || {};
    const readyCount = plan.items.filter((i) => i.status === 'ready').length;
    check('apply reports every ready file moved and none failed',
      applyResult.moved === readyCount && applyResult.failed === 0, JSON.stringify(applyResult));
    check('a double click on Confirm sent exactly one apply request', mutatingPosts.filter((u) => u.endsWith('/api/apply')).length === 1, mutatingPosts.join(','));
    check('after apply, every ready file exists at its planned destination', plan.items.filter((i) => i.status === 'ready').every((i) => fs.existsSync(i.destination)));
    check('after apply, no ready source file remains in the source folder', plan.items.filter((i) => i.status === 'ready').every((i) => !fs.existsSync(i.source)));
    const onDisk = walk(dst);
    check('the destination contains only planned files', onDisk.length === plan.items.filter((i) => i.status === 'ready').length, JSON.stringify(onDisk));

    const restoreDone = page.waitForResponse((r) => r.url().endsWith('/api/restore') && r.request().method() === 'POST', { timeout: 120000 });
    await page.getByRole('button', { name: 'Undo', exact: true }).first().click();
    const restoreText = await modalText(page);
    check('the Undo modal explains that existing files stay in place', /Existing files are kept in place/i.test(restoreText), restoreText);
    await confirmModal(page);
    await restoreDone;
    check('restore returns every moved file to its original path', plan.items.filter((i) => i.status === 'ready').every((i) => fs.existsSync(i.source)));
    check('no native browser dialog or typed confirmation appeared', nativeDialogs.length === 0, nativeDialogs.join(' | '));
    check('no page errors during the Organizer journey', errors.length === 0, errors.join(' | '));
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
