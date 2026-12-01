// Connected Dashboard truthfulness in Chromium.
// Driven by tests/test_dashboard_e2e.py. Uses the real local server and a disposable state folder.
const fs = require('fs');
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

async function bodyText(page) {
  return page.evaluate(() => document.body.innerText);
}

async function run() {
  const browser = await pw.chromium.launch({
    executablePath: process.env.CLUSTRIVA_CHROME,
    args: ['--no-sandbox'],
    headless: true,
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('dialog', (d) => d.accept());
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await page.waitForTimeout(400);

    const jobs = (await apiGet(page, '/api/jobs')).body.jobs;
    const text = await bodyText(page);
    check('connected home leads with plain-language tasks', /What would you like to do\?/.test(text) && /Tidy a folder/.test(text), text.slice(0, 300));
    check('no fictional 3,842-group count in connected mode', !/3,842/.test(text));
    check('no sample dataset label in connected home', !/Sample dataset/.test(text));
    check('no demo-only action in connected home', !/Run authorized demo/.test(text));
    check('connected home offers the three main user tasks', /Find duplicate files/.test(text) && /Undo a change/.test(text));
    check('the app sidebar has no Design system entry', !(await page.locator('#side').getByText('Design system', { exact: false }).count()));
    check('recent activity reflects whether persisted jobs exist', jobs.length ? /Continue|Recent activity/.test(text) : /Your scans and changes will appear|return to your scans/i.test(text), `jobs=${jobs.length}`);
    check('no unsupported potential-savings figure is shown', !/Potential savings/.test(text));
    check('no page errors while rendering the connected dashboard', errors.length === 0, errors.join(' | '));

    await page.locator('[data-nav="jobs"]').first().click();
    await page.waitForTimeout(300);
    check('Activity navigation opens the recent activity screen', /Recent activity/.test(await bodyText(page)));
  } finally {
    await browser.close();
  }
  return evidence;
}

run()
  .then((result) => {
    fs.writeFileSync(process.env.CLUSTRIVA_EVIDENCE, JSON.stringify(result, null, 2));
    process.exit(0);
  })
  .catch((error) => {
    evidence.error = String(error && error.message || error);
    fs.writeFileSync(process.env.CLUSTRIVA_EVIDENCE, JSON.stringify(evidence, null, 2));
    console.error(evidence.error);
    process.exit(1);
  });
