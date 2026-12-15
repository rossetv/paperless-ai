import { expect, test } from '@playwright/test';
import { stage, user } from '../support/stage';

test('the account menu opened by keyboard takes focus and chooses with the keys', async ({ page }) => {
  const populated = stage('populated');
  const admin = user(populated, 'admin');

  await page.goto(populated.url);
  await page.getByLabel('Username').fill(admin.username);
  await page.locator('input[type="password"]').fill(admin.password);
  await page.keyboard.press('Enter');
  await expect(page).not.toHaveURL(/\/login/);

  const trigger = page.getByRole('button', { name: /account menu/i });
  await trigger.focus();
  await page.keyboard.press('ArrowDown');

  const menu = page.getByRole('menu', { name: 'Account' });
  await expect(menu).toBeVisible();
  const focusInMenu = () => page.evaluate(() => document.activeElement?.closest('[role="menu"]') !== null);
  await expect.poll(focusInMenu).toBe(true);

  await page.keyboard.press('ArrowDown');
  expect(await focusInMenu()).toBe(true);

  await page.keyboard.press('Enter');
  await expect(menu).toBeHidden();
});
