// Task-first redesign journey. Driven by tests/test_redesign_e2e.py against disposable files.
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');

const evidence = { checks: [], started: new Date().toISOString() };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 500) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}
async function deliberateClick(locator, counter) {
  await locator.click();
  counter.count += 1;
}
async function waitConnected(page) {
  await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 20000 });
}
async function chooseDownloads(page, kind, counter) {
  const route = kind === 'organize' ? 'organize' : 'groups';
  await deliberateClick(page.locator(`.mq-task-main[data-act="ux:local:go:${route}"]`), counter);
  const quick = page.locator(`[data-act="ux:local:quick:${kind}:Downloads"]`).first();
  await quick.waitFor({ state: 'visible', timeout: 15000 });
  check('task page offers the suggested Downloads chip', await quick.count() === 1, kind);
  await deliberateClick(quick, counter);
}
async function waitForSummary(page, selector) {
  await page.locator(selector).waitFor({ state: 'visible', timeout: 180000 });
}
async function confirm(page, counter) {
  const button = page.locator('#cl-confirm-ok');
  await button.waitFor({ state: 'visible', timeout: 15000 });
  await deliberateClick(button, counter);
  await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 180000 });
}
async function goHome(page) {
  await page.locator('[data-nav="home"]').first().click();
  await page.locator('.mq-task-main[data-act="ux:local:go:organize"]').waitFor({ state: 'visible' });
}
async function matchMaquette(browser, page) {
  const reference = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
  try {
    await reference.goto(pathToFileURL(process.env.CLUSTRIVA_MAQUETTE).href);
    await reference.locator('#side [data-arg="tidy"]').click();
    await page.locator('#side [data-nav="organize"]').click();
    for (const width of [1440, 1024, 480]) {
      await Promise.all([reference, page].map(tab => tab.setViewportSize({ width, height: 900 })));
      for (const [first, second] of [['.side', '.mq-side'], ['.page-head', '.mq-page-head'], ['.card', '.cl-scan-panel']]) {
        const [mock, live] = await Promise.all([reference.locator(first).first().boundingBox(), page.locator(second).first().boundingBox()]);
        check(`${second} matches maquette geometry at ${width} px`, mock && live &&
          // The narrow menu now wraps over several lines (grouped, with more tools than the mock-up), so its height, and the vertical offset of what follows it, may differ.
          (width !== 480 ? ['x', 'y', 'width', 'height'] : first === '.side' ? ['x', 'y', 'width'] : ['x', 'width', 'height']).every(key => Math.abs(mock[key] - live[key]) <= 1), JSON.stringify({ mock, live }));
      }
    }
  } finally {
    await reference.close();
    await page.setViewportSize({ width: 1280, height: 900 });
    await goHome(page);
  }
}
async function undoFromSuccess(page) {
  const success = page.locator('.cl-success').first();
  const undo = success.locator('[data-act*="ux:local:restore:"]');
  await undo.waitFor({ state: 'visible', timeout: 20000 });
  await undo.click();
  await page.locator('#cl-confirm-ok').click();
  await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 180000 });
  await page.waitForFunction(() => /files? restored/i.test(document.querySelector('.cl-success')?.innerText || ''), null, { timeout: 180000 });
}
function regularFiles(folder) {
  return fs.readdirSync(folder, { withFileTypes: true }).filter(entry => entry.isFile()).map(entry => entry.name);
}

