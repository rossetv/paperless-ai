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
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'text');

  if (testInfo.project.name.startsWith('chromium')) {
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await page.getByRole('button', { name: 'Copy' }).click();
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

for (const [title, scrolled] of [
  ['Eye test results', 0],
  ['Tenancy agreement with full schedules', 1500],
] as const) {
  test(`when copying is refused the notice shows on screen, clear of the bar (${title}, scrolled ${scrolled}px)`, async ({ page }, testInfo) => {
    await page.addInitScript(() => {
      Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
      document.execCommand = () => false;
    });
    await openFromLibrary(page, title);
    await page.getByRole('radio', { name: 'Text' }).click();
    const copy = page.getByRole('button', { name: 'Copy' });
    await expect(copy).toBeVisible();
    await page.evaluate((y) => window.scrollTo(0, y), scrolled);
    if (scrolled > 0) expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(scrolled / 2);
    await copy.click();
    const notice = page.getByRole('alert').filter({ hasText: 'select the text instead' });
    await expect(notice).toBeVisible();
    // Measure once it has settled, not while it drops in.
    await notice.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
    await capture(page, testInfo, 'copy refused');

    const bar = await copy.locator('xpath=..').boundingBox();
    const box = await notice.boundingBox();
    const view = page.viewportSize();
    expect(bar && box && view).toBeTruthy();
    if (!bar || !box || !view) return;
    // On a phone it is centred on the screen like every other notice, not on the bar it came from.
    if (view.width < 700) expect(Math.abs(box.x + box.width / 2 - view.width / 2)).toBeLessThan(2);
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.y).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(view.width);
    expect(box.y + box.height).toBeLessThanOrEqual(view.height);
    const apart = box.y + box.height <= bar.y || box.y >= bar.y + bar.height || box.x + box.width <= bar.x || box.x >= bar.x + bar.width;
    expect(apart).toBe(true);
  });
}

test('switching between Page and Text leaves the switch and the sheet where they were', async ({ page }) => {
  await openFromLibrary(page, 'Eye test results');
  const pill = page.getByRole('radiogroup');
  // The sheet is the last thing after the bar the switch sits in.
  const sheet = pill.locator('xpath=..').locator('xpath=following-sibling::*').last();
  const measure = async () => {
    const pillBox = await pill.boundingBox();
    const sheetBox = await sheet.boundingBox();
    expect(pillBox && sheetBox).toBeTruthy();
    return { pillX: pillBox?.x ?? 0, pillY: pillBox?.y ?? 0, top: sheetBox?.y ?? 0, height: sheetBox?.height ?? 0 };
  };
  await expect(page.getByRole('radio', { name: 'Page' })).toHaveAttribute('aria-checked', 'true');
  await page.waitForTimeout(600);
  const onPage = await measure();
  await page.getByRole('radio', { name: 'Text' }).click();
  await expect(page.getByRole('button', { name: 'Copy' })).toBeVisible();
  await page.waitForTimeout(600);
  const onText = await measure();
  expect(Math.abs(onText.pillX - onPage.pillX)).toBeLessThan(1);
  expect(Math.abs(onText.pillY - onPage.pillY)).toBeLessThan(1);
  expect(Math.abs(onText.top - onPage.top)).toBeLessThan(1);
  expect(Math.abs(onText.height - onPage.height)).toBeLessThan(2);
});

test('the switch stays put while a cited document’s text and passage steps arrive', async ({ page }) => {
  const populated = stage('populated');
  const found = await page.request.get(`${populated.url}/api/documents?query=${encodeURIComponent('Tenancy agreement')}`);
  const id = ((await found.json()) as { documents: { id: number }[] }).documents[0]?.id;
  const clause = (n: number): string =>
    `Clause ${n}. The tenant shall keep the premises in good repair and return them at the end of the term ` +
    `in the condition recorded in the inventory, fair wear and tear excepted. Schedule ${n} lists the fixtures covered by this clause.`;
  await page.goto(`${populated.url}/document/${id}?cite=1`);
  await expect(page.getByRole('heading', { name: /Tenancy agreement/ })).toBeVisible();
  await page.evaluate(
    (passages) => history.replaceState({ usr: { passages }, key: 'cited', idx: 0 }, ''),
    [{ text: clause(5) }, { text: clause(30) }, { text: clause(55) }],
  );
  // Slow the text so the switch is measured before and after it arrives.
  await page.route(/\/api\/documents\/\d+\/text/, async (route) => {
    await new Promise((r) => setTimeout(r, 2000));
    await route.continue();
  });
  await page.reload();
  const pill = page.getByRole('radiogroup');
  await expect(pill).toBeVisible();
  await expect(page.getByText('Loading the text')).toBeVisible();
  const before = await pill.boundingBox();
  await expect(page.getByText('1 of 3')).toBeVisible();
  const after = await pill.boundingBox();
  expect(before && after).toBeTruthy();
  expect(Math.abs((after?.x ?? 0) - (before?.x ?? 0))).toBeLessThan(1);
});
