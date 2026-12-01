// Videos tool in Chromium. Driven by tests/test_videos_e2e.py.
// Detects numbered parts from the standalone Join video parts screen, merges one compatible sequence after the exact confirmation,
// checks the output and that every source part is untouched, and checks that an incompatible sequence is refused.
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { execFileSync } = require('child_process');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');
const { guardNativeDialogs, trackPosts, modalText, cancelModal, confirmModal } = require('./confirm_modal');

const evidence = { checks: [], started: new Date().toISOString() };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}
function digest(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}
async function apiGet(page, route) {
  return page.evaluate(async (r) => {
    const response = await fetch(r, { headers: { 'X-Clustriva-Token': window.__clustrivaLocalToken } });
    return { status: response.status, body: await response.json() };
  }, route);
}

const PARTS = ['show_part01.mp4', 'show_part02.mp4', 'show_part03.mp4'];

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  const src = process.env.CLUSTRIVA_SRC;
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    const nativeDialogs = [];
    guardNativeDialogs(page, nativeDialogs);
    const mergePosts = trackPosts(page, /\/api\/video-merge$/);
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await page.locator('[data-nav="videos"]').first().click();
    await page.waitForTimeout(250);
    const pathOptions = page.locator('#cl-live-holder [data-ui-details="scan-options"]');
    check('manual folder entry uses the maquette path disclosure', (await pathOptions.locator('summary').innerText()) === 'Type a folder path instead');
    await pathOptions.locator('summary').click();

    const partsBefore = PARTS.map((n) => digest(path.join(src, n)));
    await page.locator('#cl-source').fill(src);
    await page.locator('#cl-live-holder [data-act="ux:local:video:detect"]').click();
    await page.locator('#cl-live-holder .cl-results').waitFor({ state: 'visible', timeout: 30000 });
    for (const details of await page.locator('#cl-live-holder [data-ui-details^="clip-"]').all()) {
      if ((await details.getAttribute('open')) === null) await details.locator('summary').click();
    }

    const cards = await page.locator('.cl-dup-row').allInnerTexts();
    check('a numbered sequence is detected and labelled with its part count', cards.some((c) => /show\s+3 parts/.test(c)), JSON.stringify(cards).slice(0, 300));
    const showCard = cards.find((c) => /show\s+3 parts/.test(c)) || '';
    const order = showCard.split('\n').filter((l) => /show_part0\d\.mp4/.test(l)).map((l) => l.match(/show_part0\d\.mp4/)[0]);
    check('parts are shown in numeric order', JSON.stringify(order) === JSON.stringify(PARTS), JSON.stringify(order));
    check('the lone clip is not treated as a sequence', !cards.some((c) => /lone/.test(c)));

    // Opening the merge modal changes nothing, and Cancel leaves no output file.
    await page.locator('[data-video-group="show"]').getByRole('button', { name: /^Join \d+ parts$/ }).click();
    const mergeText = await modalText(page);
    check('the merge modal names the output file, the part count and that originals stay untouched',
      /Join video clips\?/.test(mergeText) && mergeText.includes('show_joined.mp4') && /Videos to create\s*1/.test(mergeText.replace(/\n/g, ' ')) && /original clips stay in place/i.test(mergeText), mergeText);
    check('opening the merge modal created no output and sent no request', !fs.existsSync(path.join(src, 'show_joined.mp4')) && mergePosts.length === 0);
    await cancelModal(page);
    check('cancelling the merge modal creates no output file', !fs.existsSync(path.join(src, 'show_joined.mp4')) && mergePosts.length === 0);

    // A deliberate Confirm merges, and the sources stay untouched.
    await page.locator('[data-video-group="show"]').getByRole('button', { name: /^Join \d+ parts$/ }).click();
    await confirmModal(page, { dblclick: true });
    await page.waitForFunction(() => /1 video created/.test(document.body.innerText), null, { timeout: 120000 });
    const merged = path.join(src, 'show_joined.mp4');
    check('a double click on Confirm sent exactly one merge request', mergePosts.length === 1, String(mergePosts.length));
    check('the merged output exists after the explicit confirmation', fs.existsSync(merged));
    const seconds = Number(execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', merged]).toString().trim());
    check('the output carries the three parts (about 3 seconds)', seconds > 2.5 && seconds < 3.8, `seconds=${seconds}`);
    check('the displayed result confirms the created video', /1 video created/.test(await page.locator('#cl-live-holder .cl-success').innerText()));
    check('every source part is byte-identical after the merge', PARTS.every((n, i) => digest(path.join(src, n)) === partsBefore[i]));

    // Incompatible parts are refused with the backend reason and create no output.
    await page.locator('[data-video-group="mix"]').getByRole('button', { name: /^Join \d+ parts$/ }).click();
    await page.locator('#cl-confirm-ok').click();
    await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 120000 });
    const refusal = await page.locator('#cl-live-holder .cl-error').innerText();
    check('incompatible parts show the backend reason inline', /Incompatible|FFmpeg merge failed|share a supported/.test(refusal), refusal);
    check('the failed merge was not retried automatically', mergePosts.length === 2, String(mergePosts.length));
    check('incompatible parts create no output', !fs.existsSync(path.join(src, 'mix_joined.mp4')));
    check('no temporary merge file is left behind', fs.readdirSync(src).every((n) => !n.startsWith('.clustriva-')));
    check('no page errors during the video journey', errors.length === 0, errors.join(' | '));
    check('the server remains responsive after the journey', (await apiGet(page, '/api/status')).status === 200);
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
