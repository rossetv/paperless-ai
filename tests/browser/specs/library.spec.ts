import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  await page.goto(`${populated.url}/library`);
  await expect(page.getByRole('heading', { name: 'Library', level: 1 })).toBeVisible();
  await expect(page.getByText('2,421 documents')).toBeVisible();
});

const rows = (page: import('@playwright/test').Page) => page.getByRole('link', { name: /./ }).filter({ has: page.locator('time') });

test('a tag filter narrows the library and Clear all brings it back', async ({ page }, testInfo) => {
  await page.getByRole('button', { name: 'Filters' }).click();
  const sheet = page.getByRole('dialog', { name: 'Filters' });
  await sheet.getByRole('button', { name: /^Receipt/ }).click();
  await capture(page, testInfo, 'filters');
  await sheet.getByRole('button', { name: 'Apply' }).click();

  await expect(sheet).toBeHidden();
  await expect(page.getByText('482 matching documents')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Remove Receipt' })).toBeVisible();
  await expect(page).toHaveURL(/tag=/);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'filtered');

  await page.getByRole('button', { name: 'Clear all' }).click();
  await expect(page.getByText('2,421 documents')).toBeVisible();
  await expect(page).not.toHaveURL(/tag=/);
});

test('the kind menu and the search box narrow the library', async ({ page }, testInfo) => {
  // Phones have the kind in the Filters sheet, not in the bar.
  if (!isPhone(testInfo)) {
    await page.getByRole('button', { name: 'All kinds' }).click();
    await page.getByRole('menuitemradio', { name: /^Contract/ }).click();
    await expect(page.getByText('242 matching documents')).toBeVisible();

    await page.getByRole('button', { name: 'Contract' }).click();
    await page.getByRole('menuitemradio', { name: /^All kinds/ }).click();
    await expect(page.getByText('2,421 documents')).toBeVisible();
  }
  await page.getByRole('searchbox', { name: 'Search the library' }).fill('boiler');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/q=boiler/);
  await expect(rows(page).first()).toContainText(/boiler/i);
});

test('sorting by title runs A to Z or Z to A', async ({ page }, testInfo) => {
  const firstTitle = async (): Promise<string> => (await rows(page).first().textContent()) ?? '';

  await page.getByRole('button', { name: /^Sort:/ }).click();
  await expect(page.getByRole('menu', { name: 'Sort by' })).toBeVisible();
  await page.getByRole('menuitemradio', { name: 'Title A to Z' }).click();
  await expect(page).toHaveURL(/sort=title/);
  await expect(page).not.toHaveURL(/desc=1/);
  await expect(page.getByRole('button', { name: 'Sort: Title A to Z' })).toBeVisible();
  await expect.poll(firstTitle).toMatch(/^Account statement/);

  await page.getByRole('button', { name: /^Sort:/ }).click();
  await page.getByRole('menuitemradio', { name: 'Title Z to A' }).click();
  await expect(page).toHaveURL(/sort=title&desc=1|desc=1&sort=title/);
  await expect(page.getByRole('button', { name: 'Sort: Title Z to A' })).toBeVisible();
  await expect.poll(firstTitle).not.toMatch(/^Account statement/);
  await capture(page, testInfo, 'title Z to A');
});

