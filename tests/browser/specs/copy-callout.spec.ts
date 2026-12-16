import type { Page } from '@playwright/test';
import { ASK, askUrl, expect, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
    document.execCommand = () => false;
  });
  await page.goto(askUrl(ASK.insurance));
  const copy = page.getByRole('article').getByRole('button', { name: 'Copy', exact: true });
  await expect(copy).toBeVisible();
  // A phone's answer is long: Copy starts below the fold. Centred, it has room on both sides of it, as the checks assume.
  await copy.evaluate((el) => el.scrollIntoView({ block: 'center' }));
});

/**
 * Puts a fixed bar just under Copy, styled by `style`, as the page's own bars are. It reaches into the lower half
 * of the window, so the note is placed by what the bar covers, not by which half it stands in.
 */
async function barUnderCopy(page: Page, tag: 'header' | 'div', style: string): Promise<void> {
  await page.getByRole('article').getByRole('button', { name: 'Copy', exact: true }).evaluate(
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
  const copy = page.getByRole('article').getByRole('button', { name: 'Copy', exact: true });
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

test('in a 320 by 300 window a refused Copy whose note below would be half under the top bars goes to the clearer side', async ({ page }, testInfo) => {
  test.skip(!isPhone(testInfo), 'Only phones come this narrow.');
  await page.setViewportSize({ width: 320, height: 300 });
  const copy = page.getByRole('article').getByRole('button', { name: 'Copy', exact: true });
  // Copy's foot sits 8 px plus half a note above the foot of the top bars, so a note below it would be half covered.
  await copy.evaluate(async (button) => {
    let topBars = 0;
    for (const bar of document.body.querySelectorAll('header, div[aria-hidden="true"]')) {
      const r = bar.getBoundingClientRect();
      if (getComputedStyle(bar).position === 'fixed' && r.height < window.innerHeight / 2 && r.top + r.height / 2 < window.innerHeight / 2) {
        topBars = Math.max(topBars, r.bottom);
      }
    }
    const noteHeight = (button.parentElement?.querySelector('[aria-hidden="true"][class*="callout"]') as HTMLElement).getBoundingClientRect().height;
    window.scrollBy(0, button.getBoundingClientRect().bottom - (topBars - 8 - noteHeight / 2));
    await new Promise((resolve) => requestAnimationFrame(resolve));
  });
  await copy.evaluate((el) => (el as HTMLElement).click());
  const words = page.getByText("Couldn't copy", { exact: true });
  await expect(words.locator('..')).toHaveCSS('opacity', '1');
  const cover = await words.evaluate((el) => {
    const box = el.parentElement as HTMLElement;
    const note = box.getBoundingClientRect();
    const button = (box.parentElement as HTMLElement).getBoundingClientRect();
    const bars: DOMRect[] = [];
    for (const bar of document.body.querySelectorAll('header, nav, form, div[aria-hidden="true"]')) {
      const style = getComputedStyle(bar);
      if (style.position !== 'fixed' || style.visibility === 'hidden' || Number(style.opacity) === 0) continue;
      const r = bar.getBoundingClientRect();
      if (r.height === 0 || r.height > window.innerHeight / 2 || r.right <= note.left || r.left >= note.right) continue;
      bars.push(r);
    }
    const covered = (top: number): number => {
      const bottom = top + note.height;
      let hidden = Math.max(0, -top) + Math.max(0, bottom - window.innerHeight);
      for (const r of bars) hidden += Math.max(0, Math.min(bottom, r.bottom) - Math.max(top, r.top));
      return Math.round(hidden);
    };
    return { now: covered(note.top), below: covered(button.bottom + 8), above: covered(button.top - 8 - note.height) };
  });
  expect(cover.now, `covered below ${cover.below}, above ${cover.above}`).toBe(Math.min(cover.below, cover.above));
});
