import type { Locator, Page } from '@playwright/test';
import { apiAs, expect, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

// The widths under a current phone's, on the one phone browser that has them.
test.skip(({ browserName, viewport }) => browserName !== 'webkit' || viewport?.width !== 393, 'run once, from the WebKit phone project');

// How far from its centre a tap still lands on the control, across and down.
async function touchArea(control: Locator): Promise<{ width: number; height: number }> {
  return control.evaluate((el) => {
    const box = el.getBoundingClientRect();
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    const lands = (dx: number, dy: number): boolean => {
      const hit = document.elementFromPoint(x + dx, y + dy);
      return hit !== null && el.contains(hit);
    };
    const reach = (dx: number, dy: number): number => {
      let steps = 0;
      while (steps < 60 && lands(dx * (steps + 1), dy * (steps + 1))) steps++;
      return steps;
    };
    return { width: reach(-1, 0) + reach(1, 0) + 1, height: reach(0, -1) + reach(0, 1) + 1 };
  });
}

async function box(locator: Locator): Promise<{ left: number; right: number; top: number; bottom: number }> {
  const found = await locator.boundingBox();
  if (found === null) throw new Error('not on screen');
  return { left: found.x, right: found.x + found.width, top: found.y, bottom: found.y + found.height };
}

const WIDTHS = [320, 360];

for (const state of ['paperless-down', 'rebuilding'] as const) {
  for (const width of WIDTHS) {
    test(`at ${width} px the index status ${state === 'rebuilding' ? 'while rebuilding' : 'with Paperless down'} crowds neither the wordmark nor the account button`, async ({ page, playwright }) => {
      await page.setViewportSize({ width, height: 800 });
      const where = stage(state);
      await signIn(page, where, user(where, 'admin'));
      if (state === 'paperless-down') {
        // The indexer notices the outage at its next cycle: ask for one now.
        const api = await apiAs(playwright, where, user(where, 'admin'));
        expect((await api.post('/api/reconcile')).ok()).toBe(true);
        await api.dispose();
      }
      await page.goto(`${where.url}/index`);
      const pill = page.locator('header [role="status"] a');
      await expect(pill).toBeVisible({ timeout: 20_000 });
      const [brand, status, account] = await Promise.all([
        box(page.locator('header a[href="/"]')),
        box(pill),
        box(page.locator('header button[aria-label$="account menu"]')),
      ]);
      expect(brand.right, 'wordmark clear of the status').toBeLessThanOrEqual(status.left);
      expect(status.right, 'status clear of the account button').toBeLessThanOrEqual(account.left);
      expect(account.right, 'account button on screen').toBeLessThanOrEqual(width);
      expect(brand.left).toBeGreaterThanOrEqual(0);
      // A fingertip needs 44px each way, and its target must not run into the account button's.
      const area = await touchArea(pill);
      expect(area.width).toBeGreaterThanOrEqual(44);
      expect(area.height).toBeGreaterThanOrEqual(44);
      const accountArea = await touchArea(page.locator('header button[aria-label$="account menu"]'));
      expect(accountArea.width).toBeGreaterThanOrEqual(44);
      await expect(pill).toHaveAccessibleName(/Waiting for Paperless|Rebuilding index/);
      if (width === 320) {
        // The 44px targets, not the 36px shapes, are what a thumb has to tell apart.
        const grown = (b: { left: number; right: number }): { left: number; right: number } => {
          const extra = Math.max(0, 44 - (b.right - b.left)) / 2;
          return { left: b.left - extra, right: b.right + extra };
        };
        expect(grown(account).left - grown(status).right, 'gap between the two targets').toBeGreaterThanOrEqual(8);
      }
    });
  }
}

// From 700 px the nav shares the top row with the wordmark and the status: none may cover another.
for (const state of ['paperless-down', 'rebuilding'] as const) {
  for (const width of [700, 800, 960, 1000, 1440]) {
    test(`at ${width} px the nav stays clear of the index status ${state === 'rebuilding' ? 'while rebuilding' : 'with Paperless down'}`, async ({ page, playwright }) => {
      await page.setViewportSize({ width, height: 800 });
      const where = stage(state);
      await signIn(page, where, user(where, 'admin'));
      if (state === 'paperless-down') {
        const api = await apiAs(playwright, where, user(where, 'admin'));
        expect((await api.post('/api/reconcile')).ok()).toBe(true);
        await api.dispose();
      }
      await page.goto(`${where.url}/index`);
      const pill = page.locator('header [role="status"] a');
      await expect(pill).toBeVisible({ timeout: 20_000 });
      const [nav, status, account] = await Promise.all([
        box(page.locator('nav[aria-label="Main"]')),
        box(pill),
        box(page.locator('header button[aria-label$="account menu"]')),
      ]);
      expect(nav.right, 'nav clear of the status').toBeLessThanOrEqual(status.left);
      expect(status.right, 'status clear of the account button').toBeLessThanOrEqual(account.left);
      await expect(pill).toHaveAccessibleName(/Waiting for Paperless|Rebuilding index/);
    });
  }
}

test('a Library row that was tapped carries no underline when the person comes back to it', async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  await page.goto(`${populated.url}/library`);
  const row = (page: Page): Locator => page.getByRole('link', { name: /./ }).filter({ has: page.locator('time') }).first();
  await expect(row(page)).toBeVisible();
  const line = (): Promise<string> => row(page).evaluate((el) => getComputedStyle(el).textDecorationLine);
  await row(page).tap();
  await expect(page).toHaveURL(/\/library\/document\//);
  await page.goBack();
  await expect(row(page)).toBeVisible();
  expect(await line()).toBe('none');
  const titles = await row(page).locator('*').evaluateAll((els) => els.map((el) => getComputedStyle(el).textDecorationLine));
  expect(titles.every((value) => value === 'none')).toBe(true);
});

// The longest words each kind of problem puts in the pill, at every width the nav shares the row.
const LONGEST = {
  'Index offline': { health: 'down', daemons: [] },
  'Some workers stopped': { health: 'degraded', daemons: [] },
  'Rebuilding index 100%': { health: 'ok', daemons: [], rebuilding: '2026-12-15T09:00:00Z', sync_progress: { done: 5, total: 5 } },
} as const;

for (const [words, body] of Object.entries(LONGEST)) {
  for (const width of [700, 800, 960, 1000]) {
    test(`at ${width} px the nav stays clear of "${words}"`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      const where = stage('populated');
      await signIn(page, where, user(where, 'admin'));
      await page.route('**/api/index/status', async (route) => {
        const real = await route.fetch();
        await route.fulfill({ response: real, json: { ...(await real.json()), ...body } });
      });
      await page.goto(`${where.url}/index`);
      const pill = page.locator('header [role="status"] a');
      await expect(pill).toHaveAccessibleName(words);
      const [nav, status, account] = await Promise.all([
        box(page.locator('nav[aria-label="Main"]')),
        box(pill),
        box(page.locator('header button[aria-label$="account menu"]')),
      ]);
      expect(nav.right, 'nav clear of the status').toBeLessThanOrEqual(status.left);
      expect(status.right, 'status clear of the account button').toBeLessThanOrEqual(account.left);
    });
  }
}

// A wider fallback font must not push the pill into the nav: the label gives way with an ellipsis.
for (const width of [800, 900, 959, 960]) {
  test(`at ${width} px a wide font in the pill leaves the nav clear`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    const where = stage('populated');
    await signIn(page, where, user(where, 'admin'));
    await page.route('**/api/index/status', async (route) => {
      const real = await route.fetch();
      await route.fulfill({ response: real, json: { ...(await real.json()), ...LONGEST['Rebuilding index 100%'] } });
    });
    await page.goto(`${where.url}/index`);
    const pill = page.locator('header [role="status"] a');
    await expect(pill).toHaveAccessibleName('Rebuilding index 100%');
    await page.addStyleTag({ content: 'header [role="status"] a { font-family: Verdana, "Courier New", monospace !important; }' });
    const [nav, status, account] = await Promise.all([
      box(page.locator('nav[aria-label="Main"]')),
      box(pill),
      box(page.locator('header button[aria-label$="account menu"]')),
    ]);
    expect(nav.right, 'nav clear of the status').toBeLessThanOrEqual(status.left);
    expect(status.right, 'status clear of the account button').toBeLessThanOrEqual(account.left);
  });
}
