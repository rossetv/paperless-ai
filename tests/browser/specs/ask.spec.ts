import type { Locator, Page, Response, TestInfo } from '@playwright/test';
import { capture } from '../support/capture';
import { ASK, askUrl, expect, expectNoSidewaysScroll, isPhone, signIn, test } from '../support/app';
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
  await expect(turn.getByRole('button', { name: 'Source 1: Home insurance policy renewal' }).first()).toBeVisible();
  await expect(turn.getByRole('button', { name: 'Source 2: Car insurance certificate' }).first()).toBeVisible();
  const sources = turn.getByRole('region', { name: 'Sources' });
  await expect(sources).toContainText('Excess 250 EUR');
  await expect(sources).toContainText('Excess 400 EUR');
  await expect(turn.getByRole('button', { name: 'Copy', exact: true })).toBeVisible();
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
  const copy = turn.getByRole('button', { name: 'Copy', exact: true });
  await expect(copy).toBeVisible();
  const boxes = () => turn.getByRole('button').evaluateAll((els) =>
    els.map((el) => {
      const r = el.getBoundingClientRect();
      // On the page, not the screen: clicking Copy may scroll it into view first.
      return [el.textContent, Math.round(r.x), Math.round(r.y + window.scrollY), Math.round(r.width), Math.round(r.height)];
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

/** Where a refused Copy's callout stands against the header, the nav and the Ask box, with Copy's foot `offset`px under the box's top. */
async function calloutAgainstChrome(page: Page, offset: number): Promise<{ callout: Box; chrome: Record<string, Box>; foot: number }> {
  await page.goto(askUrl(ASK.insurance));
  const turn = answers(page);
  const copy = turn.getByRole('button', { name: 'Copy', exact: true });
  await expect(copy).toBeVisible();
  await expect.poll(() => turn.evaluate((el) => el.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length)).toBe(0);
  const bar = page.getByRole('textbox', { name: /^Ask a follow-up$/ });
  const fixedBox = (locator: Locator): Promise<Box> =>
    locator.evaluate((el) => {
      let node: Element | null = el;
      while (node !== null && getComputedStyle(node).position !== 'fixed') node = node.parentElement;
      const r = (node ?? el).getBoundingClientRect();
      return { top: r.top, bottom: r.bottom, left: r.left, right: r.right };
    });
  const view = page.viewportSize();
  const fromFoot = (view?.height ?? 0) - (await fixedBox(bar)).top;
  const found = await copy.boundingBox();
  const foot = (found?.y ?? 0) + (found?.height ?? 0);
  await page.setViewportSize({ width: view?.width ?? 393, height: Math.round(foot - offset + fromFoot) });
  await expect.poll(async () => Math.round(foot - (await fixedBox(bar)).top) + 0).toBe(offset);
  // Copy may sit under the box here, so it is pressed without a pointer.
  await copy.evaluate((el) => (el as HTMLElement).click());
  const words = turn.getByText("Couldn't copy", { exact: true }).locator('..');
  await expect(words).toHaveCSS('opacity', '1');
  const callout = await words.evaluate((el) => {
    const r = el.getBoundingClientRect();
    return { top: r.top, bottom: r.bottom, left: r.left, right: r.right };
  });
  return {
    callout,
    foot,
    chrome: {
      'the Ask box': await fixedBox(bar),
      'the nav': await fixedBox(page.getByRole('navigation').first()),
      'the header': await fixedBox(page.getByRole('banner')),
    },
  };
}

type Box = { top: number; bottom: number; left: number; right: number };

for (const narrower of [0, 320]) {
  test(`a refused Copy at any height near the Ask box is told clear of the header, the nav and the box (${narrower || 'project'} wide)`, async ({ page }, testInfo) => {
    if (narrower > 0) test.skip(!isPhone(testInfo), 'Only phones come this narrow.');
    await page.addInitScript(() => {
      Object.defineProperty(navigator, 'clipboard', { value: { writeText: () => Promise.reject(new Error('refused')) } });
      document.execCommand = () => false;
    });
    for (let offset = -4; offset <= 8; offset += 2) {
      if (narrower > 0) await page.setViewportSize({ width: narrower, height: 568 });
      const { callout, chrome, foot } = await calloutAgainstChrome(page, offset);
      if (offset === -4 || offset === 8) await capture(page, testInfo, `callout, copy ${offset}px from the box ${narrower}`);
      for (const [name, box] of Object.entries(chrome)) {
        const apart = callout.bottom <= box.top || callout.top >= box.bottom || callout.right <= box.left || callout.left >= box.right;
        expect(apart, `callout ${Math.round(callout.top)}-${Math.round(callout.bottom)} against ${name} ${Math.round(box.top)}-${Math.round(box.bottom)}, copy's foot at ${Math.round(foot)}`).toBe(true);
      }
      expect(callout.top).toBeGreaterThanOrEqual(0);
    }
  });
}

test('on the narrowest phone a refused Copy stays on screen and the idle actions take two rows at most', async ({ page }) => {
  test.skip(!(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)), 'A mouse needs no narrow phone.');
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: () => Promise.reject(new Error('refused')) } });
    document.execCommand = () => false;
  });
  await page.setViewportSize({ width: 320, height: page.viewportSize()?.height ?? 852 });
  await page.goto(askUrl(ASK.insurance));
  const turn = answers(page);
  const copy = turn.getByRole('button', { name: 'Copy', exact: true });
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
  const cite = answers(page).locator('p', { hasText: 'bill from Acme Energy' }).getByRole('button', { name: /^Source 1:/ });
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
  await expect(answers(page).last().getByText(/^Answered from \d+ documents?( in \d+\.\d s)?$/)).toBeVisible();
  await expect.poll(() => new URL(page.url()).searchParams.get('q')).toBe(ASK.boiler);
  await capture(page, testInfo, 'follow-up');

  // The question just answered is asked once more as a turn of its own, not swallowed.
  await ask(page, ASK.boiler);
  await expect(answers(page)).toHaveCount(3);
  await expect(answers(page).last().getByRole('heading', { level: 2 })).toHaveText(ASK.boiler);
  await expect(answers(page).last().getByText(/^Answered from \d+ documents?( in \d+\.\d s)?$/)).toBeVisible();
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

