import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  await page.goto(`${populated.url}/library`);
  await expect(page.getByRole('heading', { name: 'Library', level: 1 })).toBeVisible();
  await expect(page.getByText('2,424 documents')).toBeVisible();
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
  await expect(page.getByText('2,424 documents')).toBeVisible();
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
    await expect(page.getByText('2,424 documents')).toBeVisible();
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
    await expect(page.getByText('2,424 documents')).toBeVisible();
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

test('in the grid each month starts a row of its own under its own heading', async ({ page }, testInfo) => {
  // Bills come a few a month, so most months end part-way along a row.
  await page.goto(`${stage('populated').url}/library?view=grid&q=bill`);
  await expect(page.getByText('483 matching documents')).toBeVisible();
  await expect(rows(page)).toHaveCount(24);

  const months = await page.getByRole('heading', { level: 2 }).evaluateAll((hs) =>
    hs.map((h) => {
      const box = h.getBoundingClientRect();
      const tops = [...(h.parentElement?.querySelectorAll('a') ?? [])].map((a) => Math.round(a.firstElementChild!.getBoundingClientRect().top));
      return { text: h.textContent, belowHeading: tops.every((t) => t > box.bottom), firstTop: tops[0], rowStarts: new Set(tops).size, count: tops.length };
    }),
  );
  expect(months.length).toBeGreaterThan(3);
  for (const month of months) expect(month.belowHeading, month.text ?? '').toBe(true);
  // Each month's cards sit in as many rows as they need, so none is padded out to a fixed height.
  const first = months.find((m) => m.count > 1)!;
  expect(first.rowStarts).toBeLessThan(first.count);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'grid by month');
});

test('in the grid each sender starts a row of its own under a heading as wide as the column', async ({ page }, testInfo) => {
  await page.goto(`${stage('populated').url}/library?view=grid&sort=sender`);
  await expect(page.getByText('2,424 documents')).toBeVisible();
  const headings = page.getByRole('heading', { level: 2 });
  await expect(headings.first()).toBeVisible();
  expect(await headings.count()).toBeGreaterThan(1);
  const groups = await headings.evaluateAll((hs) =>
    hs.map((h) => {
      const cards = [...(h.parentElement?.querySelectorAll('a') ?? [])].map((a) => a.firstElementChild!.getBoundingClientRect());
      const box = h.getBoundingClientRect();
      return {
        title: h.getAttribute('title'),
        text: h.textContent,
        wrapped: getComputedStyle(h).whiteSpace !== 'nowrap',
        left: Math.round(box.left),
        width: Math.round(box.width),
        gap: Math.round((cards[0]?.top ?? 0) - box.bottom),
        firstCardLeft: Math.round(cards[0]?.left ?? -1),
        cardsBelow: cards.every((c) => c.top > box.bottom),
      };
    }),
  );
  const columnLeft = Math.min(...groups.map((g) => g.firstCardLeft));
  for (const group of groups) {
    expect(group.title).toBe(group.text);
    expect(group.wrapped).toBe(true);
    // A group never begins part-way along a row another group started.
    expect(group.firstCardLeft, group.text ?? '').toBe(columnLeft);
    expect(group.left, group.text ?? '').toBe(columnLeft);
    expect(group.width).toBe(groups[0]!.width);
    expect(group.cardsBelow).toBe(true);
    expect(group.gap, group.text ?? '').toBeLessThanOrEqual(20);
  }
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'grid by sender');
});

test('in the grid every date in a row sits on one line, however many lines the titles take', async ({ page }) => {
  await page.goto(`${stage('populated').url}/library?view=grid`);
  await expect(rows(page)).toHaveCount(24);
  const cards = await rows(page).evaluateAll((links) =>
    links.map((a) => ({ top: Math.round(a.getBoundingClientRect().top), date: Math.round(a.querySelector('time')!.getBoundingClientRect().top) })),
  );
  const byRow = new Map<number, Set<number>>();
  for (const card of cards) byRow.set(card.top, (byRow.get(card.top) ?? new Set()).add(card.date));
  for (const dates of byRow.values()) expect([...dates]).toHaveLength(1);
});

test('the Library title, the headings and the cards share one left edge', async ({ page }) => {
  await page.goto(`${stage('populated').url}/library?view=grid`);
  await expect(rows(page)).toHaveCount(24);
  const lefts = await page.evaluate(() => {
    const left = (el: Element | null | undefined): number => Math.round(el?.getBoundingClientRect().left ?? -1);
    const card = [...document.querySelectorAll('a')].find((a) => a.querySelector('time'));
    return { title: left(document.querySelector('h1')), heading: left(document.querySelector('h2')), card: left(card?.firstElementChild) };
  });
  expect(lefts.heading).toBe(lefts.title);
  expect(lefts.card).toBe(lefts.title);
});

