import type { Page } from '@playwright/test';
import { ASK, askUrl, expect, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
    document.execCommand = () => false;
  });
  await page.goto(askUrl(ASK.insurance));
  await expect(page.getByRole('article').getByRole('button', { name: 'Copy' })).toBeVisible();
});

/**
 * Puts a fixed bar just under Copy, styled by `style`, as the page's own bars are. It reaches into the lower half
 * of the window, so the note is placed by what the bar covers, not by which half it stands in.
 */
async function barUnderCopy(page: Page, tag: 'header' | 'div', style: string): Promise<void> {
  await page.getByRole('article').getByRole('button', { name: 'Copy' }).evaluate(
    (button, { tag, style }) => {
      const top = button.getBoundingClientRect().bottom + 4;
      const height = Math.min(window.innerHeight / 2 - 1, Math.max(80, window.innerHeight - 2 * top + 20));
      const bar = document.createElement(tag);
      if (tag === 'div') bar.setAttribute('aria-hidden', 'true');
      bar.style.cssText = `position: fixed; top: ${top}px; height: ${height}px; left: 0; width: 100%; background: black; ${style}`;
      document.body.append(bar);
    },
    { tag, style },
  );
}

/** Refuses a copy and says where its note went, beside Copy. */
async function noteSide(page: Page): Promise<'below' | 'above'> {
  const copy = page.getByRole('article').getByRole('button', { name: 'Copy' });
  await copy.evaluate((el) => (el as HTMLElement).click());
  const words = page.getByText("Couldn't copy", { exact: true });
  await expect(words.locator('..')).toHaveCSS('opacity', '1');
  const button = await copy.boundingBox();
  const note = await words.locator('..').boundingBox();
  if (button === null || note === null) throw new Error('Copy or its note is not laid out');
  return note.y >= button.y + button.height ? 'below' : 'above';
}

test('a refused Copy goes above a bar that is in the way below it', async ({ page }) => {
  await barUnderCopy(page, 'header', '');
  expect(await noteSide(page)).toBe('above');
});

test('a refused Copy stays below it when the bar there is hidden', async ({ page }) => {
  await barUnderCopy(page, 'header', 'visibility: hidden;');
  expect(await noteSide(page)).toBe('below');
});

test('a refused Copy stays below it when the bar there is off to the side', async ({ page }) => {
  await barUnderCopy(page, 'div', 'left: auto; right: 0; width: 40px;');
  expect(await noteSide(page)).toBe('below');
});
