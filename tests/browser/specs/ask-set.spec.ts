// A question over a whole set of documents: reading progress, a partial answer, and reading the rest.
import type { Page, TestInfo } from '@playwright/test';
import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

// The stage reads every Receipt for these (480 in the bulk), 300 at a time.
const PHRASINGS = [
  'How much did I spend on receipts in total',
  'What is the total of all my receipts',
  'Add up all my receipts',
  'How much do my receipts come to',
  'What do all my receipts add up to',
  'Total amount spent across every receipt',
  'Sum of all receipts',
  'How much have I paid according to my receipts',
];

/**
 * A phrasing no other project or repeat of this run has used: each is read afresh only
 * the first time, because the stage keeps what it read. The question mark makes a second set.
 */
function freshQuestion(testInfo: TestInfo): string {
  const project = testInfo.config.projects.findIndex((p) => p.name === testInfo.project.name);
  const n = (project * 3 + testInfo.repeatEachIndex + testInfo.retry * 12) % (PHRASINGS.length * 2);
  const text = PHRASINGS[n % PHRASINGS.length] ?? '';
  return n < PHRASINGS.length ? text : `${text}?`;
}

const reduced = (page: Page) => page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches);
const answers = (page: Page) => page.getByRole('article');
const field = (page: Page) => page.getByRole('textbox', { name: /^Ask (a question|a follow-up)$/ });
const checking = (page: Page) => answers(page).getByText(/^Checking [\d,]+ of [\d,]+ documents$/);

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
});

test('a set question shows its reading, answers in part, stops and resumes, then reads the rest without the page moving', async ({ page }, testInfo) => {
  test.setTimeout(120_000);
  const turn = answers(page);
  await field(page).fill(freshQuestion(testInfo));
  await page.keyboard.press('Enter');

  await test.step('it names the matches and counts the documents checked', async () => {
    await expect(turn.getByText(/^Found [\d,]+ matching documents$/)).toBeVisible();
    await expect(checking(page)).toBeVisible();
    // Under reduced motion no step may rise in (WebKit once kept playing it); otherwise they do.
    const names = await turn.locator('li').evaluateAll((items) => items.map((li) => getComputedStyle(li).animationName));
    expect(names.length).toBeGreaterThan(1);
    if (await reduced(page)) for (const name of names) expect(name).not.toMatch(/rise/);
    else expect(names.some((name) => /rise/.test(name))).toBe(true);
    await expectNoSidewaysScroll(page);
    await capture(page, testInfo, 'checking');
  });

  await test.step('stopping part-way leaves a way to ask again, which picks the reading up', async () => {
    await page.getByRole('button', { name: 'Stop answering' }).click();
    await expect(turn.getByText('Stopped')).toBeVisible();
    await turn.getByRole('button', { name: 'Ask again' }).click();
    await expect(turn.getByText('Stopped')).toBeHidden();
  });

  const partly = turn.getByText(/^Read 300 of [\d,]+ matching documents$/);
  const more = turn.getByRole('button', { name: /^Read the (other|next) [\d,]+$/ });
  const answeredFrom = turn.getByText(/^(Partly answered|Answered) from [\d,]+ documents?/);
  let matched = 0;
  await test.step('it answers in part and offers the rest, with its number', async () => {
    await expect(partly).toBeVisible({ timeout: 60_000 });
    matched = Number(/of ([\d,]+)/.exec((await partly.textContent()) ?? '')?.[1]?.replace(/,/g, ''));
    expect(matched).toBeGreaterThan(300);
    await expect(turn.getByText('Partly answered')).toBeVisible();
    await expect(more).toHaveText(`Read the ${matched - 300 > 2000 ? 'next 2,000' : `other ${(matched - 300).toLocaleString('en-GB')}`}`);
    await expect(more).toHaveCount(1);
    await expectNoSidewaysScroll(page);
    await capture(page, testInfo, 'partly answered');
  });

  await test.step('reading the rest resumes the steps and holds the turn at its height', async () => {
    // Settled: nothing is still fading in, so the height measured is the resting one.
    await expect.poll(() => turn.evaluate((el) => el.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length)).toBe(0);
    const before = await turn.evaluate((el) => el.getBoundingClientRect().height);
    await turn.evaluate((el) => {
      const seen: number[] = [];
      (window as unknown as { __heights: number[] }).__heights = seen;
      const tick = () => {
        // Only while it is still reading: the finished answer may be shorter than the partial one.
        if (/Checking [\d,]+ of [\d,]+ documents/.test(el.textContent ?? '')) seen.push(el.getBoundingClientRect().height);
        requestAnimationFrame(tick);
      };
      tick();
    });
    await more.click();
    await expect(checking(page)).toBeVisible();
    const step = await checking(page).textContent();
    expect(Number(/Checking ([\d,]+) of/.exec(step ?? '')?.[1]?.replace(/,/g, ''))).toBeGreaterThanOrEqual(300);
    await capture(page, testInfo, 'reading the rest');

    await expect(answeredFrom).toBeVisible({ timeout: 60_000 });
    const heights = await page.evaluate(() => (window as unknown as { __heights: number[] }).__heights);
    expect(heights.length).toBeGreaterThan(3);
    expect(Math.min(...heights)).toBeGreaterThanOrEqual(before - 1);
  });

  await test.step('the answer counts every matching document as checked and no longer offers to read more', async () => {
    await expect(partly).toBeHidden();
    await expect(turn.getByText(/^Read [\d,]+ of [\d,]+ matching documents/)).toBeHidden();
    await expect(more).toBeHidden();
    // The status counts the same documents the answer's figures come from.
    const counted = /from ([\d,]+) documents?/.exec((await answeredFrom.textContent()) ?? '')?.[1];
    expect(counted).toBeTruthy();
    await expect(turn.locator('p', { hasText: 'Your receipts come to' })).toContainText(`from ${counted} document`);
    await expect(answeredFrom).not.toContainText(/checked|read/i);
    await expectNoSidewaysScroll(page);
    await capture(page, testInfo, 'answered');
  });
});
