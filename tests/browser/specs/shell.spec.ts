import type { Locator, Page, TestInfo } from '@playwright/test';
import { capture } from '../support/capture';
import { ASK, apiAs, askUrl, expect, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

type Box = { left: number; right: number } | null;

/** The horizontal extent of what `selector` matches, or null when it is not on view. */
function extent(page: Page, selector: string): Promise<Box> {
  return page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (el === null || !el.checkVisibility({ visibilityProperty: true, opacityProperty: true })) return null;
    const r = el.getBoundingClientRect();
    return { left: r.left, right: r.right };
  }, selector);
}

const WORDMARK = 'header a[href="/"]';
const NAV = 'nav[aria-label="Main"]';

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
});

test('a document opened from the Library starts at its top', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'the wide layouts are where the heading sat below the fold');
  for (const width of [820, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`${stage('populated').url}/library`);
    await expect(page.getByText('2,424 documents')).toBeVisible();
    await page.locator('main a[href*="/document/"]').first().click();
    await expect(page).toHaveURL(/\/library\/document\/\d+/);
    await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
    expect(await page.evaluate(() => window.scrollY), `scrolled at ${width}px`).toBe(0);
  }
});

test('on a phone every page title starts at the same margin as the wordmark', async ({ page }, testInfo) => {
  test.skip(!isPhone(testInfo), 'a phone has one margin; wide layouts centre their columns');
  const base = stage('populated').url;
  const paths = ['/', '/library', '/index', '/settings', '/settings/paperless', '/settings/ai', '/settings/reading', '/settings/sorting', '/settings/search', '/settings/system', '/settings/users', '/settings/keys', '/settings/account'];
  const mark = await extent(page, WORDMARK);
  expect(mark).not.toBeNull();
  for (const path of paths) {
    await page.goto(`${base}${path}`);
    const title = page.getByRole('heading', { level: 1 }).first();
    await expect(title).toBeVisible();
    await expect.poll(async () => Math.round((await extent(page, 'main h1'))?.left ?? -1), { message: path }).toBe(Math.round(mark?.left ?? 0));
  }
});

test('the wordmark never sits under the nav or a document, at any width', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo), 'widths are stepped by hand from one project');
  test.slow();
  const base = stage('populated').url;
  await page.goto(`${base}/library`);
  await expect(page.getByText('2,424 documents')).toBeVisible();
  const documentPath = await page.locator('main a[href*="/document/"]').first().getAttribute('href');

  for (const path of ['/library', documentPath ?? '']) {
    await page.goto(`${base}${path}`);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    for (let width = 600; width <= 1100; width += 20) {
      await page.setViewportSize({ width, height: 900 });
      await expect
        .poll(async () => {
          // A row fading in after the resize is still invisible: measure once it has arrived.
          const moving = await page.evaluate(
            (sels) => sels.some((sel) => document.querySelector(sel)?.getAnimations({ subtree: true }).some((a) => a.playState === 'running')),
            ['header', NAV],
          );
          if (moving) return 'moving';
          const mark = await extent(page, WORDMARK);
          if (mark === null) return 'clear';
          // The nav only shares the row on wide layouts; on a phone it floats along the bottom.
          const nav = width >= 700 ? await extent(page, NAV) : null;
          if (nav !== null && mark.right > nav.left) return `nav at ${nav.left}, wordmark ends ${mark.right}`;
          const column = path === '/library' ? null : await extent(page, 'main h1');
          if (column !== null && mark.right > column.left) return `document at ${column.left}, wordmark ends ${mark.right}`;
          return 'clear';
        }, { message: `${path} at ${width}px` })
        .toBe('clear');
    }
  }
});

