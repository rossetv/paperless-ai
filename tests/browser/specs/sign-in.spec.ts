import { capture } from '../support/capture';
import { apiAs, expect, expectNoSidewaysScroll, makeUser, projectTag, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

test('a wrong password is refused and the right one gets in', async ({ page, playwright }, testInfo) => {
  const populated = stage('populated');
  const admin = await apiAs(playwright, populated, user(populated, 'admin'));
  const member = await makeUser(admin, projectTag(testInfo));
  await admin.dispose();

  await page.goto(populated.url);
  await page.getByLabel('Username').fill(member.username);
  await page.locator('input[type="password"]').fill('not-the-password-at-all');
  await page.keyboard.press('Enter');

  await expect(page.getByRole('alert')).toHaveText('Incorrect username or password.');
  await expect(page).toHaveURL(/\/login/);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'wrong password');

  await page.locator('input[type="password"]').fill(member.password);
  await page.keyboard.press('Enter');
  await expect(page).not.toHaveURL(/\/login/);
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
});

test('signing out is held back by unsaved settings until the person chooses', async ({ page }, testInfo) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));

  await page.goto(`${populated.url}/settings/paperless`);
  const address = page.getByRole('textbox', { name: 'Address', exact: true });
  await expect(address).toBeVisible();
  await address.fill('http://paperless.example.test:8001');
  await expect(page.getByText('1 unsaved change')).toBeVisible();

  await page.getByRole('button', { name: /account menu/i }).click();
  await page.getByRole('menuitem', { name: 'Sign out' }).click();

  const ask = page.getByRole('dialog', { name: 'Sign out without saving?' });
  await expect(ask).toBeVisible();
  await expect(page).not.toHaveURL(/\/login/);
  await capture(page, testInfo, 'asked');

  // Stay keeps the edit and the session.
  await ask.getByRole('button', { name: 'Stay' }).click();
  await expect(ask).toBeHidden();
  await expect(address).toHaveValue('http://paperless.example.test:8001');

  await page.getByRole('button', { name: /account menu/i }).click();
  await page.getByRole('menuitem', { name: 'Sign out' }).click();
  await ask.getByRole('button', { name: 'Sign out' }).click();
  await expect(page).toHaveURL(/\/login/);

  // The session is really over: a protected page sends the person back to sign in.
  await page.goto(`${populated.url}/settings`);
  await expect(page).toHaveURL(/\/login/);
});
