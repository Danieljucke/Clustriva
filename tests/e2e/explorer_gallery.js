// Explorer and Gallery in Chromium. Driven by tests/test_explorer_gallery_e2e.py.
// Every displayed file name is compared with the disk and with the backend response. Only disposable folders.
const fs = require('fs');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');

const evidence = { checks: [], started: new Date().toISOString(), screenshots: [], overflow: [] };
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
async function nav(page, view) {
  if (view === 'library' && (await page.locator('[data-nav="library"]:visible').count()) === 0) {
    await page.locator('[data-act="ux:local:advanced-toggle"]').click();
  }
  await page.locator(`[data-nav="${view}"]`).first().click();
  await page.waitForTimeout(250);
}
async function tableNames(page) {
  return page.locator('table[aria-label="Explorer"] tbody tr td:first-child').allInnerTexts();
}
async function waitForRows(page, count) {
  await page.waitForFunction((n) => document.querySelectorAll('table[aria-label="Explorer"] tbody tr').length === n, count, { timeout: 15000 });
}

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  const out = process.env.CLUSTRIVA_OUT;
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('dialog', (d) => d.accept());
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await nav(page, 'library');

    let text = await page.evaluate(() => document.body.innerText);
    check('connected library shows no demonstration statistics or labels', !/3,842|Sample dataset|Demonstration sample|Demo dataset|125,480/.test(text));
    check('Explorer is the default live mode', (await page.getByRole('button', { name: 'Explorer' }).first().getAttribute('aria-pressed')) === 'true');

    // Explorer: paging, identities and order against the backend and the disk.
    await waitForRows(page, 25);
    const api1 = (await apiGet(page, `/api/plan?job=${process.env.CLUSTRIVA_ORG_JOB}&page=1&limit=25`)).body;
    const shown1 = await tableNames(page);
    check('first page shows 25 real rows', shown1.length === 25, `rows=${shown1.length}`);
    check('first page names equal the backend page, in order', JSON.stringify(shown1) === JSON.stringify(api1.items.map((i) => path.basename(i.source))), JSON.stringify(shown1.slice(0, 3)));
    check('summary states the real total of 34 files', /34 files/.test(await page.locator('.cl-summary').first().innerText()));
    check('pagination reports page 1 of 2', /1 \/ 2/.test(await page.locator('.cl-pagination').first().innerText()));

    await page.getByRole('button', { name: 'Next' }).first().click();
    await waitForRows(page, 9);
    const shown2 = await tableNames(page);
    check('page 2 shows the remaining 9 files', shown2.length === 9, `rows=${shown2.length}`);
    check('pages do not overlap and cover all 34 files', new Set([...shown1, ...shown2]).size === 34);
    check('every displayed name exists on disk', [...shown1, ...shown2].every((n) => fs.existsSync(path.join(process.env.CLUSTRIVA_SRC, n))));
    await page.getByRole('button', { name: 'Previous' }).first().click();
    await waitForRows(page, 25);

    // Search: server-side, case-insensitive, wildcards literal.
    await page.getByText('Search and filters', { exact: true }).click();
    await page.locator('#lib-search').fill('HOLIDAY');
    await page.getByRole('button', { name: 'Search' }).first().click();
    await page.waitForFunction(() => [...document.querySelectorAll('table[aria-label="Explorer"] tbody tr td:first-child')].some((td) => td.textContent === 'Holiday_photo.txt') && document.querySelectorAll('table[aria-label="Explorer"] tbody tr').length === 1, null, { timeout: 15000 });
    check('search returns exactly the matching real file', JSON.stringify(await tableNames(page)) === JSON.stringify(['Holiday_photo.txt']));
    check('filtered summary says filtered', /filtered/.test(await page.locator('.cl-summary').first().innerText()));
    await page.locator('#lib-search').fill('%');
    await page.getByRole('button', { name: 'Search' }).first().click();
    await page.waitForFunction(() => [...document.querySelectorAll('table[aria-label="Explorer"] tbody tr td:first-child')].some((td) => td.textContent === 'beta_100%.txt') && document.querySelectorAll('table[aria-label="Explorer"] tbody tr').length === 1, null, { timeout: 15000 });
    check('a literal percent sign matches only the file that contains one', JSON.stringify(await tableNames(page)) === JSON.stringify(['beta_100%.txt']));
    await page.getByRole('button', { name: 'Clear' }).first().click();
    await waitForRows(page, 25);

    // Sort: largest first must match the disk.
    await page.getByRole('button', { name: 'Largest first' }).first().click();
    // The row count is unchanged by sorting, so wait for the re-sorted first row instead of reading the old order.
    await page.waitForFunction(() => document.querySelector('table[aria-label="Explorer"] tbody tr td:first-child')?.textContent === 'alpha.txt', null, { timeout: 15000 }).catch(() => {});
    check('largest first starts with the largest real file', (await tableNames(page))[0] === 'alpha.txt', (await tableNames(page))[0]);

    // Status: an empty status yields an honest empty state.
    await page.getByRole('button', { name: 'Moved', exact: true }).first().click();
    await page.waitForFunction(() => /No files match this filter/.test(document.body.innerText), null, { timeout: 15000 });
    check('a status with no rows shows the empty state', true);
    await page.getByRole('button', { name: 'All', exact: true }).first().click();
    await waitForRows(page, 25);

    // Gallery: real similar groups, members inspected, no images rendered.
    await page.getByRole('button', { name: 'Gallery' }).first().click();
    await page.waitForFunction(() => document.querySelectorAll('.ux-gallery-card').length >= 1, null, { timeout: 15000 });
    const cards = await page.locator('.ux-gallery-card').count();
    check('Gallery shows real similar-picture cards', cards >= 1, `cards=${cards}`);
    const cardText = await page.locator('.ux-gallery-card').first().innerText();
    check('cards are labelled review only', /Review only/.test(cardText));
    check('cards show real dimensions', /\d+ × \d+ px/.test(cardText), cardText.slice(0, 160));
    check('no thumbnail images are rendered', (await page.locator('.ux-gallery img').count()) === 0);
    await page.getByRole('button', { name: 'Compare members' }).first().click();
    await page.waitForFunction(() => /Group members/.test(document.body.innerText), null, { timeout: 15000 });
    const memberRows = await page.locator('section[aria-label="Group members"] tbody tr td:first-child').allInnerTexts();
    check('member inspector lists real files that exist on disk', memberRows.length >= 2 && memberRows.every((n) => fs.existsSync(path.join(process.env.CLUSTRIVA_PICS, n))), JSON.stringify(memberRows));
    check('the inspector states similarity never authorizes deletion', /never authorizes deletion/.test(await page.locator('section[aria-label="Group members"]').innerText()));
    await page.getByRole('button', { name: 'Close comparison' }).first().click();

    // Responsive layouts and theme in both modes, with screenshots.
    const sizes = [375, 390, 768, 1024, 1440];
    for (const scheme of ['light', 'dark']) {
      for (const width of sizes) {
        const ctx = await browser.newContext({ viewport: { width, height: 900 }, colorScheme: scheme });
        const p = await ctx.newPage();
        const pageErrors = [];
        p.on('pageerror', (e) => pageErrors.push(String(e)));
        await p.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
        await p.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
        await nav(p, 'library');
        await p.waitForTimeout(300);
        for (const mode of ['Explorer', 'Gallery']) {
          await p.getByRole('button', { name: mode }).first().click();
          await p.waitForTimeout(400);
          const over = await p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
          if (over > 1) evidence.overflow.push({ width, scheme, mode, over });
          const shot = path.join(out, `library_${mode.toLowerCase()}_${width}_${scheme}.png`);
          await p.screenshot({ path: shot, fullPage: true });
          evidence.screenshots.push(path.basename(shot));
        }
        check(`no page errors at ${width}px ${scheme}`, pageErrors.length === 0, pageErrors.join(' | '));
        await ctx.close();
      }
    }
    check('no horizontal page overflow at 375, 390, 768, 1024 and 1440 px in both themes and both modes', evidence.overflow.length === 0, JSON.stringify(evidence.overflow));
    check('no page errors during the main journey', errors.length === 0, errors.join(' | '));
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