for (const [key, label] of [
  ['sender', 'Sender'],
  ['type', 'Type'],
] as const) {
  test(`sorting by ${key} groups the list under each ${key} and the direction flips it`, async ({ page }, testInfo) => {
    const firstGroup = async (): Promise<string> => (await page.getByRole('heading', { level: 2 }).first().textContent()) ?? '';
    const setSort = async (name: string): Promise<void> => {
      await page.getByRole('button', { name: /^Sort:/ }).click();
      await page.getByRole('menuitemradio', { name }).click();
      await expect(page.getByRole('button', { name: `Sort: ${name}` })).toBeVisible();
    };

    await page.goto(`${new URL(page.url()).origin}/library?sort=${key}`);
    await expect(page.getByRole('button', { name: `Sort: ${label} A to Z` })).toBeVisible();
    await expect(page.getByText('2,421 documents')).toBeVisible();
    const ascending = await firstGroup();
    await expectNoSidewaysScroll(page);
    await capture(page, testInfo, `${key} A to Z`);

    await setSort(`${label} Z to A`);
    await expect(page).toHaveURL(/desc=1/);
    await expect.poll(firstGroup).not.toBe(ascending);
    await expectNoSidewaysScroll(page);
    await capture(page, testInfo, `${key} Z to A`);

    await setSort(`${label} A to Z`);
    await expect(page).not.toHaveURL(/desc=1/);
    await expect.poll(firstGroup).toBe(ascending);
  });
}

test('switching the sort from the default reorders the rows the way the server orders them', async ({ page }) => {
  const shownIds = async (): Promise<string[]> =>
    rows(page).evaluateAll((links) => links.map((a) => /\/library\/document\/(\d+)/.exec(a.getAttribute('href') ?? '')?.[1] ?? ''));
  const serverIds = async (sort: string, descending: boolean): Promise<string[]> => {
    const response = await page.request.get(`${new URL(page.url()).origin}/api/documents?page=1&page_size=24&sort=${sort}&descending=${descending}`);
    expect(response.ok()).toBe(true);
    const body = (await response.json()) as { documents: { id: number }[] };
    return body.documents.map((d) => String(d.id));
  };
  const setSort = async (name: string): Promise<void> => {
    await page.getByRole('button', { name: /^Sort:/ }).click();
    await page.getByRole('menuitemradio', { name }).click();
    await expect(page.getByRole('button', { name: `Sort: ${name}` })).toBeVisible();
  };

  const newest = await serverIds('created', true);
  await expect.poll(shownIds).toEqual(newest);

  for (const [name, sort, descending] of [
    ['Sender A to Z', 'sender', false],
    ['Type A to Z', 'type', false],
    ['Type Z to A', 'type', true],
    ['Sender Z to A', 'sender', true],
  ] as const) {
    await setSort(name);
    const expected = await serverIds(sort, descending);
    expect(expected).not.toEqual(newest);
    await expect.poll(shownIds).toEqual(expected);
  }
});

test('the grid and the list are two views of the same page, and the choice survives a reload', async ({ page }, testInfo) => {
  const list = page.getByRole('radio', { name: 'List' });
  const grid = page.getByRole('radio', { name: 'Grid' });
  await expect(list).toBeChecked();
  const listed = await rows(page).count();

  await grid.click();
  await expect(grid).toBeChecked();
  await expect(page).toHaveURL(/view=grid/);
  await expect(rows(page)).toHaveCount(listed);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'grid');

  await page.reload();
  await expect(page.getByRole('radio', { name: 'Grid' })).toBeChecked();
  await page.getByRole('radio', { name: 'List' }).click();
  await expect(page).not.toHaveURL(/view=grid/);
});

test('the grid flows cards on across months, so a month of a few documents leaves no row half empty', async ({ page }, testInfo) => {
  // Bills come a few a month, so the months on this page end part-way along a row.
  await page.goto(`${stage('populated').url}/library?view=grid&q=bill`);
  await expect(page.getByText('483 matching documents')).toBeVisible();
  await expect(rows(page)).toHaveCount(24);
  expect(await page.getByRole('heading', { level: 2 }).count()).toBeGreaterThan(3);

  const tops = await rows(page).evaluateAll((links) => links.map((a) => Math.round(a.getBoundingClientRect().top)));
  const perRow = tops.filter((top) => top === tops[0]).length;
  expect(perRow).toBeGreaterThanOrEqual(2);
  expect(new Set(tops).size).toBe(Math.ceil(tops.length / perRow));
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'grid across months');
});

