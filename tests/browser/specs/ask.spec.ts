import type { Page } from '@playwright/test';
import { capture } from '../support/capture';
import { ASK, askUrl, expect, expectNoSidewaysScroll, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

const STREAM = '**/api/search/stream';

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
});

const answers = (page: Page) => page.getByRole('article');
const field = (page: Page) => page.getByRole('textbox', { name: /^Ask (a question|a follow-up)$/ });

async function ask(page: Page, question: string): Promise<void> {
  await field(page).fill(question);
  await page.keyboard.press('Enter');
}

test('the start offers questions from the archive, and one asks itself', async ({ page }, testInfo) => {
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  const suggestions = page.getByRole('region', { name: /From your archive/ }).getByRole('button');
  await expect(suggestions.first()).toBeVisible();
  expect(await suggestions.count()).toBeGreaterThan(2);
  await expect(page.getByRole('button', { name: 'Ask', exact: true })).toBeDisabled();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'idle');

  // The row also carries a note on the right; the question is its first span.
  const first = (await suggestions.first().locator('span').first().textContent()) ?? '';
  await suggestions.first().click();
  await expect(answers(page)).toHaveCount(1);
  await expect(answers(page).getByRole('heading', { level: 2 })).toHaveText(first);
  await expect(page).toHaveURL(/\?q=/);
});

test('an answer names its sources and each one can be read', async ({ page }, testInfo) => {
  await field(page).fill(ASK.insurance);
  await page.keyboard.press('Enter');

  const turn = answers(page);
  await expect(turn.getByText('Answered from 2 documents')).toBeVisible();
  await expect(turn.getByRole('button', { name: 'Source 1: Home insurance policy renewal' })).toBeVisible();
  await expect(turn.getByRole('button', { name: 'Source 2: Car insurance certificate' })).toBeVisible();
  const sources = turn.getByRole('region', { name: 'Sources' });
  await expect(sources).toContainText('Excess 250 EUR');
  await expect(sources).toContainText('Excess 400 EUR');
  await expect(turn.getByRole('button', { name: 'Copy' })).toBeVisible();
  await expect(turn.getByRole('button', { name: 'Ask about these' })).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'answer');
});

test('a refused Copy is told in words beside the button, wholly on screen, and nothing moves; at rest its word is level with its icon', async ({ page }, testInfo) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: () => Promise.reject(new Error('refused')) } });
    document.execCommand = () => false;
  });
  await page.goto(askUrl(ASK.insurance));
  const turn = answers(page);
  const copy = turn.getByRole('button', { name: 'Copy' });
  await expect(copy).toBeVisible();
  const boxes = () => turn.getByRole('button').evaluateAll((els) =>
    els.map((el) => {
      const r = el.getBoundingClientRect();
      return [el.textContent, Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)];
    }),
  );
  // Once the answer has finished settling in.
  await expect.poll(() => turn.evaluate((el) => el.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length)).toBe(0);
  const before = await boxes();
  await capture(page, testInfo, 'copy before');
  const level = await copy.evaluate((el) => {
    const middle = (node: Element) => {
      const r = node.getBoundingClientRect();
      return r.top + r.height / 2;
    };
    const word = Array.from(el.querySelectorAll('span')).find((n) => n.textContent === 'Copy');
    const icon = el.querySelector('svg');
    return word && icon ? Math.abs(middle(word) - middle(icon)) : -1;
  });
  expect(level).toBeGreaterThanOrEqual(0);
  expect(level).toBeLessThanOrEqual(1);
  await copy.click();
  const words = turn.getByText("Couldn't copy", { exact: true });
  await expect(words).toBeVisible();
  await expect(words.locator('..')).toHaveCSS('opacity', '1');
  await expect(turn.getByText('Select the text', { exact: true })).toBeVisible();
  const callout = await page.locator('[aria-hidden="true"]').filter({ has: page.getByText("Couldn't copy", { exact: true }) }).boundingBox();
  const view = page.viewportSize();
  expect(callout && view).toBeTruthy();
  if (callout && view) {
    expect(callout.x).toBeGreaterThanOrEqual(0);
    expect(callout.x + callout.width).toBeLessThanOrEqual(view.width);
    expect(callout.y + callout.height).toBeLessThanOrEqual(view.height);
  }
  await expect(page.getByRole('alert')).toHaveCount(0);
  await capture(page, testInfo, 'copy refused');
  const during = await boxes();
  // The words differ; where every button stands, and how big, does not.
  expect(during.map((b) => b.slice(1))).toEqual(before.map((b) => b.slice(1)));
});

