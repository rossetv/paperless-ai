import type { Locator, Page } from '@playwright/test';
import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

const TOUCH = 44;

async function openFromLibrary(page: Page, title: string): Promise<void> {
  const populated = stage('populated');
  const found = await page.request.get(`${populated.url}/api/documents?query=${encodeURIComponent(title)}`);
  const id = ((await found.json()) as { documents: { id: number }[] }).documents[0]?.id;
  expect(id).toBeDefined();
  await page.goto(`${populated.url}/library/document/${id}`);
  await expect(page.getByRole('heading', { name: title })).toBeVisible();
}

/** Whether a tap 22px above and below the control's middle still lands on it. */
async function takesFingerTap(control: Locator): Promise<boolean> {
  return control.evaluate((el, reach) => {
    // Clear of the document's bar floating at the foot of the screen.
    el.scrollIntoView({ block: 'center' });
    const box = el.getBoundingClientRect();
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    return [y - reach, y + reach].every((at) => {
      const hit = document.elementFromPoint(x, at);
      return hit !== null && (hit === el || el.contains(hit));
    });
  }, TOUCH / 2 - 1);
}

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
});

test('a document shows its text in one tap, copies it, and opens the next on the text', async ({ page, context }, testInfo) => {
  await openFromLibrary(page, 'Eye test results');
  const textChoice = page.getByRole('radio', { name: 'Text' });
  await expect(page.getByRole('radio', { name: 'Page' })).toHaveAttribute('aria-checked', 'true');
  await expect(textChoice).toBeInViewport();
  await capture(page, testInfo, 'page');

  await textChoice.click();
  const sheet = page.locator('article');
  await expect(sheet).toContainText('Clearview Opticians. Eye test on');
  // The sheet is the text's own height, not an A4 page.
  expect((await sheet.boundingBox())?.height).toBeLessThan(450);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'text');

  if (testInfo.project.name.startsWith('chromium')) {
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await page.getByRole('button', { name: 'Copy the text' }).click();
    await expect(page.getByRole('button', { name: 'Copied' })).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(/^Clearview Opticians\. Eye test on/);
  }

  await openFromLibrary(page, 'Home insurance policy renewal');
  await expect(textChoice).toHaveAttribute('aria-checked', 'true');
  await expect(sheet).toContainText('Northwind Insurance');

  await page.getByRole('link', { name: 'Back to the library' }).click();
  await expect(page).toHaveURL(/\/library$/);
});

test('on a touch screen each of the document’s controls takes a fingertip', async ({ page }, testInfo) => {
  test.skip(!(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)), 'A mouse needs no fingertip targets.');
  await openFromLibrary(page, 'Home insurance policy renewal');
  const controls: Record<string, Locator> = {
    title: page.getByRole('button', { name: /^Edit title:/ }),
    sender: page.getByRole('button', { name: 'Northwind Insurance', exact: true }),
    type: page.getByRole('button', { name: 'Policy', exact: true }),
    date: page.getByRole('button', { name: /February 2026/ }),
    'tag remove': page.getByRole('button', { name: 'Remove Insurance' }),
    'add tag': page.getByRole('button', { name: 'Add tag' }),
    page: page.getByRole('radio', { name: 'Page' }),
    text: page.getByRole('radio', { name: 'Text' }),
  };
  const small: string[] = [];
  for (const [name, control] of Object.entries(controls)) {
    if (!(await takesFingerTap(control))) small.push(name);
  }
  await capture(page, testInfo, 'controls');
  expect(small).toEqual([]);
});
