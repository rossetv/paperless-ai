import type { Locator, Page } from '@playwright/test';
import { apiAs, expect, projectTag, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

async function openSystem(page: Page): Promise<Locator> {
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings/system`);
  await expect(page.getByRole('heading', { name: 'System', level: 1 })).toBeVisible();
  return page.getByRole('group', { name: 'Server' });
}

type Box = { left: number; right: number; top: number; bottom: number };

/** The edges of an element's content box, inside its padding. */
async function contentBox(locator: Locator): Promise<Box> {
  return locator.evaluate((el) => {
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return {
      left: rect.left + parseFloat(style.paddingLeft),
      right: rect.right - parseFloat(style.paddingRight),
      top: rect.top + parseFloat(style.paddingTop),
      bottom: rect.bottom - parseFloat(style.paddingBottom),
    };
  });
}

async function borderBox(locator: Locator): Promise<Box> {
  const box = await locator.boundingBox();
  if (box === null) throw new Error('not on screen');
  return { left: box.x, right: box.x + box.width, top: box.y, bottom: box.y + box.height };
}

test('a group card holds its warning and its rows at one inset on every side', async ({ page }) => {
  const group = await openSystem(page);
  const note = group.getByText(/apply only after the server restarts/).locator('xpath=..');
  const card = note.locator('xpath=..');
  const cardBox = await borderBox(card);

  // The rows' inset: the first label's distance from the card's left, the control's from its right.
  const firstRow = card.locator('[data-keys="SEARCH_SERVER_HOST"]');
  const rowContent = await contentBox(firstRow);
  const inset = rowContent.left - cardBox.left;
  expect(inset).toBeGreaterThan(8);
  expect(cardBox.right - rowContent.right).toBeCloseTo(inset, 0);

  const noteContent = await contentBox(note);
  expect(Math.abs(noteContent.left - cardBox.left - inset)).toBeLessThanOrEqual(1);
  expect(Math.abs(cardBox.right - noteContent.right - inset)).toBeLessThanOrEqual(1);
  expect(Math.abs(noteContent.top - cardBox.top - inset)).toBeLessThanOrEqual(1);

  // The last row ends as far from the card's bottom as the rows are from its sides.
  const lastRow = card.locator('[data-keys="SEARCH_SESSION_TTL"]');
  const lastContent = await contentBox(lastRow);
  expect(Math.abs(cardBox.bottom - lastContent.bottom - inset)).toBeLessThanOrEqual(1);
});

test('the hairline between two rows is inset the same on both sides', async ({ page }) => {
  const group = await openSystem(page);
  const row = group.locator('[data-keys="SEARCH_SERVER_PORT"]');
  const [left, right] = await row.evaluate((el) => {
    const line = getComputedStyle(el, '::before');
    return [parseFloat(line.left), parseFloat(line.right)];
  });
  expect(left).toBeGreaterThan(0);
  expect(right).toBe(left);
});

test('how long a sign-in lasts reads in days, not seconds', async ({ page }) => {
  const group = await openSystem(page);
  await expect(group.getByRole('spinbutton', { name: 'Stay signed in for' })).toHaveValue('7');
  await expect(group.getByRole('combobox', { name: 'Stay signed in for, unit' })).toHaveValue('days');
});

/** The left and right insets of every hairline drawn between list rows on the page. */
async function hairlineInsets(page: Page): Promise<[number, number][]> {
  return page.locator('main').evaluate((main) =>
    [...main.querySelectorAll('li')].flatMap((el) => {
      const line = getComputedStyle(el, '::before');
      if (line.content === 'none' || line.position !== 'absolute') return [];
      return [[parseFloat(line.left), parseFloat(line.right)] as [number, number]];
    }),
  );
}

test('the hairlines between people and between API keys are inset the same on both sides', async ({ page, playwright }, testInfo) => {
  const target = stage('populated');
  const admin = await apiAs(playwright, target, user(target, 'admin'));
  const names = [`${projectTag(testInfo)}-a`, `${projectTag(testInfo)}-b`];
  const ids: number[] = [];
  for (const name of names) {
    const made = await admin.post('/api/api-keys', { data: { name, scopes: ['api'] } });
    expect(made.ok()).toBe(true);
    const body = (await made.json()) as { id?: number; api_key?: { id: number } };
    ids.push(body.api_key?.id ?? body.id ?? 0);
  }
  try {
    await signIn(page, target, user(target, 'admin'));
    for (const path of ['/settings/users', '/settings/keys']) {
      await page.goto(`${target.url}${path}`);
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
      await expect(page.locator('main li').nth(1)).toBeVisible();
      const insets = await hairlineInsets(page);
      expect(insets.length, path).toBeGreaterThan(0);
      for (const [left, right] of insets) expect(right, path).toBe(left);
    }
  } finally {
    for (const id of ids) await admin.delete(`/api/api-keys/${id}`);
    await admin.dispose();
  }
});

test('the setup card holds its first line and its buttons at the card inset', async ({ page }) => {
  const target = stage('paperless-down');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings`);
  const setup = page.getByRole('group', { name: 'Setup' });
  const action = setup.getByRole('link', { name: 'Continue setup' });
  await expect(action).toBeVisible();
  const line = action.locator('xpath=..');
  const cardBox = await borderBox(line.locator('xpath=..'));
  const dot = await borderBox(line.locator('span').first());
  const message = await borderBox(line.locator('span').nth(1));
  const first = await borderBox(action);
  const last = await borderBox(line.getByRole('button'));
  expect(Math.abs(dot.left - cardBox.left - 16)).toBeLessThanOrEqual(1);
  const top = Math.min(message.top, first.top) - cardBox.top;
  expect(Math.abs(top - 16)).toBeLessThanOrEqual(1);
  if (first.top < message.bottom) {
    // Beside the message: the buttons end at the card's side inset.
    expect(Math.abs(cardBox.right - last.right - 16)).toBeLessThanOrEqual(1);
  }
});

test('the log level choices fit inside their card on a 320 px phone', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 });
  await openSystem(page);
  const level = page.getByRole('radiogroup', { name: 'Detail' });
  await level.scrollIntoViewIfNeeded();
  const card = await borderBox(page.getByRole('group', { name: 'Logs' }).locator('[data-keys="LOG_LEVEL"]'));
  const box = await borderBox(level);
  expect(box.right).toBeLessThanOrEqual(card.right - 16 + 1);
  for (const choice of await level.getByRole('radio').all()) {
    const fits = await choice.evaluate((el) => el.scrollWidth <= el.clientWidth);
    expect(fits).toBe(true);
  }
});