async function run() {
  const browser = await pw.chromium.launch({
    executablePath: process.env.CLUSTRIVA_CHROME,
    headless: true,
    args: ['--no-sandbox'],
  });
  const downloads = process.env.CLUSTRIVA_DOWNLOADS;
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce' });
    const pageErrors = [];
    page.on('pageerror', error => pageErrors.push(String(error)));
    page.on('dialog', async dialog => {
      pageErrors.push(`native ${dialog.type()}: ${dialog.message()}`);
      await dialog.dismiss();
    });
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await waitConnected(page);
    // The design reference only exists in the development repository.
    if (process.env.CLUSTRIVA_MAQUETTE && fs.existsSync(process.env.CLUSTRIVA_MAQUETTE)) await matchMaquette(browser, page);
    await page.locator('[data-nav="organize"]').first().click();
    const picker = page.locator('[data-cl-folder-drop="organize"]');
    await picker.evaluate(zone => {
      const data = new DataTransfer();
      data.items.add(new File(['test drop'], 'path-hidden-by-browser.txt'));
      zone.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: data }));
    });
    const dropDialog = page.locator('#cl-folder-dialog');
    await dropDialog.waitFor({ state: 'visible' });
    await dropDialog.getByRole('button', { name: 'Cancel', exact: true }).click();
    check('browser drop opens the chooser without starting a scan',
      await page.evaluate(() => !window.ClustrivaLocal.getStatus().organizationJob));
    await goHome(page);

    // Home Start -> suggested Downloads -> apply -> confirm: four deliberate clicks.
    const organizerClicks = { count: 0 };
    await chooseDownloads(page, 'organize', organizerClicks);
    await waitForSummary(page, '#organizer-summary');
    const organizer = page.locator('#organizer-summary');
    const organizerText = await organizer.innerText();
    check('1,000 ready files are summarized instead of rendered as a file list', /Ready to organize 1[,.]?000 files/i.test(organizerText), organizerText.slice(0, 500));
    check('the ambiguous exception is explicitly left in place', /1 file.*stay where (it is|they are)/i.test(organizerText), organizerText.slice(0, 500));
    check('large summary renders bounded category cards', await organizer.locator('.cl-summary-grid article').count() < 20);
    check('summary shows the real From and To cards', /From/.test(organizerText) && /To/.test(organizerText), organizerText.slice(0, 500));
    const planDetails = page.locator('details[data-ui-details="plan-details"]');
    check('per-file details remain collapsed by default', await planDetails.count() === 1 && (await planDetails.getAttribute('open')) === null);
    check('per-file details have a stable action hook', await page.locator('[data-act="ux:local:toggle-details:plan-details"]').count() === 1);
    check('routine saving remains directly available', await page.locator('[data-act="ux:local:rule:save"]', { hasText: 'Save as a routine' }).count() === 1);
    await deliberateClick(organizer.locator(`[data-act="ux:local:apply"]`), organizerClicks);
    await confirm(page, organizerClicks);
    await page.waitForFunction(() => /1[,.]?000 files moved/i.test(document.querySelector('.cl-success')?.innerText || ''), null, { timeout: 180000 });
    check('organizer Home flow takes exactly four clicks', organizerClicks.count === 4, organizerClicks.count);
    check('exception remains untouched after apply', fs.existsSync(path.join(downloads, 'ambiguous.ts')));
    check('ready files moved beneath the suggested Organized destination', fs.existsSync(path.join(path.dirname(downloads), 'Organized', 'Downloads', 'Documents', 'document-0000.pdf')));

    await undoFromSuccess(page);
    check('Undo restores all organizer-ready files', regularFiles(downloads).length === 1001, regularFiles(downloads).length);
    check('Undo leaves the exception untouched', fs.readFileSync(path.join(downloads, 'ambiguous.ts'), 'utf8') === 'must stay in Downloads');

    await goHome(page);
    const duplicateClicks = { count: 0 };
    await chooseDownloads(page, 'dupes', duplicateClicks);
    await waitForSummary(page, `[data-act="ux:local:quarantine"]`);
    const boxes = page.locator('input[data-cl-digest]');
    check('both exact duplicate groups are displayed', await boxes.count() === 2, await boxes.count());
    check('all safe exact groups are selected by default', await boxes.evaluateAll(items => items.every(item => item.checked)));
    await deliberateClick(page.locator(`[data-act="ux:local:quarantine"]`), duplicateClicks);
    await confirm(page, duplicateClicks);
    await page.waitForFunction(() => /2 extra copies moved/i.test(document.querySelector('.cl-success')?.innerText || ''), null, { timeout: 180000 });
    check('duplicate Home flow takes exactly four clicks', duplicateClicks.count === 4, duplicateClicks.count);
    await undoFromSuccess(page);
    check('duplicate Undo restores both groups', ['keep-alpha.pdf', 'copy-alpha.pdf', 'keep-beta.pdf', 'copy-beta.pdf'].every(name => fs.existsSync(path.join(downloads, name))));

    // Repeat without counting toward the four-click primary flow: excluding one initially selected
    // group must leave both of its members alone while the other group is quarantined.
    await goHome(page);
    await page.locator('.mq-task-foot [data-act="ux:local:quick:dupes:Downloads"]').click();
    await waitForSummary(page, `[data-act="ux:local:quarantine"]`);
    const cards = page.locator('.cl-dup-row[data-tier="exact"]');
    const excluded = cards.filter({ hasText: 'alpha' });
    check('alpha duplicate group can be identified for exclusion', await excluded.count() === 1, await cards.allInnerTexts());
    await excluded.locator('input[data-cl-digest]').click();
    check('one group can be excluded from the default selection', !(await excluded.locator('input[data-cl-digest]').isChecked()));
    await page.locator(`[data-act="ux:local:quarantine"]`).click();
    await page.locator('#cl-confirm-ok').click();
    await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 180000 });
    await page.waitForFunction(() => /1 extra cop(y|ies) moved/i.test(document.querySelector('.cl-success')?.innerText || ''), null, { timeout: 180000 });
    check('excluded group remains completely untouched', fs.existsSync(path.join(downloads, 'keep-alpha.pdf')) && fs.existsSync(path.join(downloads, 'copy-alpha.pdf')));
    check('included group moves exactly one copy', ['keep-beta.pdf', 'copy-beta.pdf'].filter(name => fs.existsSync(path.join(downloads, name))).length === 1);

    await undoFromSuccess(page);
    await goHome(page);
    await page.locator('.mq-task-foot [data-act="ux:local:quick:dupes:Downloads"]').click();
    await waitForSummary(page, '[data-act="ux:local:quarantine"]');
    await page.locator('[data-act="ux:local:dupes:clear"]').click();
    await cards.filter({ hasText: 'beta' }).locator('input[data-cl-digest]').click();
    await page.route('**/api/jobs', route => route.abort());
    await page.locator('[data-act="ux:local:quarantine"]').click();
    await confirm(page, { count: 0 });
    const result = page.locator('.cl-success[role=status]').filter({ hasText: 'Open Recent activity to refresh the result.' });
    await result.waitFor({ timeout: 20000 });
    check('a failed history refresh leaves the committed result visible', /1 extra copy moved/.test(await result.innerText()));
    check('an explicitly moved group no longer offers to move the same copy',
      await page.locator('[data-act="ux:local:quarantine"]').isDisabled());
    await page.unroute('**/api/jobs');

    await goHome(page);
    const interrupted = process.env.CLUSTRIVA_INTERRUPTED_JOB;
    const resume = page.locator(`[data-act="ux:local:resume-scan:${interrupted}"]`);
    await resume.click({ timeout: 10000 });
    await waitForSummary(page, '#organizer-summary');
    check('Home resumes a scan older than the activity limit in one click',
      await page.evaluate(id => window.ClustrivaLocal.getStatus().organizationJob?.id === id, interrupted));
    check('resuming prepares a preview without changing the original file',
      fs.existsSync(path.join(path.dirname(downloads), 'Documents', 'resume-me.pdf')));

    await page.setViewportSize({ width: 480, height: 720 });
    await goHome(page);
    const nav = page.locator('#nav [data-nav]');
    const navLabels = await nav.locator('.nav-caption').evaluateAll(items => items.map(item => ({
      text: item.textContent.trim(),
      visible: Boolean(item.offsetWidth || item.offsetHeight || item.getClientRects().length),
    })));
    check('narrow navigation keeps every label visible', navLabels.length > 0 && navLabels.every(item => item.text && item.visible), JSON.stringify(navLabels));
    check('narrow layout has no horizontal page overflow', await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1));
    await page.locator('[data-nav="settings"]').click();
    check('settings navigation uses the new label', /Settings/.test(await page.locator('[data-nav="settings"]').first().innerText()));
    check('settings screen uses Organizing defaults', /Organizing defaults/.test(await page.locator('body').innerText()));
    check('application action is named Quit', /Quit/.test(await page.locator('body').innerText()));
    const language = page.locator('[data-select="language"]');
    const trigger = language.getByRole('combobox');
    const options = language.getByRole('listbox');
    await trigger.press('Enter');
    await options.waitFor({ state: 'visible' });
    const [triggerBox, optionsBox] = await Promise.all([trigger.boundingBox(), options.boundingBox()]);
    check('custom language popover aligns with its selector at 480 px',
      Math.abs(triggerBox.x - optionsBox.x) <= 1 && Math.abs(triggerBox.width - optionsBox.width) <= 1);
    await page.keyboard.press('Escape');
    check('Escape closes the popover and returns keyboard focus to its selector',
      await trigger.getAttribute('aria-expanded') === 'false' && await trigger.evaluate(el => el === document.activeElement));
    await trigger.press('ArrowDown');
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Enter');
    check('keyboard selection changes the language and retains focus on its selector',
      await page.locator('html').getAttribute('lang') === 'fr' && await trigger.evaluate(el => el === document.activeElement));
    check('journey produced no page errors or native dialogs', pageErrors.length === 0, pageErrors.join(' | '));
  } finally {
    await browser.close();
  }
}

run().then(() => {
  evidence.ok = true;
}).catch(error => {
  evidence.ok = false;
  evidence.error = String((error && error.message) || error);
}).finally(() => {
  evidence.finished = new Date().toISOString();
  fs.writeFileSync(process.env.CLUSTRIVA_EVIDENCE, JSON.stringify(evidence, null, 2));
  process.exit(evidence.ok ? 0 : 1);
});