test('the pager moves between pages and keeps the end buttons honest', async ({ page }) => {
  const pager = page.getByRole('navigation', { name: 'Pages' });
  await expect(pager).toContainText('Page 1 of 101');
  await expect(pager.getByRole('button', { name: 'Previous' })).toBeDisabled();
  const first = await rows(page).first().textContent();

  await pager.getByRole('button', { name: 'Next' }).click();
  await expect(pager).toContainText('Page 2 of 101');
  await expect(page).toHaveURL(/page=2/);
  await expect.poll(async () => rows(page).first().textContent()).not.toBe(first);

  await pager.getByRole('button', { name: 'Previous' }).click();
  await expect(pager).toContainText('Page 1 of 101');
  await expect(page).not.toHaveURL(/page=/);
});

// The pager sits at the very end of the page, which is where a scroll is most easily lost.
async function scrollToEnd(page: import('@playwright/test').Page): Promise<void> {
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(300);
}

test('Next and Previous from the end of a page bring the new page to the top and read out its first heading', async ({ page }) => {
  const pager = page.getByRole('navigation', { name: 'Pages' });
  // Previous lands on a page already fetched, which swaps in at once with a different height.
  for (const [move, to] of [
    ['Next', 2],
    ['Next', 3],
    ['Previous', 2],
  ] as const) {
    await scrollToEnd(page);
    await pager.getByRole('button', { name: move }).click();
    await expect(pager).toContainText(`Page ${to} of 101`);
    await expect(page.getByRole('heading', { level: 2 }).first()).toBeFocused();
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeLessThan(250);
    await expect(page.getByRole('heading', { level: 2 }).first()).toBeInViewport();
  }
});

test('paging under a title order, which has no headings, moves focus to the first result below the top row', async ({ page }, testInfo) => {
  await page.goto(`${stage('populated').url}/library?sort=title`);
  const pager = page.getByRole('navigation', { name: 'Pages' });
  await expect(pager).toContainText('Page 1 of 101');
  await scrollToEnd(page);
  await pager.getByRole('button', { name: 'Next' }).click();
  await expect(pager).toContainText('Page 2 of 101');
  await expect(rows(page).first()).toBeFocused();
  await expect(rows(page).first()).toBeInViewport();
  if (isPhone(testInfo)) {
    // The first result sits just under the 64px top row, not 96px down with the filter chips half hidden.
    // The scroll is smooth, so only a position that has stopped moving counts.
    let last = -1;
    await expect
      .poll(async () => {
        const y = (await rows(page).first().boundingBox())?.y ?? 999;
        const settled = y === last;
        last = y;
        return settled ? y : 999;
      })
      .toBeLessThan(80);
  }
});

test('Back from a document lands where the list was left', async ({ page }) => {
  const row = rows(page).nth(14);
  await row.scrollIntoViewIfNeeded();
  await page.evaluate(() => window.scrollBy(0, 200));
  const before = await page.evaluate(() => window.scrollY);
  expect(before).toBeGreaterThan(300);
  await row.click();
  await expect(page).toHaveURL(/\/library\/document\/\d+/);

  await page.goBack();
  await expect(page).toHaveURL(/\/library(\?|$)/);
  await expect(page.getByText('2,421 documents')).toBeVisible();
  await expect.poll(async () => Math.abs((await page.evaluate(() => window.scrollY)) - before)).toBeLessThan(120);
});

test('a search that matches nothing says so and can be cleared', async ({ page }, testInfo) => {
  await page.getByRole('searchbox', { name: 'Search the library' }).fill('zzzqqq');
  await page.keyboard.press('Enter');

  await expect(page.getByText('No documents match.')).toBeVisible();
  await expect(page.getByText('0 matching documents')).toBeVisible();
  await expect(rows(page)).toHaveCount(0);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'empty');

  await page.getByRole('button', { name: 'Clear filters' }).click();
  await expect(page.getByText('2,421 documents')).toBeVisible();
  await expect(page.getByText('No documents match.')).toBeHidden();
});
