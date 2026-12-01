const fs = require('fs');

async function verifySimilarSelection(page, kind, source, before, check) {
  const boxes = page.locator(`input[data-cl-similar^="${kind}:"]`);
  const action = page.locator(`[data-act="ux:local:set-aside:${kind}"]`);
  check('similar groups start unchecked',
    await boxes.count() > 0 && await boxes.evaluateAll(items => items.every(item => !item.checked)));
  check('Set aside is unavailable until a group is ticked', await action.isDisabled());

  const card = page.locator('.cl-dup-row').first();
  await card.locator('input[data-cl-similar]').check();
  await card.getByRole('combobox', { name: 'File to keep' }).click();
  const members = await card.getByRole('option').locator('span').allTextContents();
  const alternate = card.getByRole('option', { selected: false }).first();
  const keeper = await alternate.locator('span').innerText();
  await alternate.click();

  await action.click();
  await page.locator('#cl-confirm-cancel').click();
  check('cancellation leaves all files in place',
    JSON.stringify(fs.readdirSync(source).sort()) === JSON.stringify(before));
  await action.click();
  await page.locator('#cl-confirm-ok').click();
  const undo = page.locator('.cl-success [data-act^="ux:local:restore:"]');
  await undo.waitFor({ timeout: 30000 });
  const expectedRemaining = before.filter(name => name === keeper || !members.includes(name));
  check('only the selected group’s extra files were set aside', expectedRemaining.length < before.length &&
    JSON.stringify(fs.readdirSync(source).sort()) === JSON.stringify(expectedRemaining));
  await undo.click();
  await page.locator('#cl-confirm-ok').click();
  await page.waitForFunction(() => /files? restored/.test(document.querySelector('.cl-success')?.innerText || ''));
  check('Undo restored every file',
    JSON.stringify(fs.readdirSync(source).sort()) === JSON.stringify(before));
}

module.exports = { verifySimilarSelection };
