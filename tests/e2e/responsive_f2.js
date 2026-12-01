// Multilingual responsive validation of the connected screens.
// Languages EN, FR, ES, ZH; widths 375, 390, 768, 1024 and 1440 px; light and dark. The app's own theme and language
// are set through Settings for every pass. Checks: no horizontal page overflow, navigation and main-screen buttons
// inside the viewport, no page errors, and no English prose visible in French, Spanish or Chinese.
// Screenshots are written to CLUSTRIVA_OUT.
const fs = require('fs');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');

const evidence = { checks: [], started: new Date().toISOString(), overflow: [], clipped: [], shots: [], untranslated: [] };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}

const VIEWS = ['home', 'organize', 'library', 'jobs', 'settings'];
const WIDTHS = [375, 390, 768, 1024, 1440];
const THEMES = ['light', 'dark'];
const LANGS = ['en', 'fr', 'es', 'zh'];

// English function words: a line with two or more of them is English prose.
const EN_WORDS = /\b(the|and|with|your|is|are|to|of|for|not|this|will|be|by|from|or|on|when|before|after|only|can|any|it|you|we|our|at|has|have|was|were|been|into|about|if|than|which|each)\b/gi;
// Phrases that must come from the dictionary, not from fixed English text.
const KNOWN_ENGLISH = /SMART FILE MANAGE|Local engine active|Real changes require explicit authorization/;
// Technical tokens that are legitimately not translated: file names, paths, hashes, versions, tool and brand names.
const SKIP_LINE = /[\/\\]|\.(txt|mp4|mp3|wav|png|jpg|pdf|json|sqlite3?)\b|SHA|[0-9a-f]{10,}|Clustriva|FFmpeg|FFprobe|fpcalc|Chromaprint|Pillow|ImageHash|OpenCV|Python|SQLite|JSON|winget|pip|v0\.5|Demo|demo/;

async function setLanguage(page, code) {
  await page.locator('[data-nav="settings"]').first().click();
  await page.locator('[data-select="language"] .select-trigger').click();
  await page.locator(`[data-option="language:${code}"]`).click();
  await page.waitForFunction(lang => document.documentElement.lang === lang, code === 'zh' ? 'zh-Hans' : code);
}

async function nav(page, view) {
  if (['library', 'rules'].includes(view) && !(await page.locator(`[data-nav="${view}"]`).first().isVisible())) {
    await page.locator('[data-act="ux:local:advanced-toggle"]').click();
  }
  const item = page.locator(`[data-nav="${view}"]`).first();
  await item.evaluate((element) => element.scrollIntoView({ block: 'nearest', inline: 'nearest' }));
  await item.click();
}

// Every visible navigation item and main-screen button must lie inside the viewport horizontally.
async function clippedControls(page) {
  return page.evaluate(() => {
    const width = document.documentElement.clientWidth;
    const selector = 'main button, main .cl-btn, main .ux-tab, main .ux-pick';
    const bad = [];
    for (const el of document.querySelectorAll(selector)) {
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) continue;
      const style = getComputedStyle(el);
      if (style.visibility === 'hidden' || style.display === 'none') continue;
      if (rect.left < -1 || rect.right > width + 1) bad.push((el.innerText || el.getAttribute('data-nav') || '').trim().slice(0, 40));
    }
    const side = document.querySelector('.mq-side');
    if (side) {
      const original = side.scrollLeft;
      for (const el of side.querySelectorAll('[data-nav]')) {
        if (!el.offsetParent) continue;
        el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        const rect = el.getBoundingClientRect();
        if (rect.left < -1 || rect.right > width + 1) bad.push(`unreachable nav: ${(el.innerText || el.dataset.nav).trim()}`);
      }
      side.scrollLeft = original;
    }
    return bad.slice(0, 8);
  });
}

async function visibleLines(page) {
  return page.evaluate(() => document.body.innerText.split('\n').map((x) => x.trim()).filter(Boolean));
}

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  const out = process.env.CLUSTRIVA_OUT;
  try {
    for (const lang of LANGS) {
      for (const theme of THEMES) {
        for (const width of WIDTHS) {
          const ctx = await browser.newContext({ viewport: { width, height: 900 } });
          const page = await ctx.newPage();
          const errors = [];
          page.on('pageerror', (e) => errors.push(String(e)));
          page.on('dialog', (d) => d.accept());
          await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
          await page.waitForFunction(() => document.documentElement.dataset.connected === 'true', null, { timeout: 15000 });
          if (lang !== 'en') await setLanguage(page, lang);
          await page.locator('[data-nav="settings"]').first().click();
          await page.locator(`[data-act="theme:${theme}"]`).first().click();
          const applied = await page.evaluate(() => document.documentElement.dataset.theme);
          check(`${lang} ${theme} applied at ${width} px`, applied === theme, `applied=${applied}`);
          for (const view of VIEWS) {
            await nav(page, view);
            await page.locator('.mq-page-head h1').waitFor();
            const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
            if (over > 1) evidence.overflow.push({ lang, theme, width, view, over });
            const clipped = await clippedControls(page);
            if (clipped.length) evidence.clipped.push({ lang, theme, width, view, clipped });
            const name = `f2_${lang}_${view}_${width}_${theme}.png`;
            await page.screenshot({ path: path.join(out, name), fullPage: true });
            evidence.shots.push(name);
            if (lang !== 'en' && theme === 'light' && width === 1024) {
              for (const line of await visibleLines(page)) {
                const words = new Set((line.match(EN_WORDS) || []).map((w) => w.toLowerCase()));
                if ((words.size >= 2 || KNOWN_ENGLISH.test(line)) && !SKIP_LINE.test(line)) {
                  evidence.untranslated.push(`${lang} ${view}: ${line.slice(0, 120)}`);
                }
              }
            }
          }
          check(`no page errors in ${lang} ${theme} at ${width} px`, errors.length === 0, errors.join(' | '));
          await ctx.close();
        }
      }
    }
    check('no horizontal page overflow on any connected screen in four languages, two themes, five widths',
      evidence.overflow.length === 0, JSON.stringify(evidence.overflow).slice(0, 400));
    check('no navigation or main-screen control is clipped by the viewport',
      evidence.clipped.length === 0, JSON.stringify(evidence.clipped).slice(0, 400));
    check('no English prose is visible on connected screens in French, Spanish or Chinese',
      evidence.untranslated.length === 0, [...new Set(evidence.untranslated)].slice(0, 60).join(' || '));
    check('every expected capture was taken', evidence.shots.length === LANGS.length * VIEWS.length * WIDTHS.length * THEMES.length,
      `shots=${evidence.shots.length}`);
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
