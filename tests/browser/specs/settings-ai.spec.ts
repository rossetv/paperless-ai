import type { Locator, Page, TestInfo } from '@playwright/test';
import { capture } from '../support/capture';
import { apiAs, expect, expectNoSidewaysScroll, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

const PHONE_MAX_WIDTH = 600;

/** Lets the page settle: two frames, so anything a change sets off has run. */
const settled = (page: Page) => page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));

async function dragAbove(page: Page, handle: Locator, target: Locator): Promise<void> {
  const from = await handle.boundingBox();
  const to = await target.boundingBox();
  if (from === null || to === null) throw new Error('the rows are not on screen');
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
  await page.mouse.down();
  await page.mouse.move(from.x + from.width / 2, to.y + 4, { steps: 12 });
  await page.mouse.up();
}

/** Scrolls the job's summary just out of sight above the window, its list of models still in view. */
async function hideSummary(page: Page, head: Locator): Promise<void> {
  const box = await head.boundingBox();
  if (box === null) throw new Error('the job is not on screen');
  await page.evaluate((y) => window.scrollBy(0, y), box.y + box.height + 8);
  await settled(page);
}

/**
 * Where the list sits in the window. The page may grow above it once there is something to save,
 * and the browser then scrolls to keep it still, so its place on screen is what must not move.
 */
async function onScreen(list: Locator): Promise<number> {
  const box = await list.boundingBox();
  if (box === null) throw new Error('the list is not on screen');
  return Math.round(box.y);
}

/**
 * Whether this project is the one that saves to the shared stage: the first Chromium project of
 * its kind (phone or wide) among the widths being run, so two widths never reorder one list at once.
 */
function savesToStage(testInfo: TestInfo): boolean {
  if (!testInfo.project.name.startsWith('chromium')) return false;
  const width = testInfo.project.use.viewport?.width ?? 0;
  const widths = (process.env['VIEWPORTS'] ?? '393,1440').split(',').map(Number);
  return widths.find((w) => (w <= PHONE_MAX_WIDTH) === (width <= PHONE_MAX_WIDTH)) === width;
}

const picked = (list: Locator) => list.getByRole('combobox').evaluateAll((boxes) => (boxes as HTMLSelectElement[]).map((box) => box.value));

