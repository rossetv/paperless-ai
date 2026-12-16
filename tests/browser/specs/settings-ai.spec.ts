import type { Locator, Page } from '@playwright/test';
import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

async function dragAbove(page: Page, handle: Locator, target: Locator): Promise<void> {
  const from = await handle.boundingBox();
  const to = await target.boundingBox();
  if (from === null || to === null) throw new Error('the rows are not on screen');
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
  await page.mouse.down();
  await page.mouse.move(from.x + from.width / 2, to.y + 4, { steps: 12 });
  await page.mouse.up();
}

const picked = (list: Locator) => list.getByRole('combobox').evaluateAll((boxes) => (boxes as HTMLSelectElement[]).map((box) => box.value));

test('a backup dragged above the main model becomes the main model, and stays so after saving and reloading', async ({ page }, testInfo) => {
  // Every project shares the stage's saved settings: the phone and the wide screen each move a
  // different job, and only Chromium saves, so no two runs reorder the same list at once.
  const job = isPhone(testInfo) ? 'Reading scans' : 'Sorting and tagging';
  const saves = testInfo.project.name.startsWith('chromium');
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings/ai`);
  await page.getByRole('button', { name: new RegExp(`^${job}`) }).click();
  const list = page.getByRole('list', { name: `${job} models, in the order they are tried` });
  const rows = list.getByRole('listitem');
  await expect(rows).toHaveCount(2);
  const [main, backup] = await picked(list);

  await rows.nth(1).scrollIntoViewIfNeeded();
  await dragAbove(page, rows.nth(1).locator('[data-drag-handle]'), rows.nth(0));
  await expect.poll(() => picked(list)).toEqual([backup, main]);
  await expect(page.getByRole('combobox', { name: `${job} model` })).toHaveValue(backup as string);
  await expect(page.getByRole('status').filter({ hasText: 'is now the main model' })).toHaveCount(1);
  await expect(page.getByRole('button', { name: new RegExp(`^${job}`) })).toContainText('1 backup');
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'dragged');
  if (!saves) return;

  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Settings saved.')).toBeVisible();
  await page.reload();
  await page.getByRole('button', { name: new RegExp(`^${job}`) }).click();
  await expect.poll(() => picked(list)).toEqual([backup, main]);

  // Put it back, so the shared stage stays as it was.
  await rows.nth(1).getByRole('button', { name: /^Move .* up$/ }).click();
  await expect.poll(() => picked(list)).toEqual([main, backup]);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText(/unsaved change/)).toBeHidden();
});
