import { expect, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

// Classic scrollbars take width from the page only when it scrolls, so a short page and a
// long one must still share their content edges.
test.use({ launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'], args: ['--disable-features=OverlayScrollbar'] } });

test('a short page and a long one share their content edges when scrollbars take space', async ({ page }, testInfo) => {
  test.skip(isPhone(testInfo) || testInfo.project.name.startsWith('webkit'), 'classic scrollbars are forced in Chromium on a wide screen');
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  const edges = async (path: string) => {
    await page.goto(`${populated.url}${path}`);
    await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();
    return page.evaluate(() => {
      const r = document.querySelector('main h1')?.getBoundingClientRect();
      return { left: r?.left ?? -1, scrolls: document.documentElement.scrollHeight > window.innerHeight };
    });
  };

  const short = await edges('/settings/users');
  const long = await edges('/settings/paperless');
  expect(long.scrolls, 'the long page must scroll for this to prove anything').toBe(true);
  expect(short.scrolls, 'the short page must not scroll').toBe(false);
  expect(short.left).toBeCloseTo(long.left, 1);
});