// These two save "Sorting and tagging" on the same stage, so they take turns.
test.describe('saving a job\'s models', () => {
  test.describe.configure({ mode: 'serial' });

  test('a backup dragged above the main model becomes the main model, and stays so after saving and reloading', async ({ page }, testInfo) => {
    // Every project shares the stage's saved settings: the phone and the wide screen each move a
    // different job, and only one Chromium project of each kind saves, so no two runs reorder the same list at once.
    const job = isPhone(testInfo) ? 'Reading scans' : 'Sorting and tagging';
    const saves = savesToStage(testInfo);
    const target = stage('populated');
    await signIn(page, target, user(target, 'admin'));
    const head = page.getByRole('button', { name: new RegExp(`^${job}`) });
    const list = page.getByRole('list', { name: `${job} models, in the order they are tried` });
    const rows = list.getByRole('listitem');
    // The typing test below keeps its own model id saved for a few seconds: load again until both
    // rows are picked from the catalogue, as the stage has them.
    await expect(async () => {
      await page.goto(`${target.url}/settings/ai`);
      await head.click();
      await expect(rows).toHaveCount(2, { timeout: 2_000 });
      await expect(list.getByRole('combobox')).toHaveCount(2, { timeout: 2_000 });
      expect(await picked(list)).not.toContain('__other__');
    }).toPass({ timeout: 20_000 });
    const [main, backup] = await picked(list);

    // The summary that was clicked to open the job is out of sight: dropping must not bring it back.
    await hideSummary(page, head);
    const at = await onScreen(list);
    await dragAbove(page, rows.nth(1).locator('[data-drag-handle]'), rows.nth(0));
    await expect.poll(() => picked(list)).toEqual([backup, main]);
    await settled(page);
    expect(await onScreen(list)).toBe(at);
    await expect(page.getByRole('combobox', { name: `${job} model` })).toHaveValue(backup as string);
    await expect(page.getByRole('status').filter({ hasText: 'is now the main model' })).toHaveCount(1);
    await expect(page.getByRole('button', { name: new RegExp(`^${job}`) })).toContainText('1 backup');
    await expectNoSidewaysScroll(page);
    await capture(page, testInfo, 'dragged');
    if (!saves) return;

    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByText('Settings saved.')).toBeVisible();
    await page.reload();
    await page.getByRole('button', { name: new RegExp(`^${job}`) }).click();
    await expect.poll(() => picked(list)).toEqual([backup, main]);

    // Put it back, so the shared stage stays as it was.
    await rows.nth(1).getByRole('button', { name: /^Move .* up$/ }).click();
    await expect.poll(() => picked(list)).toEqual([main, backup]);
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByText(/unsaved change/)).toBeHidden();
  });

  test('Save pressed while a model id is still being typed saves it with the other change', async ({ page, playwright }, testInfo) => {
    test.skip(isPhone(testInfo) || !savesToStage(testInfo), 'saves the shared stage, so one wide project does it');
    const target = stage('populated');
    await signIn(page, target, user(target, 'admin'));
    await page.goto(`${target.url}/settings/ai`);
    await page.getByRole('button', { name: /^Sorting and tagging/ }).click();
    const list = page.getByRole('list', { name: 'Sorting and tagging models, in the order they are tried' });
    const thinking = page.getByRole('combobox', { name: 'Sorting and tagging thinking' });
    const backup = page.getByRole('combobox', { name: 'Sorting and tagging backup 1' });
    // What the stage has, own ids included, to put back however the test ends.
    const effort = await thinking.inputValue();
    const models = await list.getByRole('listitem').evaluateAll((rows) =>
      rows.map((row) => {
        const box = row.querySelector('input');
        return box !== null ? box.value : (row.querySelector('select')?.value ?? '');
      }),
    );
    try {
      const otherEffort = await thinking.locator('option').evaluateAll(
        (options, current) => (options as HTMLOptionElement[]).map((o) => o.value).find((v) => v !== current),
        effort,
      );
      await thinking.selectOption(otherEffort as string);
      await backup.selectOption('__other__');
      const box = page.getByRole('textbox', { name: 'Sorting and tagging backup 1, model ID' });
      await box.fill('');
      await box.pressSequentially('gpt-own-model');

      // The press lands where Save was: the button must not move under it.
      const save = page.getByRole('button', { name: 'Save', exact: true });
      const before = await save.boundingBox();
      if (before === null) throw new Error('Save is not on screen');
      const [x, y] = [before.x + before.width / 2, before.y + before.height / 2];
      await page.mouse.move(x, y);
      await page.mouse.down();
      // A pressed button may shrink a little; the point pressed must still be on it.
      const during = await save.boundingBox();
      if (during === null) throw new Error('Save went away mid-press');
      expect(x).toBeGreaterThan(during.x);
      expect(x).toBeLessThan(during.x + during.width);
      expect(y).toBeGreaterThan(during.y);
      expect(y).toBeLessThan(during.y + during.height);
      await page.mouse.up();
      await expect(page.getByText('Settings saved.')).toBeVisible();

      await page.reload();
      await page.getByRole('button', { name: /^Sorting and tagging/ }).click();
      await expect(page.getByRole('textbox', { name: 'Sorting and tagging backup 1, model ID' })).toHaveValue('gpt-own-model');
      await expect(thinking).toHaveValue(otherEffort as string);
    } finally {
      const admin = await apiAs(playwright, target, user(target, 'admin'));
      const put = await admin.put('/api/settings', {
        data: { changes: { CLASSIFY_MODELS: models.join(', '), CLASSIFY_REASONING_EFFORT: effort } },
      });
      expect(put.ok()).toBe(true);
      await admin.dispose();
    }
  });
});

