// Dependency install UI in Chromium (RC4). Driven by tests/test_install_ui_e2e.py.
// The page is the real one. /api/status is rewritten to describe a packaged build (pip installs unavailable) and
// /api/install is answered by a stand-in that reports a failed install, so no package manager is ever run.
const fs = require('fs');
const path = require('path');
const pw = require(process.env.CLUSTRIVA_PW || 'playwright-core');
const { guardNativeDialogs, trackPosts, modalText, cancelModal, confirmModal } = require('./confirm_modal');

const evidence = { checks: [], started: new Date().toISOString() };
function check(name, ok, detail = '') {
  evidence.checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });
  if (!ok) throw new Error(`CHECK FAILED: ${name} ${detail}`);
}

const RAW_FAILURE = 'No package found matching input criteria. 0x8a150014 (stand-in output)';

async function run() {
  const browser = await pw.chromium.launch({ executablePath: process.env.CLUSTRIVA_CHROME, args: ['--no-sandbox'], headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    const nativeDialogs = [];
    guardNativeDialogs(page, nativeDialogs);
    const installPosts = trackPosts(page, /\/api\/install$/);
    let videoHelperInstalled = false;
    let installCanFinish = false;
    let macWithoutChromaprint = false;
    await page.route('**/api/status', async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      if (macWithoutChromaprint) body.platform = 'darwin';
      body.dependencies = { ffmpeg: videoHelperInstalled, ffprobe: videoHelperInstalled, chromaprint_fpcalc: !macWithoutChromaprint, pillow: true, imagehash: false, opencv: false };
      const packaged = 'This library cannot be installed from the packaged Clustriva app. Clustriva works without it, or you can install it in a development environment.';
      body.installers = {
        ffmpeg: { available: true, reason: '' }, chromaprint: { available: true, reason: '' },
        pillow: { available: false, reason: packaged }, imagehash: { available: false, reason: packaged }, opencv: { available: false, reason: packaged },
      };
      await route.fulfill({ response, json: body });
    });
    await page.route('**/api/install', async (route) => {
      const job = { id: 'standin', tool: 'ffmpeg', status: installCanFinish ? 'running' : 'failed', message: installCanFinish ? '' : RAW_FAILURE };
      await route.fulfill({ json: { job } });
    });
    await page.route('**/api/installation/standin', async (route) => {
      videoHelperInstalled = true;
      await route.fulfill({ json: { job: { id: 'standin', tool: 'ffmpeg', status: 'completed' } } });
    });
    await page.goto(process.env.CLUSTRIVA_URL, { waitUntil: 'load' });
    await page.waitForFunction(() => document.getElementById('demo-chip')?.textContent.includes('Local engine active'), null, { timeout: 15000 });
    await page.locator('[data-nav="settings"]').first().click();
    await page.waitForSelector('.cl-dep[data-tool="ffmpeg"]');
    await page.locator('details[data-ui-details="settings-addons"] > summary').click();

    const card = (name) => page.locator(`.cl-dep[data-tool="${name}"]`);
    for (const name of ['imagehash', 'opencv']) {
      const c = card(name);
      check(`${name}: an unavailable install shows an explanation, not an Install button`, (await c.getByRole('button', { name: 'Install' }).count()) === 0 && /Not available in this build/.test(await c.innerText()), await c.innerText());
      check(`${name}: the card says what the library is for`, /Optional\. No current Clustriva feature needs it\./.test(await c.innerText()));
    }
    check('ffmpeg: a supported install is still offered', (await card('ffmpeg').getByRole('button', { name: 'Install' }).count()) === 1);
    check('installed tools offer no Install button', (await card('chromaprint_fpcalc').getByRole('button', { name: 'Install' }).count()) === 0 && (await card('pillow').getByRole('button', { name: 'Install' }).count()) === 0);

    // Layout: Quit lives in its own Application section, outside Add-ons.
    check('Quit is in Application, outside Add-ons', (await page.locator('.cl-app .cl-exit').count()) === 1 && (await page.locator('.cl-dep .cl-exit').count()) === 0);
    check('the add-on list carries no scan-status text', !/Scan is read-only|No files were deleted/.test(await page.locator('#cl-live-holder').innerText()));

    // Supported install: the modal confirms it; opening or cancelling sends nothing.
    await card('ffmpeg').getByRole('button', { name: 'Install' }).click();
    const text = await modalText(page);
    check('the install modal names the tool and says Windows may ask for permission', /Install on this computer\?/.test(text) && /ffmpeg/.test(text) && /permission/i.test(text), text);
    check('opening the install modal started nothing', installPosts.length === 0);
    await cancelModal(page);
    check('cancelling the install modal started nothing', installPosts.length === 0);

    // A failed install is shown as a readable alert; the raw output sits behind Technical details.
    await card('ffmpeg').getByRole('button', { name: 'Install' }).click();
    await confirmModal(page);
    const alert = page.locator('.cl-install-result[role=alert]');
    await alert.waitFor({ state: 'visible', timeout: 10000 });
    const alertText = await alert.innerText();
    check('a failed install is explained in plain language', /The installation did not complete\. Nothing else was changed\./.test(alertText), alertText);
    check('the raw command output is not dumped into the visible alert', !alertText.includes('0x8a150014'), alertText);
    check('technical details are available on request', (await alert.locator('details').count()) === 1 && (await alert.locator('details').getAttribute('open')) === null);
    await alert.locator('summary').click();
    check('opening Technical details shows the raw output', (await alert.innerText()).includes('0x8a150014'));
    check('exactly one install request was sent', installPosts.length === 1, String(installPosts.length));

    installCanFinish = true;
    await page.locator('[data-nav="videos"]').click();
    await page.locator('#cl-live-holder').getByRole('button', { name: 'Install', exact: true }).click();
    await confirmModal(page);
    await page.locator('#cl-live-holder').getByRole('button', { name: 'Choose a folder' }).waitFor();
    check('an inline install unlocks the media screen without leaving it', await page.locator('[data-nav="videos"][aria-current="page"]').count() === 1);
    check('the media screen shows installation completion', /Installation finished/.test(await page.locator('.cl-install-result').innerText()));
    await page.screenshot({ path: path.join(process.env.CLUSTRIVA_OUT || '.', 'settings_dependencies.png'), fullPage: true });

    macWithoutChromaprint = true;
    await page.route('**/api/folders', route => route.fulfill({ json: { folders: [
      { name: 'Movies', path: process.env.CLUSTRIVA_OUT }
    ] } }));
    await page.reload();
    await page.waitForFunction(() => document.documentElement.dataset.connected === 'true');
    await page.locator('[data-nav="music"]').click();
    check('macOS music explains how to install its missing helper',
      /brew install chromaprint/.test(await page.locator('#cl-live-holder').innerText()));
    check('macOS music does not offer a Windows installer',
      await page.locator('#cl-live-holder').getByRole('button', { name: 'Install', exact: true }).count() === 0);
    await page.locator('[data-nav="videos"]').click();
    check('the macOS video view offers the Movies folder shortcut',
      await page.locator('[data-act="ux:local:quick:video:Movies"]').isVisible());

    check('no native dialog or typed confirmation appeared', nativeDialogs.length === 0, nativeDialogs.join(' | '));
    check('no page errors', errors.length === 0, errors.join(' | '));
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
