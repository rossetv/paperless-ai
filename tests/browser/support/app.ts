// What the flows share: the test with its console watch, signing in, throwaway users and widths.
import { expect, test as base, type APIRequestContext, type Page, type PlaywrightWorkerArgs, type TestInfo } from '@playwright/test';
import { stage, type StageState, type StageUser } from './stage';

const PHONE_MAX_WIDTH = 600;

export type Problems = {
  /** Lets a console error through, for a spec that breaks something on purpose. */
  allow: (pattern: RegExp) => void;
};

// A signed-out visit asks who is signed in and is told no: that is not a fault.
const EXPECTED_ERRORS = [/status of 401/];

/** The test every flow uses: it fails when the page logs an error or throws. */
export const test = base.extend<{ problems: Problems }>({
  problems: [
    async ({ page }, use) => {
      const seen: string[] = [];
      const allowed: RegExp[] = [...EXPECTED_ERRORS];
      page.on('console', (message) => {
        if (message.type() === 'error') seen.push(message.text());
      });
      page.on('pageerror', (error) => seen.push(`${error.name}: ${error.message}`));
      await use({ allow: (pattern) => allowed.push(pattern) });
      expect(seen.filter((text) => !allowed.some((pattern) => pattern.test(text)))).toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };

export function isPhone(testInfo: TestInfo): boolean {
  const width = testInfo.project.use.viewport?.width ?? 0;
  return width <= PHONE_MAX_WIDTH;
}

/** A number that is the same for every spec in this project, so projects never share a name. */
export function projectTag(testInfo: TestInfo): string {
  return `${testInfo.project.name}-${testInfo.parallelIndex}-${Date.now().toString(36)}`;
}

/** A separate fresh install for this project: `slot` 0 or 1 when a spec needs two. */
export function freshFor(testInfo: TestInfo, slot: 0 | 1 = 0): `fresh-${number}` {
  const index = testInfo.config.projects.findIndex((project) => project.name === testInfo.project.name);
  return `fresh-${index * 2 + slot + 1}`;
}

export async function signIn(page: Page, state: StageState, who: Pick<StageUser, 'username' | 'password'>): Promise<void> {
  await page.goto(state.url);
  await expect(page).toHaveURL(/\/login/);
  await page.getByLabel('Username').fill(who.username);
  await page.locator('input[type="password"]').fill(who.password);
  await page.keyboard.press('Enter');
  await expect(page).not.toHaveURL(/\/login/);
}

/** An API session for `who`, to set up what a flow needs without clicking through it. */
export async function apiAs(
  playwright: PlaywrightWorkerArgs['playwright'],
  state: StageState,
  who: Pick<StageUser, 'username' | 'password'>,
): Promise<APIRequestContext> {
  const api = await playwright.request.newContext({ baseURL: state.url, extraHTTPHeaders: { Origin: state.url } });
  const response = await api.post('/api/auth/login', { data: { ...who, remember: false } });
  expect(response.ok()).toBe(true);
  return api;
}

export const PASSWORD = 'Flow-Pass-Stage-2026';

/** A new member or admin that only this spec uses. */
export async function makeUser(
  admin: APIRequestContext,
  tag: string,
  role: StageUser['role'] = 'member',
): Promise<{ username: string; password: string }> {
  const username = `flow-${tag}`.slice(0, 40);
  const response = await admin.post('/api/users', { data: { username, password: PASSWORD, role } });
  expect(response.status()).toBe(201);
  return { username, password: PASSWORD };
}

/** No page of the app scrolls sideways: not the document, not the body, once a screen change has landed. */
export async function expectNoSidewaysScroll(page: Page): Promise<void> {
  await page.evaluate(() => {
    // Scroll-driven animations never finish, and nothing here should wait for one.
    const running = document
      .getAnimations()
      .filter((animation) => animation.timeline instanceof DocumentTimeline && animation.effect?.getComputedTiming().iterations !== Infinity);
    const settled = Promise.all(running.map((animation) => animation.finished.catch(() => undefined)));
    return Promise.race([settled, new Promise((resolve) => setTimeout(resolve, 2000))]);
  });
  const over = await page.evaluate(() => {
    const root = document.documentElement;
    return { root: root.scrollWidth - root.clientWidth, body: document.body.scrollWidth - root.clientWidth };
  });
  expect(over.root, 'the page is wider than the window').toBeLessThanOrEqual(0);
  expect(over.body, 'the body is wider than the window').toBeLessThanOrEqual(0);
}

export const ASK = {
  electricity: 'How much was the electricity bill in March 2026?',
  boiler: 'When does the boiler warranty end?',
  insurance: 'What is the excess on the home insurance?',
  notFound: 'What is the wifi password at the beach house?',
  vague: 'stuff',
} as const;

export const askUrl = (question: string): string => `${stage('populated').url}/?q=${encodeURIComponent(question)}`;
