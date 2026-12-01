// Confirmation modal behaviour in Chromium (RC4). Driven by tests/test_confirm_modals_e2e.py.
// Uses a disposable duplicate folder and the real local server. Covers keyboard, cancel, backdrop, failures without
// automatic retry, double submission, four languages, both themes and the required widths.
const fs = require('fs');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');
const { guardNativeDialogs, trackPosts, waitForModal, modalText, confirmModal } = require('./confirm_modal');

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
  await page.waitForTimeout(250);
}
async function setLanguage(page, code) {
  await nav(page, 'settings');
  await page.locator('[data-select="language"] .select-trigger').click();
  await page.locator(`[data-option="language:${code}"]`).click();
  await page.waitForTimeout(300);
}

const TITLE = { en: 'Move extra copies?', fr: 'Déplacer les copies supplémentaires ?', es: '¿Mover las copias adicionales?', zh: '要移动多余副本吗？' };
const CANCEL = { en: 'Cancel', fr: 'Annuler', es: 'Cancelar', zh: '取消' };
const CONFIRM = { en: 'Move extra copies', fr: 'Déplacer les copies supplémentaires', es: 'Mover las copias adicionales', zh: '移动多余副本' };
const CONFLICT = { en: 'current state', fr: 'état actuel', es: 'estado actual', zh: '当前状态' };

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  const dup = process.env.CLUSTRIVA_DUP;
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    const nativeDialogs = [];
    guardNativeDialogs(page, nativeDialogs);
    const posts = trackPosts(page, /\/api\/quarantine$/);
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await nav(page, 'groups');
    await page.locator('details[data-ui-details="scan-options"] > summary').click();
    await page.locator('#cl-source').fill(dup);
    await page.getByRole('button', { name: 'Scan exact duplicates' }).click();
    await page.locator('[data-act="ux:local:quarantine"]').waitFor({ state: 'visible', timeout: 60000 });
      check('safe exact groups are selected by default', await page.locator('input[data-cl-digest]').first().isChecked());
    const quarantineButton = () => page.locator('[data-act="ux:local:quarantine"]');

    // 1. Content, focus and keyboard.
    await quarantineButton().click();
    const text = await modalText(page);
    check('the modal names the operation and explains the reversible holding folder', /Move extra copies\?/.test(text) && /holding folder/.test(text), text);
    check('the modal shows how many groups are selected and the scanned folder name', /Groups selected\s*1/.test(text.replace(/\n/g, ' ')) && text.includes(path.basename(dup)), text);
    check('the modal has an explicit Cancel and an action-specific Confirm', (await page.locator('#cl-confirm-cancel').innerText()) === 'Cancel' && (await page.locator('#cl-confirm-ok').innerText()) === 'Move extra copies');
    check('the modal is an accessible alert dialog with a title and description',
      await page.evaluate(() => { const d = document.querySelector('#cl-confirm-layer [role=alertdialog]'); return Boolean(d && d.getAttribute('aria-modal') === 'true' && document.getElementById(d.getAttribute('aria-labelledby')) && document.getElementById(d.getAttribute('aria-describedby'))); }));
    check('focus starts on the safe choice (Cancel)', await page.evaluate(() => document.activeElement && document.activeElement.id === 'cl-confirm-cancel'));
    await page.keyboard.press('Tab');
    check('Tab moves focus to Confirm inside the modal', await page.evaluate(() => document.activeElement.id === 'cl-confirm-ok'));
    await page.keyboard.press('Tab');
    check('Tab wraps back to Cancel (focus is trapped)', await page.evaluate(() => document.activeElement.id === 'cl-confirm-cancel'));
    await page.keyboard.press('Shift+Tab');
    check('Shift+Tab wraps to Confirm', await page.evaluate(() => document.activeElement.id === 'cl-confirm-ok'));
    check('opening the modal sent nothing', posts.length === 0);
    await page.keyboard.press('Escape');
    await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 5000 });
    check('Escape closes the modal without a request and leaves both copies', posts.length === 0 && fs.readdirSync(dup).length === 2);
    await quarantineButton().click();
    await waitForModal(page);
    await page.mouse.click(4, 4);
    await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 5000 });
    check('clicking outside the dialog cancels, never confirms', posts.length === 0 && fs.readdirSync(dup).length === 2);

    // 2. A refused operation: confirmation closes, then the localized error appears on the page.
    await page.route('**/api/quarantine', (route) => route.fulfill({ status: 400, contentType: 'application/json', body: JSON.stringify({ error: 'refused for the test', code: 'conflict' }) }));
    await quarantineButton().click();
    await page.locator('#cl-confirm-ok').click();
    await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 15000 });
    const refusal = page.locator('#cl-live-holder .cl-error');
    await refusal.waitFor({ state: 'visible', timeout: 15000 });
    check('a refused operation shows the localized backend reason inline', (await refusal.innerText()).includes(CONFLICT.en), await refusal.innerText());
    await page.waitForTimeout(1500);
    check('a failed operation is never retried automatically', posts.length === 1, String(posts.length));
    check('nothing changed on disk after the failures', fs.readdirSync(dup).length === 2);

    // 3. Four languages: title, buttons and the backend failure message.
    for (const lang of ['fr', 'es', 'zh', 'en']) {
      await setLanguage(page, lang);
      await nav(page, 'groups');
      await quarantineButton().or(page.locator('[data-act="ux:local:quarantine"]')).first().click();
      const t = await modalText(page);
      check(`${lang}: the modal title is localized`, t.includes(TITLE[lang]), t);
      check(`${lang}: Cancel and Confirm are localized`, (await page.locator('#cl-confirm-cancel').innerText()) === CANCEL[lang] && (await page.locator('#cl-confirm-ok').innerText()) === CONFIRM[lang]);
      await page.locator('#cl-confirm-ok').click();
      await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 15000 });
      const failure = await page.locator('#cl-live-holder .cl-error').innerText();
      check(`${lang}: the refusal message is localized`, failure.includes(CONFLICT[lang]), failure);
    }
    await page.unroute('**/api/quarantine');

    // 4. Layout: both themes at the required widths. The dialog and both buttons must stay inside the viewport.
    const problems = [];
    for (const theme of ['dark', 'light']) {
      for (const width of [375, 390, 768, 1024, 1440]) {
        await page.setViewportSize({ width, height: 700 });
        await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme);
        await page.waitForTimeout(100);
        await page.locator('[data-act="ux:local:quarantine"]').first().click();
        await waitForModal(page);
        const m = await page.evaluate(() => {
          const r = (el) => { const b = el.getBoundingClientRect(); return { l: b.left, r: b.right, t: b.top, b: b.bottom }; };
          const d = r(document.querySelector('#cl-confirm-layer .cl-confirm-dialog'));
          return { d, ok: r(document.getElementById('cl-confirm-ok')), cancel: r(document.getElementById('cl-confirm-cancel')),
            sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, vw: innerWidth, vh: innerHeight };
        });
        const inside = (b) => b.l >= -0.5 && b.r <= m.vw + 0.5 && b.t >= -0.5 && b.b <= m.vh + 0.5;
        if (!inside(m.d) || !inside(m.ok) || !inside(m.cancel) || m.sw > m.cw + 1) problems.push({ theme, width, m });
        if (width === 375 || width === 1440) await page.screenshot({ path: path.join(process.env.CLUSTRIVA_OUT || '.', `confirm_modal_${width}_${theme}.png`) });
        await page.keyboard.press('Escape');
        await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 5000 });
      }
    }
    check('the modal fits in the viewport at 375, 390, 768, 1024 and 1440 px in both themes', problems.length === 0, JSON.stringify(problems).slice(0, 280));
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'));

    // 5. A real confirmation with a double click: exactly one request, files quarantined.
    const before = posts.length;
    await page.locator('[data-act="ux:local:quarantine"]').first().click();
    await confirmModal(page, { dblclick: true });
    for (let i = 0; i < 100 && fs.readdirSync(dup).length > 1; i += 1) await page.waitForTimeout(150);
    await page.waitForTimeout(500);
    check('a double click on Confirm sent exactly one quarantine request', posts.length === before + 1, `${before} -> ${posts.length}`);
    check('exactly one copy remains after the confirmed quarantine', fs.readdirSync(dup).length === 1, String(fs.readdirSync(dup).length));

    check('no native dialog or typed confirmation appeared', nativeDialogs.length === 0, nativeDialogs.join(' | '));
    check('no page errors', errors.length === 0, errors.join(' | '));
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
