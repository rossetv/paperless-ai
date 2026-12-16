import type { Page } from '@playwright/test';
import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, isPhone, signIn, test } from '../support/app';
import { stage, user, type StateName } from '../support/stage';

async function openSettings(page: Page, state: StateName, path = '/settings') {
  const target = stage(state);
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}${path}`);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  return target;
}

const sidebar = (page: Page) => page.getByRole('navigation', { name: 'Settings sections' });

// A service's status line and its Test button share one parent.
const status = (page: Page, name: string) =>
  page.getByRole('button', { name: `Test ${name}` }).locator('xpath=..').getByRole('status');

const PAGES = [
  ['Paperless', 'Paperless'],
  ['AI', 'AI'],
  ['Reading scans', 'Reading scans'],
  ['Sorting and tagging', 'Sorting and tagging'],
  ['Search and answers', 'Search and answers'],
  ['Users', 'Users'],
  ['API keys', 'API keys'],
  ['Index', 'Index'],
  ['System', 'System'],
] as const;

test('the nav says Settings, and the sidebar walks every settings page', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'a phone shows the list of places instead of a sidebar');
  await openSettings(page, 'populated');
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Settings' })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { name: 'Overview', level: 1 })).toBeVisible();
  // With everything set up, the overview says nothing about setup.
  await expect(page.getByRole('heading', { name: 'Setup' })).toHaveCount(0);
  await expect(page.getByRole('group', { name: 'Status' }).getByRole('link', { name: /^Paperless/ })).toContainText(/Connected · [\d,]+ documents/);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'overview');

  for (const [link, heading] of PAGES) {
    await sidebar(page).getByRole('link', { name: link, exact: true }).click();
    await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible();
    await expect(sidebar(page).getByRole('link', { name: link, exact: true })).toHaveAttribute('aria-current', 'page');
    await expectNoSidewaysScroll(page);
    await capture(page, testInfo, link);
  }
  await page.goto(`${stage('populated').url}/settings/advanced`);
  await expect(page.getByRole('heading', { name: 'Overview', level: 1 })).toBeVisible();
});

test('in a short window the sidebar stays below the top bar, even with the page scrolled to its end', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'a phone shows the list of places instead of a sidebar');
  await page.setViewportSize({ width: 1024, height: 560 });
  await openSettings(page, 'populated', '/settings/search');
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  const box = await sidebar(page).boundingBox();
  // The wordmark and nav sit in the top 64 px.
  expect(box!.y).toBeGreaterThanOrEqual(64);
  await capture(page, testInfo, 'short-window');
});

test('in a short window the list fades where it runs on, and wheeling at its end scrolls the page', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'a phone shows the list of places instead of a sidebar');
  await page.setViewportSize({ width: 820, height: 500 });
  await openSettings(page, 'populated', '/settings/search');
  const list = sidebar(page);
  await expect(list).toHaveAttribute('data-fade-end', 'true');
  await expect(list).not.toHaveAttribute('data-fade-start', 'true');
  const box = await list.boundingBox();
  await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
  // Wheel until the list is at its end, then on: the page takes over.
  await list.evaluate((el) => el.scrollTo(0, el.scrollHeight));
  await expect(list).toHaveAttribute('data-fade-start', 'true');
  await expect(list).not.toHaveAttribute('data-fade-end', 'true');
  await page.mouse.wheel(0, 400);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
  await capture(page, testInfo, 'short-window-fade');
});

test('on a phone, Settings is a list that opens each page and changes a model there', async ({ page }, testInfo) => {
  test.skip(!isPhone(testInfo), 'a wide screen shows the sidebar instead');
  await openSettings(page, 'populated');
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
  await expect(sidebar(page)).toBeHidden();
  await expect(page.getByRole('link', { name: /^AI/ })).toContainText('OpenAI for everything');
  const people = page.getByRole('region', { name: 'People' });
  await expect(people.getByRole('link', { name: /^Users/ })).toContainText(/\d+ (person|people)/);
  await expect(people.getByRole('link', { name: /^API keys/ })).toContainText(/\d+ keys?/);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'list');

  await page.getByRole('link', { name: /^AI/ }).click();
  await expect(page.getByRole('heading', { name: 'AI', level: 1 })).toBeVisible();
  const answers = page.getByRole('button', { name: /^Answering agent/ });
  await answers.click();
  const model = page.getByRole('combobox', { name: 'Answering agent model' });
  const before = await model.inputValue();
  const other = await model.locator('option').evaluateAll(
    (options, current) => (options as HTMLOptionElement[]).map((o) => o.value).find((v) => v !== current && v !== '' && !v.startsWith('__')),
    before,
  );
  expect(other).toBeDefined();
  await model.selectOption(other as string);
  await expect(page.getByText('1 unsaved change')).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'changed');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Settings saved.')).toBeVisible();

  // Put it back, so the shared stage stays as it was.
  await model.selectOption(before);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText(/unsaved change/)).toBeHidden();

  await page.getByRole('link', { name: 'Settings', exact: true }).first().click();
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
});

test('Test on a connection reports what it found', async ({ page }, testInfo) => {
  await openSettings(page, 'populated', '/settings/paperless');
  await page.getByRole('button', { name: 'Test Paperless' }).click();
  await expect(status(page, 'Paperless')).toHaveText(/^Paperless: Connected · [\d,]+ documents$/);

  await page.goto(`${stage('populated').url}/settings/ai`);
  await page.getByRole('button', { name: 'Test OpenAI' }).click();
  await expect(status(page, 'OpenAI')).toHaveText('OpenAI: Connected');
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'tested');
});

test('a connection that fails says why', async ({ page }) => {
  await openSettings(page, 'ai-quota', '/settings/ai');
  await page.getByRole('button', { name: 'Test OpenAI' }).click();
  await expect(status(page, 'OpenAI')).toContainText('OpenAI answered with an error (429)');
});

test('Paperless being down shows in the test, not as a broken page', async ({ page }, testInfo) => {
  await openSettings(page, 'paperless-down', '/settings/paperless');
  await page.getByRole('button', { name: 'Test Paperless' }).click();
  await expect(status(page, 'Paperless')).toContainText('Could not reach Paperless');
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'down');
});

test('an edit on Reading scans is carried to AI without asking, and Discard puts both back', async ({ page }, testInfo) => {
  const target = await openSettings(page, 'populated', '/settings/reading');
  const dpi = page.getByRole('spinbutton', { name: 'Scan resolution' });
  const original = await dpi.inputValue();
  await page.getByRole('button', { name: 'Increase Scan resolution' }).click();
  await expect(page.getByText('1 unsaved change')).toBeVisible();

  await page.getByRole('link', { name: /^AI model/ }).click();
  await expect(page.getByRole('heading', { name: 'AI', level: 1 })).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Reading scans/ })).toHaveAttribute('aria-expanded', 'true');
  await page.getByRole('switch', { name: 'Cheaper, slower processing' }).click();
  await expect(page.getByText('2 unsaved changes')).toBeVisible();
  await capture(page, testInfo, 'carried');

  await page.getByRole('button', { name: 'Discard' }).click();
  await expect(page.getByText(/unsaved change/)).toBeHidden();
  await page.goto(`${target.url}/settings/reading`);
  await expect(dpi).toHaveValue(original);
});

test('Fix in the save bar lands on the key that is missing, from another settings page', async ({ page }, testInfo) => {
  await openSettings(page, 'populated', '/settings/ai');
  await page.getByRole('radiogroup', { name: 'Provider for every job' }).getByRole('radio', { name: 'Anthropic' }).click();
  await expect(page.getByText('Anthropic needs a key')).toBeVisible();
  const fix = page.getByRole('button', { name: 'Add key', exact: true });
  await expect(fix).toBeVisible();

  if (isPhone(testInfo)) {
    await page.getByRole('link', { name: 'Settings', exact: true }).first().click();
    await page.getByRole('link', { name: /^Search and answers/ }).click();
  } else {
    await sidebar(page).getByRole('link', { name: 'Search and answers' }).click();
  }
  await expect(page.getByRole('heading', { name: 'Search and answers', level: 1 })).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await fix.click();
  await expect(page).toHaveURL(/\/settings\/ai/);
  await expect(page.getByRole('region', { name: 'Anthropic' }).getByLabel('API key')).toBeFocused();
  await capture(page, testInfo, 'fix');
  await page.getByRole('button', { name: 'Discard' }).click();
  await expect(page.getByText(/needs a key/)).toBeHidden();
});

test('a number typed out of range is never saved from another page, and Fix number leads back to it', async ({ page }, testInfo) => {
  await openSettings(page, 'populated', '/settings/search');
  const closest = page.getByRole('spinbutton', { name: 'Closest match needed' });
  const original = await closest.inputValue();
  await closest.selectText();
  await closest.pressSequentially('1.5');
  await expect(closest).toHaveAttribute('aria-invalid', 'true');
  await expect(page.getByText('Number out of range', { exact: true })).toBeVisible();

  if (isPhone(testInfo)) {
    await page.getByRole('link', { name: 'Settings', exact: true }).first().click();
    await page.getByRole('link', { name: /^Reading scans/ }).click();
  } else {
    await sidebar(page).getByRole('link', { name: 'Reading scans' }).click();
  }
  await expect(page.getByRole('heading', { name: 'Reading scans', level: 1 })).toBeVisible();
  await expect(page.getByRole('button', { name: /^Save/ })).toHaveCount(0);
  await capture(page, testInfo, 'out of range elsewhere');
  await page.getByRole('button', { name: 'Fix number' }).click();
  await expect(page).toHaveURL(/\/settings\/search/);
  await expect(closest).toBeFocused();
  await expect(closest).toHaveValue('1.5');

  await page.getByRole('button', { name: 'Discard' }).click();
  await expect(closest).toHaveValue(original);
  await expect(closest).not.toHaveAttribute('aria-invalid', 'true');
  await expect(page.getByText(/out of range|unsaved change/)).toBeHidden();
});

test('on a 320 px phone the save bar says a number is out of range in full beside both buttons', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 320, height: 700 });
  await openSettings(page, 'populated', '/settings/search');
  const closest = page.getByRole('spinbutton', { name: 'Closest match needed' });
  await closest.selectText();
  await closest.pressSequentially('1.5');
  const message = page.locator('[data-save-bar="shown"]').getByText('Number out of range', { exact: true });
  await expect(message).toBeVisible();
  // Cut off would mean ellipsed text (wider inside than shown) or a box too short for its lines.
  const fit = await message.evaluate((el) => ({
    wide: el.scrollWidth > el.clientWidth,
    tall: el.scrollHeight > el.clientHeight,
    cut: getComputedStyle(el).textOverflow === 'ellipsis' && el.scrollWidth > el.clientWidth,
  }));
  expect(fit).toEqual({ wide: false, tall: false, cut: false });
  const bar = page.locator('[data-save-bar="shown"]');
  // Measured mid-rise, a box reads a fraction of a pixel off its real size.
  await expect(bar).toHaveCSS('transform', 'none');
  const text = await message.boundingBox();
  for (const name of ['Discard', 'Fix number']) {
    const button = await bar.getByRole('button', { name }).boundingBox();
    expect(button !== null && text !== null && text.x + text.width <= button.x + 1, `the message ends before ${name}`).toBe(true);
    expect(button?.height, `${name} keeps its full size`).toBeGreaterThanOrEqual(44);
  }
  await capture(page, testInfo, 'bar at 320');
});

test('saving a replaced token typed again leaves no unsaved change and closes the token box', async ({ page }, testInfo) => {
  await openSettings(page, 'populated', '/settings/paperless');
  await page.getByRole('button', { name: 'Replace' }).first().click();
  await page.getByLabel('API token').fill('stage-paperless-token');
  await expect(page.locator('[data-save-bar="shown"]')).toBeVisible();
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Settings saved.')).toBeVisible();
  await expect(page.locator('[data-save-bar="shown"]')).toHaveCount(0);
  await expect(page.getByLabel('API token')).toHaveAttribute('readonly', '');
  await expect(page.getByRole('button', { name: 'Replace' }).first()).toBeVisible();
  await capture(page, testInfo, 'token saved');
});

test('the AI page fits the screen with Anthropic chosen and its job editors open', async ({ page }, testInfo) => {
  await openSettings(page, 'populated', '/settings/ai');
  await page.getByRole('radiogroup', { name: 'Provider for every job' }).getByRole('radio', { name: 'Anthropic' }).click();
  for (const job of ['Reading scans', 'Answering agent', 'Search index']) {
    await page.getByRole('button', { name: new RegExp(`^${job}`) }).click();
  }
  await expect(page.getByRole('combobox', { name: 'Reading scans thinking' })).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'anthropic-editors');
  await page.getByRole('button', { name: 'Discard' }).click();
});

test('a job editor grows open and folds shut, and with reduced motion simply appears and goes', async ({ page }, testInfo) => {
  await openSettings(page, 'populated', '/settings/ai');
  const head = page.getByRole('button', { name: /^Reading scans/ });
  /** Clicks the row in the page, then reports the editor once it is seen moving, or after 200 ms and two frames of not: there, and moving? */
  const toggle = () =>
    head.evaluate(
      (el) =>
        new Promise<{ present: boolean; moving: boolean }>((resolve) => {
          const start = performance.now();
          let frames = 0;
          const look = () => {
            frames += 1;
            const editor = document.getElementById('job-ocr-editor');
            const moving = (editor?.parentElement?.getAnimations().length ?? 0) > 0;
            if (moving || (frames >= 2 && performance.now() - start >= 200)) resolve({ present: editor !== null, moving });
            else requestAnimationFrame(look);
          };
          (el as HTMLElement).click();
          requestAnimationFrame(look);
        }),
    );
  const editor = page.locator('#job-ocr-editor');

  expect(await toggle()).toEqual({ present: true, moving: true });
  await capture(page, testInfo, 'job growing');
  await expect(page.getByRole('combobox', { name: 'Reading scans model' })).toBeVisible();
  // Closing, the editor stays while it folds, then goes.
  expect(await toggle()).toEqual({ present: true, moving: true });
  await expect(editor).toHaveCount(0);

  await page.emulateMedia({ reducedMotion: 'reduce' });
  expect(await toggle()).toEqual({ present: true, moving: false });
  expect(await toggle()).toEqual({ present: false, moving: false });
});

test('leaving settings with edits asks first, and Stay keeps them', async ({ page }, testInfo) => {
  await openSettings(page, 'populated', '/settings/paperless');
  const address = page.getByRole('textbox', { name: 'Address', exact: true });
  await address.fill('http://paperless.example.test:8001');
  await expect(page.getByText('1 unsaved change')).toBeVisible();

  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Library' }).click();
  const ask = page.getByRole('dialog', { name: 'Leave without saving?' });
  await expect(ask).toBeVisible();
  await expect(page).toHaveURL(/\/settings/);
  await capture(page, testInfo, 'leave asked');

  await ask.getByRole('button', { name: 'Stay' }).click();
  await expect(ask).toBeHidden();
  await expect(address).toHaveValue('http://paperless.example.test:8001');

  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Library' }).click();
  await page.getByRole('dialog', { name: 'Leave without saving?' }).getByRole('button', { name: 'Leave' }).click();
  await expect(page).toHaveURL(/\/library/);
});

test('a tap on the pill above or below the digits lands in the number box', async ({ page }, testInfo) => {
  await openSettings(page, 'populated', '/settings/reading');
  const dpi = page.getByRole('spinbutton', { name: 'Scan resolution' });
  const pill = await dpi.locator('xpath=../..').boundingBox();
  const box = await dpi.boundingBox();
  if (pill === null || box === null) throw new Error('the number box is not on screen');
  for (const y of [pill.y + 2, pill.y + pill.height - 2]) {
    await page.getByRole('heading', { level: 1 }).click();
    await expect(dpi).not.toBeFocused();
    await page.mouse.click(box.x + box.width / 2, y);
    await expect(dpi).toBeFocused();
  }
  await capture(page, testInfo, 'focused');
});

test('a save that finds a connection down says so in the page, with no toast over it, and leaves the way back clear', async ({ page, problems }, testInfo) => {
  // The save is answered with a 502 on purpose, and the browser logs it.
  problems.allow(/status of 502/);
  await openSettings(page, 'paperless-down', '/settings/paperless');
  await page.getByRole('button', { name: 'Replace' }).first().click();
  await page.getByLabel('API token').fill('stage-paperless-token');
  await page.getByRole('button', { name: 'Save', exact: true }).click();

  const alert = page.getByRole('alert').filter({ hasText: 'Could not reach Paperless' });
  await expect(alert).toBeInViewport();
  // The toast would sit over the alert's end and its Dismiss button: it is gone, not fading, as the alert comes.
  expect(await page.getByRole('status').filter({ hasText: 'Settings saved.' }).count()).toBe(0);
  await expect(alert).toContainText('Settings saved.');
  if (isPhone(testInfo)) {
    const back = page.getByRole('link', { name: 'Settings', exact: true }).first();
    await expect(back).toBeInViewport();
    await back.click({ trial: true });
  }
  await capture(page, testInfo, 'alert');

  await alert.getByRole('button', { name: 'Dismiss' }).click();
  await expect(alert).toBeHidden();
});

/** Where the save bar's top edge is, in the window. */
/** Where the save bar's top rests, once it has finished rising. */
async function barTop(page: Page): Promise<number> {
  const shown = page.locator('[data-save-bar="shown"]');
  await expect(shown).toHaveCSS('transform', 'none');
  const bar = await shown.boundingBox();
  if (bar === null) throw new Error('the save bar is not up');
  return bar.y;
}

test('a number box refuses a value far past its range, saying the range, and Fix number brings it out from behind the bar', async ({ page }, testInfo) => {
  await openSettings(page, 'populated', '/settings/search');
  const box = page.getByRole('spinbutton', { name: 'Check for changes every' });
  const before = await box.inputValue();
  await box.selectText();
  await box.pressSequentially('99999999');
  await expect(box).toHaveAttribute('aria-invalid', 'true');
  const range = page.getByText('Enter a whole number from 1 to 10,080 minutes.');
  await expect(range).toBeVisible();
  await expect(page.getByRole('button', { name: /^Save/ })).toHaveCount(0);

  // The bottom of the page: the field sits as low as it can go.
  await page.getByRole('heading', { level: 1 }).click();
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await expect.poll(() => page.evaluate(() => Math.ceil(window.scrollY + window.innerHeight) >= document.documentElement.scrollHeight - 1)).toBe(true);
  const top = await barTop(page);
  const message = await range.boundingBox();
  expect(message !== null && message.y + message.height <= top, 'the range line is clear of the save bar at the foot of the page').toBe(true);

  await page.evaluate(() => window.scrollTo(0, 0));
  await page.getByRole('button', { name: 'Fix number' }).click();
  await expect(box).toBeFocused();
  await expect(box).toBeInViewport();
  // Once the smooth scroll ends, the box and its range line sit above the bar.
  await expect.poll(async () => {
    const shown = await range.boundingBox();
    return shown !== null && shown.y + shown.height <= (await barTop(page));
  }).toBe(true);
  await capture(page, testInfo, 'fix number');

  await page.getByRole('button', { name: 'Discard' }).click();
  await expect(box).toHaveValue(before);
});

test('a number box emptied and left shows its number again', async ({ page }, testInfo) => {
  await openSettings(page, 'populated', '/settings/search');
  const box = page.getByRole('spinbutton', { name: 'Documents per answer' });
  const before = await box.inputValue();
  await box.click();
  await box.selectText();
  await page.keyboard.press('Backspace');
  await expect(box).toHaveValue('');
  const heading = page.getByRole('heading', { level: 1 });
  if (isPhone(testInfo)) await heading.tap();
  else await heading.click();
  await expect(box).not.toBeFocused();
  await expect(box).toHaveValue(before);
  await expect(box).not.toHaveAttribute('aria-invalid', 'true');
  await expect(page.getByText(/out of range|unsaved change/)).toBeHidden();
});

test('the save bar rising never hides the number box being typed in, nor its range line', async ({ page }) => {
  await openSettings(page, 'populated', '/settings/search');
  const box = page.getByRole('spinbutton', { name: 'Documents per answer' });
  // Put the box near the foot of the window, where the bar comes up.
  await box.evaluate((el) => {
    const r = el.getBoundingClientRect();
    window.scrollBy(0, r.bottom - window.innerHeight + 40);
  });
  await box.focus();
  await box.selectText();
  await box.pressSequentially('9999');
  const range = page.getByText('Enter a number from 1 to 100.');
  await expect(range).toBeVisible();
  await expect.poll(async () => {
    const shown = await range.boundingBox();
    return shown !== null && shown.y + shown.height <= (await barTop(page));
  }).toBe(true);
  await page.getByRole('button', { name: 'Discard' }).click();
});