test('a finger on the handle drags the row and leaves the page where it was', async ({ browser }, testInfo) => {
  test.skip(!testInfo.project.name.startsWith('chromium') || !isPhone(testInfo), 'real touches are sent through Chromium, on a phone');
  // The projects emulate no touch screen; this test needs one, so the browser treats the touch as a finger.
  const context = await browser.newContext({ ...testInfo.project.use, hasTouch: true });
  const page = await context.newPage();
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings/ai`);
  const head = page.getByRole('button', { name: /^Reading scans/ });
  await head.tap();
  const list = page.getByRole('list', { name: 'Reading scans models, in the order they are tried' });
  const rows = list.getByRole('listitem');
  await expect(rows).toHaveCount(2);
  const [main, backup] = await picked(list);
  await hideSummary(page, head);

  const from = await rows.nth(1).locator('[data-drag-handle]').boundingBox();
  const to = await rows.nth(0).boundingBox();
  if (from === null || to === null) throw new Error('the rows are not on screen');
  const x = from.x + from.width / 2;
  const startY = from.y + from.height / 2;
  const at = await onScreen(list);
  const touch = await context.newCDPSession(page);
  await touch.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y: startY }] });
  for (let step = 1; step <= 12; step += 1) {
    const y = startY + ((to.y + 4 - startY) * step) / 12;
    await touch.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y }] });
  }
  await touch.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });

  await expect.poll(() => picked(list)).toEqual([backup, main]);
  await settled(page);
  expect(await onScreen(list)).toBe(at);
  await context.close();
});

test('a backup’s own model id typed key by key becomes a backup at once, its box keeping the typing', async ({ page }) => {
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings/ai`);
  await page.getByRole('button', { name: /^Reading scans/ }).click();
  const list = page.getByRole('list', { name: 'Reading scans models, in the order they are tried' });
  await expect(list.getByRole('listitem')).toHaveCount(2);

  await page.getByRole('button', { name: 'Add a backup' }).click();
  await page.getByRole('combobox', { name: 'Reading scans new backup' }).selectOption('__other__');
  await page.getByRole('textbox', { name: 'Reading scans new backup, model ID' }).pressSequentially('gpt-6-luna-2');
  await expect(list.getByRole('listitem')).toHaveCount(3);
  const box = page.getByRole('textbox', { name: 'Reading scans backup 2, model ID' });
  await expect(box).toHaveValue('gpt-6-luna-2');
  await expect(box).toBeFocused();
  await expect(page.getByText('1 unsaved change')).toBeVisible();
});

test('each provider tile keeps its text inside it, on a wide screen and a narrow one', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'the widths are set here');
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  for (const width of [700, 820, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`${target.url}/settings/ai`);
    const tiles = page.getByRole('radiogroup', { name: 'Provider for every job' }).getByRole('radio');
    await expect(tiles).toHaveCount(3);
    const spills = await tiles.evaluateAll((radios) =>
      radios.flatMap((radio) => {
        const box = radio.getBoundingClientRect();
        return Array.from(radio.querySelectorAll('span'))
          .filter((span) => {
            const text = span.getBoundingClientRect();
            return text.width > 0 && (text.left < box.left - 0.5 || text.right > box.right + 0.5);
          })
          .map((span) => span.textContent);
      }),
    );
    expect(spills, `at ${width} px`).toEqual([]);
  }
});