test('under a date sort each card names its full date, year included', async ({ page }) => {
  await page.goto(`${stage('populated').url}/library?view=grid`);
  await expect(rows(page).first()).toBeVisible();
  const label = await rows(page).first().locator('time').getAttribute('aria-label');
  expect(label).toMatch(/\d{4}$/);
});

// How far from its centre a tap still lands on the control, across and down.
async function touchArea(control: import('@playwright/test').Locator): Promise<{ width: number; height: number }> {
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

test('on a touch screen every Library control and filter chip takes a 44px tap', async ({ page }, testInfo) => {
  test.skip(!isPhone(testInfo), 'touch screens only');
  await page.goto(`${stage('populated').url}/library?q=bill`);
  await expect(page.getByText('483 matching documents')).toBeVisible();
  const controls = [
    page.getByRole('radio', { name: 'List' }),
    page.getByRole('radio', { name: 'Grid' }),
    page.getByRole('button', { name: /^Filters/ }),
    page.getByRole('group', { name: 'Show' }).getByRole('button').first(),
    page.getByRole('button', { name: 'Remove “bill”' }),
    page.getByRole('button', { name: 'Clear all' }),
    page.getByRole('button', { name: /^Sort:/ }),
  ];
  for (const control of controls) {
    const name = (await control.getAttribute('aria-label')) ?? (await control.textContent()) ?? '';
    const area = await touchArea(control);
    expect(area.width, name).toBeGreaterThanOrEqual(44);
    expect(area.height, name).toBeGreaterThanOrEqual(44);
  }

  await page.getByRole('button', { name: /^Filters/ }).click();
  const tags = page.getByRole('dialog', { name: 'Filters' }).getByRole('button', { pressed: false });
  // The sheet rises into place, so only a position that has stopped moving counts.
  let last = -1;
  await expect
    .poll(async () => {
      const y = (await tags.first().boundingBox())?.y ?? -1;
      const settled = y === last;
      last = y;
      return settled;
    })
    .toBe(true);
  // The first rows of tags: the top one sits against the list's edge, the next ones against each other.
  for (let i = 0; i < 6; i++) {
    const area = await touchArea(tags.nth(i));
    expect(area.height, (await tags.nth(i).textContent()) ?? '').toBeGreaterThanOrEqual(44);
  }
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

test('Next and Previous from the end of a page start the new page at the top of the Library and read out its first heading', async ({ page }) => {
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
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
    await expect(page.getByRole('heading', { name: 'Library', level: 1 })).toBeInViewport();
  }
});

test('paging under a title order, which has no headings, moves focus to the first result', async ({ page }) => {
  await page.goto(`${stage('populated').url}/library?sort=title`);
  const pager = page.getByRole('navigation', { name: 'Pages' });
  await expect(pager).toContainText('Page 1 of 101');
  await scrollToEnd(page);
  await pager.getByRole('button', { name: 'Next' }).click();
  await expect(pager).toContainText('Page 2 of 101');
  await expect(rows(page).first()).toBeFocused();
  await expect(rows(page).first()).toBeInViewport();
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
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
  await expect(page.getByText('2,424 documents')).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(before);
});

test('Back from a document opened in the grid lands where the grid was left', async ({ page }) => {
  await page.getByRole('radio', { name: 'Grid' }).click();
  await expect(page).toHaveURL(/view=grid/);
  // The grid is drawn and still before it is scrolled and measured: a late reflow would move the
  // card between choosing it and clicking it, and the click would scroll the page.
  await expect(rows(page).first()).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight)).toBeGreaterThanOrEqual(900);
  await page.evaluate(() => window.scrollTo(0, 900));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(900);
  const before = 900;
  // The first card wholly on screen after the scroll, opened without scrolling to it.
  const firstWhole = () => rows(page).evaluateAll((els) => els.findIndex((el) => el.getBoundingClientRect().top > 120));
  await expect.poll(firstWhole).toBeGreaterThanOrEqual(0);
  const card = rows(page).nth(await firstWhole());
  await expect(card).toBeInViewport({ ratio: 1 });
  await card.click();
  await expect(page).toHaveURL(/\/library\/document\/\d+/);

  await page.goBack();
  await expect(page).toHaveURL(/\/library\?.*view=grid/);
  await expect(page.getByText('2,424 documents')).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(before);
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
  await expect(page.getByText('2,424 documents')).toBeVisible();
  await expect(page.getByText('No documents match.')).toBeHidden();
});
