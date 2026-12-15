import type { Page } from '@playwright/test';
import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, freshFor, signIn, test } from '../support/app';
import { stage, user, type StageState } from '../support/stage';

const OWNER = { username: 'owner', password: 'Owner-Pass-Stage-2026' };

async function enterToken(page: Page, fresh: StageState): Promise<void> {
  await page.goto(fresh.url);
  await expect(page).toHaveURL(/\/setup/);
  await expect(page.getByRole('heading', { name: 'Set up Paperless AI' })).toBeVisible();
  await page.getByLabel('Setup token').fill(fresh.setup_token ?? '');
  await page.getByRole('button', { name: 'Continue' }).click();
}

async function createAccount(page: Page): Promise<void> {
  await expect(page.getByRole('heading', { name: 'Create your admin account' })).toBeVisible();
  await page.getByRole('textbox', { name: 'Username' }).fill(OWNER.username);
  await page.getByRole('textbox', { name: 'Password', exact: true }).fill(OWNER.password);
  await page.getByRole('textbox', { name: 'Confirm password' }).fill(OWNER.password);
  await page.getByRole('button', { name: 'Create account' }).click();
}

async function connect(page: Page, fresh: StageState): Promise<void> {
  await expect(page.getByRole('heading', { name: 'Connect your services' })).toBeVisible();
  await page.getByRole('textbox', { name: 'Address' }).fill(fresh.paperless_url);
  await page.getByRole('textbox', { name: 'Access token' }).fill(fresh.paperless_token);
  await page.getByRole('button', { name: 'Test Paperless' }).click();
  await expect(page.getByRole('region', { name: 'Paperless' }).getByRole('status')).toContainText('Connected');
  await page.getByRole('textbox', { name: 'OpenAI API key' }).fill(fresh.openai_key);
  await page.getByRole('button', { name: 'Test OpenAI' }).click();
  await expect(page.getByRole('region', { name: 'AI provider' }).getByRole('status')).toContainText('OpenAI answered');
  await page.getByRole('button', { name: 'Save and continue' }).click();
}

/** A finger 21px above or below the middle of "Watch progress" still lands on it: a 44px target. */
async function expectWatchTargetTall(page: Page): Promise<void> {
  const hits = await page.evaluate(() => {
    const link = [...document.querySelectorAll('a')].find((a) => a.textContent === 'Watch progress');
    if (link === undefined) return [];
    const box = link.getBoundingClientRect();
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    return [y - 21, y + 21].map((at) => link.contains(document.elementFromPoint(x, at)));
  });
  expect(hits).toEqual([true, true]);
}