test('each provider tile leaves its text room on the right as well as the left', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'the width is set here');
  await page.setViewportSize({ width: 700, height: 900 });
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings/ai`);
  const tiles = page.getByRole('radiogroup', { name: 'Provider for every job' }).getByRole('radio');
  await expect(tiles).toHaveCount(3);
  const room = await tiles.evaluateAll((radios) =>
    radios.map((radio) => {
      const box = radio.getBoundingClientRect();
      // The text itself, not the boxes around it, and not what is only there for a screen reader.
      const texts = Array.from(radio.querySelectorAll('span'))
        .flatMap((span) => Array.from(span.childNodes).filter((node) => node.nodeType === Node.TEXT_NODE && node.textContent?.trim() !== ''))
        .map((node) => {
          const range = document.createRange();
          range.selectNodeContents(node);
          return range.getBoundingClientRect();
        })
        .filter((r) => r.width > 2);
      return {
        left: Math.min(...texts.map((r) => r.left)) - box.left,
        right: box.right - Math.max(...texts.map((r) => r.right)),
        name: radio.textContent,
      };
    }),
  );
  await capture(page, testInfo, 'tiles 700');
  await page.setViewportSize({ width: 820, height: 900 });
  await capture(page, testInfo, 'tiles 820');
  for (const { left, right, name } of room) expect(right, `${name}: ${right}px right, ${left}px left`).toBeGreaterThanOrEqual(left - 2);
});

test('an empty backup keeps its Backup label beside its handle after its job is collapsed and reopened', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'the label is hidden only on one line, on a wide screen');
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings/ai`);
  const head = page.getByRole('button', { name: /^Reading scans/ });
  await head.click();
  await page.getByRole('button', { name: 'Add a backup' }).click();
  await page.getByRole('combobox', { name: 'Reading scans new backup' }).selectOption('__other__');
  await page.getByRole('textbox', { name: 'Reading scans new backup, model ID' }).pressSequentially('x');
  await page.getByRole('textbox', { name: 'Reading scans backup 2, model ID' }).fill('');
  await head.click();
  await expect(head).toHaveAttribute('aria-expanded', 'false');
  const list = page.getByRole('list', { name: 'Reading scans models, in the order they are tried' });
  // Once the editor has folded away it is built afresh, and its empty backup shows a picker to choose from, not the box it was typed in.
  await expect(list).toHaveCount(0);
  await head.click();
  await expect(head).toHaveAttribute('aria-expanded', 'true');
  const empty = list.getByRole('listitem').last();
  await expect(empty.getByText(/^Backup \d$/)).toBeVisible();
  const label = await empty.getByText(/^Backup \d$/).boundingBox();
  const handle = await empty.locator('[data-drag-handle]').boundingBox();
  const field = await empty.locator('select, input').first().boundingBox();
  if (label === null || handle === null || field === null) throw new Error('the row is not on screen');
  await capture(page, testInfo, 'empty backup');
  const left = (row: Locator) => row.locator('select, input').first().evaluate((el) => Math.round(el.getBoundingClientRect().left));
  const filled = list.getByRole('listitem').filter({ has: page.getByRole('combobox') }).first();
  expect(await left(empty), 'the empty row\'s picker lines up with the filled rows\'').toBe(await left(filled));
  expect(label.width, 'the label is drawn, not only there for a screen reader').toBeGreaterThan(20);
  expect(label.x).toBeGreaterThanOrEqual(handle.x + handle.width);
  expect(label.x + label.width).toBeLessThanOrEqual(field.x);
});

