import type { Page } from '@playwright/test';
import { capture } from '../support/capture';
import { ASK, askUrl, expect, isPhone, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

test.beforeEach(async ({ page }) => {
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
    document.execCommand = () => false;
  });
});

/**
 * The refused Copy's note, the fixed things drawn across its width (the bars and the fades at the window's top and foot)
 * that it overlaps, and whether the window has a clear place for it at all, below Copy or above.
 */
async function noteAgainstBars(page: Page): Promise<{ note: { top: number; bottom: number }; under: string[]; roomy: boolean }> {
  const words = page.getByText("Couldn't copy", { exact: true });
  await expect(words.locator('..')).toHaveCSS('opacity', '1');
  return words.evaluate((el) => {
    const box = el.parentElement as HTMLElement;
    const note = box.getBoundingClientRect();
    const button = (box.parentElement as HTMLElement).getBoundingClientRect();
    const bars: { name: string; top: number; bottom: number }[] = [];
    for (const bar of document.body.querySelectorAll('header, nav, form, div[aria-hidden="true"]')) {
      const style = getComputedStyle(bar);
      if (style.position !== 'fixed' || style.visibility === 'hidden' || Number(style.opacity) === 0) continue;
      const r = bar.getBoundingClientRect();
      if (r.height === 0 || r.height > window.innerHeight / 2 || r.right <= note.left || r.left >= note.right) continue;
      bars.push({ name: `${bar.tagName.toLowerCase()} ${Math.round(r.top)}-${Math.round(r.bottom)}`, top: r.top, bottom: r.bottom });
    }
    const clear = (top: number) => top >= 0 && top + note.height <= window.innerHeight && bars.every((b) => top + note.height <= b.top || top >= b.bottom);
    return {
      note: { top: note.top, bottom: note.bottom },
      under: bars.filter((b) => note.bottom > b.top && note.top < b.bottom).map((b) => b.name),
      roomy: clear(button.bottom + 8) || clear(button.top - 8 - note.height),
    };
  });
}

/** Scrolls so Copy's foot is `foot`px from the window's top (as near as the page allows) and presses it without a pointer, since a bar may cover it. */
async function refuseAt(page: Page, foot: number): Promise<void> {
  const copy = page.getByRole('button', { name: 'Copy' });
  await expect(copy).toBeVisible();
  await page.evaluate(async (target) => {
    const button = Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Copy'));
    if (button) window.scrollBy(0, button.getBoundingClientRect().bottom - target);
    await new Promise((resolve) => requestAnimationFrame(resolve));
  }, foot);
  await copy.evaluate((el) => (el as HTMLElement).click());
}

// Copy stands from just under the top fade to the window foot, so each part of the note meets each bar.
for (const place of ['Ask', 'a document'] as const) {
  test(`in a 320 by 300 window a refused Copy on ${place} is told clear of every bar and fade, wherever Copy stands`, async ({ page }, testInfo) => {
    test.skip(!isPhone(testInfo), 'Only phones come this narrow.');
    await page.setViewportSize({ width: 320, height: 300 });
    const stages: number[] = [];
    for (let foot = 100; foot <= 300; foot += 10) stages.push(foot);
    for (const foot of stages) {
      if (place === 'Ask') {
        await page.goto(askUrl(ASK.insurance));
        await expect(page.getByRole('article').getByRole('button', { name: 'Copy' })).toBeVisible();
      } else {
        const populated = stage('populated');
        const found = await page.request.get(`${populated.url}/api/documents?query=${encodeURIComponent('Eye test results')}`);
        const id = ((await found.json()) as { documents: { id: number }[] }).documents[0]?.id;
        await page.goto(`${populated.url}/library/document/${id}`);
        await page.getByRole('radio', { name: 'Text' }).click();
      }
      await refuseAt(page, foot);
      const { note, under, roomy } = await noteAgainstBars(page);
      if (foot === 140) await capture(page, testInfo, `${place} copy foot ${foot}`);
      // Where the window has a clear place for the note, it is there; where it has none, nothing can be asked of it.
      if (!roomy) continue;
      expect(note.top, `foot ${foot}`).toBeGreaterThanOrEqual(0);
      expect(note.bottom, `foot ${foot}`).toBeLessThanOrEqual(300);
      expect(under, `note ${Math.round(note.top)}-${Math.round(note.bottom)}, Copy's foot near ${foot}`).toEqual([]);
    }
  });
}