/**
 * The question asked afresh: the fake AI drops trailing question marks, the answer store does
 * not, so each project and repeat gets its own count of them and no stored answer is served.
 */
function fresh(question: string, testInfo: TestInfo): string {
  const project = testInfo.config.projects.findIndex((p) => p.name === testInfo.project.name);
  return question + '?'.repeat(1 + project * 8 + testInfo.repeatEachIndex + testInfo.retry * 4);
}

/** The conversation a finished stream's answer belongs to. */
async function conversationOf(response: Response): Promise<string | undefined> {
  const frames = (await response.text()).split('\n').filter((line) => line.trim() !== '');
  const result = frames.map((line) => JSON.parse(line) as { type: string; result?: { conversation_id?: string } }).find((f) => f.type === 'result');
  return result?.result?.conversation_id;
}

test('the answer shows its tokens and cost in one line, with no step list', async ({ page }, testInfo) => {
  await ask(page, fresh(ASK.insurance, testInfo));
  const turn = answers(page);
  await expect(turn.getByText('Answered from 2 documents')).toBeVisible();

  await expect(turn.getByText(/^[\d.]+k? tokens · /)).toHaveCount(1);
  await expect(turn.getByText('How this was found')).toHaveCount(0);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'usage line');
});

test('a follow-up carries on the conversation its first question started', async ({ page }, testInfo) => {
  const first = page.waitForResponse(STREAM);
  await ask(page, fresh(ASK.insurance, testInfo));
  const started = await first;
  expect(started.request().postDataJSON()).not.toHaveProperty('conversation_id');
  const id = await conversationOf(started);
  expect(id).toBeTruthy();
  await expect(answers(page).getByText('Answered from 2 documents')).toBeVisible();

  const second = page.waitForRequest(STREAM);
  await ask(page, 'And on the car?');
  expect((await second).postDataJSON()).toMatchObject({ conversation_id: id });
  await expect(answers(page)).toHaveCount(2);
  await expect(answers(page).last()).toContainText('400 EUR');

  // A new question starts a conversation of its own.
  await answers(page).last().getByRole('button', { name: 'New question' }).click();
  const third = page.waitForRequest(STREAM);
  await ask(page, ASK.boiler);
  expect((await third).postDataJSON()).not.toHaveProperty('conversation_id');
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

test('a question with no answer in the archive says so', async ({ page }, testInfo) => {
  await page.goto(askUrl(ASK.notFound));
  const turn = answers(page);
  await expect(turn.getByText('Not found in your documents')).toBeVisible();
  await expect(turn.getByRole('button', { name: /^Source / })).toHaveCount(0);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'not found');
});

test('a reply that asks for more detail and cites nothing is not marked answered', async ({ page }, testInfo) => {
  await page.goto(askUrl('stuff'));
  const turn = answers(page);
  await expect(turn).toContainText('Say what kind of document you mean');
  await expect(turn.getByText(/no documents cited/)).toBeVisible();
  await expect(turn.getByText(/^Answered/)).toHaveCount(0);
  await expect(turn.locator('[data-icon="check"]')).toHaveCount(0);
  await capture(page, testInfo, 'cites nothing');
});

test('on a phone the answer actions fill each row they wrap into, leaving none on its own', async ({ page }, testInfo) => {
  test.skip(!isPhone(testInfo), 'a wide screen has room for every action on one row');
  await page.goto(askUrl(BROADBAND));
  const turn = answers(page);
  await expect(turn.getByRole('button', { name: 'New question' })).toBeVisible();
  // Once the reply has revealed, its actions are in the picture.
  await expect.poll(() => turn.evaluate((el) => el.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length)).toBe(0);
  // Each row's actions run from the row's left edge to its right edge.
  const rows = await turn.getByRole('button', { name: 'New question' }).evaluate((button) => {
    const row = button.parentElement as HTMLElement;
    const box = row.getBoundingClientRect();
    const byTop = new Map<number, number[]>();
    for (const child of Array.from(row.children)) {
      const r = child.getBoundingClientRect();
      if (r.width === 0) continue;
      const top = Math.round(r.top);
      byTop.set(top, [Math.min(byTop.get(top)?.[0] ?? r.left, r.left), Math.max(byTop.get(top)?.[1] ?? r.right, r.right)]);
    }
    return [...byTop.values()].map(([left, right]) => [Math.round((left ?? 0) - box.left), Math.round(box.right - (right ?? 0))]);
  });
  expect(rows.length).toBeGreaterThan(0);
  for (const [left, right] of rows) expect([left, right]).toEqual([0, 0]);
  // The shot is the screen as it stands: bring the actions up clear of the Ask box.
  await turn.getByRole('button', { name: 'New question' }).evaluate((b) => b.scrollIntoView({ block: 'center' }));
  await capture(page, testInfo, 'actions');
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

const BROADBAND = 'How has the broadband bill changed month by month?';

async function top(locator: Locator): Promise<number> {
  return (await locator.boundingBox())?.y ?? Number.NaN;
}

test('each new question comes to the top of the screen, clear of the field, after a long answer before it', async ({ page }, testInfo) => {
  await page.goto(askUrl(ASK.insurance));
  await expect(answers(page).getByText('Answered from 2 documents')).toBeVisible();
  await ask(page, BROADBAND);
  await expect(answers(page)).toHaveCount(2);
  await expect(answers(page).last().getByRole('region', { name: 'Broadband each month, 2026' })).toBeVisible();

  await ask(page, 'And on the car?');
  await expect(answers(page)).toHaveCount(3);
  const question = answers(page).last().getByRole('heading', { level: 2 });
  await expect(question).toHaveText('And on the car?');
  const bar = page.getByRole('search', { name: 'Ask' });
  // Once the scroll has run its course, the question sits in the top quarter, above the floating field.
  await expect
    .poll(async () => {
      const heading = await question.boundingBox();
      const field = await bar.boundingBox();
      const height = page.viewportSize()?.height ?? 0;
      return heading !== null && field !== null && heading.y >= 0 && heading.y + heading.height <= field.y && heading.y < height / 4;
    })
    .toBe(true);
  await capture(page, testInfo, 'third question at the top');
});

test('an answer leads with its figure, then the prose, then its other blocks', async ({ page }, testInfo) => {
  await page.goto(askUrl(ASK.boiler));
  const turn = answers(page);
  const figure = turn.getByText('12 Oct 2026', { exact: true }).first();
  const prose = turn.getByText(/parts and labour warranty/);
  const timeline = turn.getByRole('region', { name: 'The boiler' });
  await expect(figure).toBeVisible();
  await expect(timeline).toContainText('Annual service');
  expect(await top(figure)).toBeLessThan(await top(prose));
  expect(await top(prose)).toBeLessThan(await top(timeline));
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'blocks');
});

test('text in a block is shown as written, its markup never drawn', async ({ page }, testInfo) => {
  await page.goto(askUrl(ASK.insurance));
  const turn = answers(page);
  await expect(turn.getByRole('region', { name: 'Your policies' })).toContainText('Car');
  const numbers = turn.getByRole('region', { name: 'Policy numbers' });
  await expect(numbers.getByText('**HX-77310** &amp; co', { exact: true })).toBeVisible();
  await expect(numbers.locator('strong, b')).toHaveCount(0);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'table-and-facts');
});

test('a bar chart stands its bars up on a wide screen and lays them down on a phone', async ({ page }, testInfo) => {
  await page.goto(askUrl(BROADBAND));
  const chart = answers(page).getByRole('region', { name: 'Broadband each month, 2026' });
  await expect(chart.getByRole('button', { name: /^Aug: €42\.49/ })).toBeVisible();
  if (isPhone(testInfo)) {
    await expect(chart.getByRole('listitem')).toHaveCount(6);
    await expect(chart.locator('svg')).toHaveCount(0);
  } else {
    await expect(chart.locator('svg')).toBeVisible();
    await expect(chart.getByRole('listitem')).toHaveCount(0);
  }
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'chart');
});

