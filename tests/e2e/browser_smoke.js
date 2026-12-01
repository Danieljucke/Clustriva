// Real-browser checks for Clustriva. Driven by tests/test_e2e_browser.py.
// Environment:
//   CLUSTRIVA_URL       live origin of a running local server (http://127.0.0.1:PORT/)
//   CLUSTRIVA_HTML      path to index.html for offline (no token) mode
//   CLUSTRIVA_CHROME    chrome.exe path
//   CLUSTRIVA_PW        path to playwright-core module directory
//   CLUSTRIVA_SRC/CLUSTRIVA_DST  disposable fixture folders (absolute)
//   CLUSTRIVA_EVIDENCE  JSON output path
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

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

async function liveSuite(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
  await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
  check('live engine connected', true);

  const bodyText = await page.locator('body').innerText();
  check('no sample statistic 125,480 on live dashboard', !bodyText.includes('125,480'), '');
  check('no "Example section below" on live screens', !bodyText.includes('Example section below'));
  check('overview carries no demonstration-dataset label when live', !bodyText.includes('Demo dataset') && !bodyText.includes('Nothing real is modified in this prototype'));
  check('connected home is task-first and not a sample dashboard',
    bodyText.includes('What would you like to do?') && bodyText.includes('Tidy a folder') && bodyText.includes('Find duplicate files') && !bodyText.includes('Sample dataset'));

  // Real Organizer journey on disposable folders.
  const src = process.env.CLUSTRIVA_SRC;
  const dst = process.env.CLUSTRIVA_DST;
  await nav(page, 'organize');
  check('organizer shows no demonstration section', !(await page.locator('.cl-example-label').count()));
  await page.locator('details[data-ui-details="scan-options"] > summary').click();
  await page.locator('#cl-source').fill(src);
  await page.locator('#cl-dest').fill(dst);
  await page.getByRole('button', { name: 'Start real scan' }).click();
  await page.locator('#organizer-summary').waitFor({ state: 'visible', timeout: 60000 });
  check('real organizer scan completes', true);
  const plan = await page.locator('#organizer-summary').innerText();
  check('summary reports the real ready count', /Ready to organize [\d,]+ files/.test(plan), plan);
  await page.screenshot({ path: path.join(process.env.CLUSTRIVA_OUT || '.', 'organize_live.png'), fullPage: false });

  // A single user confirmation performs the internal authorization and apply.
  await page.locator('[data-act="ux:local:apply"]').click();
  await confirmModal(page);
  await page.waitForTimeout(1500);
  const moved = fs.existsSync(src) ? fs.readdirSync(path.join(dst)).length > 0 : false;
  check('apply moved at least one file into the destination', moved);
  check('source file is no longer at its original place after apply',
    !fs.existsSync(path.join(src, 'alpha.txt')));

  // Restore the applied move through the recovery-safe backend.
  await page.getByRole('button', { name: 'Undo', exact: true }).first().click();
  await confirmModal(page);
  await page.waitForTimeout(1500);
  check('restore brings the file back to its original folder', fs.existsSync(path.join(src, 'alpha.txt')));

  // Exact duplicates: scan, select one group, quarantine after the typed confirmation, then restore.
  const dup = process.env.CLUSTRIVA_DUP;
  await nav(page, 'groups');
  await page.locator('details[data-ui-details="scan-options"] > summary').click();
  await page.locator('#cl-source').fill(dup);
  await page.getByRole('button', { name: 'Scan exact duplicates' }).click();
  await page.locator('[data-act="ux:local:quarantine"]').waitFor({ state: 'visible', timeout: 60000 });
  const dupSummary = await page.locator('.cl-results').first().innerText();
  check('duplicate scan reports one duplicate group', /1 group · 2 files/.test(dupSummary), dupSummary);
  check('the safe duplicate group is selected by default', await page.locator('input[data-cl-digest]').first().isChecked());
  await page.locator('[data-act="ux:local:quarantine"]').click();
  await confirmModal(page);
  await page.waitForTimeout(1500);
  const remainingCopies = fs.readdirSync(dup).length;
  check('quarantine leaves exactly one copy in place', remainingCopies === 1, String(remainingCopies));
  check('duplicate notice reports the moved extra copy', /1 extra cop(y|ies) moved/.test(await page.locator('.cl-success[role=status]').innerText().catch(() => '')));
  await page.getByRole('button', { name: 'Undo', exact: true }).first().click();
  await confirmModal(page);
  await page.waitForTimeout(1500);
  check('restoring quarantine returns both copies', fs.readdirSync(dup).length === 2, String(fs.readdirSync(dup).length));

  check('no page errors in live mode', errors.length === 0, errors.join(' | '));
  await page.close();
}


