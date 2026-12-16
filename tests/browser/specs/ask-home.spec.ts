// The motion of the Ask home: the bar growing under focus, the rows coming in,
// and the handover between the home and an answer.
import type { Locator, Page, TestInfo } from '@playwright/test';
import { capture } from '../support/capture';
import { ASK, askUrl, expect, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
});

const bar = (page: Page) => page.getByRole('search', { name: 'Ask' });
const field = (page: Page) => page.getByRole('textbox', { name: /^Ask (a question|a follow-up)$/ });
const rows = (page: Page) => page.getByRole('region', { name: /From your archive/ }).getByRole('button');

const reduced = (testInfo: TestInfo) => testInfo.project.use.reducedMotion === 'reduce';

type Box = { x: number; y: number; width: number; height: number };

async function box(locator: Locator): Promise<Box> {
  return locator.evaluate((el) => {
    const r = el.getBoundingClientRect();
    return { x: r.x, y: r.y, width: r.width, height: r.height };
  });
}

async function boxes(locator: Locator): Promise<Box[]> {
  return locator.evaluateAll((els) =>
    els.map((el) => {
      const r = el.getBoundingClientRect();
      return { x: r.x, y: r.y, width: r.width, height: r.height };
    }),
  );
}

/** Waits until every movement with an end has ended; a spinner goes on. */
async function settled(page: Page): Promise<void> {
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          document
            .getAnimations()
            .filter((a) => a.playState === 'running' && a.effect?.getTiming().iterations !== Infinity)
            .map((a) => (a as CSSAnimation).animationName ?? (a as CSSTransition).transitionProperty ?? 'script'),
      ),
    )
    .toEqual([]);
}

/** Saves a frame `ms` into what is moving, then lets it run on. */
async function frameAt(page: Page, testInfo: TestInfo, ms: number, name: string): Promise<void> {
  await page.evaluate((at) => {
    for (const animation of document.getAnimations()) {
      animation.pause();
      animation.currentTime = at;
    }
  }, ms);
  await capture(page, testInfo, name);
  await page.evaluate(() => {
    for (const animation of document.getAnimations()) animation.play();
  });
}

test('the bar grows and lifts when typed in, and nothing around it moves', async ({ page }, testInfo) => {
  await expect(rows(page).first()).toBeVisible();
  await settled(page);
  const around = page.locator('h1, h2, section button');
  const before = await boxes(around);
  const rest = await box(bar(page));

  await field(page).click();
  if (!reduced(testInfo)) await frameAt(page, testInfo, 80, 'bar growing');
  await settled(page);
  const focused = await box(bar(page));

  expect(focused.width, 'the bar grows').toBeGreaterThan(rest.width + 8);
  expect(focused.y, 'the bar lifts').toBeLessThan(rest.y);
  expect(focused.height).toBe(rest.height);
  expect(await boxes(around), 'the page around the bar stays put').toEqual(before);
  await capture(page, testInfo, 'bar focused');
});

test('the rows of the home come in one after another', async ({ page }, testInfo) => {
  test.skip(reduced(testInfo), 'reduced motion has no entrance');
  await expect(rows(page).first()).toBeVisible();
  const entrances = await page.locator('section li').evaluateAll((items) =>
    items.map((item) => {
      const style = getComputedStyle(item);
      return { name: style.animationName, delay: Number.parseFloat(style.animationDelay) };
    }),
  );
  expect(entrances.length).toBeGreaterThan(2);
  for (const entrance of entrances) expect(entrance.name).not.toBe('none');
  const delays = entrances.map((entrance) => entrance.delay);
  expect(delays, 'each row starts after the one above').toEqual([...delays].sort((a, b) => a - b));
  expect(new Set(delays).size).toBe(delays.length);
});

test('under reduced motion the home and the bar change at once', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.reload();
  await expect(rows(page).first()).toBeVisible();
  const items = await page.locator('section li').evaluateAll((els) => els.map((el) => getComputedStyle(el).animationName));
  expect(items.every((name) => name === 'none'), 'no row entrance').toBe(true);

  const rest = await box(bar(page));
  await field(page).click();
  const moving = await bar(page).evaluate((el) => el.getAnimations().length);
  expect(moving, 'the bar does not ease into focus').toBe(0);
  expect((await box(bar(page))).width).toBeGreaterThan(rest.width);
});