test('a job’s provider pills fit their group without overlapping, from 700 px up', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'the widths are set here');
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings/ai`);
  await page.getByRole('button', { name: /^Reading scans/ }).click();
  const group = page.getByRole('radiogroup', { name: 'Reading scans provider' });
  await expect(group).toBeVisible();
  for (const width of [700, 720, 740, 760, 780, 800, 820]) {
    await page.setViewportSize({ width, height: 900 });
    await settled(page);
    const fit = await group.evaluate((el) => {
      const box = el.getBoundingClientRect();
      const pills = Array.from(el.querySelectorAll('[role="radio"]')).map((pill) => ({ rect: pill.getBoundingClientRect(), spill: pill.scrollWidth - pill.clientWidth }));
      return {
        spill: pills.map((p) => p.spill),
        outside: pills.filter((p) => p.rect.left < box.left - 0.5 || p.rect.right > box.right + 0.5).length,
        overlap: pills.slice(1).filter((p, i) => p.rect.left < (pills[i]?.rect.right ?? 0) - 0.5).length,
      };
    });
    expect(fit, `at ${width} px`).toEqual({ spill: [0, 0, 0], outside: 0, overlap: 0 });
    await expect(group.getByRole('radio').locator('svg'), `the provider marks stay at ${width} px`).toHaveCount(3);
    for (const mark of await group.getByRole('radio').locator('svg').all()) await expect(mark).toBeVisible();
    if (width === 700 || width === 760) await capture(page, testInfo, `pills ${width}`);
  }
});

test('the Backup label column fits the longest label shown and is only reserved while one is', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'the label shares the row with its picker on a wide screen only');
  await page.setViewportSize({ width: 700, height: 900 });
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings/ai`);
  await page.getByRole('button', { name: /^Reading scans/ }).click();
  const list = page.getByRole('list', { name: 'Reading scans models, in the order they are tried' });
  const rows = list.getByRole('listitem');
  await expect(rows).toHaveCount(2);
  const pickerLeft = (row: Locator) => row.locator('select').first().evaluate((el) => Math.round(el.getBoundingClientRect().left));
  const listLeft = Math.round((await list.boundingBox())?.x ?? 0);
  // With no label shown, the picker keeps the room it had.
  expect(await pickerLeft(rows.first()) - listLeft, 'a picker beside no label').toBeLessThanOrEqual(88);

  // The picker for a new backup starts where the rows' pickers do, with and without a label.
  await page.getByRole('button', { name: 'Add a backup' }).click();
  const fresh = page.getByRole('combobox', { name: 'Reading scans new backup' });
  const freshLeft = () => fresh.evaluate((el) => Math.round(el.getBoundingClientRect().left));
  expect(await freshLeft(), 'a new backup\'s picker lines up with the rows\'').toBe(await pickerLeft(rows.first()));
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Ten empty backups: "Backup 10" is the widest label.
  for (let n = 2; n <= 10; n += 1) {
    await page.getByRole('button', { name: 'Add a backup' }).click();
    await page.getByRole('combobox', { name: 'Reading scans new backup' }).selectOption('__other__');
    await page.getByRole('textbox', { name: 'Reading scans new backup, model ID' }).pressSequentially('x');
    await page.getByRole('textbox', { name: `Reading scans backup ${n}, model ID` }).fill('');
  }
  await expect(rows).toHaveCount(11);
  const labels = await rows.evaluateAll((items) =>
    items.map((item) => {
      const place = Array.from(item.querySelectorAll('span')).find((span) => /^(Main|Backup \d+)$/.test(span.textContent ?? ''));
      const picker = item.querySelector('select');
      if (place === undefined || picker === null) return null;
      const range = document.createRange();
      range.selectNodeContents(place);
      return { text: place.textContent, drawn: range.getBoundingClientRect().right, picker: Math.round(picker.getBoundingClientRect().left) };
    }),
  );
  const empties = labels.filter((l) => l !== null && l.text !== 'Main' && l.text !== 'Backup 1');
  expect(empties.length).toBeGreaterThan(5);
  for (const l of empties) expect(l?.drawn, `${l?.text} stays clear of its picker`).toBeLessThanOrEqual((l?.picker ?? 0) - 1);
  expect(new Set(labels.map((l) => l?.picker)).size, 'every picker starts at the same place').toBe(1);
  await page.getByRole('button', { name: 'Add a backup' }).click();
  expect(await freshLeft(), 'a new backup\'s picker lines up with the rows\' beside labels').toBe(labels[0]?.picker);
});

test('one answering agent answers questions, with its own model and thinking, and no other answer jobs', async ({ page }, testInfo) => {
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings/ai`);
  const head = page.getByRole('button', { name: /^Answering agent/ });
  await head.click();
  await expect(page.getByRole('combobox', { name: 'Answering agent model' })).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'Answering agent thinking' })).toBeVisible();
  await expect(page.getByText(/must be able to call tools/)).toBeVisible();
  for (const retired of ['Understanding questions', 'Noting documents', 'Reading documents', 'Writing answers']) {
    await expect(page.getByRole('button', { name: new RegExp(`^${retired}`) })).toHaveCount(0);
  }
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'answering agent');
});

test('the three limits on an answer are set in words, each saying what happens when it is reached', async ({ page }, testInfo) => {
  const target = stage('populated');
  await signIn(page, target, user(target, 'admin'));
  await page.goto(`${target.url}/settings/search`);
  const group = page.getByRole('region', { name: 'How answers are made' });
  await group.getByText(/^More · \d+$/).click();
  for (const label of ['Most searches and reads per answer', 'Most text an answer may read', 'Longest an answer may take']) {
    await expect(group.getByText(label, { exact: true })).toBeVisible();
  }
  await expect(group.getByText(/the answer is given from what was found/)).toHaveCount(3);
  await expect(group.getByRole('spinbutton', { name: 'Most searches and reads per answer' })).toHaveValue('30');
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'answer limits');
});