async function recoverySuite(browser) {
  const jobId = process.env.CLUSTRIVA_RECOVERY_JOB;
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const nativeDialogs = [];
  guardNativeDialogs(page, nativeDialogs);
  await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
  await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
  await nav(page, 'jobs');
  const loadBtn = page.getByRole('button', { name: 'Check what happened' });
  await loadBtn.waitFor({ timeout: 15000 });
  await loadBtn.click();
  await page.waitForSelector('.cl-recovery');
  await page.locator('[data-ui-details="recovery-report"] > summary').click();
  const text = await page.locator('.cl-recovery').innerText();
  check('recovery panel labels totals as unverified', /unverified/.test(text), text.slice(0, 160));
  const advanced = page.locator('[data-ui-details="recovery-report"]');
  for (const label of ['Verify file locations', 'Retry safe moves', 'Mark older operations reviewed']) {
    check(`advanced recovery retains "${label}"`, await advanced.getByRole('button', { name: label, exact: true }).isVisible());
  }
  await advanced.locator(':scope > summary').click();
  const finish = page.getByRole('button', { name: 'Finish verified moves', exact: true });
  check('the verified next action is offered with advanced recovery closed', await finish.isVisible());
  const recoveryPosts = trackPosts(page, /\/api\/recovery\/run$/);
  await finish.click();
  const description = await modalText(page);
  check('confirmation explains when the original is removed', /removing the original only after verifying/i.test(description), description);
  await cancelModal(page);
  check('cancel leaves the recovery action unapplied', recoveryPosts.length === 0, recoveryPosts.length);
  await finish.click();
  await confirmModal(page);
  await page.locator('.cl-recovery .cl-success[role=status]')
    .filter({ hasText: 'No unresolved rows remain.' }).waitFor({ timeout: 60000 });
  check('the recommended action runs once', recoveryPosts.length === 1, recoveryPosts.length);
  const status = await page.evaluate(async (jid) => {
    const r = await fetch('/api/jobs/' + encodeURIComponent(jid), { headers: { 'X-Clustriva-Token': window.__clustrivaLocalToken } });
    return (await r.json()).job.status;
  }, jobId);
  evidence.recoveryJobStatusAfterActions = status;
  check('the verified interrupted move is recorded as applied', status === 'applied', status);
  check('no native dialog or typed confirmation in the recovery flow', nativeDialogs.length === 0, nativeDialogs.join(' | '));
  check('no page errors in recovery flow', errors.length === 0, errors.join(' | '));
  await page.screenshot({ path: path.join(process.env.CLUSTRIVA_OUT || '.', 'recovery_panel.png') });
  await page.close();
}

async function responsiveSuite(browser) {
  const views = ['home', 'organize', 'groups', 'jobs', 'settings'];
  const widths = [375, 390, 768, 1024, 1440];
  const overflow = [];
  for (const theme of ['dark', 'light']) {
    for (const width of widths) {
      const page = await browser.newPage({ viewport: { width, height: 844 }, colorScheme: theme });
      await page.addInitScript((t) => localStorage.setItem('clustriva-theme', t), theme);
      await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
      await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
      for (const view of views) {
        await nav(page, view);
        const r = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
        if (r.sw > r.cw + 1) overflow.push({ theme, width, view, scrollWidth: r.sw, clientWidth: r.cw });
        const themeOk = await page.evaluate((t) => document.documentElement.getAttribute('data-theme') === t, theme);
        if (!themeOk) overflow.push({ theme, width, view, note: 'theme not applied' });
        if ((view === 'organize' || view === 'jobs' || view === 'home') && (width === 375 || width === 1440)) {
          await page.screenshot({ path: path.join(process.env.CLUSTRIVA_OUT || '.', `${view}_${width}_${theme}.png`) });
        }
      }
      await page.close();
    }
  }
  evidence.overflow = overflow;
  check('no horizontal page overflow at 375/390/768/1024/1440 in both themes', overflow.length === 0, JSON.stringify(overflow).slice(0, 280));
}

