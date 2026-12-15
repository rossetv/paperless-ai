// Browser suite against the stage in tests/browser: the built app on fake services.
import { defineConfig, devices, type Project } from '@playwright/test';

const PHONE_MAX_WIDTH = 600;
const HEIGHTS: Record<number, number> = { 393: 852, 440: 956, 1440: 900, 1920: 1080 };

// VIEWPORTS=393,1440,1920,440 picks widths; MOTION=reduce runs every project with reduced motion.
const widths = (process.env['VIEWPORTS'] ?? '393,1440').split(',').map(Number);
const reduced = process.env['MOTION'] === 'reduce';

const browsers = {
  chromium: devices['Desktop Chrome'],
  webkit: devices['Desktop Safari'],
};

const projects: Project[] = Object.entries(browsers).flatMap(([browser, device]) =>
  widths.map((width) => {
    const phone = width <= PHONE_MAX_WIDTH;
    return {
      name: `${browser}-${width}${reduced ? '-reduced' : ''}`,
      use: {
        ...device,
        viewport: { width, height: HEIGHTS[width] ?? 900 },
        deviceScaleFactor: phone ? 3 : 1,
        isMobile: phone,
        hasTouch: phone,
        reducedMotion: reduced ? 'reduce' : 'no-preference',
      },
    };
  }),
);

export default defineConfig({
  testDir: '../tests/browser/specs',
  outputDir: '../tests/browser/output/results',
  globalSetup: '../tests/browser/support/global-setup.ts',
  fullyParallel: true,
  forbidOnly: Boolean(process.env['CI']),
  retries: process.env['CI'] ? 1 : 0,
  workers: process.env['CI'] ? 2 : 4,
  reporter: process.env['CI']
    ? [['github'], ['html', { open: 'never', outputFolder: '../tests/browser/output/report' }]]
    : 'list',
  use: {
    locale: 'en-GB',
    timezoneId: 'UTC',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects,
});