test('the account menu sits as far from the right edge as the wordmark from the left', async ({ page }, testInfo) => {
  await page.goto(`${stage('populated').url}/library`);
  const widths = isPhone(testInfo) ? [page.viewportSize()?.width ?? 0] : [820, 1440];
  for (const width of widths) {
    await page.setViewportSize({ width, height: page.viewportSize()?.height ?? 900 });
    await expect
      .poll(async () => {
        const mark = await extent(page, WORDMARK);
        const menu = await extent(page, 'header button[aria-label*="account menu"]');
        // The page's own width, scrollbar or the room kept for one left out: clientWidth counts that room when the page is short.
        const edge = await page.evaluate(() => document.documentElement.offsetWidth);
        if (mark === null || menu === null) return 'not on view yet';
        return `${Math.round(edge - menu.right)} from the right, ${Math.round(mark.left)} from the left`;
      }, { message: `at ${width}px` })
      .toMatch(/^(\d+) from the right, \1 from the left$/);
  }
});

type Rect = { x: number; y: number; width: number; height: number };

function overlap(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
}

/**
 * What the toast covers, as "name at top-bottom" lines: the wordmark and every control that stays
 * put on screen (the top row, the nav, a bar at the foot), and the page's title and way back.
 * Page content scrolling by passes under the toast as it does under the nav and the bars.
 */
function covered(toast: Locator): Promise<string[]> {
  return toast.evaluate((host) => {
    const shown = host.getBoundingClientRect();
    const fixed = (el: Element): boolean => {
      for (let at: Element | null = el; at !== null; at = at.parentElement) if (getComputedStyle(at).position === 'fixed') return true;
      return false;
    };
    const controls = 'a[href], button, input, select, textarea, [role="switch"], [tabindex]:not([tabindex="-1"])';
    const title = document.querySelector('main h1');
    const back = [...document.querySelectorAll('main a[href]')].find((el) => el.checkVisibility()) ?? null;
    return [...new Set([...document.querySelectorAll<HTMLElement>(controls), title, back])]
      .filter((el): el is HTMLElement => el instanceof HTMLElement && !host.contains(el))
      .filter((el) => el === title || el === back || fixed(el))
      .filter((el) => el.checkVisibility({ visibilityProperty: true, opacityProperty: true }))
      .map((el) => ({ el, r: el.getBoundingClientRect() }))
      .filter(({ r }) => shown.left < r.right && r.left < shown.right && shown.top < r.bottom && r.top < shown.bottom)
      .map(({ el, r }) => `${el.getAttribute('aria-label') ?? el.textContent?.trim() ?? el.tagName} at ${Math.round(r.top)}-${Math.round(r.bottom)}`);
  });
}

// The longest titles sit furthest right: the toast has to keep clear of the widest. Each page and
// width is a test of its own, so the many saves it takes never add up to one slow test.
const toastCases = [
  { path: '/settings/reading', field: 'Pages at once' },
  { path: '/settings/sorting', field: 'Tags per document' },
].flatMap((page) => [820, 1024, 1100, 1200, 1440].map((width) => ({ ...page, width })));

/** One project writes to the stage's shared settings (the first Chromium width of its kind, phone or wide, and its first run); the others save nothing. */
function writesToStage(testInfo: TestInfo): boolean {
  const width = testInfo.project.use.viewport?.width ?? 0;
  const widths = (process.env['VIEWPORTS'] ?? '393,1440').split(',').map(Number).filter((w) => (w <= 600) === (width <= 600));
  return testInfo.project.name.startsWith('chromium') && width === widths[0] && testInfo.repeatEachIndex === 0;
}

/**
 * Answers every save with the re-index notice. A project that does not write answers it itself,
 * from the settings as the stage has them with the change applied, and sends nothing to the stage.
 */
async function answerSaves(page: Page, writes: boolean): Promise<void> {
  // What this page has "saved" without the stage: shown again whenever the page reads the settings.
  const saved: Record<string, string> = {};
  await page.route('**/api/settings', async (route) => {
    const request = route.request();
    if (writes) {
      if (request.method() !== 'PUT') return route.fallback();
      const response = await route.fetch();
      return route.fulfill({ response, json: { ...(await response.json()), reindex_triggered: true } });
    }
    if (request.method() === 'PUT') Object.assign(saved, (request.postDataJSON() as { changes: Record<string, string> }).changes);
    const current = await route.fetch({ method: 'GET', postData: '' });
    const body = (await current.json()) as { settings: { key: string; value: string | null }[] };
    const settings = body.settings.map((item) => (item.key in saved ? { ...item, value: saved[item.key] ?? item.value } : item));
    return route.fulfill({ response: current, json: { settings, reindex_triggered: request.method() === 'PUT' } });
  });
}

