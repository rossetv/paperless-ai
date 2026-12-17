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

  await rows(page).first().click();
  await expect(page.getByRole('article')).toHaveCount(1);
  await page.evaluate(() => {
    (window as unknown as { before: Set<Animation> }).before = new Set(document.getAnimations());
  });
  await page.goBack();
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  // Everything that starts moving coming home, the light behind the screen included.
  const started = await page.evaluate(() => {
    const before = (window as unknown as { before: Set<Animation> }).before;
    return document
      .getAnimations()
      .filter((a) => !before.has(a) && a.effect?.getTiming().iterations !== Infinity)
      .map((a) => (a.effect instanceof KeyframeEffect ? a.effect.target : null))
      .filter((target) => target !== null)
      .map((target) => `${target?.tagName.toLowerCase()}.${String(target?.className)}`);
  });
  expect(started, 'coming home, nothing on the Ask screen moves').toEqual([]);
  // The light behind the screen changes with it on some screens; it changes at once too.
  const lights = await page.getByTestId('background').evaluate((background) => getComputedStyle(background.firstElementChild as Element).transitionDuration);
  expect(lights.split(',').map((d) => Number.parseFloat(d)), 'the background light does not fade').toEqual([0]);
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
  await expect(rows(page).first()).toBeVisible();
  // The suggestions and the recent questions arrive separately: hold the entrance once both have.
  await page.waitForLoadState('networkidle');
  // Hold the entrance 150 ms in, where the first row is coming in and the lowest have not started. The clock is set, not
  // waited for: a slow frame cannot carry the entrance past it.
  const shown = await page.evaluate(async () => {
    const entering = (): Animation[] => Array.from(document.querySelectorAll('section li'), (li) => li.getAnimations()).flat();
    while (entering().length === 0) await new Promise((resolve) => requestAnimationFrame(resolve));
    for (const animation of entering()) {
      animation.pause();
      animation.currentTime = 150;
    }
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

/** Notes, for every view copy that starts fading, how far it is through the fade at each moment the arriving view shows. */
async function watchArrival(page: Page): Promise<void> {
  await page.evaluate(() => {
    const overlap: number[][] = [];
    (window as unknown as { overlap: number[][] }).overlap = overlap;
    new MutationObserver((records) => {
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (!(node instanceof HTMLElement && node.inert)) continue;
          const [fade] = node.getAnimations();
          if (fade === undefined) continue;
          fade.pause();
          // Some browsers start the arriving view's animation a frame or two after the copy appears.
          const findArrival = (frames: number): void => {
            const arrival = document
              .getAnimations()
              .find((a) => a.effect instanceof KeyframeEffect && a.effect.target !== node && String((a as CSSAnimation).animationName).includes('arrive'));
            if (arrival === undefined) {
              if (frames > 0) requestAnimationFrame(() => findArrival(frames - 1));
              else fade.play();
              return;
            }
            const target = (arrival.effect as KeyframeEffect).target as Element;
            arrival.pause();
            for (let t = 0; t <= 400; t += 10) {
              fade.currentTime = t;
              arrival.currentTime = t;
              overlap.push([t, Number(getComputedStyle(node).opacity), Number(getComputedStyle(target).opacity)]);
            }
            fade.play();
            arrival.play();
          };
          findArrival(30);
        }
      }
    }).observe(document.body, { childList: true, subtree: true });
  });
}

test('the arriving view shows only once the one leaving is all but gone', async ({ page }, testInfo) => {
  test.skip(reduced(testInfo), 'reduced motion has nothing fading');
  await expect(rows(page).first()).toBeVisible();
  await settled(page);
  await watchArrival(page);
  await rows(page).first().click();
  await expect(page.getByRole('article')).toHaveCount(1);
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { overlap: number[][] }).overlap.length), {
      message: 'a copy faded as an answer arrived',
    })
    .toBeGreaterThan(0);
  const overlap = await page.evaluate(() => (window as unknown as { overlap: number[][] }).overlap);
  const both = overlap.filter(([, leaving, arriving]) => (leaving ?? 0) > 0.08 && (arriving ?? 0) > 0.08);
  expect(both, 'moments both views can be read').toEqual([]);
});

/** Asks from the home, then `more` follow-ups, and waits for every answer. */
async function threadOf(page: Page, more: number): Promise<Locator> {
  const answers = page.getByRole('article');
  const newQuestion = answers.last().getByRole('button', { name: 'New question' });
  await rows(page).first().click();
  await expect(newQuestion).toBeVisible();
  const followUps = [ASK.boiler, ASK.electricity, ASK.insurance];
  for (let i = 0; i < more; i += 1) {
    await field(page).fill(followUps[i % followUps.length] ?? ASK.boiler);
    await page.keyboard.press('Enter');
    await expect(answers).toHaveCount(i + 2);
    await expect(newQuestion).toBeVisible();
  }
  return answers;
}