test('a refused Copy just above the Ask box is told above it, not hidden under it', async ({ page }, testInfo) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: () => Promise.reject(new Error('refused')) } });
    document.execCommand = () => false;
  });
  await page.goto(askUrl(ASK.insurance));
  const turn = answers(page);
  const copy = turn.getByRole('button', { name: 'Copy' });
  await expect(copy).toBeVisible();
  await expect.poll(() => turn.evaluate((el) => el.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length)).toBe(0);
  // The window is made as tall as puts the button 20px above the box's top edge: near enough that a callout below it lands under the box.
  const bar = page.getByRole('textbox', { name: /^Ask a follow-up$/ });
  const top = (): Promise<number> => bar.evaluate((el) => {
    let node: Element | null = el;
    while (node !== null && getComputedStyle(node).position !== 'fixed') node = node.parentElement;
    return (node ?? el).getBoundingClientRect().top;
  });
  const fromFoot = (page.viewportSize()?.height ?? 0) - (await top());
  const found = await copy.boundingBox();
  const copyBottom = (found?.y ?? 0) + (found?.height ?? 0);
  const height = Math.round(copyBottom + 20 + fromFoot);
  await page.setViewportSize({ width: page.viewportSize()?.width ?? 393, height });
  await expect.poll(top).toBeGreaterThan(copyBottom);
  await copy.click();
  const words = turn.getByText("Couldn't copy", { exact: true });
  await expect(words.locator('..')).toHaveCSS('opacity', '1');
  const callout = await words.locator('..').boundingBox();
  const box = await bar.evaluate((el) => {
    let node: Element | null = el;
    while (node !== null && getComputedStyle(node).position !== 'fixed') node = node.parentElement;
    const r = (node ?? el).getBoundingClientRect();
    return { top: r.top, bottom: r.bottom };
  });
  await capture(page, testInfo, 'copy refused above the box');
  expect(callout).not.toBeNull();
  // Wholly clear of the box, above or below it.
  expect((callout?.y ?? 0) + (callout?.height ?? 0) <= box.top || (callout?.y ?? 0) >= box.bottom).toBe(true);
  expect(callout?.y).toBeGreaterThanOrEqual(0);
});

test('on the narrowest phone a refused Copy stays on screen and the idle actions take two rows at most', async ({ page }) => {
  test.skip(!(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)), 'A mouse needs no narrow phone.');
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: () => Promise.reject(new Error('refused')) } });
    document.execCommand = () => false;
  });
  await page.setViewportSize({ width: 320, height: page.viewportSize()?.height ?? 852 });
  await page.goto(askUrl(ASK.insurance));
  const turn = answers(page);
  const copy = turn.getByRole('button', { name: 'Copy' });
  const rows = await turn.getByRole('button').evaluateAll((els) =>
    new Set(els.filter((el) => /^(Copy|Ask about these|New question)$/.test(el.textContent ?? '')).map((el) => Math.round(el.getBoundingClientRect().top))).size,
  );
  expect(rows).toBeLessThanOrEqual(2);
  await copy.click();
  const words = turn.getByText("Couldn't copy", { exact: true });
  await expect(words).toBeVisible();
  const box = await page.locator('[aria-hidden="true"]').filter({ has: page.getByText("Couldn't copy", { exact: true }) }).boundingBox();
  expect(box).not.toBeNull();
  expect(box?.x).toBeGreaterThanOrEqual(0);
  expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(320);
});

