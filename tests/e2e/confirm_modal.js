// Helpers for the in-app confirmation modal (#cl-confirm-layer) shared by the Chromium journeys.
// Journeys must fail if a native browser dialog (alert/confirm/prompt) appears: typed confirmations are gone.

function guardNativeDialogs(page, sink) {
  page.on('dialog', async (dialog) => {
    sink.push(`${dialog.type()}: ${dialog.message()}`);
    await dialog.dismiss();
  });
}

function trackPosts(page, pattern) {
  const posts = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && pattern.test(request.url())) posts.push(request.url());
  });
  return posts;
}

async function waitForModal(page) {
  const layer = page.locator('#cl-confirm-layer');
  await layer.waitFor({ state: 'visible', timeout: 15000 });
  return layer;
}

async function modalText(page) {
  return (await waitForModal(page)).innerText();
}

async function cancelModal(page) {
  await waitForModal(page);
  await page.locator('#cl-confirm-cancel').click();
  await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 15000 });
}

// A deliberate Confirm click. Waits for the modal to close, which only happens after the server answered.
async function confirmModal(page, { dblclick = false } = {}) {
  await waitForModal(page);
  if (dblclick) await page.locator('#cl-confirm-ok').dblclick();
  else await page.locator('#cl-confirm-ok').click();
  await page.locator('#cl-confirm-layer').waitFor({ state: 'detached', timeout: 120000 });
}

// Confirm, expecting the server to refuse: the modal stays open and shows the real backend message.
// Returns the error text shown inside the modal. The caller then cancels the modal.
async function confirmExpectingError(page) {
  await waitForModal(page);
  await page.locator('#cl-confirm-ok').click();
  const error = page.locator('#cl-confirm-error');
  await error.waitFor({ state: 'visible', timeout: 120000 });
  return error.innerText();
}

module.exports = { guardNativeDialogs, trackPosts, waitForModal, modalText, cancelModal, confirmModal, confirmExpectingError };
