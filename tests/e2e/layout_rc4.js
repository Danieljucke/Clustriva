// Layout and spacing checks in Chromium (RC4). Driven by tests/test_layout_rc4_e2e.py.
// Real server, disposable fixtures with long names and deep paths. Measures real element boxes, not screenshots.
const fs = require('fs');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');

const evidence = { checks: [], started: new Date().toISOString() };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}

const WIDTHS = [375, 390, 768, 1024, 1440];
const SELECT_ALL = { en: 'Select all groups in this scan', fr: 'Sélectionner tous les groupes de cette analyse', es: 'Seleccionar todos los grupos de este análisis', zh: '选择此次扫描的所有组' };
const SEARCH = { en: 'Search', fr: 'Rechercher', es: 'Buscar', zh: '搜索' };

async function nav(page, view) {
  await page.locator(`[data-nav="${view}"]`).first().click();
  await page.waitForTimeout(250);
}
async function setLanguage(page, code) {
  await nav(page, 'settings');
  await page.locator('[data-select="language"] .select-trigger').click();
  await page.locator(`[data-option="language:${code}"]`).click();
  await page.waitForTimeout(300);
}
const overflow = (page) => page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
const box = (page, selector, index = 0) => page.evaluate(([s, i]) => {
  const el = document.querySelectorAll(s)[i];
  if (!el) return null;
  const b = el.getBoundingClientRect();
  return { l: b.left, r: b.right, t: b.top, b: b.bottom, w: b.width, h: b.height };
}, [selector, index]);

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce' });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    // Negative control for the test itself: CLUSTRIVA_LAYOUT_BREAK injects deliberately broken CSS, which must be detected.
    if (process.env.CLUSTRIVA_LAYOUT_BREAK) await page.addStyleTag({ content: process.env.CLUSTRIVA_LAYOUT_BREAK });

    await nav(page, 'organize');
    await page.locator('details[data-ui-details="scan-options"] > summary').click();
    await page.locator('details[data-ui-details="sorting-options"] > summary').click();
    await page.locator('#cl-source').fill(process.env.CLUSTRIVA_SRC);
    await page.locator('#cl-dest').fill(process.env.CLUSTRIVA_DST);
    await page.getByRole('button', { name: 'Start real scan' }).click();
    await page.locator('#organizer-summary').waitFor({ state: 'visible', timeout: 60000 });
    await nav(page, 'groups');
    await page.locator('details[data-ui-details="scan-options"] > summary').click();
    await page.locator('#cl-source').fill(process.env.CLUSTRIVA_DUP);
    await page.getByRole('button', { name: 'Scan exact duplicates' }).click();
    await page.locator('.cl-dup-row[data-tier="exact"]').first().waitFor({ timeout: 60000 });

    const problems = [];
    const note = (theme, width, what, detail) => problems.push({ theme, width, what, detail });

    for (const theme of ['dark', 'light']) {
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: 900 });
        await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme);

        // ---- Smart Groups: summary, disclaimer, selection controls and cards are separate blocks.
        await nav(page, 'groups');
        const text = await page.evaluate(() => document.body.innerText);
        if (/filesAn estimate/.test(text.replace(/\s/g, ' ').replace(/ /g, '')) || /\d filesAn/.test(text)) note(theme, width, 'smart groups text collision');
        const total = await box(page, '.cl-dup-total');
        const main = await box(page, '.cl-dup-total-main > .mq-muted');
        const disclaimer = await box(page, '.cl-dup-total-note');
        const bar = await box(page, '.cl-selection-bar');
        const firstCard = await box(page, '.cl-dup-row');
        if (!total || !main || !disclaimer || !bar || !firstCard) { note(theme, width, 'smart groups blocks missing'); continue; }
        if (disclaimer.t < main.b - 0.5) note(theme, width, 'disclaimer overlaps summary', { main, disclaimer });
        if (bar.t < total.b + 8) note(theme, width, 'selection bar too close to the summary', { total, bar });
        if (firstCard.t < bar.b + 8) note(theme, width, 'first card too close to the selection bar', { bar, firstCard });
        const cardGap = await page.evaluate(() => { const c = document.querySelectorAll('.cl-dup-row > .mq-grow'); return c.length > 1 ? c[1].getBoundingClientRect().top - c[0].getBoundingClientRect().bottom : 16; });
        if (cardGap < 8) note(theme, width, 'cards touch', cardGap);
        const o = await overflow(page);
        if (o.sw > o.cw + 1) note(theme, width, 'smart groups horizontal overflow', o);

        // ---- Explorer: compact Search button, aligned with its input; long paths do not break the layout.
        await nav(page, 'jobs');
        await nav(page, 'library');
        await page.locator('[data-act="ux:local:libx:mode:explorer"]').first().click().catch(() => {});
        const filters = page.locator('[data-library-filters]');
        if (await filters.count() && !(await filters.getAttribute('open'))) await filters.locator('summary').click();
        await page.waitForSelector('.cl-search-row', { state: 'visible', timeout: 15000 });
        const input = await box(page, '.cl-search-row .mq-input');
        const searchBtn = await box(page, '.cl-search-row [data-act="ux:local:libx:search"]');
        const clearBtn = await box(page, '.cl-search-row [data-act="ux:local:libx:clear"]');
        const row = await box(page, '.cl-search-row');
        if (Math.abs(input.h - searchBtn.h) > 1 || Math.abs(searchBtn.h - clearBtn.h) > 1) note(theme, width, 'search controls differ in height', { input: input.h, search: searchBtn.h, clear: clearBtn.h });
        if (searchBtn.w > row.w * 0.4 && width >= 768) note(theme, width, 'Search button is oversized', { button: searchBtn.w, row: row.w });
        if (width >= 768 && Math.abs((input.t + input.b) / 2 - (searchBtn.t + searchBtn.b) / 2) > 2) note(theme, width, 'Search button not aligned with the input', { input, searchBtn });
        if (searchBtn.r > width + 0.5 || clearBtn.r > width + 0.5) note(theme, width, 'search buttons clipped');
        if (searchBtn.h > 46) note(theme, width, 'Search label wraps', searchBtn.h);
        const contrast = await page.evaluate(() => {
          const el = document.querySelector('.cl-search-row [data-act="ux:local:libx:search"]');
          const cs = getComputedStyle(el);
          const parse = (c) => c.match(/[\d.]+/g).slice(0, 3).map(Number);
          const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
          const a = lum(parse(cs.color)), b = lum(parse(cs.backgroundColor));
          return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        });
        if (contrast < 4.5) note(theme, width, 'Search button contrast below 4.5:1', contrast);
        const tips = await page.evaluate(() => [...document.querySelectorAll('.cl-explorer-table tbody tr')].every((tr) => [...tr.querySelectorAll('td')].filter((td, i) => [0, 1, 4].includes(i)).every((td) => (td.getAttribute('title') || '').length > 0)));
        if (!tips) note(theme, width, 'path cells lack a full-value tooltip');
        const o2 = await overflow(page);
        if (o2.sw > o2.cw + 1) note(theme, width, 'explorer horizontal overflow', o2);

        // ---- Organizer options: maquette settings remain separated and their controls stay usable.
        await nav(page, 'organize');
        const previewSorting = page.locator('details[data-ui-details="preview-sorting"]');
        if (await previewSorting.count() && (await previewSorting.getAttribute('open')) === null) {
          await page.locator('[data-act="ux:local:toggle-details:preview-sorting"]').click();
        }
        const durationToggle = page.locator('[data-act="ux:local:video-duration"]');
        if ((await durationToggle.getAttribute('aria-checked')) === 'false') await durationToggle.click();
        const gaps = await page.evaluate(() => {
          const out = { itemGap: [], threshold: null, check: null };
          const settings = [...document.querySelectorAll('.cl-org-options .mq-setting')];
          const rects = settings.map((w) => w.getBoundingClientRect());
          for (let i = 1; i < rects.length; i++) {
            const prev = rects[i - 1], cur = rects[i];
            if (cur.top > prev.bottom - 1) out.itemGap.push(Math.round(cur.top - prev.bottom));
          }
          const heights = [...document.querySelectorAll('.cl-org-options .select-trigger')].map((e) => Math.round(e.getBoundingClientRect().height));
          out.heights = [...new Set(heights)];
          const num = document.querySelector('.cl-org-options .mq-stepper');
          if (num) out.threshold = Math.round(num.getBoundingClientRect().height);
          const chk = document.querySelector('.cl-org-options label.mq-check');
          if (chk) { const i = chk.querySelector('input').getBoundingClientRect(), s = chk.querySelector('span').getBoundingClientRect(); out.check = Math.round(s.left - i.right); }
          return out;
        });
        if (!gaps.itemGap.length || !gaps.itemGap.every((g) => g >= 12)) note(theme, width, 'organizer option groups too close', gaps.itemGap);
        if (gaps.heights.length !== 1) note(theme, width, 'select heights differ', gaps.heights);
        if (!gaps.threshold || gaps.threshold < 32) note(theme, width, 'threshold stepper is too short', gaps.threshold);
        if (gaps.check === null || gaps.check < 8) note(theme, width, 'checkbox label too close to the checkbox', gaps.check);
        const o3 = await overflow(page);
        if (o3.sw > o3.cw + 1) note(theme, width, 'organizer horizontal overflow', o3);

        // ---- Settings: Quit in its own Application section; cards separated by 24 px.
        await nav(page, 'settings');
        const settings = await page.evaluate(() => {
          const sections = [...document.querySelectorAll('#view .mq-page .mq-section')];
          const app = document.querySelector('.cl-app');
          const cards = [...document.querySelectorAll('.cl-dep > .mq-grow')].filter(el => el.offsetWidth).map(el => el.getBoundingClientRect());
          let cardGapMin = 99;
          for (let i = 0; i < cards.length; i++) for (let j = i + 1; j < cards.length; j++) {
            const a = cards[i], b = cards[j];
            const vertical = b.top >= a.bottom - 1 ? b.top - a.bottom : (a.top >= b.bottom - 1 ? a.top - b.bottom : 99);
            const horizontal = b.left >= a.right - 1 ? b.left - a.right : (a.left >= b.right - 1 ? a.left - b.right : 99);
            if (vertical < 99 && horizontal === 99) cardGapMin = Math.min(cardGapMin, vertical);
            if (horizontal < 99 && vertical === 99) cardGapMin = Math.min(cardGapMin, horizontal);
          }
          const sectionGaps=sections.slice(1).map((section,index)=>Math.round(section.getBoundingClientRect().top-sections[index].getBoundingClientRect().bottom));
          return { sectionGaps, exitOutsideApp: Boolean(document.querySelector('.cl-exit')&&!app?.querySelector('.cl-exit')), exitInApp: Boolean(app?.querySelector('.cl-exit')), cardGapMin };
        });
        if (!settings.sectionGaps.length || settings.sectionGaps.some(gap=>gap<20)) note(theme, width, 'settings sections too close', settings.sectionGaps);
        if (settings.exitOutsideApp || !settings.exitInApp) note(theme, width, 'Quit is not in its own Application section', settings);
        if (settings.cardGapMin < 10) note(theme, width, 'dependency cards too close', settings.cardGapMin);
        const o4 = await overflow(page);
        if (o4.sw > o4.cw + 1) note(theme, width, 'settings horizontal overflow', o4);
      }
    }
    check('spacing, search toolbar, Smart Groups and Explorer layout hold at 375/390/768/1024/1440 px in both themes', problems.length === 0, JSON.stringify(problems).slice(0, 290));

    // ---- Four languages: changed UI is translated, labels do not wrap awkwardly, nothing overflows.
    await page.setViewportSize({ width: 390, height: 900 });
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'));
    const langProblems = [];
    for (const lang of ['fr', 'es', 'zh', 'en']) {
      await setLanguage(page, lang);
      await nav(page, 'groups');
      const select = await page.locator('[data-act="ux:local:dupes:all"]').first().innerText();
      if (select.trim() !== SELECT_ALL[lang]) langProblems.push({ lang, what: 'select-all label', got: select });
      const help = await page.locator('.cl-selection-help').innerText();
      if (lang !== 'en' && /Applies to every page/.test(help)) langProblems.push({ lang, what: 'selection help not translated' });
      await nav(page, 'jobs');
      await nav(page, 'library');
      await page.locator('[data-act="ux:local:libx:mode:explorer"]').first().click().catch(() => {});
      const filters = page.locator('[data-library-filters]');
      if (await filters.count() && !(await filters.getAttribute('open'))) await filters.locator('summary').click();
      await page.waitForSelector('.cl-search-row', { state: 'visible', timeout: 15000 });
      const searchText = (await page.locator('.cl-search-row [data-act="ux:local:libx:search"]').innerText()).trim();
      if (searchText !== SEARCH[lang]) langProblems.push({ lang, what: 'search label', got: searchText });
      const h = await box(page, '.cl-search-row [data-act="ux:local:libx:search"]');
      if (h.h > 46) langProblems.push({ lang, what: 'search label wraps', h: h.h });
      for (const view of ['groups', 'organize', 'settings']) {
        await nav(page, view);
        const o = await overflow(page);
        if (o.sw > o.cw + 1) langProblems.push({ lang, view, what: 'overflow', o });
      }
    }
    check('changed UI is translated and fits in English, French, Spanish and Chinese', langProblems.length === 0, JSON.stringify(langProblems).slice(0, 290));
    check('no page errors', errors.length === 0, errors.join(' | '));
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.screenshot({ path: path.join(process.env.CLUSTRIVA_OUT || '.', 'layout_final.png') });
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