test('asking hands the bar over to its docked place, and going back brings it home', async ({ page }, testInfo) => {
  // Where the bar sits under an answer opened directly.
  await page.goto(askUrl(ASK.insurance));
  await expect(page.getByRole('article')).toHaveCount(1);
  await field(page).blur();
  await settled(page);
  const docked = await box(bar(page));

  await page.goto(stage('populated').url);
  await expect(rows(page).first()).toBeVisible();
  await settled(page);
  const home = await box(bar(page));
  if (!isPhone(testInfo)) expect(home.y, 'at home the bar rests in the column').toBeLessThan(docked.y - 100);

  // The fading copy of the home lives for a moment only: note where it appears.
  const titleTop = await page.getByRole('heading', { name: 'Ask your documents' }).evaluate((el) => el.getBoundingClientRect().top);
  await page.evaluate(() => {
    const seen: number[] = [];
    (window as unknown as { leftAt: number[] }).leftAt = seen;
    new MutationObserver((records) => {
      for (const record of records) {
        for (const node of record.addedNodes) {
          const title = node instanceof HTMLElement && node.inert ? node.querySelector('h1') : null;
          if (title !== null && title !== undefined) seen.push(title.getBoundingClientRect().top);
        }
      }
    }).observe(document.body, { childList: true, subtree: true });
  });

  await rows(page).first().click();
  if (!reduced(testInfo)) {
    await page.locator('[inert]').waitFor({ state: 'attached', timeout: 2000 }).catch(() => undefined);
    await frameAt(page, testInfo, 60, 'handing over');
  }
  await expect(page.getByRole('article')).toHaveCount(1);
  await field(page).blur();
  await settled(page);
  const leftAt = await page.evaluate(() => (window as unknown as { leftAt: number[] }).leftAt);
  if (reduced(testInfo)) expect(leftAt, 'under reduced motion the home simply goes').toEqual([]);
  else expect(leftAt, 'the home fades out where it stood').toEqual([titleTop]);
  await expect(page.locator('[inert]'), 'the fading home is gone once it has faded').toHaveCount(0);
  const landed = await box(bar(page));
  expect(Math.abs(landed.y - docked.y), 'the bar lands where an answer keeps it').toBeLessThanOrEqual(1);
  expect(Math.abs(landed.x - docked.x)).toBeLessThanOrEqual(1);
  await capture(page, testInfo, 'docked');

  await page.goBack();
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  if (!reduced(testInfo)) await frameAt(page, testInfo, 120, 'going home');
  await field(page).blur();
  await settled(page);
  // On a wide screen the bar rests over its place in the column, which now also offers the last answer.
  const place = page.locator('h1 ~ div[aria-hidden="true"]');
  await expect
    .poll(async () => Math.abs((await box(bar(page))).y - (isPhone(testInfo) ? home : await box(place)).y), {
      message: 'the bar is back in its place at home',
    })
    .toBeLessThanOrEqual(1);
  await capture(page, testInfo, 'home again');
});

test('the home leaves as it was on screen, with rows still coming in caught where they were', async ({ page }, testInfo) => {
  test.skip(reduced(testInfo), 'reduced motion has no entrance and nothing fading');
  await page.reload();
  // Hold the entrance once the first row is coming in and the lowest have not started, and note how each row looks.
  const shown = await page.evaluate(async () => {
    const first = (): Element | null => document.querySelector('section li');
    for (;;) {
      await new Promise((resolve) => requestAnimationFrame(resolve));
      const row = first();
      const entrance = row?.getAnimations()[0];
      if (entrance !== undefined && Number(entrance.currentTime) >= 150) break;
    }
    for (const animation of document.getAnimations()) animation.pause();
    return Array.from(document.querySelectorAll('section li'), (li) => Number(getComputedStyle(li).opacity));
  });
  expect(Math.min(...shown), 'the lowest rows are still coming in').toBeLessThan(0.5);

  await page.evaluate(() => {
    const left: number[][] = [];
    (window as unknown as { left: number[][] }).left = left;
    new MutationObserver((records) => {
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (!(node instanceof HTMLElement && node.inert)) continue;
          left.push(Array.from(node.querySelectorAll('section li'), (li) => Number(getComputedStyle(li).opacity)));
        }
      }
    }).observe(document.body, { childList: true, subtree: true });
  });
  await rows(page).first().click();
  await expect(page.getByRole('article')).toHaveCount(1);
  const left = await page.evaluate(() => (window as unknown as { left: number[][] }).left);
  expect(left).toHaveLength(1);
  expect(left[0]?.map((o) => Math.round(o * 100) / 100), 'each row leaves as it looked').toEqual(shown.map((o) => Math.round(o * 100) / 100));
});

test('a long thread read far down fades where it is read, without sliding', async ({ page }, testInfo) => {
  test.skip(reduced(testInfo), 'reduced motion has nothing fading');
  await expect(rows(page).first()).toBeVisible();
  await rows(page).first().click();
  const answer = page.getByRole('article');
  await expect(answer).toHaveCount(1);
  await settled(page);
  // A long answer, read 3000 px down.
  await answer.evaluate((article) => {
    const more = document.createElement('div');
    more.style.height = '4000px';
    article.append(more);
  });
  await page.evaluate(() => window.scrollTo(0, 3000));

  // The part of the fading copy in the middle of the window, at the start of the fade and at its end.
  await page.evaluate(() => {
    const drift: number[] = [];
    (window as unknown as { drift: number[] }).drift = drift;
    new MutationObserver((records) => {
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (!(node instanceof HTMLElement && node.inert)) continue;
          const [fade] = node.getAnimations();
          if (fade === undefined) continue;
          const middle = window.innerHeight / 2;
          const marker = document.createElement('i');
          marker.style.cssText = `position: absolute; left: 0; top: ${middle - node.getBoundingClientRect().top}px; width: 1px; height: 1px;`;
          node.append(marker);
          fade.pause();
          fade.currentTime = 0;
          const start = marker.getBoundingClientRect().top;
          const end = Number(fade.effect?.getComputedTiming().endTime ?? 0);
          fade.currentTime = end - 1;
          drift.push(marker.getBoundingClientRect().top - start);
          fade.play();
        }
      }
    }).observe(document.body, { childList: true, subtree: true });
  });
  await page.goBack();
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  await expect.poll(() => page.evaluate(() => (window as unknown as { drift: number[] }).drift.length)).toBe(1);
  const [drift] = await page.evaluate(() => (window as unknown as { drift: number[] }).drift);
  expect(Math.abs(drift ?? Infinity), 'what was being read stays where it was read').toBeLessThanOrEqual(2);
});
