import { capture } from '../support/capture';
import { apiAs, expect, expectNoSidewaysScroll, makeUser, projectTag, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

test('an index rebuild in progress shows how far it has got and cannot be started twice', async ({ page }, testInfo) => {
  const rebuilding = stage('rebuilding');
  await signIn(page, rebuilding, user(rebuilding, 'admin'));
  await page.goto(`${rebuilding.url}/index`);

  const progress = page.getByRole('region', { name: 'Rebuilding the index' });
  await expect(progress.getByRole('progressbar', { name: 'Rebuilding the index' })).toBeVisible();
  // The stage holds the rebuild before its first document is read.
  await expect(progress).toContainText('Starting');
  await expect(progress).not.toContainText(/\d documents so far/);
  await expect(page.getByRole('region', { name: 'Index', exact: true })).toContainText('Rebuilding');
  await expect(page.getByRole('button', { name: 'Rebuild running' })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Check after the rebuild' })).toBeDisabled();
  const history = page.getByRole('region', { name: 'Sync history' });
  await expect(history.getByRole('listitem').first()).toContainText('Rebuild running');
  // The rebuild is one row while it runs, not a running row above a finished one.
  await expect(history.getByRole('listitem').filter({ hasText: /rebuil/i })).toHaveCount(1);
  await expect(page.getByText(/document\(s\)/)).toHaveCount(0);
  await expect(page.getByText(/rebuilding index: |pruned 0/)).toHaveCount(0);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'rebuilding');
});

test('a document that failed to index is listed with its reason and can be retried', async ({ page }, testInfo) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  await page.goto(`${populated.url}/index`);

  const failed = page.getByRole('region', { name: /^Failed documents/ });
  // It never reached the index, so its name comes from what Paperless said when it failed.
  await expect(failed).toContainText('Water-damaged lease scan');
  await expect(failed).not.toContainText(/Document \d+/);
  await expect(failed).toContainText("Couldn't be prepared for search");
  await expect(failed).toContainText('Non-retryable embedding failure');
  await expect(failed.getByRole('link', { name: /^View PDF of document/ })).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'failed');

  const retry = page.waitForRequest((request) => request.url().endsWith('/api/index/retry') && request.method() === 'POST');
  await failed.getByRole('button', { name: 'Retry all' }).click();
  await retry;
  await expect(failed.getByRole('button', { name: 'Retry all' })).toBeVisible();
});

test('rebuilding the index asks for the word REBUILD and can be called off', async ({ page }, testInfo) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  await page.goto(`${populated.url}/index`);

  await page.getByRole('button', { name: 'Rebuild the index…' }).click();
  const confirm = page.getByRole('dialog', { name: 'Rebuild the whole index?' });
  await expect(confirm).toContainText('This cannot be undone or paused.');
  const go = confirm.getByRole('button', { name: 'Rebuild now' });
  await expect(go).toBeDisabled();
  await confirm.getByRole('textbox', { name: 'Type REBUILD to confirm' }).fill('rebuild');
  await expect(go).toBeDisabled();
  await confirm.getByRole('textbox', { name: 'Type REBUILD to confirm' }).fill('REBUILD');
  await expect(go).toBeEnabled();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'confirm');

  // Never confirmed: the stage's index is shared with every other spec.
  await confirm.getByRole('button', { name: 'Cancel' }).click();
  await expect(confirm).toBeHidden();
  await expect(page.getByRole('button', { name: 'Rebuild the index…' })).toBeVisible();
});

test('a member sees the index but none of its controls or error details', async ({ page, playwright }, testInfo) => {
  const populated = stage('populated');
  const admin = await apiAs(playwright, populated, user(populated, 'admin'));
  const member = await makeUser(admin, projectTag(testInfo));
  await admin.dispose();

  await signIn(page, populated, member);
  await expect(page.getByRole('link', { name: 'Settings' })).toBeHidden();
  await page.goto(`${populated.url}/index`);

  await expect(page.getByRole('region', { name: 'Index', exact: true })).toContainText('indexed');
  await expect(page.getByRole('region', { name: /^Failed documents/ })).toBeVisible();
  await expect(page.getByRole('region', { name: /^Failed documents/ })).not.toContainText('EmbeddingError');
  await expect(page.getByRole('button', { name: 'Retry all' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Rebuild the index…' })).toHaveCount(0);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'member');
});

for (const state of ['populated', 'paperless-down'] as const) {
  test(`on a wide window the answer to Check Paperless now (${state}) leaves the button uncovered`, async ({ page }, testInfo) => {
    const width = testInfo.project.use.viewport?.width ?? 0;
    test.skip(width < 1240, 'the answer rises at the foot of a narrower window');
    const where = stage(state);
    await signIn(page, where, user(where, 'admin'));
    // The indexer's next cycle is slow to come, so once the check is asked a newer sync row is fed in.
    let asked = false;
    await page.route('**/api/index/activity', async (route) => {
      const real = await route.fetch();
      const body = (await real.json()) as { cycles: { id: number }[] };
      if (!asked) return route.fulfill({ response: real, json: body });
      const down = state === 'paperless-down';
      const now = new Date().toISOString();
      const sync = {
        id: Math.max(0, ...body.cycles.map((cycle) => cycle.id)) + 1000,
        kind: 'sync',
        started_at: now,
        finished_at: now,
        ok: !down,
        summary: down ? {} : { indexed: 2 },
        detail: down ? 'retrying after error: Paperless is not answering' : 'indexed 2, 0 failed',
      };
      return route.fulfill({ response: real, json: { ...body, cycles: [sync, ...body.cycles] } });
    });
    await page.goto(`${where.url}/index`);

    const button = page.getByRole('button', { name: 'Check Paperless now' });
    await button.click();
    asked = true;
    const answer = page.getByRole('status').filter({ hasText: /^(Checked Paperless|Paperless is still|The AI provider is still)/ });
    await expect(answer).toBeVisible({ timeout: 20_000 });
    // The button is back to its own name once the answer is in, and the answer sits clear of it.
    const [buttonBox, answerBox] = await Promise.all([button.boundingBox(), answer.boundingBox()]);
    expect(buttonBox).not.toBeNull();
    expect(answerBox).not.toBeNull();
    expect(answerBox!.y, 'the answer starts below the button').toBeGreaterThanOrEqual(buttonBox!.y + buttonBox!.height);
    await capture(page, testInfo, `answer-${state}`);
  });
}
