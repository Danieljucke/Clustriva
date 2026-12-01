// Music tool in Chromium. Driven by tests/test_music_e2e.py.
// Runs the real Chromaprint scan from the standalone Similar music screen on disposable generated tones and compares every
// displayed pair with /api/audio and with the disk. Acoustic results move nothing until the user ticks and confirms.
const fs = require('fs');
const path = require('path');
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
    await page.locator('[data-nav="music"]').first().click();
    await page.waitForTimeout(250);
    const pathOptions = page.locator('#cl-live-holder [data-ui-details="scan-options"]');
    check('manual folder entry uses the maquette path disclosure', (await pathOptions.locator('summary').innerText()) === 'Type a folder path instead');
    await pathOptions.locator('summary').click();

    const before = fs.readdirSync(src).sort();
    await page.locator('#cl-source').fill(src);
    await page.getByRole('button', { name: 'Scan acoustic duplicates' }).first().click();
    await page.waitForFunction(() => document.querySelectorAll('.cl-dup-row').length >= 1, null, { timeout: 30000 });

    const jobs = (await apiGet(page, '/api/jobs')).body.jobs;
    const job = jobs.find((j) => j.kind === 'audio' && j.status === 'completed');
    check('a real audio job completed', Boolean(job));
    const api = (await apiGet(page, `/api/audio?job=${job.id}&page=1&limit=30`)).body;
    check('the backend reports three matching pairs for the generated tones', api.total === 3, `total=${api.total}`);

    const rows = await page.locator('.cl-dup-row').count();
    check('one displayed row per backend pair', rows === api.total, `rows=${rows}`);
    const text = await page.locator('.cl-results').innerText();
    check('exact byte-identical pair is visibly distinguished', (text.match(/Exact duplicate/g) || []).length === 1, text.slice(0, 300));
    check('acoustic pairs are visibly labelled as similar', (text.match(/Sounds similar/g) || []).length === 2, text.slice(0, 300));
    check('all three pairs show their backend similarity', (text.match(/100\.0% Similarity/g) || []).length === 3, text.slice(0, 300));
    check('acoustic results say nothing moves without a tick', /Nothing moves unless you tick a group/.test(text));
    check('durations of both tracks are shown', (text.match(/12\.0 s/g) || []).length === 6, text.slice(0, 300));
    check('the summary reports short tracks skipped from the job', text.includes(`${job.review || 0} short tracks skipped`), text.slice(0, 300));
    check('the unreadable track is reported as Not analyzed, not hidden', /Not analyzed: 1/.test(text), text.slice(0, 300));
    check('the Not analyzed notice asks for a manual check', /Check them manually/.test(text));
    const displayed = await page.locator('.cl-dup-row .cl-job > div[title]').evaluateAll(items => items.map(item => item.getAttribute('title')));
    const expected = api.items.flatMap((m) => [m.file_a, m.file_b]);
    check('displayed file identities equal the backend pairs', JSON.stringify(displayed) === JSON.stringify(expected), JSON.stringify(displayed));
    check('every displayed track exists on disk', displayed.every((f) => fs.existsSync(f)));
    check('no control deletes or quarantines music matches', (await page.getByRole('button', { name: /delete|remove|quarantine/i }).count()) === 0);
    check('the source folder is unchanged after the scan', JSON.stringify(fs.readdirSync(src).sort()) === JSON.stringify(before));
    await verifySimilarSelection(page, 'audio', src, before, check);
    check('no page errors during the music journey', errors.length === 0, errors.join(' | '));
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
