import { expect, test } from '@playwright/test';
import { capture } from '../support/capture';
import { stage, user } from '../support/stage';

test('the sign-in page loads and an admin gets past it', async ({ page }, testInfo) => {
  const populated = stage('populated');
  const admin = user(populated, 'admin');

  await page.goto(populated.url);
  await expect(page).toHaveURL(/\/login/);
  await capture(page, testInfo, 'sign-in');

  await page.getByLabel('Username').fill(admin.username);
  await page.locator('input[type="password"]').fill(admin.password);
  await page.keyboard.press('Enter');
  await expect(page).not.toHaveURL(/\/login/);
  await capture(page, testInfo, 'signed in');
});

test('a fresh install opens the setup flow', async ({ page }, testInfo) => {
  const fresh = stage('fresh');

  await page.goto(fresh.url);
  await expect(page).toHaveURL(/\/setup/);
  await expect(page.getByLabel(/setup (token|code)/i)).toBeVisible();
  await capture(page, testInfo, 'setup');
});
