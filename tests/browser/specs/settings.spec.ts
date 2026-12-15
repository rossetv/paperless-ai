import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, signIn, test } from '../support/app';
import { stage, user, type StateName } from '../support/stage';

async function openSettings(page: import('@playwright/test').Page, state: StateName) {
  const target = stage(state);
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings`);
  await expect(page.getByRole('heading', { name: 'Connections', level: 1 })).toBeVisible();
  return target;
}

// A service's status line and its Test button share one parent.
const group = (page: import('@playwright/test').Page, name: string) =>
  page.getByRole('button', { name: `Test ${name}` }).locator('xpath=..');

const adminLink = (page: import('@playwright/test').Page, name: string) =>
  page.getByRole('navigation', { name: 'Admin sections' }).getByRole('link', { name });

test('Admin opens on Connections, with one list of admin sections', async ({ page }, testInfo) => {
  await openSettings(page, 'populated');
  await expect(page.getByRole('navigation', { name: 'Admin sections' })).toHaveCount(1);
  await expect(page.getByRole('navigation', { name: 'Settings sections' })).toHaveCount(0);
  for (const name of ['Connections', 'Users', 'API keys', 'Indexing', 'Advanced']) {
    await expect(adminLink(page, name)).toBeVisible();
  }
  await expect(page.getByRole('group', { name: 'Paperless' })).toBeVisible();
  await expect(page.getByRole('group', { name: 'AI provider' })).toBeVisible();
  // With everything set up, the page says nothing about setup.
  await expect(page.getByRole('heading', { name: 'Setup' })).toHaveCount(0);
  await expect(group(page, 'Paperless').getByRole('status')).toHaveText(/^Connected · [\d,]+ documents$/);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'connections');

  await adminLink(page, 'Advanced').click();
  await expect(page.getByRole('heading', { name: 'Advanced', level: 1 })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Reading scans' })).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'advanced');
});

test('Test on a connection reports what it found', async ({ page }, testInfo) => {
  await openSettings(page, 'populated');

  const paperless = group(page, 'Paperless');
  await paperless.getByRole('button', { name: 'Test Paperless' }).click();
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
  const paperless = group(page, 'Paperless');
  await paperless.getByRole('button', { name: 'Test Paperless' }).click();
  await expect(paperless.getByRole('status')).toContainText('Could not reach Paperless');
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'down');
});

test('the save bar counts edits on both settings pages, and Discard puts every field back', async ({ page }, testInfo) => {
  await openSettings(page, 'populated');
  const address = page.getByRole('textbox', { name: 'Address', exact: true });
  const original = await address.inputValue();
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeHidden();

  await address.fill('http://paperless.example.test:8002');
  await expect(page.getByText('1 unsaved change')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'unsaved');

  // Advanced shares the edits, so moving there asks nothing and keeps the count.
  await adminLink(page, 'Advanced').click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const linkAddress = page.getByRole('textbox', { name: 'Address for links' });
  const linkOriginal = await linkAddress.inputValue();
  await linkAddress.fill('http://paperless.example.test:8001');
  await expect(page.getByText('2 unsaved changes')).toBeVisible();

  await page.getByRole('button', { name: 'Discard' }).click();
  await expect(linkAddress).toHaveValue(linkOriginal);
  await expect(page.getByText(/unsaved change/)).toBeHidden();
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeHidden();
  await adminLink(page, 'Connections').click();
  await expect(page.getByRole('textbox', { name: 'Address', exact: true })).toHaveValue(original);
});

test('leaving settings with edits asks first, and Stay keeps them', async ({ page }, testInfo) => {
  await openSettings(page, 'populated');
  const address = page.getByRole('textbox', { name: 'Address', exact: true });
  await address.fill('http://paperless.example.test:8001');
  await expect(page.getByText('1 unsaved change')).toBeVisible();

  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Library' }).click();
  const ask = page.getByRole('dialog', { name: 'Leave without saving?' });
  await expect(ask).toBeVisible();
  await expect(page).toHaveURL(/\/settings/);
  await capture(page, testInfo, 'leave asked');

  await ask.getByRole('button', { name: 'Stay' }).click();
  await expect(ask).toBeHidden();
  await expect(address).toHaveValue('http://paperless.example.test:8001');

  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Library' }).click();
  await page.getByRole('dialog', { name: 'Leave without saving?' }).getByRole('button', { name: 'Leave' }).click();
  await expect(page).toHaveURL(/\/library/);
});
