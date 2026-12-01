// Smart Groups cards and member inspector in Chromium. Driven by tests/test_smart_groups_e2e.py.
// Starts an exact-duplicate scan from the real UI on disposable folders with known sizes, then checks the
// cards, the whole-result estimate, the keeper and the member list against the backend and the disk.
const fs = require('fs');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');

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
async function nav(page, view) {
  await page.locator(`[data-nav="${view}"]`).first().click();
  await page.waitForTimeout(150);
}

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('dialog', (d) => d.accept());
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await nav(page, 'groups');
    const manual = page.locator('details[data-ui-details="scan-options"]');
    check('duplicate manual folder entry uses the live maquette disclosure', await manual.count() === 1);
    check('manual folder disclosure has the new label', /Type a folder path instead/.test(await manual.locator(':scope > summary').innerText()));
    await manual.locator(':scope > summary').click();
    await page.locator('#cl-source').fill(process.env.CLUSTRIVA_SRC);
    await page.locator('[data-act="ux:local:dupes:scan"]').click();
    await page.locator('.cl-dup-row[data-tier="exact"]').first().waitFor({ timeout: 60000 });
    await page.waitForTimeout(300);

    const text = await page.evaluate(() => document.body.innerText);
    const recoverable = (await page.locator('.cl-dup-total .mq-big-num').innerText()).trim();
    check('whole-result estimate is shown above the cards', recoverable.length > 0, text.slice(0, 300));
    check('estimate equals bytes that can be recovered (2 x 1000 + 1 x 500 = 2.4 KB)', recoverable === '2.4 KB', recoverable);
    check('summary counts both verified groups and five files', /2 groups · 5 files/.test(text));
    check('estimate is labelled as an estimate, not free space', /not guaranteed free space/.test(text));
    const cards = await page.locator('.cl-dup-row[data-tier="exact"]').count();
    check('one card per verified exact group', cards === 2, `cards=${cards}`);
    check('exact group cards are visible without a legacy results disclosure', await page.locator('[data-ui-details="duplicate-details"]').count() === 0);
    check('cards identify the copy retained in each group', await page.getByRole('combobox', { name: 'Copy to keep', exact: true }).count() >= 2, text.slice(0, 400));

    const firstCard = page.locator('.cl-dup-row[data-tier="exact"]').first();
    const keeper = firstCard.getByRole('combobox', { name: 'Copy to keep' });
    await keeper.press('Enter');
    const otherCopy = firstCard.getByRole('option', { selected: false }).first();
    const replacement = await otherCopy.locator('span').innerText();
    await otherCopy.click();
    check('choosing another copy updates the retained copy and returns focus',
      (await keeper.innerText()).trim() === replacement && await keeper.evaluate(el => el === document.activeElement));
    const copies = firstCard.locator('details[data-ui-details^="dup-"]');
    check('duplicate card exposes the Show all copies disclosure', await copies.count() === 1);
    check('duplicate member disclosure uses the new label', /Show all copies/.test(await copies.locator(':scope > summary').innerText()));
    if ((await copies.getAttribute('open')) === null) await copies.locator(':scope > summary').click();
    const memberRows = firstCard.locator('[data-copy-path]');
    const members = await memberRows.allInnerTexts();
    check('member inspector lists the real members of the group', members.length === 3, JSON.stringify(members));
    const memberPaths = await memberRows.evaluateAll(items => items.map(item => item.dataset.copyPath));
    const onDisk = memberPaths.every((p) => fs.existsSync(p));
    check('every listed member exists on disk', onDisk);
    check('exactly one member is marked as kept', members.filter((m) => /Will keep|Copy to keep/.test(m)).length === 1);

    const sourceFiles = 6;
    check('scan did not change any file (six disposable files remain)', fs.readdirSync(process.env.CLUSTRIVA_SRC, { recursive: true }).filter((f) => /\.bin$/.test(f)).length === sourceFiles);
    check('no page errors on Smart Groups', errors.length === 0, errors.join(' | '));
  } finally {
    await browser.close();
  }
  return evidence;
}

run().then((result) => {
  fs.writeFileSync(process.env.CLUSTRIVA_EVIDENCE, JSON.stringify(result, null, 2));
  process.exit(0);
}).catch((error) => {
  evidence.error = String(error && error.message || error);
  fs.writeFileSync(process.env.CLUSTRIVA_EVIDENCE, JSON.stringify(evidence, null, 2));
  console.error(evidence.error);
  process.exit(1);
});