test('on a touch phone a table cannot be swiped sideways, and its citations still take a finger', async ({ page }) => {
  test.skip(!(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)), 'a mouse needs no wider target');
  await page.goto(askUrl(ASK.insurance));
  const table = answers(page).getByRole('region', { name: 'Your policies' }).getByRole('table');
  await expect(table).toBeVisible();
  const box = await table.evaluate((el) => {
    const parent = el.parentElement as HTMLElement;
    return { scroll: parent.scrollWidth, client: parent.clientWidth, tall: parent.scrollHeight, high: parent.clientHeight };
  });
  expect(box.scroll).toBeLessThanOrEqual(box.client);
  expect(box.tall).toBeLessThanOrEqual(box.high);
  const target = await table.getByRole('button', { name: /^Source 1:/ }).evaluate((el) => {
    const after = getComputedStyle(el, '::after');
    return [Number.parseFloat(after.width), Number.parseFloat(after.height)];
  });
  for (const side of target) expect(side).toBeGreaterThanOrEqual(44);
});

test('on a phone, where a table becomes cards, each row names its first value too', async ({ page }, testInfo) => {
  test.skip(!isPhone(testInfo), 'a wide table has its column headers');
  await page.goto(askUrl(ASK.insurance));
  const cell = answers(page).getByRole('region', { name: 'Your policies' }).locator('td', { hasText: 'Car' }).first();
  await expect(cell).toBeVisible();
  expect(await cell.evaluate((el) => getComputedStyle(el, '::before').content)).toBe('"Policy"');
});