/** Up then back down, so a project that writes leaves the stage's setting as it was. Another project may have left it at either end: those that do not write start on the step still allowed. */
async function stepsFor(page: Page, field: string, writes: boolean): Promise<('Increase' | 'Decrease')[]> {
  if (writes) return ['Increase', 'Decrease'];
  const up = page.getByRole('button', { name: `Increase ${field}` });
  await expect(up).toBeVisible();
  return (await up.getAttribute('aria-disabled')) === 'true' ? ['Decrease', 'Increase'] : ['Increase', 'Decrease'];
}

// The wide checks step "Pages at once" and "Tags per document"; the phone check steps "Largest page image", which no other check reads, so the two writers never meet.
const RAISED = (testInfo: TestInfo): string[] => (testInfo.title.startsWith('on a phone') ? ['OCR_MAX_SIDE'] : ['PAGE_WORKERS', 'CLASSIFY_TAG_LIMIT']);

// Each test raises a setting and puts it back: within the project that writes they take turns, and
// whatever a test leaves is set back to what the stage had.
test.describe('toast placement', () => {
  test.describe.configure({ mode: 'serial' });

  const started = new Map<string, string>();

  test.beforeEach(async ({ playwright }, testInfo) => {
    if (!writesToStage(testInfo)) return;
    const admin = await apiAs(playwright, stage('populated'), user(stage('populated'), 'admin'));
    const { settings } = (await (await admin.get('/api/settings')).json()) as { settings: { key: string; value: string | null; default_value: string | null }[] };
    for (const item of settings) if (RAISED(testInfo).includes(item.key)) started.set(item.key, item.value ?? item.default_value ?? '');
    await admin.dispose();
  });

  test.afterEach(async ({ playwright }, testInfo) => {
    if (started.size === 0 || !writesToStage(testInfo)) return;
    const admin = await apiAs(playwright, stage('populated'), user(stage('populated'), 'admin'));
    const put = await admin.put('/api/settings', { data: { changes: Object.fromEntries(started) } });
    expect(put.ok()).toBe(true);
    await admin.dispose();
    started.clear();
  });

  for (const { path, field, width } of toastCases) {
    test(`a toast never covers the page title, the nav, the top row or the account button, on ${path} at ${width}px`, async ({ page }, testInfo) => {
      test.skip(isPhone(testInfo), 'a phone has its own placement, checked below');
      const save = page.getByRole('button', { name: 'Save', exact: true });
      const toast = page.getByRole('status').filter({ hasText: 'Settings saved.' });
      const account = page.getByRole('button', { name: /account menu/ });
      // A long, wrapping message: the wider the toast, the more it has to keep clear of.
      const writes = writesToStage(testInfo);
      await answerSaves(page, writes);
      await page.setViewportSize({ width, height: page.viewportSize()?.height ?? 900 });
      await page.goto(`${stage('populated').url}${path}`);
      for (const step of await stepsFor(page, field, writes)) {
        await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
        await page.getByRole('button', { name: `${step} ${field}` }).click();
        await save.click();
        await expect(toast).toBeVisible();
        await expect(toast).toContainText('Re-indexing every document');
        // Scrolled a little, the page's first links rise to where a toast at the top would sit.
        await page.evaluate(() => window.scrollTo({ top: 50, behavior: 'instant' }));
        // Let every entrance and transition on the page finish (the toast's, the nav's, the screen's),
        // so everything measured below is where it stays.
        await expect
          .poll(() =>
            page.evaluate(
              () =>
                document.getAnimations().filter((a) => a.playState === 'running' && a.effect?.getComputedTiming().iterations !== Infinity)
                  .length,
            ),
          )
          .toBe(0);
        const shown = await toast.boundingBox();
        expect(shown).not.toBeNull();
        const where = `toast at ${JSON.stringify(shown)}, ${width}px`;
        const clear = async (name: string, rect: Rect | null) => {
          expect(rect, name).not.toBeNull();
          if (shown !== null && rect !== null) expect(overlap(shown, rect), `${name} at ${JSON.stringify(rect)}; ${where}`).toBe(false);
        };
        await clear('the account button', await account.boundingBox());
        // The wordmark, the index's state and the account button.
        await clear('the top row', await page.locator('header').first().boundingBox());
        await clear('the page title', await page.getByRole('heading', { level: 1 }).boundingBox());
        if (width < 1240) {
          // Below the wide layout the page's column fills the window and its title, first links and
          // first lines run under any top corner: the toast rests at the foot, where the page scrolls
          // under it as it does under a bar, and the links near the top stay clear.
          const view = page.viewportSize();
          expect(shown !== null && view !== null && shown.y > view.height * 0.7, where).toBe(true);
          for (const change of await page.getByRole('main').getByText('Change', { exact: true }).all()) {
            if (await change.isVisible()) await clear('a Change link', await change.boundingBox());
          }
        }
        await capture(page, testInfo, `toast ${path} ${width} ${step}`);
        // The nav is on the top bar here: each link stays where a click lands.
        const links = page.getByRole('navigation', { name: 'Main' }).getByRole('link');
        expect(await links.count()).toBeGreaterThan(1);
        for (const link of await links.all()) {
          await clear('a nav link', await link.boundingBox());
          const reached = await link.evaluate((el) => {
            const r = el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
          });
          expect(reached, `a nav link cannot be clicked; ${where}`).toBe(true);
        }
        await page.getByRole('button', { name: /^Dismiss/ }).click();
        await expect(toast).toBeHidden();
      }
    });
  }

  test('on a phone a toast covers no fixed control, the wordmark or the way back, with or without the save bar up', async ({ page }, testInfo) => {
    test.skip(!isPhone(testInfo), 'the wide layouts are checked above');
    // Four widths, two saves each: more than 30 seconds of work on a slow runner.
    test.slow();
    const save = page.getByRole('button', { name: 'Save', exact: true });
    const toast = page.getByRole('status').filter({ hasText: 'Settings saved.' });
    const field = 'Largest page image';
    const writes = writesToStage(testInfo);
    await answerSaves(page, writes);
    await page.goto(`${stage('populated').url}/settings/reading`);
    const settled = async () => {
      await expect.poll(() => toast.evaluate((el) => el.getAnimations().filter((a) => a.playState === 'running').length)).toBe(0);
      const shown = await toast.boundingBox();
      if (shown === null) throw new Error('the toast is not on view');
      return shown;
    };
    for (const width of [320, 360, 393, 430]) {
      await page.setViewportSize({ width, height: page.viewportSize()?.height ?? 852 });
      for (const step of await stepsFor(page, field, writes)) {
        await page.getByRole('button', { name: `${step} ${field}` }).click();
        await save.click();
        await expect(toast).toContainText('Re-indexing every document');
        // From the top of the page, where its title and the way back sit.
        await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
        const shown = await settled();
        expect(await covered(toast), `toast at ${JSON.stringify(shown)}, ${width}px`).toEqual([]);
        // An edit while the toast is up brings the save bar: the toast keeps clear of it too.
        await page.getByRole('button', { name: `${step === 'Increase' ? 'Decrease' : 'Increase'} ${field}` }).click();
        await expect(save).toBeVisible();
        const raised = await settled();
        expect(await covered(toast), `toast at ${JSON.stringify(raised)}, ${width}px, save bar up`).toEqual([]);
        await page.getByRole('button', { name: 'Discard' }).click();
        await capture(page, testInfo, `toast ${width} ${step}`);
        await page.getByRole('button', { name: /^Dismiss/ }).click();
        await expect(toast).toBeHidden();
      }
    }
  });
});

