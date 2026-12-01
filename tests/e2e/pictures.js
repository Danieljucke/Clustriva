// Pictures tool in Chromium. Driven by tests/test_pictures_e2e.py.
// Runs the real similar-picture scan from the standalone Similar photos screen on disposable generated images and compares
// every displayed member with /api/images and with the disk. Similarity moves nothing until the user ticks and confirms.
const fs = require('fs');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');

const { verifySimilarSelection } = require('./similar_selection');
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

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  const src = process.env.CLUSTRIVA_SRC;
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('dialog', (d) => d.accept());
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await page.locator('[data-nav="photos"]').first().click();
    await page.waitForTimeout(250);
    const pathOptions = page.locator('#cl-live-holder [data-ui-details="scan-options"]');
    check('manual folder entry uses the maquette path disclosure', (await pathOptions.locator('summary').innerText()) === 'Type a folder path instead');
    await pathOptions.locator('summary').click();

    const before = fs.readdirSync(src).sort();
    await page.locator('#cl-source').fill(src);
    await page.getByRole('button', { name: 'Scan similar pictures' }).first().click();
    await page.waitForFunction(() => document.querySelectorAll('.cl-dup-row').length >= 1, null, { timeout: 30000 });

    const jobs = (await apiGet(page, '/api/jobs')).body.jobs;
    const job = jobs.find((j) => j.kind === 'images' && j.status === 'completed');
    check('a real similar-picture job completed', Boolean(job));
    const api = (await apiGet(page, `/api/images?job=${job.id}&page=1&limit=12`)).body;
    check('the backend reports at least one similar group', api.total >= 1, `total=${api.total}`);

    const groups = await page.locator('.cl-dup-row').count();
    check('one displayed card per backend group', groups === api.items.length, `cards=${groups}`);
    for (const summary of await page.locator('.cl-dup-row details summary').all()) await summary.click();
    const shown = await page.locator('.cl-dup-row details p[title]').evaluateAll(items => items.map(item => item.getAttribute('title')));
    const members = api.items.flatMap((g) => g.files.map((f) => f.path));
    check('displayed members equal the backend members, in order', shown.length === members.length && shown.every((s, i) => s === members[i]), JSON.stringify(shown).slice(0, 300));
    check('every displayed picture exists on disk', members.every((m) => fs.existsSync(m)));
    const text = await page.locator('.cl-results').innerText();
    check('the backend identifies exactly one anchor per group', api.items.every(group => group.files.filter(file => file.role === 'anchor').length === 1));
    check('each member shows real dimensions', /\d+ × \d+/.test(text));
    check('each member shows a similarity tier from the backend', /Near identical|Likely variant|Possible variant/.test(text));
    check('the groups say nothing moves without a tick', /Nothing moves unless you tick a group/.test(text));
    check('no control deletes or quarantines similar pictures', (await page.getByRole('button', { name: /delete|remove|quarantine/i }).count()) === 0);
    check('the source folder is unchanged after the scan', JSON.stringify(fs.readdirSync(src).sort()) === JSON.stringify(before));
    await verifySimilarSelection(page, 'images', src, before, check);
    check('no page errors during the pictures journey', errors.length === 0, errors.join(' | '));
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
