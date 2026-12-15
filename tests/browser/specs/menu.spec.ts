import { expect, isPhone, signIn, test } from '../support/app';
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

test('the open account menu keeps clear of the window edge', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'a phone opens the menu as a sheet');
  const populated = stage('populated');
  const admin = user(populated, 'admin');

  await signIn(page, populated, admin);

  for (const width of [820, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await page.getByRole('button', { name: /account menu/i }).click();
    const menu = page.getByRole('menu', { name: 'Account' });
    await expect(menu).toBeVisible();
    // Let the grow-in finish: a scaled menu is smaller than it settles.
    const layer = menu.locator('xpath=..');
    await expect.poll(() => layer.evaluate((el) => el.getAnimations().filter((a) => a.playState === 'running').length)).toBe(0);
    const box = await layer.boundingBox();
    expect(box).not.toBeNull();
    const gap = (await page.evaluate(() => document.documentElement.clientWidth)) - ((box?.x ?? 0) + (box?.width ?? 0));
    expect(gap, `${width}px wide, the menu is ${Math.round(box?.width ?? 0)}px`).toBeGreaterThanOrEqual(12);
    await page.keyboard.press('Escape');
    await expect(menu).toBeHidden();
  }
});
