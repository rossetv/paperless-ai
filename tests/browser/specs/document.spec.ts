import type { Locator, Page } from '@playwright/test';
import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, isPhone, signIn, test } from '../support/app';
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

/** Whether a tap 22px above, below, left and right of the control's middle still lands on it. */
async function takesFingerTap(control: Locator): Promise<boolean> {
  return control.evaluate((el, reach) => {
    // Clear of the document's bar floating at the foot of the screen.
    el.scrollIntoView({ block: 'center' });
    const box = el.getBoundingClientRect();
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    return [
      [x, y - reach],
      [x, y + reach],
      [x - reach, y],
      [x + reach, y],
    ].every(([atX, atY]) => {
      const hit = document.elementFromPoint(atX as number, atY as number);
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

test('on the narrowest phone each control in the bar takes a fingertip', async ({ page }, testInfo) => {
  test.skip(!(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)), 'A mouse needs no fingertip targets.');
  await page.setViewportSize({ width: 320, height: page.viewportSize()?.height ?? 852 });
  await openCited(page);
  await expect(page.getByText('1 of 3')).toBeVisible();
  const controls: Record<string, Locator> = {
    previous: page.getByRole('button', { name: 'Previous passage' }),
    next: page.getByRole('button', { name: 'Next passage' }),
    copy: page.getByRole('button', { name: 'Copy' }),
    page: page.getByRole('radio', { name: 'Page' }),
    text: page.getByRole('radio', { name: 'Text' }),
  };
  const small: string[] = [];
  for (const [name, control] of Object.entries(controls)) {
    if (!(await takesFingerTap(control))) small.push(name);
  }
  await capture(page, testInfo, 'bar controls');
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

const clause = (n: number): string =>
  `Clause ${n}. The tenant shall keep the premises in good repair and return them at the end of the term ` +
  `in the condition recorded in the inventory, fair wear and tear excepted. Schedule ${n} lists the fixtures covered by this clause.`;

/** Opens the long tenancy agreement as an answer that cited three of its clauses would. */
async function openCited(page: Page, slowText = false): Promise<void> {
  const populated = stage('populated');
  const found = await page.request.get(`${populated.url}/api/documents?query=${encodeURIComponent('Tenancy agreement')}`);
  const id = ((await found.json()) as { documents: { id: number }[] }).documents[0]?.id;
  expect(id).toBeDefined();
  await page.goto(`${populated.url}/document/${id}?cite=1`);
  await expect(page.getByRole('heading', { name: /Tenancy agreement/ })).toBeVisible();
  // A reload that cuts a request short is logged as an error in WebKit.
  await page.waitForLoadState('networkidle');
  await page.evaluate(
    (passages) => history.replaceState({ usr: { passages }, key: 'cited', idx: 0 }, ''),
    [{ text: clause(5) }, { text: clause(30) }, { text: clause(55) }],
  );
  if (slowText) await slowDownText(page);
  await page.reload();
}

async function slowDownText(page: Page): Promise<void> {
  await page.route(/\/api\/documents\/\d+\/text/, async (route) => {
    await new Promise((r) => setTimeout(r, 2000));
    await route.continue();
  });
}

/** The glass bar the Page/Text switch sits in. */
const barOf = (page: Page): Locator => page.getByRole('radiogroup').locator('xpath=..');

async function box(of: Locator): Promise<{ x: number; y: number; width: number; height: number }> {
  const found = await of.boundingBox();
  expect(found).toBeTruthy();
  return found ?? { x: 0, y: 0, width: 0, height: 0 };
}

test('switching between Page and Text leaves the switch and the sheet where they were', async ({ page }) => {
  await slowDownText(page);
  await openFromLibrary(page, 'Eye test results');
  const pill = page.getByRole('radiogroup');
  // The sheet is the last thing after the bar the switch sits in.
  const sheet = barOf(page).locator('xpath=following-sibling::*').last();
  const measure = async () => {
    const pillBox = await box(pill);
    const sheetBox = await box(sheet);
    return { pillX: pillBox.x, pillY: pillBox.y, top: sheetBox.y, height: sheetBox.height };
  };
  await expect(page.getByRole('radio', { name: 'Page' })).toHaveAttribute('aria-checked', 'true');
  await page.waitForTimeout(600);
  const onPage = await measure();
  await page.getByRole('radio', { name: 'Text' }).click();
  await expect(page.getByText('Loading the text')).toBeVisible();
  const loading = await measure();
  await expect(page.getByRole('button', { name: 'Copy' })).toBeVisible();
  await page.waitForTimeout(600);
  const onText = await measure();
  for (const then of [loading, onText]) {
    expect(Math.abs(then.pillX - onPage.pillX)).toBeLessThan(1);
    expect(Math.abs(then.pillY - onPage.pillY)).toBeLessThan(1);
    expect(Math.abs(then.top - onPage.top)).toBeLessThan(1);
    expect(Math.abs(then.height - onPage.height)).toBeLessThan(2);
  }
});

test('the switch stays put while a cited document’s text and passage steps arrive', async ({ page }) => {
  await openCited(page, true);
  const pill = page.getByRole('radiogroup');
  await expect(pill).toBeVisible();
  await expect(page.getByText('Loading the text')).toBeVisible();
  const before = await box(pill);
  await expect(page.getByText('1 of 3')).toBeVisible();
  const after = await box(pill);
  expect(Math.abs(after.x - before.x)).toBeLessThan(1);
});

for (const cited of [false, true]) {
  test(`on Page the switch's bar holds no empty room (${cited ? 'several passages cited' : 'nothing cited'})`, async ({ page }, testInfo) => {
    if (cited) {
      await openCited(page);
      await expect(page.getByText('1 of 3')).toBeVisible();
      await page.getByRole('radio', { name: 'Page' }).click();
    } else {
      await openFromLibrary(page, 'Eye test results');
    }
    await expect(page.getByRole('radio', { name: 'Page' })).toHaveAttribute('aria-checked', 'true');
    const pill = await box(page.getByRole('radiogroup'));
    const bar = await box(barOf(page));
    await capture(page, testInfo, 'page view bar');
    // The bar is the switch and its padding, nothing more.
    expect(pill.x - bar.x).toBeLessThan(8);
    expect(bar.x + bar.width - (pill.x + pill.width)).toBeLessThan(8);
  });
}

// Phones down to the narrowest still sold, and the project's own width.
for (const narrower of [0, 360, 320]) {
  test(`with several passages cited the bar fits inside the document’s column, before and after copying (${narrower || 'project'} wide)`, async ({ page, context }, testInfo) => {
    if (narrower > 0) {
      test.skip(!isPhone(testInfo), 'Only phones come this narrow.');
      await page.setViewportSize({ width: narrower, height: page.viewportSize()?.height ?? 852 });
    }
    await openCited(page, true);
    const pill = page.getByRole('radiogroup');
    await expect(page.getByText('Loading the text')).toBeVisible();
    const before = await box(pill);
    await expect(page.getByText('1 of 3')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Copy' })).toBeVisible();
    const fits = async (): Promise<void> => {
      const bar = await box(barOf(page));
      const column = await box(barOf(page).locator('xpath=..'));
      const now = await box(pill);
      expect(bar.x).toBeGreaterThanOrEqual(column.x - 0.5);
      expect(bar.x + bar.width).toBeLessThanOrEqual(column.x + column.width + 0.5);
      // The switch sits inside the bar, where it stood before the steps and Copy came.
      expect(now.x + now.width).toBeLessThanOrEqual(bar.x + bar.width + 0.5);
      expect(Math.abs(now.x - before.x)).toBeLessThan(1);
    };
    await capture(page, testInfo, 'cited bar');
    await fits();
    await expectNoSidewaysScroll(page);

    if (testInfo.project.name.startsWith('chromium')) {
      await context.grantPermissions(['clipboard-read', 'clipboard-write']);
      await page.getByRole('button', { name: 'Copy' }).click();
      await expect(page.getByRole('button', { name: 'Copied' })).toBeVisible();
      await fits();
    }
  });
}