test("the account menu's glass hides the page behind it even where no blur is drawn", async ({ page }) => {
  await page.goto(`${stage('populated').url}/settings/users`);
  await page.getByRole('button', { name: /account menu/ }).click();
  const menu = page.getByRole('menu');
  await expect(menu).toBeVisible();
  const alpha = await menu.evaluate((el) => {
    let surface: Element | null = el;
    while (surface !== null && !/glass/.test(String(surface.className))) surface = surface.parentElement;
    const colour = surface === null ? '' : getComputedStyle(surface).backgroundColor;
    const parts = colour.match(/[\d.]+/g) ?? [];
    return parts.length === 4 ? Number(parts[3]) : parts.length === 3 ? 1 : -1;
  });
  expect(alpha).toBe(1);
});

/** Whether a 44px square centred on what `locator` finds lands on it at every corner. */
async function touchable(page: Page, name: string, locator: ReturnType<Page['locator']>): Promise<void> {
  await expect(locator, name).toBeVisible();
  await locator.scrollIntoViewIfNeeded();
  const misses = await locator.evaluate((el) => {
    const r = el.getBoundingClientRect();
    const cx = r.left + r.width / 2;
    const cy = r.top + r.height / 2;
    const reach = 21;
    const corners = [[-reach, -reach], [reach, -reach], [-reach, reach], [reach, reach]];
    return corners.filter(([dx, dy]) => {
      const hit = document.elementFromPoint(cx + (dx ?? 0), cy + (dy ?? 0));
      return hit === null || !(hit === el || el.contains(hit) || (el as HTMLInputElement).labels?.[0]?.contains(hit) === true);
    }).length;
  });
  expect(misses, `${name}: corners of a 44px square that miss it`).toBe(0);
}

