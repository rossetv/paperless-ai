import type { Page } from '@playwright/test';
import { capture } from '../support/capture';
import { ASK, askUrl, expect, expectNoSidewaysScroll, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

const EXTREMES = [
  'Letter confirming the outcome',
  'Everything folder cover sheet',
  'Chimney inspection report',
  '電気料金のお知らせ',
  'فاتورة البريد السريع',
  'Building regulations handbook',
  'Tenancy agreement with full schedules',
  'Untitled scan',
];

async function documentId(page: Page, base: string, title: string): Promise<number> {
  const found = await page.request.get(`${base}/api/documents?query=${encodeURIComponent(title)}`);
  const id = ((await found.json()) as { documents: { id: number }[] }).documents[0]?.id;
  expect(id, `a document called "${title}"`).toBeDefined();
  return id as number;
}

/** Opens a path, waits for its screen to settle, and checks it fits the window. */
async function fits(page: Page, url: string, ready: () => Promise<void>): Promise<void> {
  await page.goto(url);
  await ready();
  await expectNoSidewaysScroll(page);
}

test('no signed-out screen scrolls sideways', async ({ page }) => {
  const populated = stage('populated');
  await fits(page, populated.url, () => expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible());
  await fits(page, stage('fresh').url, () => expect(page.getByRole('heading', { name: 'Set up Paperless AI' })).toBeVisible());
});

test('no screen of the app scrolls sideways, whoever looks and however much it holds', async ({ page }, testInfo) => {
  // Thirty-odd screens and four large documents: well over the default budget on a busy machine.
  test.slow();
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));

  await fits(page, `${populated.url}/`, () => expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible());
  await fits(page, askUrl(ASK.insurance), () => expect(page.getByRole('article').getByText('Answered from 2 documents')).toBeVisible());
  await fits(page, `${populated.url}/library`, () => expect(page.getByText('2,424 documents')).toBeVisible());
  await fits(page, `${populated.url}/library?view=grid`, () => expect(page.getByText('2,424 documents')).toBeVisible());
  await fits(page, `${populated.url}/library?sort=title&desc=1`, () => expect(page.getByText('2,424 documents')).toBeVisible());
  await fits(page, `${populated.url}/index`, () => expect(page.getByRole('region', { name: 'Workers' })).toBeVisible());
  await fits(page, `${populated.url}/settings`, () => expect(page.getByRole('heading', { level: 1 })).toHaveText(/^(Overview|Settings)$/));
  for (const [path, title] of [
    ['paperless', 'Paperless'],
    ['ai', 'AI'],
    ['reading', 'Reading scans'],
    ['sorting', 'Sorting and tagging'],
    ['search', 'Search and answers'],
    ['system', 'System'],
  ]) {
    await fits(page, `${populated.url}/settings/${path}`, () => expect(page.getByRole('heading', { name: title, level: 1 })).toBeVisible());
  }
  await fits(page, `${populated.url}/settings/users`, () => expect(page.getByRole('heading', { name: 'Users', level: 1 })).toBeVisible());
  await fits(page, `${populated.url}/settings/keys`, () => expect(page.getByRole('heading', { name: 'API keys', level: 1 })).toBeVisible());
  await fits(page, `${populated.url}/settings/account`, () => expect(page.getByRole('heading', { name: 'Your account', level: 1 })).toBeVisible());

  for (const title of EXTREMES) {
    const id = await documentId(page, populated.url, title);
    for (const path of [`/document/${id}`, `/library/document/${id}`]) {
      await fits(page, `${populated.url}${path}`, () => expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible());
    }
  }

  await page.goto(`${populated.url}/library?q=${encodeURIComponent('Letter confirming')}`);
  await expect(page.getByText(/1 matching document/)).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'extreme title in the library');
});

test('with reduced motion nothing moves on a screen change, and the answer is there at once', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));

  // Fading and colour changes are fine; anything that moves or resizes is not.
  const movement = (): Promise<string[]> =>
    page.evaluate(() => {
      const still = new Set(['opacity', 'color', 'background-color', 'border-color', 'outline-color', 'fill', 'stroke']);
      const moving: string[] = [];
      for (const animation of document.getAnimations()) {
        const timing = animation.effect?.getComputedTiming();
        if (timing === undefined || timing.iterations === Infinity) continue;
        const keyframes = (animation.effect as KeyframeEffect).getKeyframes();
        for (const frame of keyframes) {
          for (const property of Object.keys(frame)) {
            if (['offset', 'easing', 'composite', 'computedOffset'].includes(property)) continue;
            const dashed = property.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`);
            if (!still.has(dashed)) moving.push(dashed);
          }
        }
      }
      return moving;
    });

  const nav = page.getByRole('navigation', { name: 'Main' });
  for (const name of ['Library', 'Ask', 'Settings']) {
    await nav.getByRole('link', { name }).click();
    // Let the screen finish arriving, so the next step does not abandon its files mid-load.
    await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();
    expect(await movement(), `moving to ${name}`).toEqual([]);
  }

  await page.goto(askUrl(ASK.electricity));
  await expect(page.getByRole('article').getByText('Answered from 1 document')).toBeVisible();
  // The whole answer is there at once instead of arriving word by word.
  await expect(page.getByRole('article')).toContainText('came to 120.00 EUR, paid by direct debit by 28 March');
  expect(await movement(), 'the answer arriving').toEqual([]);
});
