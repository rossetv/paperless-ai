import type { Page } from '@playwright/test';
import { expect, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

type Box = { left: number; right: number } | null;

/** The horizontal extent of what `selector` matches, or null when it is not on view. */
function extent(page: Page, selector: string): Promise<Box> {
  return page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (el === null || !el.checkVisibility({ visibilityProperty: true, opacityProperty: true })) return null;
    const r = el.getBoundingClientRect();
    return { left: r.left, right: r.right };
  }, selector);
}

const WORDMARK = 'header a[href="/"]';
const NAV = 'nav[aria-label="Main"]';

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
});

test('a document opened from the Library starts at its top', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'the wide layouts are where the heading sat below the fold');
  for (const width of [820, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`${stage('populated').url}/library`);
    await expect(page.getByText('2,421 documents')).toBeVisible();
    await page.locator('main a[href*="/document/"]').first().click();
    await expect(page).toHaveURL(/\/library\/document\/\d+/);
    await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
    expect(await page.evaluate(() => window.scrollY), `scrolled at ${width}px`).toBe(0);
  }
});

test('on a phone every page title starts at the same margin as the wordmark', async ({ page }, testInfo) => {
  test.skip(!isPhone(testInfo), 'a phone has one margin; wide layouts centre their columns');
  const base = stage('populated').url;
  const paths = ['/', '/library', '/index', '/settings', '/settings/paperless', '/settings/ai', '/settings/reading', '/settings/sorting', '/settings/search', '/settings/system', '/settings/users', '/settings/keys', '/settings/account'];
  const mark = await extent(page, WORDMARK);
  expect(mark).not.toBeNull();
  for (const path of paths) {
    await page.goto(`${base}${path}`);
    const title = page.getByRole('heading', { level: 1 }).first();
    await expect(title).toBeVisible();
    await expect.poll(async () => Math.round((await extent(page, 'main h1'))?.left ?? -1), { message: path }).toBe(Math.round(mark?.left ?? 0));
  }
});

test('the wordmark never sits under the nav or a document, at any width', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'widths are stepped by hand from one project');
  test.slow();
  const base = stage('populated').url;
  await page.goto(`${base}/library`);
  await expect(page.getByText('2,421 documents')).toBeVisible();
  const documentPath = await page.locator('main a[href*="/document/"]').first().getAttribute('href');

  for (const path of ['/library', documentPath ?? '']) {
    await page.goto(`${base}${path}`);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    for (let width = 600; width <= 1100; width += 20) {
      await page.setViewportSize({ width, height: 900 });
      await expect
        .poll(async () => {
          // A row fading in after the resize is still invisible: measure once it has arrived.
          const moving = await page.evaluate(
            (sels) => sels.some((sel) => document.querySelector(sel)?.getAnimations({ subtree: true }).some((a) => a.playState === 'running')),
            ['header', NAV],
          );
          if (moving) return 'moving';
          const mark = await extent(page, WORDMARK);
          if (mark === null) return 'clear';
          // The nav only shares the row on wide layouts; on a phone it floats along the bottom.
          const nav = width >= 700 ? await extent(page, NAV) : null;
          if (nav !== null && mark.right > nav.left) return `nav at ${nav.left}, wordmark ends ${mark.right}`;
          const column = path === '/library' ? null : await extent(page, 'main h1');
          if (column !== null && mark.right > column.left) return `document at ${column.left}, wordmark ends ${mark.right}`;
          return 'clear';
        }, { message: `${path} at ${width}px` })
        .toBe('clear');
    }
  }
});