const newQuestionFrom = (answers: Locator) =>
  answers.last().getByRole('button', { name: 'New question' }).evaluate((button) => (button as HTMLElement).click());

test('starting a new question from a thread read far down fades that thread where it was read', async ({ page }, testInfo) => {
  test.skip(reduced(testInfo), 'reduced motion has nothing fading');
  await expect(rows(page).first()).toBeVisible();
  const answers = await threadOf(page, 3);
  await settled(page);
  await page.evaluate(() => window.scrollTo(0, (document.documentElement.scrollHeight - window.innerHeight) / 2));
  // The thread as it stands on screen: the view holding the answers.
  const view = await answers.first().evaluate((article) => {
    const r = (article.parentElement?.parentElement as HTMLElement).getBoundingClientRect();
    return { top: Math.round(r.top), height: Math.round(r.height) };
  });
  expect(view.top, 'the thread is read well down').toBeLessThan(-200);
  await page.evaluate(() => {
    const left: { top: number; height: number }[] = [];
    (window as unknown as { left: typeof left }).left = left;
    new MutationObserver((records) => {
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (node instanceof HTMLElement && node.inert) left.push({ top: Math.round(Number.parseFloat(node.style.top)), height: Math.round(Number.parseFloat(node.style.height)) });
        }
      }
    }).observe(document.body, { childList: true, subtree: true });
  });
  await newQuestionFrom(answers);
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  const left = await page.evaluate(() => (window as unknown as { left: { top: number; height: number }[] }).left);
  expect(left, 'the thread fades from where it was read, whole').toEqual([view]);
});

test('a new question from a thread opened again with Back starts the home at its top', async ({ page }, testInfo) => {
  // A short window, so the home is taller than it on every width.
  if (!isPhone(testInfo)) await page.setViewportSize({ width: testInfo.project.use.viewport?.width ?? 1440, height: 600 });
  await expect(rows(page).first()).toBeVisible();
  const answers = await threadOf(page, 2);
  await newQuestionFrom(answers);
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  await page.goBack();
  await expect(answers).toHaveCount(3);
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await newQuestionFrom(answers);
  const title = page.getByRole('heading', { name: 'Ask your documents' });
  await expect(title).toBeVisible();
  expect(await page.evaluate(() => window.scrollY), 'the home starts at its top').toBe(0);
  expect((await box(title)).y).toBeGreaterThan(0);
});

test('a row\'s arrow shows only once its note has moved out of the way', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo) || reduced(testInfo), 'only a pointer hovers, and reduced motion moves nothing');
  await expect(rows(page).first()).toBeVisible();
  await settled(page);
  const row = rows(page).nth(1);
  await row.hover();
  const clashes = await row.evaluate((button) => {
    const note = button.querySelector('span:nth-child(2)') as HTMLElement;
    const arrow = button.querySelector('svg') as SVGElement;
    const moving = [...note.getAnimations(), ...arrow.getAnimations()];
    if (moving.length === 0) return null;
    for (const a of moving) a.pause();
    const found: number[] = [];
    for (let t = 0; t <= 400; t += 10) {
      for (const a of moving) a.currentTime = t;
      const shown = Number(getComputedStyle(arrow).opacity) > 0.05;
      if (shown && arrow.getBoundingClientRect().left < note.getBoundingClientRect().right + 2) found.push(t);
    }
    for (const a of moving) a.play();
    return found;
  });
  expect(clashes, 'the note and arrow were caught moving').not.toBeNull();
  expect(clashes, 'moments the arrow shows over the note').toEqual([]);
});