test('on the narrowest phone the scope chip and the hint beside it read whole', async ({ page }, testInfo) => {
  test.skip(!(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)), 'A mouse needs no narrow phone.');
  await page.setViewportSize({ width: 320, height: page.viewportSize()?.height ?? 852 });
  await page.goto(askUrl(ASK.insurance));
  await answers(page).getByRole('button', { name: 'Ask about these' }).click();
  const input = page.getByRole('textbox', { name: /^Ask about / });
  await expect(input).toBeVisible();
  const clipped = await input.evaluate((el) => {
    const bar = el.closest('form');
    const label = bar?.querySelector('span[title]') as HTMLElement | null;
    const style = getComputedStyle(el);
    const ctx = document.createElement('canvas').getContext('2d');
    if (ctx === null || label === null) throw new Error('no chip or canvas');
    ctx.font = style.font;
    const room = (el as HTMLInputElement).clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    const hint = (el as HTMLInputElement).placeholder;
    return { chip: label.scrollWidth > label.clientWidth, hint: ctx.measureText(hint).width > room };
  });
  await capture(page, testInfo, 'scoped-320');
  expect(clipped).toEqual({ chip: false, hint: false });
  await expectNoSidewaysScroll(page);
});

test('on a touch screen a citation can be tapped a finger wide around it', async ({ page }) => {
  test.skip(!(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)), 'a mouse needs no wider target');
  await page.goto(askUrl(ASK.electricity));
  const cite = answers(page).getByRole('button', { name: /^Source 1:/ });
  await expect(cite).toBeVisible();
  const box = await cite.boundingBox();
  if (box === null) throw new Error('the citation has no box');
  const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
  // A 44 px target reaches 21 px from its centre every way.
  for (const [dx, dy] of [[-21, 0], [21, 0], [0, -21], [0, 21]] as const) {
    const hit = await page.evaluate(
      ([px, py]) => document.elementFromPoint(px, py)?.closest('button')?.getAttribute('aria-label') ?? null,
      [x + dx, y + dy] as const,
    );
    expect(hit, `${dx},${dy} from the centre`).toMatch(/^Source 1:/);
  }
});

test('a follow-up becomes a second turn and the same question can be asked again', async ({ page }, testInfo) => {
  await page.goto(askUrl(ASK.electricity));
  await expect(answers(page)).toHaveCount(1);
  await expect(answers(page).getByText('Answered from 1 document')).toBeVisible();
  await expect(answers(page)).toContainText('120.00 EUR');

  await ask(page, ASK.boiler);
  await expect(answers(page)).toHaveCount(2);
  await expect(answers(page).last()).toContainText('12 October 2026');
  await expect(answers(page).last()).not.toContainText('The closest matches');
  await expect(answers(page).last().getByText(/^Answered from \d+ documents?$/)).toBeVisible();
  await expect.poll(() => new URL(page.url()).searchParams.get('q')).toBe(ASK.boiler);
  await capture(page, testInfo, 'follow-up');

  // The question just answered is asked once more as a turn of its own, not swallowed.
  await ask(page, ASK.boiler);
  await expect(answers(page)).toHaveCount(3);
  await expect(answers(page).last().getByRole('heading', { level: 2 })).toHaveText(ASK.boiler);
  await expect(answers(page).last().getByText(/^Answered from \d+ documents?$/)).toBeVisible();
  await expectNoSidewaysScroll(page);
});

test('a follow-up is read against the question before it', async ({ page }, testInfo) => {
  await page.goto(askUrl(ASK.insurance));
  await expect(answers(page)).toHaveCount(1);
  await expect(answers(page)).toContainText('400 EUR');

  await ask(page, 'And on the car?');
  await expect(answers(page)).toHaveCount(2);
  const car = answers(page).last();
  await expect(car).toContainText('The car insurance excess is 400 EUR');
  await expect(car.getByText('Answered from 1 document')).toBeVisible();
  const sources = car.getByRole('region', { name: 'Sources' }).getByRole('listitem');
  await expect(sources).toHaveCount(1);
  await expect(sources.first()).toContainText('Car insurance certificate');
  await capture(page, testInfo, 'follow-up-rewritten');
});