test('on a phone the shared controls take a 44px touch', async ({ page }, testInfo) => {
  test.skip(!isPhone(testInfo), 'a 44px target is for a finger');
  const base = stage('populated').url;
  await touchable(page, 'account menu', page.getByRole('button', { name: /account menu/ }));
  await page.goto(`${base}/settings/search`);
  await touchable(page, 'switch', page.getByRole('switch').first());
  await page.goto(`${base}/settings/paperless`);
  await touchable(page, 'text box', page.getByRole('textbox', { name: 'Address', exact: true }));
});

test('on a phone the show-password eye takes a 44px touch', async ({ page }, testInfo) => {
  test.skip(!isPhone(testInfo), 'a 44px target is for a finger');
  await page.context().clearCookies();
  await page.goto(`${stage('populated').url}/login`);
  await touchable(page, 'show password', page.getByRole('button', { name: /^Show / }));
});

test("an answer's action row scrolled under the top edge is faded out with the rest, not drawn over the fade", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: page.viewportSize()?.width ?? 393, height: 260 });
  await page.goto(askUrl(ASK.insurance));
  const copy = page.getByRole('article').getByRole('button', { name: 'Copy', exact: true });
  await expect(copy).toBeVisible();
  await expect.poll(() => page.getByRole('article').evaluate((el) => el.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length)).toBe(0);
  // The row's button is brought up under the fade.
  const top = (await copy.boundingBox())?.y ?? 0;
  await page.evaluate((by) => window.scrollBy(0, by), top - 20);
  await expect.poll(async () => (await copy.boundingBox())?.y ?? 999).toBeLessThan(40);
  await capture(page, testInfo, 'action row under the fade');
  const order = await page.evaluate(() => {
    const fade = Array.from(document.querySelectorAll<HTMLElement>('[aria-hidden="true"]')).find((el) => /fade-top/.test(String(el.className)));
    const button = Array.from(document.querySelectorAll('article button')).find((el) => el.textContent?.includes('Copy'));
    if (fade === undefined || button === undefined) return { fade: -1, button: -1 };
    const r = button.getBoundingClientRect();
    // The fade takes no taps; made hittable for a moment, the list runs from what is drawn on top down.
    fade.style.pointerEvents = 'auto';
    const drawn = document.elementsFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    fade.style.pointerEvents = '';
    return { fade: drawn.indexOf(fade), button: drawn.findIndex((el) => el === button || button.contains(el)) };
  });
  expect(order.fade).toBeGreaterThanOrEqual(0);
  expect(order.fade).toBeLessThan(order.button);
});
