// A question over a whole set of documents: reading progress, a partial answer, and reading the rest.
import { mkdirSync, rmSync } from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import type { Locator, Page, TestInfo } from '@playwright/test';
import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, signIn, test } from '../support/app';
import { stage, user, type StageState } from '../support/stage';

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
 * A phrasing no other project or repeat of this run has used, so no answer stored for an
 * earlier ask is served. The question mark makes a second set.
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
const turnedAway = (page: Page) =>
  answers(page).getByText(/^Read (none|[\d,]+) of [\d,]+ matching documents: other questions that read many documents are running\. Try again in a moment\.$/);

/**
 * Waits for *reading*, asking again while the question is turned away because other questions
 * (other projects of this run) hold every reading slot, as a person would. Bounded: it fails
 * once the slots stay taken for too many tries.
 */
async function pastTurnedAway(page: Page, reading: Locator, beforeAskingAgain?: () => Promise<void>): Promise<void> {
  const away = turnedAway(page);
  for (let tries = 0; ; tries += 1) {
    await expect(reading.or(away)).toBeVisible({ timeout: 90_000 });
    if (!(await away.isVisible())) return;
    expect(tries, 'turned away every time it asked again').toBeLessThan(20);
    // A pause, as a person would wait before asking again, so the questions reading can finish.
    await page.waitForTimeout(3_000);
    await beforeAskingAgain?.();
    await answers(page).getByRole('button', { name: 'Ask again' }).click();
    await expect(away).toBeHidden();
  }
}

// The app keeps each document's reading for every later question, so a second ask would be
// answered from those readings at once, with no reading to see. Each test takes this lock
// for its whole run, so no other project reads the receipts meanwhile, and starts with none kept.
const lock = path.join(path.dirname(process.env['STAGE_FILE'] ?? ''), 'ask-set.lock');
let held = false;

async function takeLock(): Promise<void> {
  for (;;) {
    try {
      mkdirSync(lock);
      held = true;
      return;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
  }
}

function forgetReadings(state: StageState): void {
  const db = new DatabaseSync(path.join(state.logs, 'app.db'));
  try {
    db.exec('PRAGMA busy_timeout = 5000; DELETE FROM document_facts; DELETE FROM set_plans;');
  } finally {
    db.close();
  }
}

test.beforeEach(async ({ page }) => {
  // Long enough to wait for the other projects' turns at the lock as well as its own.
  test.setTimeout(600_000);
  const populated = stage('populated');
  await takeLock();
  forgetReadings(populated);
  await signIn(page, populated, user(populated, 'admin'));
});

test.afterEach(() => {
  // Only the lock this test took: one that timed out waiting leaves the holder's alone.
  if (held) rmSync(lock, { recursive: true, force: true });
  held = false;
});

test('a set question shows its reading, answers in part, stops and resumes, then reads the rest without the page moving', async ({ page }, testInfo) => {
  const turn = answers(page);
  await field(page).fill(freshQuestion(testInfo));
  await page.keyboard.press('Enter');

  await test.step('it names the matches and counts the documents checked', async () => {
    await pastTurnedAway(page, checking(page));
    await expect(turn.getByText(/^Found [\d,]+ matching documents$/)).toBeVisible();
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
    await pastTurnedAway(page, partly);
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
    const height = () => turn.evaluate((el) => el.getBoundingClientRect().height);
    let before = await height();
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
    // Asked again after a turn-away, the turn holds the height it has then.
    await pastTurnedAway(page, checking(page), async () => {
      before = await height();
      await page.evaluate(() => (window as unknown as { __heights: number[] }).__heights.splice(0));
    });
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