test('a question about a month only finds what was dated in it', async ({ page }) => {
  await page.goto(askUrl('Show me my bills from April 2026'));
  const answer = answers(page).first();
  await expect(answer.getByText(/^Answered from \d+ documents?$/)).toBeVisible();
  const sources = answer.getByRole('region', { name: 'Sources' }).getByRole('listitem');
  expect(await sources.count()).toBeGreaterThan(0);
  for (const source of await sources.all()) await expect(source).toContainText('Apr 2026');
});

test('stopping an answer that never comes ends it and offers to ask again', async ({ page }, testInfo) => {
  await page.route(STREAM, () => new Promise<void>(() => undefined));
  await page.goto(askUrl(ASK.electricity));
  await expect(answers(page)).toHaveCount(1);
  await expect(answers(page).getByRole('list')).toBeVisible();
  await capture(page, testInfo, 'waiting');

  await page.getByRole('button', { name: 'Stop answering' }).click();
  await expect(answers(page).getByText('Stopped')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop answering' })).toBeHidden();
  await capture(page, testInfo, 'stopped');

  await page.unroute(STREAM);
  await answers(page).getByRole('button', { name: 'Ask again' }).click();
  await expect(answers(page).getByText('Answered from 1 document')).toBeVisible();
});

test('stopping an answer keeps a typed follow-up in the field, unsent', async ({ page }) => {
  await page.route(STREAM, () => new Promise<void>(() => undefined));
  await page.goto(askUrl(ASK.electricity));
  await expect(answers(page).getByRole('list')).toBeVisible();

  await field(page).fill(ASK.boiler);
  await page.getByRole('button', { name: 'Stop answering' }).click();
  await expect(answers(page).getByText('Stopped')).toBeVisible();
  await expect(answers(page)).toHaveCount(1);
  await expect(field(page)).toHaveValue(ASK.boiler);
  expect(new URL(page.url()).searchParams.get('q')).toBe(ASK.electricity);
  if (!(await page.evaluate(() => matchMedia('(pointer: coarse)').matches))) await expect(field(page)).toBeFocused();
});

test('a question with no answer in the archive says so',async ({ page }, testInfo) => {
  await page.goto(askUrl(ASK.notFound));
  const turn = answers(page);
  await expect(turn.getByText('Not found in your documents')).toBeVisible();
  await expect(turn.getByRole('button', { name: /^Source / })).toHaveCount(0);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'not found');

  await page.goto(askUrl(ASK.vague));
  await expect(answers(page).getByText('Needs a little more detail')).toBeVisible();
});

test('a search that fails can be tried again', async ({ page, problems }, testInfo) => {
  problems.allow(/status of 500/);
  let fail = true;
  await page.route(STREAM, async (route) => {
    if (!fail) return route.continue();
    await route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: 'The search service broke' }) });
  });
  await page.goto(askUrl(ASK.electricity));
  const turn = answers(page);
  await expect(turn.getByText('The search did not finish.')).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'error');

  fail = false;
  await turn.getByRole('button', { name: 'Try again' }).click();
  await expect(turn.getByText('Answered from 1 document')).toBeVisible();
  await expect(turn.getByText('The search did not finish.')).toBeHidden();
});

test('a link with a question asks it, and a reload asks it again', async ({ page }) => {
  await page.goto(askUrl(ASK.boiler));
  await expect(answers(page).getByText('Answered from 1 document')).toBeVisible();

  await page.reload();
  await expect(answers(page)).toHaveCount(1);
  await expect(answers(page).getByRole('heading', { level: 2 })).toHaveText(ASK.boiler);
  await expect(answers(page).getByText('Answered from 1 document')).toBeVisible();
});
