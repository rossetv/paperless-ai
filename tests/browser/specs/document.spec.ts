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

test('on a phone a short text sits on a sheet that fits it, not on a full empty page', async ({ page }, testInfo) => {
  test.skip(!isPhone(testInfo), 'the sheet keeps its page shape on wider screens');
  await openFromLibrary(page, 'Eye test results');
  await page.getByRole('radio', { name: 'Text' }).click();
  const sheet = page.locator('article');
  await expect(sheet).toContainText('Clearview Opticians. Eye test on');
  const box = await sheet.boundingBox();
  expect(box).not.toBeNull();
  if (box) expect(box.height).toBeLessThan(box.width * 1.4142 * 0.7);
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

for (const [title, scrolled, narrower] of [
  ['Eye test results', 0, 0],
  ['Tenancy agreement with full schedules', 1500, 0],
  ['Eye test results', 0, 320],
] as const) {
  test(`when copying is refused the button says so, and nothing covers the title (${title}, scrolled ${scrolled}px, ${narrower || 'project'} wide)`, async ({ page }, testInfo) => {
    if (narrower > 0) {
      test.skip(!isPhone(testInfo), 'Only phones come this narrow.');
      await page.setViewportSize({ width: narrower, height: page.viewportSize()?.height ?? 852 });
    }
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
    const heading = page.getByRole('heading', { level: 1 });
    const before = scrolled === 0 ? await heading.evaluate((el) => {
      const r = el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(r.x + 4, r.y + r.height / 2));
    }) : false;
    await copy.click();
    // In words anyone can read, with what to do instead, even where Copy is otherwise an icon alone.
    const words = page.getByText("Couldn't copy", { exact: true });
    await expect(words).toBeVisible();
    await expect(words.locator('..')).toHaveCSS('opacity', '1');
    await expect(page.getByText('Select the text', { exact: true })).toBeVisible();
    // In the colour of a fault, once its colour has eased in.
    await expect(words).toHaveCSS('color', 'rgb(255, 129, 112)');
    await expect(page.getByRole('status').filter({ hasText: 'select the text instead' })).toBeAttached();
    await capture(page, testInfo, 'copy refused');
    // No notice floats over the page: the title is still what a tap on it reaches.
    await expect(page.getByRole('alert')).toHaveCount(0);
    if (scrolled === 0) {
      const after = await heading.evaluate((el) => {
        const r = el.getBoundingClientRect();
        return [0.05, 0.5, 0.95].every((at) => el.contains(document.elementFromPoint(r.x + r.width * at, r.y + r.height / 2)));
      });
      expect(before).toBe(true);
      expect(after).toBe(true);
    }
    // Wholly on screen, never clipped by the bar around it.
    const callout = page.locator('[aria-hidden="true"]').filter({ has: words });
    const box = await callout.boundingBox();
    const view = page.viewportSize();
    expect(box && view).toBeTruthy();
    if (!box || !view) return;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(view.width);
    expect(box.y).toBeGreaterThanOrEqual(0);
    expect(box.y + box.height).toBeLessThanOrEqual(view.height);
    // Drawn on top and not clipped: made hittable for a moment, a point on it finds it.
    expect(await callout.evaluate((el) => {
      const host = el as HTMLElement;
      host.style.pointerEvents = 'auto';
      const r = host.getBoundingClientRect();
      const found = [0.1, 0.5, 0.9].every((at) => host.contains(document.elementFromPoint(r.x + r.width * at, r.y + r.height / 2)));
      host.style.pointerEvents = '';
      return found;
    })).toBe(true);
    await expect(words).toBeHidden({ timeout: 8000 });
  });
}

test('a refused Copy leaves every control in the document bar where it stood, and at rest its word is level with its icon', async ({ page }, testInfo) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: () => Promise.reject(new Error('refused')) } });
    document.execCommand = () => false;
  });
  await openFromLibrary(page, 'Eye test results');
  await page.getByRole('radio', { name: 'Text' }).click();
  const copy = page.getByRole('button', { name: 'Copy' });
  await expect(copy).toBeVisible();
  const boxes = () => page.locator('button, [role="radio"]').evaluateAll((els) =>
    els.map((el) => {
      const r = el.getBoundingClientRect();
      return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)];
    }),
  );
  const before = await boxes();
  const level = await copy.evaluate((el) => {
    const middle = (node: Element) => {
      const r = node.getBoundingClientRect();
      return r.top + r.height / 2;
    };
    const word = Array.from(el.querySelectorAll('span')).find((n) => n.textContent === 'Copy');
    const icon = el.querySelector('svg');
    return word && icon ? Math.abs(middle(word) - middle(icon)) : -1;
  });
  expect(level).toBeGreaterThanOrEqual(0);
  expect(level).toBeLessThanOrEqual(1);
  await copy.click();
  await expect(page.getByText("Couldn't copy", { exact: true }).locator('..')).toHaveCSS('opacity', '1');
  await capture(page, testInfo, 'copy refused bar');
  expect(await boxes()).toEqual(before);
});

test('with Paperless down the text view shows the saved text, and the only console noise is the browser noting each refused fetch', async ({ page, problems }) => {
  // The browser itself logs every 502 it is handed; the app handles each and logs nothing of its own.
  problems.allow(/the server responded with a status of 502/);
  const down = stage('paperless-down');
  await signIn(page, down, user(down, 'admin'));
  const found = await page.request.get(`${down.url}/api/documents?query=${encodeURIComponent('Eye test')}`);
  const id = ((await found.json()) as { documents: { id: number }[] }).documents[0]?.id;
  expect(id).toBeDefined();
  await page.goto(`${down.url}/library/document/${id}`);
  await page.getByRole('radio', { name: 'Text' }).click();
  await expect(page.getByText('Paperless can’t be reached, so this is the text saved in the search index.')).toBeVisible();
  await expect(page.getByText(/Clearview Opticians\. Eye test on/)).toBeVisible();
});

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

test('switching between Page and Text leaves the switch and the sheet where they were', async ({ page }, testInfo) => {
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
    // A phone's text sheet is as tall as its text, so only a wider screen keeps the page's height.
    if (!isPhone(testInfo)) expect(Math.abs(then.height - onPage.height)).toBeLessThan(2);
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
    const steps = await box(page.getByRole('button', { name: 'Previous passage' }));

    if (testInfo.project.name.startsWith('chromium')) {
      await context.grantPermissions(['clipboard-read', 'clipboard-write']);
      await page.getByRole('button', { name: 'Copy' }).click();
      await expect(page.getByRole('button', { name: 'Copied' })).toBeVisible();
      await fits();
    }

    // A refused copy says so beside the button, and the bar still fits.
    await page.evaluate(() => {
      Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
      document.execCommand = () => false;
    });
    await page.getByRole('button', { name: /^Cop(y|ied)$/ }).click();
    await expect(page.getByText("Couldn't copy", { exact: true })).toBeVisible();
    // The passage steps stay where the finger left them.
    const phone = (page.viewportSize()?.width ?? 0) < 440;
    await expect(page.getByRole('status').filter({ hasText: /select the text/i })).toHaveCount(1);
    await capture(page, testInfo, 'cited bar, copy refused');
    await fits();
    await expectNoSidewaysScroll(page);
    if (phone) {
      const now = await box(page.getByRole('button', { name: 'Previous passage' }));
      expect(Math.abs(now.x - steps.x)).toBeLessThan(1);
      expect(Math.abs(now.y - steps.y)).toBeLessThan(1);
    }
  });
}
