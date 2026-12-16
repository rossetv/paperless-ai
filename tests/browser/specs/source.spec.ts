import { capture } from '../support/capture';
import { ASK, askUrl, expect, expectNoSidewaysScroll, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

const clause = (n: number): string =>
  `Clause ${n}. The tenant shall keep the premises in good repair and return them at the end of the term ` +
  `in the condition recorded in the inventory, fair wear and tear excepted. Schedule ${n} lists the fixtures covered by this clause.`;

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
});

test('a source opens its document with the cited passage marked, and Back returns to the answer', async ({ page }, testInfo) => {
  let searches = 0;
  page.on('request', (request) => {
    if (request.url().includes('/api/search/stream')) searches += 1;
  });
  await page.goto(askUrl(ASK.boiler));
  await page.locator('p', { hasText: 'parts and labour warranty' }).getByRole('button', { name: /^Source 1:/ }).click();

  await expect(page).toHaveURL(/\/document\/\d+\?.*cite=1/);
  const mark = page.locator('article mark');
  await expect(mark).toHaveCount(1);
  await expect(mark).toContainText('Annual boiler service completed 12 October 2025');
  // The quote and the passage marked in the page are both on the first screen, on every width.
  await expect(page.getByRole('heading', { name: 'Cited in your answer' })).toBeInViewport();
  await expect(page.getByRole('blockquote')).toContainText('Thermaline 30i combi boiler');
  const quote = page.getByRole('blockquote');
  await expect(quote).toBeInViewport({ ratio: 1 });
  await expect(mark).toBeInViewport({ ratio: 1 });
  // Not under the document's bar floating at the foot of the screen either.
  const quoteBox = await quote.boundingBox();
  const barBox = await page.getByRole('navigation', { name: 'Document' }).boundingBox();
  expect(quoteBox && barBox).toBeTruthy();
  if (quoteBox && barBox) expect(quoteBox.y + quoteBox.height).toBeLessThanOrEqual(barBox.y);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'document');

  await page.getByRole('link', { name: 'Back to the answer' }).click();
  await expect(page).toHaveURL(/\/\?q=/);
  await expect(page.getByRole('article').getByText('Answered from 1 document')).toBeVisible();
  // The kept answer is shown again, not asked again.
  expect(searches).toBe(1);
});

test('several cited passages are stepped through, and the page can be shown instead of the text', async ({ page }, testInfo) => {
  const populated = stage('populated');
  const found = await page.request.get(`${populated.url}/api/documents?query=${encodeURIComponent('Tenancy agreement')}`);
  const id = ((await found.json()) as { documents: { id: number }[] }).documents[0]?.id;
  expect(id).toBeDefined();

  // An answer hands its passages to the document through the history entry.
  await page.goto(`${populated.url}/document/${id}?cite=1`);
  await expect(page.getByRole('heading', { name: /Tenancy agreement/ })).toBeVisible();
  await page.evaluate(
    (passages) => history.replaceState({ usr: { passages }, key: 'cited', idx: 0 }, ''),
    [{ text: clause(5) }, { text: clause(30), page_hint: 12 }, { text: clause(55) }],
  );
  await page.reload();

  const marks = page.locator('article mark');
  await expect(marks).toHaveCount(3);
  const previous = page.getByRole('button', { name: 'Previous passage' });
  const next = page.getByRole('button', { name: 'Next passage' });
  await expect(page.getByText('1 of 3')).toBeVisible();
  await expect(previous).toBeDisabled();
  await expect(marks.nth(0)).toBeInViewport();
  await capture(page, testInfo, 'first passage');

  await next.click();
  await expect(page.getByText('2 of 3')).toBeVisible();
  await expect(marks.nth(1)).toBeInViewport();
  await next.click();
  await expect(page.getByText('3 of 3')).toBeVisible();
  await expect(next).toBeDisabled();
  await expect(marks.nth(2)).toBeInViewport();
  await previous.click();
  await expect(page.getByText('2 of 3')).toBeVisible();
  await expectNoSidewaysScroll(page);

  await page.getByRole('radio', { name: 'Page' }).click();
  await expect(page.locator('main img[src$="/thumb"]')).toBeVisible();
  await expect(page.locator('article')).toHaveCount(0);
  await expect(next).toBeHidden();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'page view');

  await page.getByRole('radio', { name: 'Text' }).click();
  await expect(marks).toHaveCount(3);
  await expect(page.locator('main img[src$="/thumb"]')).toBeHidden();
});
