import type { Page } from '@playwright/test';
import { capture } from '../support/capture';
import { ASK, askUrl, expect, expectNoSidewaysScroll, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

const MANY = 40;

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
});

/**
 * The first answer comes back citing MANY documents: the stage's real result, its sources
 * multiplied into fictional ones that borrow the first one's thumbnail. Later questions pass through.
 */
async function answerFromMany(
  page: Page,
  answer = `The garden club kept a receipt for every purchase [doc 90001], the largest being the shed paint [doc ${90_000 + MANY}].`,
): Promise<void> {
  let thumbOf = 0;
  const fake = new Set<number>();
  await page.route(/\/api\/documents\/(\d+)\/thumb/, async (route) => {
    const id = Number(/documents\/(\d+)\//.exec(route.request().url())?.[1]);
    if (!fake.has(id)) return route.continue();
    await route.continue({ url: route.request().url().replace(`/documents/${id}/`, `/documents/${thumbOf}/`) });
  });
  let first = true;
  await page.route('**/api/search/stream', async (route) => {
    if (!first) return route.continue();
    first = false;
    const response = await route.fetch();
    const lines = (await response.text()).split('\n').map((line) => {
      if (line.trim() === '') return line;
      const event = JSON.parse(line) as { type: string; result?: { sources: Record<string, unknown>[]; answer: string; blocks?: unknown[]; coverage?: unknown } };
      if (event.type !== 'result' || event.result === undefined) return line;
      const real = event.result.sources[0] as Record<string, unknown>;
      thumbOf = real['document_id'] as number;
      const sources = Array.from({ length: MANY }, (_, i) => {
        const id = 90_001 + i;
        fake.add(id);
        return {
          ...real,
          document_id: id,
          title: `Garden club receipt ${i + 1}`,
          correspondent: 'Willow Lane Garden Club',
          snippet: 'Seeds, twine and a watering can for the allotment.',
          passages: [{ text: 'Seeds, twine and a watering can for the allotment.' }],
        };
      });
      event.result.sources = sources;
      event.result.answer = answer;
      event.result.blocks = [];
      event.result.coverage = null;
      return JSON.stringify(event);
    });
    await route.fulfill({ response, body: lines.join('\n') });
  });
}

test('a long list of sources does not stretch its turn: the next question starts right after the answer', async ({ page }, testInfo) => {
  await answerFromMany(page);
  await page.goto(askUrl(ASK.insurance));
  const first = page.getByRole('article').first();
  await expect(first.getByText(`Answered from ${MANY} documents`)).toBeVisible();

  await page.getByRole('textbox', { name: 'Ask a follow-up' }).fill(ASK.boiler);
  await page.keyboard.press('Enter');
  const next = page.getByRole('article').nth(1);
  await expect(next.getByText('Answered from 1 document')).toBeVisible();

  // Measured in one frame, as the page may still be scrolling to the new question.
  const { answerBottom, turnBottom, nextTop } = await page.evaluate(() => {
    const [turn, after] = Array.from(document.querySelectorAll('article'));
    const answer = turn?.querySelector('h2')?.parentElement;
    return {
      answerBottom: answer?.getBoundingClientRect().bottom ?? Number.NaN,
      turnBottom: turn?.getBoundingClientRect().bottom ?? Number.NaN,
      nextTop: after?.getBoundingClientRect().top ?? Number.NaN,
    };
  });
  // Some room is fine (beside a short answer the rail stays a few sources tall; below one, the first few
  // sources show); the length of the whole list is not.
  const room = isPhone(testInfo) ? 900 : 160;
  expect(turnBottom).toBeLessThan(answerBottom + room);
  expect(nextTop).toBeLessThan(answerBottom + 64 + room);
  await expectNoSidewaysScroll(page);

  await first.evaluate((turn) => turn.scrollIntoView({ block: 'start' }));
  await capture(page, testInfo, 'many sources');
  if (isPhone(testInfo)) {
    const all = first.getByRole('button', { name: `Show all ${MANY} sources` });
    await expect(all).toBeVisible();
    await all.evaluate((button) => button.scrollIntoView({ block: 'center' }));
    await capture(page, testInfo, 'the first few sources');
    const cards = first.getByRole('region', { name: 'Sources' }).getByRole('listitem');
    // The fold in the component and the CSS that hides the rest must agree.
    await expect(cards.filter({ visible: true })).toHaveCount(5);
    await all.click();
    await expect(cards.last()).toBeVisible();
    // The button that had focus is gone; focus moves on to the first source it showed.
    await expect(cards.nth(5).getByRole('button')).toBeFocused();
    await capture(page, testInfo, 'all sources shown');
  }
});

test('pointing at a late citation brings its source into view beside the answer', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'the sources sit beside the answer only on a wide screen');
  await answerFromMany(page);
  await page.goto(askUrl(ASK.insurance));
  const turn = page.getByRole('article').first();
  await expect(turn.getByText(`Answered from ${MANY} documents`)).toBeVisible();

  await turn.locator(`[aria-label^="Source ${MANY}:"]`).hover();
  const card = turn.getByRole('region', { name: 'Sources' }).getByRole('listitem').nth(MANY - 1);
  await expect
    .poll(async () => {
      const box = await card.boundingBox();
      const rail = await turn.getByRole('region', { name: 'Sources' }).evaluate((r) => {
        const scroller = r.parentElement as HTMLElement;
        const rect = scroller.getBoundingClientRect();
        return { top: Math.max(rect.top, 0), bottom: Math.min(rect.bottom, window.innerHeight) };
      });
      return box !== null && box.y >= rail.top - 1 && box.y + box.height <= rail.bottom + 1;
    })
    .toBe(true);
  // A new answer's sources fade in one after another; the shot waits for the last.
  await card.evaluate((item) => Promise.all(item.getAnimations().map((animation) => animation.finished)));
  await capture(page, testInfo, 'late source in view');
});

