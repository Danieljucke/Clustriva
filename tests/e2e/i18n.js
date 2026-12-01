// Language switching in Chromium. Driven by tests/test_i18n_e2e.py.
// The language is changed in Settings and each live screen is checked in French, Spanish and Simplified Chinese.
// Switching must keep the user's place: a typed source folder survives the change.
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
  await page.waitForTimeout(250);
}
async function setLanguage(page, code) {
  await nav(page, 'settings');
  await page.locator('[data-select="language"] .select-trigger').click();
  await page.locator(`[data-option="language:${code}"]`).click();
  await page.waitForTimeout(300);
}
const CJK = /[一-鿿]/;

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('dialog', (d) => d.accept());
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });

    await nav(page, 'organize');
    await page.locator('details[data-ui-details="scan-options"] > summary').click();
    const typed = process.env.CLUSTRIVA_TYPED_SOURCE;
    await page.locator('#cl-source').fill(typed);
    await page.waitForTimeout(150);
    check('English is the starting language', /Tidy a folder/.test(await page.evaluate(() => document.body.innerText)));

    await setLanguage(page, 'fr');
    const fr = await page.evaluate(() => document.body.innerText);
    check('French navigation and screens are translated', /Ranger un dossier/.test(fr) && /Paramètres/.test(fr), fr.slice(0, 200));
    await nav(page, 'organize');
    const manual = page.locator('[data-ui-details="scan-options"]:not([open]) > summary');
    if (await manual.count()) await manual.click();
    check('the typed source folder survives the language change', (await page.locator('#cl-source').inputValue()) === typed);
    await page.locator('details[data-ui-details="sorting-options"] > summary').click();
    check('French Organizer options are translated', /Règles de classement|Seuil|Documents/.test(await page.evaluate(() => document.body.innerText)));
    await nav(page, 'library');
    const frLib = await page.evaluate(() => document.body.innerText);
    check('French Library screen is translated', /Bibliothèque|Explorateur|Galerie|Outils/.test(frLib), frLib.slice(0, 200));

    await setLanguage(page, 'es');
    await nav(page, 'organize');
    if (await manual.count()) await manual.click();
    const es = await page.evaluate(() => document.body.innerText);
    check('Spanish navigation is translated', /Ordenar una carpeta/.test(es) && /Ajustes/.test(es), es.slice(0, 200));
    check('the typed source folder survives the Spanish change', (await page.locator('#cl-source').inputValue()) === typed);

    await setLanguage(page, 'zh');
    await nav(page, 'organize');
    if (await manual.count()) await manual.click();
    const zh = await page.evaluate(() => document.body.innerText);
    check('Simplified Chinese text is shown', CJK.test(zh), zh.slice(0, 200));
    check('the typed source folder survives the Chinese change', (await page.locator('#cl-source').inputValue()) === typed);
    await nav(page, 'jobs');
    check('Chinese Jobs screen is translated', CJK.test(await page.evaluate(() => document.body.innerText)));

    await setLanguage(page, 'en');
    await nav(page, 'organize');
    check('switching back to English restores English labels', /Tidy a folder|Start real scan/.test(await page.evaluate(() => document.body.innerText)));
    check('no page errors during language switching', errors.length === 0, errors.join(' | '));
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
