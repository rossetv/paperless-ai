// A lookup: the documents found are noted, and a partial answer says why it is partial.
import type { Page, TestInfo } from '@playwright/test';
import { capture } from '../support/capture';
import { expect, expectNoSidewaysScroll, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

test.beforeEach(async ({ page }) => {
  // Room for the answer's own 60 s wait on a slow runner.
  test.setTimeout(120_000);
  const populated = stage('populated');
  await signIn(page, populated, user(populated, 'admin'));
});

const answers = (page: Page) => page.getByRole('article');
const field = (page: Page) => page.getByRole('textbox', { name: /^Ask (a question|a follow-up)$/ });

/**
 * The question asked afresh: the fake AI drops trailing question marks, the answer cache does
 * not, so each project and repeat gets its own count of them and no stored answer is served.
 */
function fresh(question: string, testInfo: TestInfo): string {
  const project = testInfo.config.projects.findIndex((p) => p.name === testInfo.project.name);
  return question + '?'.repeat(1 + project * 8 + testInfo.repeatEachIndex + testInfo.retry * 4);
}

/** Records every step the turn shows while it works, however briefly each is on screen. */
async function recordSteps(page: Page): Promise<() => Promise<string[]>> {
  await page.evaluate(() => {
    const seen = new Set<string>();
    (window as unknown as { __steps: Set<string> }).__steps = seen;
    const note = () => document.querySelectorAll('article li').forEach((li) => seen.add((li.textContent ?? '').trim()));
    new MutationObserver(note).observe(document.body, { childList: true, subtree: true, characterData: true });
  });
  return () => page.evaluate(() => [...(window as unknown as { __steps: Set<string> }).__steps]);
}

async function ask(page: Page, question: string): Promise<void> {
  await field(page).fill(question);
  await page.keyboard.press('Enter');
}

test('a partial lookup says it is partial and why, and shows the documents it noted', async ({ page }, testInfo) => {
  const steps = await recordSteps(page);
  await ask(page, fresh('Did I pay the home insurance renewal in 2025', testInfo));
  const turn = answers(page);

  await test.step('the status names the reason in words', async () => {
    await expect(turn.getByText(/^Partly answered: no receipt found for the 2025 renewal/)).toBeVisible({ timeout: 60_000 });
    await expect(turn.getByRole('button', { name: 'Source 1: Home insurance policy renewal' }).first()).toBeVisible();
    await expectNoSidewaysScroll(page);
    await capture(page, testInfo, 'partial with reason');
  });

  await test.step('noting the documents found was a step while it worked, and stays in the trace', async () => {
    expect(await steps()).toContainEqual(expect.stringMatching(/^(Noting|Noted) /));
    await turn.getByText('How this was found').click();
    const noted = turn.getByText(/^[\d,]+ (of [\d,]+ )?documents? noted$/);
    await expect(noted).toBeVisible();
    await noted.scrollIntoViewIfNeeded();
    await expectNoSidewaysScroll(page);
    await capture(page, testInfo, 'trace with notes');
  });
});

test('a lookup answered in full names its source and gives no partial status', async ({ page }, testInfo) => {
  await ask(page, fresh('What is the excess on the car insurance', testInfo));
  const turn = answers(page);
  await expect(turn.getByText(/^Answered from 1 document/)).toBeVisible({ timeout: 60_000 });
  await expect(turn.getByRole('button', { name: 'Source 1: Car insurance certificate' }).first()).toBeVisible();
  await expect(turn.getByText(/^Partly answered/)).toHaveCount(0);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'full answer');
});