async function offlineSuite(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto(pathToFileURL(process.env.CLUSTRIVA_HTML).href, { waitUntil: 'load' });
  await page.waitForTimeout(400);
  const before = await page.locator('.ux-job').allInnerTexts();
  await nav(page, 'jobs');
  const jobsBefore = await page.locator('.ux-job').allInnerTexts();
  await page.waitForTimeout(4000);
  const jobsAfter = await page.locator('.ux-job').allInnerTexts();
  check('offline sample jobs do not advance over time', JSON.stringify(jobsBefore) === JSON.stringify(jobsAfter),
    'before=' + jobsBefore.join('|').slice(0, 120));
  check('offline job list is labelled as sample', (await page.locator('body').innerText()).includes('Sample dataset') ||
    (await page.locator('body').innerText()).includes('Actions are simulated'));

  // Probe the real click delegation: demonstration mutations must be refused and must not change state.
  const probe = async (act) => {
    await page.evaluate((a) => {
      const b = document.createElement('button');
      b.id = 'probe'; b.setAttribute('data-act', a); b.textContent = 'probe';
      document.body.appendChild(b); b.click(); b.remove();
    }, act);
    await page.waitForTimeout(150);
  };
  const rulesBefore = await page.evaluate(() => JSON.stringify(window.ClustrivaDemo.getSnapshot().rules));
  await probe('ux:run-rules');
  await probe('ux:draft-save');
  await probe('ux:rule-revoke:exact-audio');
  const rulesAfter = await page.evaluate(() => JSON.stringify(window.ClustrivaDemo.getSnapshot().rules));
  check('demonstration rule mutations do not change rule state', rulesBefore === rulesAfter);
  const jobsStateBefore = await page.evaluate(() => JSON.stringify(window.ClustrivaDemo.getSnapshot().jobs));
  await probe('ux:job-pause:photo-scan');
  await probe('ux:job-cancel:music-fp');
  const jobsStateAfter = await page.evaluate(() => JSON.stringify(window.ClustrivaDemo.getSnapshot().jobs));
  check('demonstration job controls do not change job state', jobsStateBefore === jobsStateAfter);
  const toastText = await page.locator('#toast').innerText().catch(() => '');
  const modalText = await page.locator('#ux-dialog-layer, #modal-layer').allInnerTexts().catch(() => ['']);
  check('demonstration mutation shows an honest notice',
    /Demonstration only/.test(toastText + modalText.join(' ')), toastText);
  await page.keyboard.press('Escape').catch(() => {});

  await nav(page, 'groups');
  await page.getByRole('button', { name: /Start demo scan|Start real scan/ }).first().click({ force: true }).catch(() => {});
  await page.waitForTimeout(800);
  const pct = await page.locator('#scan-percentage').count();
  check('demo scan shows no progress bar', pct === 0);
  check('no page errors in offline mode', errors.length === 0, errors.join(' | '));
  await page.close();
}

(async () => {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, headless: true, args: ['--no-sandbox'] });
  try {
    const recoveryOnly = Boolean(process.env.CLUSTRIVA_RECOVERY_JOB);
    if (recoveryOnly) {
      await recoverySuite(browser);
    } else {
      if (process.env.CLUSTRIVA_URL) await liveSuite(browser);
      if (process.env.CLUSTRIVA_URL) await responsiveSuite(browser);
      await offlineSuite(browser);
    }
    evidence.ok = true;
  } catch (err) {
    evidence.ok = false;
    evidence.error = String(err && err.message || err);
  } finally {
    evidence.finished = new Date().toISOString();
    fs.writeFileSync(process.env.CLUSTRIVA_EVIDENCE, JSON.stringify(evidence, null, 2), 'utf8');
    await browser.close();
  }
  process.exit(evidence.ok ? 0 : 1);
})();