test('a wide table written in the answer scrolls in its own box, never the page', async ({ page }, testInfo) => {
  await page.goto(askUrl('Compare my home and car insurance policies in detail'));
  const table = answers(page).getByRole('table');
  await expect(table.getByRole('cell', { name: /^Buildings and contents/ })).toBeVisible();
  await expectNoSidewaysScroll(page);
  const box = await table.evaluate((el) => {
    const parent = el.parentElement as HTMLElement;
    return { right: parent.getBoundingClientRect().right, view: innerWidth, overflow: getComputedStyle(parent).overflowX };
  });
  expect(box.right).toBeLessThanOrEqual(box.view);
  expect(box.overflow).toBe('auto');
  const last = table.getByRole('cell', { name: /^Renews each September/ });
  await last.scrollIntoViewIfNeeded();
  await expect(last).toBeInViewport({ ratio: 0.9 });
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'written-table');
});

test('on a touch phone each of two citations side by side opens its own source', async ({ page }) => {
  test.skip(!(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)), 'a mouse needs no wider target');
  await page.goto(askUrl(BROADBAND));
  const turn = answers(page);
  const row = turn.getByRole('region', { name: 'Monthly price' }).getByRole('row', { name: /Until July/ });
  await expect(row.getByRole('button')).toHaveCount(2);
  await expect(turn.locator('p', { hasText: 'You paid' }).getByRole('button')).toHaveCount(3);
  await expect.poll(() => turn.evaluate((el) => el.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length)).toBe(0);
  // Every citation in the answer, wherever it sits, is what a tap on its centre lands on.
  const misses = await turn.evaluate((article) =>
    Array.from(article.querySelectorAll<HTMLButtonElement>('button[aria-label^="Source "]'))
      .filter((button) => button.offsetParent !== null)
      .flatMap((button) => {
        button.scrollIntoView({ block: 'center' });
        const r = button.getBoundingClientRect();
        const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)?.closest('button');
        return hit === button ? [] : [`${button.getAttribute('aria-label')} -> ${hit?.getAttribute('aria-label') ?? 'nothing'}`];
      }),
  );
  expect(misses).toEqual([]);
  const first = row.getByRole('button').first();
  const label = (await first.getAttribute('aria-label')) ?? '';
  await first.tap();
  await expect(page).toHaveURL(new RegExp(`cite=${/^Source (\d+)/.exec(label)?.[1]}`));
});

test('lists in an answer show bullets and numbers', async ({ page }) => {
  await ask(page, 'What should I do before the boiler warranty ends?');
  const turn = answers(page);
  await expect(turn).toContainText('Book the annual service');
  const style = (list: Locator, property: string) => list.evaluate((el, name) => getComputedStyle(el).getPropertyValue(name), property);
  const bullets = turn.locator('ul', { hasText: 'Book the annual service' });
  const numbers = turn.locator('ol', { hasText: 'Send the receipt' });
  expect(await style(bullets, 'list-style-type')).toBe('disc');
  expect(await style(bullets.locator('li').first(), 'list-style-type')).toBe('disc');
  expect(await style(numbers, 'list-style-type')).toBe('decimal');
  await expect(numbers).toHaveAttribute('start', '3');
  const after = turn.locator('p', { hasText: 'Then, in order:' });
  expect(await style(after, 'margin-top')).not.toBe('0px');
});
