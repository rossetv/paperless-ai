import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, signIn, test } from '../support/app';
import { stage, user, type StateName } from '../support/stage';

async function openSettings(page: import('@playwright/test').Page, state: StateName) {
  const target = stage(state);
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings`);
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
  return target;
}

// A service's status line and its Test button share one parent.
const group = (page: import('@playwright/test').Page, name: string) =>
  page.getByRole('button', { name: `Test ${name}` }).locator('xpath=..');

test('Test on a connection reports what it found', async ({ page }, testInfo) => {
  await openSettings(page, 'populated');

  const paperless = group(page, 'Paperless-ngx');
  await paperless.getByRole('button', { name: 'Test Paperless-ngx' }).click();
  await expect(paperless.getByRole('status')).toHaveText(/^Connected · [\d,]+ documents$/);

  const openai = group(page, 'OpenAI');
  await openai.getByRole('button', { name: 'Test OpenAI' }).click();
  await expect(openai.getByRole('status')).toHaveText('Connected');
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'tested');
});

test('a connection that fails says why', async ({ page }) => {
  await openSettings(page, 'ai-quota');
  const openai = group(page, 'OpenAI');
  await openai.getByRole('button', { name: 'Test OpenAI' }).click();
  await expect(openai.getByRole('status')).toContainText('OpenAI answered with an error (429)');
});

test('Paperless being down shows in the test, not as a broken page', async ({ page }, testInfo) => {
  await openSettings(page, 'paperless-down');
  const paperless = group(page, 'Paperless-ngx');
  await paperless.getByRole('button', { name: 'Test Paperless-ngx' }).click();
  await expect(paperless.getByRole('status')).toContainText('Could not reach Paperless');
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'down');
});

test('the save bar counts edits, and Discard puts every field back', async ({ page }, testInfo) => {
  await openSettings(page, 'populated');
  const publicUrl = page.getByRole('textbox', { name: 'Public URL' });
  const original = await publicUrl.inputValue();
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeHidden();

  await publicUrl.fill('http://paperless.example.test:8001');
  await expect(page.getByText('1 unsaved change')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'unsaved');

  await page.getByRole('textbox', { name: 'Server URL' }).fill('http://paperless.example.test:8002');
  await expect(page.getByText('2 unsaved changes')).toBeVisible();

  await page.getByRole('button', { name: 'Discard' }).click();
  await expect(publicUrl).toHaveValue(original);
  await expect(page.getByText(/unsaved change/)).toBeHidden();
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeHidden();
});

test('leaving settings with edits asks first, and Stay keeps them', async ({ page }, testInfo) => {
  await openSettings(page, 'populated');
  const publicUrl = page.getByRole('textbox', { name: 'Public URL' });
  await publicUrl.fill('http://paperless.example.test:8001');
  await expect(page.getByText('1 unsaved change')).toBeVisible();

  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Library' }).click();
  const ask = page.getByRole('dialog', { name: 'Leave without saving?' });
  await expect(ask).toBeVisible();
  await expect(page).toHaveURL(/\/settings/);
  await capture(page, testInfo, 'leave asked');

  await ask.getByRole('button', { name: 'Stay' }).click();
  await expect(ask).toBeHidden();
  await expect(publicUrl).toHaveValue('http://paperless.example.test:8001');

  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Library' }).click();
  await page.getByRole('dialog', { name: 'Leave without saving?' }).getByRole('button', { name: 'Leave' }).click();
  await expect(page).toHaveURL(/\/library/);
});
