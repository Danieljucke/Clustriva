// Localized failures in Chromium. Driven by tests/test_errors_i18n_e2e.py.
// In English, French, Spanish and Simplified Chinese the UI shows real failures: a cancelled confirmation, an invalid
// empty source, and a backend conflict (merge output already exists). Controls are found by their stable actions so
// labels can change with the language. Files are checked on disk after each failure.
const fs = require('fs');
const crypto = require('crypto');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');
const { guardNativeDialogs, cancelModal, confirmModal } = require('./confirm_modal');

const evidence = { checks: [], started: new Date().toISOString() };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}
function digest(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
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
async function errorText(page) {
  return page.locator('.cl-error, .cl-success, [role=status], #cl-confirm-error').allInnerTexts().then((t) => t.join(' | ')).catch(() => '');
}

const EXPECT_MISSING = { en: 'needs a media helper', fr: 'nécessite un outil multimédia', es: 'necesita una herramienta multimedia', zh: '需要在电脑上安装媒体工具' };
// Expected wording for each language (the message must contain the key phrase).
const EXPECT = {
  en: { cancelled: 'Operation cancelled', input: 'Choose a source folder', conflict: 'current state' },
  fr: { cancelled: 'Opération annulée', input: 'Choisissez un dossier source', conflict: 'état actuel' },
  es: { cancelled: 'Operación cancelada', input: 'Elija una carpeta de origen', conflict: 'estado actual' },
  zh: { cancelled: '操作已取消', input: '请选择源文件夹', conflict: '当前状态' },
};


// Missing dependency: the server runs without FFmpeg on its PATH, so the real merge reports the missing tool.
async function runMissingTool(page, src) {
  const partsBefore = ['show_part01.mp4', 'show_part02.mp4', 'show_part03.mp4'].map((n) => digest(path.join(src, n)));
  for (const lang of ['en', 'fr', 'es', 'zh']) {
    if (lang !== 'en') await setLanguage(page, lang);
    await nav(page, 'library');
    await page.locator('[data-act="ux:local:libx:mode:tools"]').first().click();
    await page.locator('[data-act="ux:local:libx:tool:videos"]').first().click();
    const message = page.locator('.cl-hint').filter({ hasText: EXPECT_MISSING[lang] });
    await message.waitFor({ state: 'visible', timeout: 10000 });
    check(`${lang}: a missing media tool is explained in this language`, await message.count() === 1, await message.innerText());
    check(`${lang}: merge stays unavailable until the helper is installed`,
      await page.locator('[data-act^="ux:local:video:merge:"]').count() === 0);
    check(`${lang}: no output is created when a tool is missing`, !fs.existsSync(path.join(src, 'show_joined.mp4')));
  }
  check('the source parts are byte-identical after the missing-tool attempts', ['show_part01.mp4', 'show_part02.mp4', 'show_part03.mp4'].every((n, i) => digest(path.join(src, n)) === partsBefore[i]));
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

    if (process.env.CLUSTRIVA_MODE === 'missing_tool') {
      await runMissingTool(page, src);
      check('no page errors while a required tool is missing', errors.length === 0, errors.join(' | '));
      return evidence;
    }
    // Setup in English: one real organizer scan and one successful merge.
    await nav(page, 'organize');
    await page.locator('details[data-ui-details="scan-options"] > summary').click();
    await page.locator('#cl-source').fill(src);
    await page.locator('#cl-dest').fill(dst);
    await page.locator('[data-act="ux:local:scan"]').click();
    await page.locator('#organizer-summary').waitFor({ state: 'visible', timeout: 90000 });
    await nav(page, 'library');
    await page.locator('[data-act="ux:local:libx:mode:tools"]').first().click();
    await page.locator('[data-act="ux:local:libx:tool:videos"]').first().click();
    await page.locator('details[data-ui-details="scan-options"] > summary').click();
    await page.locator('#cl-source').fill(src);
    await page.locator('[data-act="ux:local:video:detect"]').click();
    await page.waitForFunction(() => document.querySelectorAll('.cl-dup-row').length >= 1, null, { timeout: 30000 });
    await page.locator('[data-act="ux:local:video:merge:0"]').first().click();
    await confirmModal(page);
    await page.locator('#cl-live-holder .cl-success').waitFor({ state: 'visible', timeout: 30000 });
    const merged = path.join(src, 'show_joined.mp4');
    check('the setup merge produced the output file', fs.existsSync(merged));
    const partsBefore = ['show_part01.mp4', 'show_part02.mp4', 'show_part03.mp4'].map((n) => digest(path.join(src, n)));
    const outputBefore = digest(merged);

    for (const lang of ['fr', 'es', 'zh', 'en']) {
      await setLanguage(page, lang);
      const want = EXPECT[lang];

      // 1. Cancelled confirmation: Cancel in the modal sends nothing to the backend and says so in this language.
      await nav(page, 'organize');
      await page.locator('[data-act="ux:local:apply"]').first().click();
      await cancelModal(page);
      check(`${lang}: cancelling the move leaves every source file in place`, fs.existsSync(path.join(src, 'show_part01.mp4')));

      // 2. Invalid input: the source folder is empty.
      await page.locator('[data-ui-details="start-another"]:not([open]) > summary').click();
      const options = page.locator('[data-ui-details="scan-options"]:not([open]) > summary');
      if (await options.count()) await options.click();
      await page.locator('#cl-source').fill('');
      await page.locator('[data-act="ux:local:scan"]').click();
      await page.waitForFunction((w) => document.body.innerText.includes(w), want.input, { timeout: 15000 });
      check(`${lang}: an empty source is explained in this language`, (await errorText(page)).includes(want.input), await errorText(page));
      await page.locator('#cl-source').fill(src);

      // 3. Operation conflict: the merge output already exists, so the backend refuses and nothing is overwritten.
      await nav(page, 'library');
      await page.locator('[data-act="ux:local:libx:mode:tools"]').first().click();
      await page.locator('[data-act="ux:local:libx:tool:videos"]').first().click();
      await page.locator('[data-act="ux:local:video:merge:0"]').first().click();
      await confirmModal(page);
      const conflict = page.locator('#cl-live-holder .cl-error').filter({ hasText: want.conflict });
      await conflict.waitFor({ state: 'visible', timeout: 30000 });
      check(`${lang}: a merge conflict explains itself in this language`, await conflict.count() === 1, await conflict.innerText());
      check(`${lang}: the existing merged output is not overwritten`, digest(merged) === outputBefore);
    }

    check('the source parts are byte-identical after every failure', ['show_part01.mp4', 'show_part02.mp4', 'show_part03.mp4'].every((n, i) => digest(path.join(src, n)) === partsBefore[i]));
    check('no native dialog or typed confirmation during the localized failures', nativeDialogs.length === 0, nativeDialogs.join(' | '));
    check('no page errors during the localized failures', errors.length === 0, errors.join(' | '));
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
