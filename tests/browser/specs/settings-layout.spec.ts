import type { Locator, Page } from '@playwright/test';
import { expect, signIn, test } from '../support/app';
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