test('pointing at a citation partway down a long answer brings its source on screen', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'the sources sit beside the answer only on a wide screen');
  const paragraphs = Array.from(
    { length: 24 },
    (_, i) =>
      `In week ${i + 1} the garden club bought seed trays, twine, a hand fork and a bag of compost for the allotment beds, ` +
      `and the treasurer noted each item against the season's budget before the next meeting [doc ${90_001 + i}].`,
  );
  await answerFromMany(page, paragraphs.join('\n\n'));
  await page.goto(askUrl(ASK.insurance));
  const turn = page.getByRole('article').first();
  await expect(turn.getByText(`Answered from ${MANY} documents`)).toBeVisible();

  // The answer's words fade in one after another; the badge is pointed at once they are all in.
  await turn.evaluate((t) => Promise.all(t.getAnimations({ subtree: true }).map((animation) => animation.finished)));
  // One partway down, where the rail stays put on screen, and one near the end, where it is held to the answer's foot.
  for (const n of [14, 22]) {
    const badge = turn.locator(`[aria-label^="Source ${n}:"]`);
    await badge.evaluate((b) => b.scrollIntoView({ block: 'center' }));
    await badge.hover();
    const card = turn.getByRole('region', { name: 'Sources' }).getByRole('listitem').nth(n - 1);
    await expect
      .poll(() =>
        // Measured once the rail has stopped scrolling, so a card passing through the view does not count.
        card.evaluate(
          (item) =>
            new Promise<boolean>((resolve) => {
              const rail = item.closest('section')?.parentElement as HTMLElement;
              let last = Number.NaN;
              let still = 0;
              const settle = (): void => {
                still = rail.scrollTop === last ? still + 1 : 0;
                last = rail.scrollTop;
                if (still < 10) return void requestAnimationFrame(settle);
                const box = item.getBoundingClientRect();
                const view = rail.getBoundingClientRect();
                resolve(box.top >= 0 && box.bottom <= window.innerHeight && box.top >= view.top - 1 && box.bottom <= view.bottom + 1);
              };
              requestAnimationFrame(settle);
            }),
        ),
      )
      .toBe(true);
    await capture(page, testInfo, `source ${n} in view`);
  }
});

test('every source of a new answer is fading in within half a second, however many there are', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'the sources sit beside the answer only on a wide screen');
  await answerFromMany(page);
  await page.goto(askUrl(ASK.insurance));
  const turn = page.getByRole('article').first();
  await expect(turn.getByText(`Answered from ${MANY} documents`)).toBeVisible();

  const last = turn.getByRole('region', { name: 'Sources' }).getByRole('listitem').nth(MANY - 1);
  const finish = await last.evaluate((item) => {
    const fade = item.getAnimations().find((a) => (a as CSSAnimation).animationName.includes('note-fade'));
    const timing = fade?.effect?.getComputedTiming();
    return timing === undefined ? Number.NaN : Number(timing.delay) + Number(timing.duration);
  });
  expect(finish).toBeLessThan(500);
});