for (const size of [
  { width: 1288, height: 667 },
  { width: 1355, height: 719 },
  { width: 1288, height: 440 },
]) {
  test(`on a ${size.width}x${size.height} window the home bar scrolls with the page and stays under the nav`, async ({ page }, testInfo) => {
    test.skip(isPhone(testInfo), 'a phone keeps the bar at the foot');
    await page.setViewportSize(size);
    // A question asked puts the last answer and the questions asked before on the home, so it outgrows the window.
    await threadOf(page, 0);
    await page.goBack();
    await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
    await expect(rows(page).first()).toBeVisible();
    await field(page).blur();
    await settled(page);
    const title = page.getByRole('heading', { name: 'Ask your documents' });
    const nav = page.getByRole('navigation', { name: 'Main' });
    const place = await box(page.locator('h1 ~ div[aria-hidden="true"]'));
    expect(Math.abs((await box(bar(page))).y - place.y), 'the bar rests over its place in the column').toBeLessThanOrEqual(1);
    const room = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
    expect(room, 'the home is taller than the window').toBeGreaterThan(40);

    for (const by of [Math.round(room / 2), room]) {
      // Read in the same task as the scroll: anything placed by a scroll listener has not moved yet.
      const seen = await page.evaluate(
        ({ to }) => {
          const top = (selector: string): number => (document.querySelector(selector) as Element).getBoundingClientRect().top;
          window.scrollTo(0, 0);
          const before = { bar: top('form[role="search"]'), title: top('h1') };
          window.scrollTo(0, to);
          return { scrolled: window.scrollY, bar: top('form[role="search"]') - before.bar, title: top('h1') - before.title };
        },
        { to: by },
      );
      expect(Math.abs(seen.title + seen.scrolled), 'the heading scrolls with the page').toBeLessThanOrEqual(1);
      expect(Math.abs(seen.bar - seen.title), `the bar moves with the heading, scrolled ${seen.scrolled}px`).toBeLessThanOrEqual(1);
      await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
      const titleBox = await box(title);
      const barBox = await box(bar(page));
      expect(barBox.y, 'the bar stays clear of the heading').toBeGreaterThan(titleBox.y + titleBox.height);
      // Where the bar reaches the nav, the nav is drawn over it.
      const navBox = await box(nav);
      const left = Math.max(barBox.x, navBox.x);
      const right = Math.min(barBox.x + barBox.width, navBox.x + navBox.width);
      const top = Math.max(barBox.y, navBox.y);
      const bottom = Math.min(barBox.y + barBox.height, navBox.y + navBox.height);
      if (left < right && top < bottom) {
        const onTop = await page.evaluate(
          ({ x, y }) => document.elementFromPoint(x, y)?.closest('form[role="search"]') === null,
          { x: (left + right) / 2, y: (top + bottom) / 2 },
        );
        expect(onTop, 'the nav is not covered by the bar').toBe(true);
      }
    }
    await page.evaluate(() => window.scrollTo(0, Math.round((document.documentElement.scrollHeight - window.innerHeight) / 2)));
    await capture(page, testInfo, `home scrolled halfway ${size.width}x${size.height}`);

    // Asked from a scrolled home, the bar sets off from where it was on screen.
    test.skip(reduced(testInfo), 'under reduced motion the bar docks at once');
    const seen = await box(bar(page));
    await rows(page).first().click();
    // Caught once the answer view has taken over and the bar's slide has begun, then held at its first frame.
    const start = await bar(page).evaluate(async (el) => {
      for (let frame = 0; frame < 60; frame += 1) {
        if (el.getAnimations().some((a) => (a as CSSTransition).transitionProperty === 'translate')) {
          for (const animation of document.getAnimations()) {
            animation.pause();
            animation.currentTime = 0;
          }
          return el.getBoundingClientRect().top;
        }
        await new Promise((done) => requestAnimationFrame(done));
      }
      return null;
    });
    expect(start, 'the bar slides to its docked place').not.toBeNull();
    expect(Math.abs((start ?? 0) - seen.y), 'the bar starts docking where it was seen').toBeLessThanOrEqual(3);
    await capture(page, testInfo, `just asked ${size.width}x${size.height}`);
    await page.evaluate(() => {
      for (const animation of document.getAnimations()) animation.play();
    });
    await expect(page.getByRole('article')).toHaveCount(1);
  });
}

test('the field reached from the keyboard behind the nav comes into view below it', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'a phone keeps the bar at the foot');
  await page.setViewportSize({ width: 1288, height: 440 });
  await threadOf(page, 0);
  await page.goBack();
  await expect(rows(page).first()).toBeVisible();
  await field(page).blur();
  await settled(page);
  await page.locator('main section button').last().focus();
  // Scrolled until the bar sits just under the top edge, behind the nav.
  await page.evaluate(() => {
    const top = (document.querySelector('form[role="search"]') as Element).getBoundingClientRect().top;
    window.scrollBy(0, top - 10);
  });
  expect((await box(bar(page))).y, 'the bar is behind the nav').toBeLessThan(20);
  await page.keyboard.press('Tab');
  await expect(field(page)).toBeFocused();
  await settled(page);
  const nav = await box(page.getByRole('navigation', { name: 'Main' }));
  expect((await box(bar(page))).y, 'the bar is clear of the nav').toBeGreaterThanOrEqual(nav.y + nav.height);
});
