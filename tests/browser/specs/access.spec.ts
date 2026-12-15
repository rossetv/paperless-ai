import { capture } from '../support/capture';
import { apiAs, expect, expectNoSidewaysScroll, makeUser, PASSWORD, projectTag, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

test('a new API key shows its secret once, and the secret works', async ({ page, playwright }, testInfo) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  await page.goto(`${populated.url}/settings/keys`);
  await expect(page.getByRole('heading', { name: 'API keys', level: 1 })).toBeVisible();

  const name = `flow key ${projectTag(testInfo)}`;
  await page.getByRole('button', { name: 'New key' }).click();
  const sheet = page.getByRole('dialog', { name: 'New API key' });
  await sheet.getByRole('textbox', { name: 'Name' }).fill(name);
  await sheet.getByRole('button', { name: 'Create key' }).click();

  const created = page.getByRole('dialog', { name: 'Key created' });
  const secret = (await created.locator('code').textContent()) ?? '';
  expect(secret).toMatch(/^sk-pls-/);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'secret');

  const bare = await playwright.request.newContext({ baseURL: populated.url });
  const allowed = await bare.get('/api/documents', { headers: { Authorization: `Bearer ${secret}` } });
  expect(allowed.status()).toBe(200);
  await bare.dispose();

  await created.getByRole('button', { name: /^Done/ }).click();
  await expect(created).toBeHidden();
  await expect(page.getByText(name)).toBeVisible();
  await expect(page.getByText(secret)).toHaveCount(0);
  await expect(page.getByRole('listitem').filter({ hasText: name })).toContainText(`${secret.slice(0, 8)}`);

  await page.reload();
  await expect(page.getByText(name)).toBeVisible();
  await expect(page.getByText(secret)).toHaveCount(0);

  const admin = await apiAs(playwright, populated, user(populated, 'admin'));
  const keys = (await (await admin.get('/api/api-keys')).json()) as { api_keys?: { id: number; name: string }[] } | { id: number; name: string }[];
  const list = Array.isArray(keys) ? keys : (keys.api_keys ?? []);
  for (const key of list.filter((k) => k.name === name)) await admin.delete(`/api/api-keys/${key.id}`);
  await admin.dispose();
});

test('an admin adds a user and sees them in the list', async ({ page }, testInfo) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  await page.goto(`${populated.url}/settings/users`);
  await expect(page.getByRole('heading', { name: 'Users', level: 1 })).toBeVisible();
  await expect(page.getByRole('button', { name: /^Maria Lopes, .*, edit$/ })).toBeVisible();

  const username = `flow-${projectTag(testInfo)}`.slice(0, 40);
  await page.getByRole('button', { name: 'Add user' }).click();
  const sheet = page.getByRole('dialog', { name: 'Add user' });
  await sheet.getByRole('textbox', { name: 'Username' }).fill(username);
  await sheet.getByRole('textbox', { name: 'Password', exact: true }).fill(PASSWORD);
  await sheet.getByRole('textbox', { name: 'Confirm password' }).fill(PASSWORD);
  await capture(page, testInfo, 'add user');
  await sheet.getByRole('button', { name: 'Add user' }).click();

  await expect(sheet).toBeHidden();
  await expect(page.getByRole('button', { name: new RegExp(`^${username}`) })).toBeVisible();
  await expectNoSidewaysScroll(page);
});

test('a person changes their own password, and only the new one signs them in', async ({ page, playwright, problems }, testInfo) => {
  // The wrong current password is answered with a 400, which is what the page then explains.
  problems.allow(/status of 400/);
  const populated = stage('populated');
  const admin = await apiAs(playwright, populated, user(populated, 'admin'));
  const member = await makeUser(admin, projectTag(testInfo));
  await admin.dispose();

  await signIn(page, populated, member);
  await page.getByRole('button', { name: /account menu/i }).click();
  await page.getByRole('menuitem', { name: 'Account' }).click();
  await expect(page).toHaveURL(/\/settings\/account/);
  await expect(page.getByRole('heading', { name: 'Your account', level: 1 })).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'account');

  const current = page.getByLabel('Current password');
  const next = page.getByLabel('New password', { exact: true });
  const confirm = page.getByLabel('Confirm new password');
  const change = page.getByRole('button', { name: 'Change password' });
  const replacement = 'Changed-Pass-Stage-2026';

  await current.fill('not-my-password');
  await next.fill(replacement);
  await confirm.fill(replacement);
  await change.click();
  await expect(page.getByText('That is not your current password.')).toBeVisible();

  await current.fill(member.password);
  await confirm.fill('something else entirely');
  await change.click();
  await expect(page.getByText('The two passwords do not match.')).toBeVisible();

  await confirm.fill(replacement);
  await change.click();
  await expect(page.getByText(/^Password changed/)).toBeVisible();
  await capture(page, testInfo, 'changed');

  const old = await playwright.request.newContext({ baseURL: populated.url, extraHTTPHeaders: { Origin: populated.url } });
  const refused = await old.post('/api/auth/login', { data: { username: member.username, password: member.password } });
  expect(refused.status()).toBe(401);
  const accepted = await old.post('/api/auth/login', { data: { username: member.username, password: replacement } });
  expect(accepted.ok()).toBe(true);
  await old.dispose();
});

test('a member has no admin screens, and the ones they ask for send them home', async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'member'));

  await expect(page.getByRole('link', { name: 'Settings' })).toBeHidden();
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Library' })).toBeVisible();

  for (const path of ['/settings', '/settings/ai', '/settings/users', '/settings/keys']) {
    await page.goto(`${populated.url}${path}`);
    await expect(page).toHaveURL(`${populated.url}/`);
    await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  }

  // Their own account is still theirs to reach.
  await page.goto(`${populated.url}/settings/account`);
  await expect(page.getByRole('heading', { name: 'Your account', level: 1 })).toBeVisible();
});
