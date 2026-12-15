// Step screenshots and frozen mid-transition frames, saved for visual review under
// tests/browser/output/shots/<project>/<test>/ and attached to the report.
import path from 'node:path';
import type { Page, TestInfo } from '@playwright/test';

const steps = new WeakMap<TestInfo, number>();

function slug(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
}

/** Screenshot the page as the test's next numbered step. */
export async function capture(
  page: Page,
  testInfo: TestInfo,
  name: string,
  options: { fullPage?: boolean } = {},
): Promise<string> {
  const step = (steps.get(testInfo) ?? 0) + 1;
  steps.set(testInfo, step);
  const file = path.join(
    testInfo.project.outputDir,
    '..',
    'shots',
    testInfo.project.name,
    slug(testInfo.titlePath.slice(1).join(' ')),
    `${String(step).padStart(2, '0')}-${slug(name)}.png`,
  );
  await page.screenshot({ path: file, fullPage: options.fullPage ?? false });
  await testInfo.attach(name, { path: file, contentType: 'image/png' });
  return file;
}

/**
 * Run `start`, then freeze every running animation and transition and capture it at
 * each of `atMs` milliseconds into its timeline, then let them run on. Animations
 * that begin after the first frame following `start` are not caught.
 */
export async function captureFrames(
  page: Page,
  testInfo: TestInfo,
  name: string,
  start: () => Promise<void>,
  atMs: number[] = [0, 60, 120, 180, 240],
): Promise<string[]> {
  await start();
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => {
          for (const animation of document.getAnimations()) animation.pause();
          resolve();
        }),
      ),
  );
  const files: string[] = [];
  for (const ms of atMs) {
    await page.evaluate((time) => {
      for (const animation of document.getAnimations()) animation.currentTime = time;
    }, ms);
    files.push(await capture(page, testInfo, `${name} ${ms}ms`));
  }
  await page.evaluate(() => {
    for (const animation of document.getAnimations()) animation.play();
  });
  return files;
}