test('a blank install goes from the setup token to its first question', async ({ page, problems }, testInfo) => {
  // The first question meets an index that is still empty, which the server answers with a 503.
  problems.allow(/status of 503/);
  test.setTimeout(300_000);
  const fresh = stage(freshFor(testInfo));

  await enterToken(page, fresh);
  await expect(page.getByText('Step 2 of 5 · Admin account')).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'account');

  await createAccount(page);
  await connect(page, fresh);
  await expect(page.getByRole('heading', { name: 'Choose your tags' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'To read' })).toHaveValue('ai-ocr');
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'tags');

  await page.getByRole('button', { name: 'Use these tags' }).click();
  await expect(page.getByRole('heading', { name: 'Setup is done' })).toBeVisible();
  await expect(page.getByRole('list', { name: 'Done', exact: true })).toContainText('An admin account exists');
  const watch = page.getByRole('region', { name: 'Reading your documents' }).getByRole('link', { name: 'Watch progress' });
  await expect(watch).toBeVisible();
  await expectWatchTargetTall(page);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'done');

  // The step says the read is over soon after it ends, though no poll may ever have shown it running.
  await expect
    .poll(async () => ((await (await page.request.get(`${fresh.url}/api/stats`)).json()) as { last_reconcile_at?: string | null }).last_reconcile_at ?? null, {
      timeout: 240_000,
      intervals: [2_000],
    })
    .not.toBeNull();
  const finished = page.getByRole('region', { name: 'Reading your documents' }).getByRole('status');
  await expect(finished).toHaveText(/^(All [\d,]+ documents? read|[\d,]+ documents? read, [\d,]+ couldn’t be read)$/, {
    timeout: 35_000,
  });
  // The count is the index's own, not one taken part-way through the read.
  const indexed = ((await (await page.request.get(`${fresh.url}/api/stats`)).json()) as { document_count: number }).document_count;
  await expect(finished).toHaveText(new RegExp(`^(All )?${indexed.toLocaleString('en-GB')} documents? read`));
  await expect(page.getByRole('heading', { name: 'Paperless AI is ready' })).toBeVisible();
  await capture(page, testInfo, 'done read');

  await page.getByRole('button', { name: 'Start using Paperless AI' }).click();
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();

  // The idle screen fills by itself when the first sync ends: the count and a suggested question, no reload.
  const archive = page.getByRole('region', { name: /From your archive/ });
  await expect(archive).toContainText(/\d[\d,]* documents?/, { timeout: 240_000 });
  await expect(archive.getByRole('button').first()).toBeVisible();
  await capture(page, testInfo, 'idle filled');

  // The first sync may still be running: a question asked early waits, then gets its answer.
  await page.getByRole('textbox', { name: 'Ask a question' }).fill('How much was the electricity bill in March 2026?');
  await page.keyboard.press('Enter');
  // The wait does not retry by itself: ask again until the first sync has finished.
  await expect(async () => {
    await page.getByRole('button', { name: 'Retry now' }).click({ timeout: 2_000 }).catch(() => undefined);
    await expect(page.getByRole('article').getByText('Answered from 1 document')).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 240_000, intervals: [2_000] });
  await expect(page.getByRole('article')).toContainText('120.00 EUR');
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'first question');
});

test('a setup left unfinished says so on Ask and the index, and picks up at the step still open', async ({ page, problems }, testInfo) => {
  // Search refuses with a 503 until the services are connected.
  problems.allow(/status of 503/);
  const fresh = stage(freshFor(testInfo, 1));

  await enterToken(page, fresh);
  await createAccount(page);
  await expect(page.getByRole('heading', { name: 'Connect your services' })).toBeVisible();

  await page.goto(`${fresh.url}/index`);
  const workers = page.getByRole('region', { name: 'Workers' });
  await expect(workers.getByText('Waiting for setup').first()).toBeVisible({ timeout: 30_000 });
  await expect(workers).not.toContainText('Working');
  await expect(page.getByText(/PAPERLESS_TOKEN|OPENAI_API_KEY/)).toHaveCount(0);
  await capture(page, testInfo, 'index before setup');

  await page.goto(fresh.url);
  await page.getByRole('textbox', { name: 'Ask a question' }).fill('When does the boiler warranty end?');
  await page.keyboard.press('Enter');
  await expect(page.getByText("Setup isn't finished.")).toBeVisible();
  await expect(page.getByText(/initialising/)).toHaveCount(0);
  await capture(page, testInfo, 'ask before setup');
  await page.getByRole('button', { name: 'Finish setup' }).click();
  await expect(page.getByRole('heading', { name: 'Connect your services' })).toBeVisible();

  await page.goto(`${fresh.url}/setup`);
  await expect(page.getByRole('heading', { name: 'Connect your services' })).toBeVisible();
  await expect(page.getByText('Step 3 of 5 · Connections')).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'resumed');

  // Signing in again with setup still open lands on the wizard, not on Ask.
  await page.context().clearCookies();
  await page.goto(`${fresh.url}/login`);
  await page.getByLabel('Username').fill(OWNER.username);
  await page.locator('input[type="password"]').fill(OWNER.password);
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Connect your services' })).toBeVisible();
  await expect(page).toHaveURL(/\/setup/);
});

test('an admin who signs in while Paperless is down goes to Ask, not back into setup', async ({ page, problems }) => {
  problems.allow(/status of 5\d\d/);
  const down = stage('paperless-down');
  await signIn(page, down, user(down, 'admin'));
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  await expect(page).not.toHaveURL(/\/setup/);
});
