import { expect, isPhone, signIn, test as base } from '../support/app';
import { stage, user } from '../support/stage';

// Classic scrollbars take width from the page only when it scrolls, so a short page and a
// long one must still share their content edges.
// Only Chromium knows these flags: WebKit refuses to start with them, even for a test it skips.
const test = base.extend({
  launchOptions: [
    async ({ browserName, launchOptions }, use) => {
      await use(browserName === 'chromium' ? { ...launchOptions, ignoreDefaultArgs: ['--hide-scrollbars'], args: ['--disable-features=OverlayScrollbar'] } : launchOptions);
    },
    { scope: 'worker' },
  ],
});

test('a short page and a long one share their content edges when scrollbars take space', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo) || testInfo.project.name.startsWith('webkit'), 'classic scrollbars are forced in Chromium on a wide screen');
  // Tall enough that the short page has hundreds of pixels to spare, yet the long page still overflows.
  await page.setViewportSize({ width: page.viewportSize()?.width ?? 1440, height: 1100 });
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  const measure = () =>
    page.evaluate(() => {
      const r = document.querySelector('main h1')?.getBoundingClientRect();
      return { left: r?.left ?? -1, scrolls: document.documentElement.scrollHeight > window.innerHeight };
    });
  // Layout keeps settling under load (fonts, lazy content), so each page is measured once its
  // scrolling matches what the page is meant to do, never on the first frame.
  const edges = async (path: string, scrolls: boolean, why: string) => {
    await page.goto(`${populated.url}${path}`);
    await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    await expect.poll(async () => (await measure()).scrolls, { message: why }).toBe(scrolls);
    return measure();
  };

  const short = await edges('/settings', false, 'the settings front page lists nothing other specs add, so it must not scroll');
  const long = await edges('/settings/paperless', true, 'the long page must scroll for this to prove anything');
  expect(short.left).toBeCloseTo(long.left, 1);
});
