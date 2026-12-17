// Stored conversations: the list on the Ask home, opening one whole from its link,
// carrying it on, renaming and deleting it. Each test signs in as a member of its own,
// so the conversations it sees are only the ones it made.
import type { APIRequestContext, Page, PlaywrightWorkerArgs, TestInfo } from '@playwright/test';
import { capture } from '../support/capture';
import { apiAs, ASK, expect, expectNoSidewaysScroll, isPhone, makeUser, projectTag, signIn, test } from '../support/app';
import { stage, user } from '../support/stage';

type Summary = { id: string; title: string; questions: number };

const populated = () => stage('populated');
const answers = (page: Page) => page.getByRole('article');
const field = (page: Page) => page.getByRole('textbox', { name: /^Ask / });
const list = (page: Page) => page.getByRole('region', { name: 'Conversations' });
const actionsFor = (page: Page, title: string) => page.getByRole('button', { name: `Rename or delete “${title}”` });

/** A member only this test uses, signed in on the page, with an API session of their own. */
async function member(page: Page, playwright: PlaywrightWorkerArgs['playwright'], testInfo: TestInfo, name: string): Promise<APIRequestContext> {
  const admin = await apiAs(playwright, populated(), user(populated(), 'admin'));
  const who = await makeUser(admin, `${projectTag(testInfo)}-${name}`);
  await admin.dispose();
  await signIn(page, populated(), who);
  return apiAs(playwright, populated(), who);
}

/** Asks through the API, as a follow-up when `after` is given; returns the conversation and its answer. */
async function asked(
  api: APIRequestContext,
  question: string,
  after?: { id: string; question: string; answer: string },
): Promise<{ id: string; question: string; answer: string }> {
  const response = await api.post('/api/search', {
    data: { query: question, ...(after ? { conversation_id: after.id, history: [{ question: after.question, answer: after.answer }] } : {}) },
  });
  expect(response.ok()).toBe(true);
  const body = (await response.json()) as { answer: string; conversation_id: string | null };
  expect(body.conversation_id).toBeTruthy();
  return { id: body.conversation_id as string, question, answer: body.answer };
}

async function conversations(api: APIRequestContext): Promise<Summary[]> {
  const response = await api.get('/api/conversations?limit=50');
  return ((await response.json()) as { conversations: Summary[] }).conversations;
}

/** The insurance question and its follow-up, stored as one conversation. */
async function insuranceThread(api: APIRequestContext): Promise<Summary> {
  const first = await asked(api, ASK.insurance);
  await asked(api, 'And on the car?', first);
  const found = (await conversations(api)).find((c) => c.id === first.id);
  expect(found?.questions).toBe(2);
  return found as Summary;
}

/** Counts the questions sent to the AI from here on. */
function searchesFrom(page: Page): () => number {
  let count = 0;
  page.on('request', (request) => {
    if (new URL(request.url()).pathname.startsWith('/api/search')) count += 1;
  });
  return () => count;
}

test('the home lists the five latest conversations, and Show all lists every one', async ({ page, playwright }, testInfo) => {
  const api = await member(page, playwright, testInfo, 'list');
  for (let n = 1; n <= 6; n += 1) await asked(api, `Which letters came from the council in 202${n}?`);
  const stored = await conversations(api);
  await page.reload();

  const rows = list(page).getByRole('link');
  await expect(rows).toHaveCount(5);
  await expect(rows.first()).toContainText(stored[0]?.title ?? '');
  await expect(rows.first()).toContainText(/1 question · just now/);
  await expect(page.getByText('Asked before')).toHaveCount(0);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'home list');

  await list(page).getByRole('button', { name: 'Show all' }).click();
  await expect(rows).toHaveCount(6);
  await expect(rows.last()).toContainText(stored[5]?.title ?? '');
  await capture(page, testInfo, 'show all', { fullPage: true });
  await list(page).getByRole('button', { name: 'Show fewer' }).click();
  await expect(rows).toHaveCount(5);
  await api.dispose();
});

test('a conversation opens whole from its link with no question asked, and reload and Back reopen it', async ({ page, playwright }, testInfo) => {
  const api = await member(page, playwright, testInfo, 'open');
  const thread = await insuranceThread(api);
  await page.reload();
  const searches = searchesFrom(page);

  await list(page).getByRole('link', { name: new RegExp(thread.title.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) }).click();
  await expect(answers(page)).toHaveCount(2);
  await expect(page).toHaveURL(new RegExp(`[?&]c=${thread.id}`));
  await expect(page.getByRole('heading', { level: 1, name: thread.title })).toBeVisible();
  const latest = answers(page).last();
  await expect(latest).toContainText('400 EUR');
  await expect(latest.getByText(/^[\d.]+k? tokens · /)).toHaveCount(1);
  await expect(answers(page).first().getByRole('region', { name: 'Sources' })).toContainText('Excess 250 EUR');
  // It opens at its newest turn.
  await expect.poll(async () => (await latest.boundingBox())?.y ?? 9999).toBeLessThan(page.viewportSize()!.height / 2);
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'opened thread');

  await page.reload();
  await expect(answers(page)).toHaveCount(2);
  await expect(answers(page).last()).toContainText('400 EUR');

  await answers(page).last().getByRole('button', { name: 'New question' }).click();
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  await page.goBack();
  await expect(answers(page)).toHaveCount(2);
  await expect(answers(page).last()).toContainText('400 EUR');
  expect(searches()).toBe(0);
  await api.dispose();
});

test('a follow-up carries on the opened conversation, and a new question gets a link of its own', async ({ page, playwright }, testInfo) => {
  const api = await member(page, playwright, testInfo, 'more');
  const thread = await insuranceThread(api);
  await page.goto(`${populated().url}/?c=${thread.id}`);
  await expect(answers(page)).toHaveCount(2);

  const sent = page.waitForRequest('**/api/search/stream');
  await field(page).fill(ASK.boiler);
  await page.keyboard.press('Enter');
  expect((await sent).postDataJSON()).toMatchObject({ conversation_id: thread.id });
  await expect(answers(page)).toHaveCount(3);
  await expect(answers(page).last()).toContainText(/Answered from/);
  await expect(page).toHaveURL(new RegExp(`[?&]c=${thread.id}`));
  expect((await conversations(api)).find((c) => c.id === thread.id)?.questions).toBe(3);

  // A new question starts a conversation of its own, and its link reopens it.
  await answers(page).last().getByRole('button', { name: 'New question' }).click();
  await field(page).fill(ASK.electricity);
  await page.keyboard.press('Enter');
  await expect(answers(page)).toHaveCount(1);
  await expect(answers(page).getByText(/Answered from/)).toBeVisible();
  await expect(page).toHaveURL(/[?&]c=/);
  const fresh = new URL(page.url()).searchParams.get('c');
  expect(fresh).not.toBe(thread.id);
  const searches = searchesFrom(page);
  await page.reload();
  await expect(answers(page)).toHaveCount(1);
  await expect(answers(page).getByText(/Answered from/)).toBeVisible();
  expect(searches()).toBe(0);
  await api.dispose();
});

test('a conversation is renamed in place, and a name the server refuses is said', async ({ page, playwright, problems }, testInfo) => {
  const api = await member(page, playwright, testInfo, 'name');
  // The refused name answers 422, which the page expects.
  problems.allow(/status of 422/);
  const thread = await insuranceThread(api);
  await page.reload();

  await actionsFor(page, thread.title).click();
  await page.getByRole('menuitem', { name: 'Rename' }).click();
  const name = page.getByRole('textbox', { name: 'Conversation name' });
  await expect(name).toBeFocused();
  await name.fill('   ');
  await page.keyboard.press('Enter');
  await expect(page.getByText('Title must not be empty')).toBeVisible();

  await name.fill('Insurance excesses');
  await page.keyboard.press('Enter');
  await expect(list(page).getByRole('link', { name: /Insurance excesses/ })).toBeVisible();
  await expect(actionsFor(page, 'Insurance excesses')).toBeFocused();
  expect((await conversations(api))[0]?.title).toBe('Insurance excesses');
  await api.dispose();
});

test('deleting asks first in the app, and deleting the open conversation goes home', async ({ page, playwright }, testInfo) => {
  const api = await member(page, playwright, testInfo, 'gone');
  const thread = await insuranceThread(api);
  page.on('dialog', () => {
    throw new Error('a browser dialog opened');
  });
  await page.goto(`${populated().url}/?c=${thread.id}`);
  await expect(answers(page)).toHaveCount(2);

  await actionsFor(page, thread.title).click();
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  const dialog = page.getByRole('dialog', { name: 'Delete conversation' });
  await expect(dialog).toContainText('This conversation and its 2 questions will be deleted.');
  await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused();
  // Not fading out behind the dialog: the menu is gone the moment the dialog is up.
  expect(await page.getByRole('menu').isVisible()).toBe(false);
  await capture(page, testInfo, 'delete confirm');
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  expect(await conversations(api)).toHaveLength(1);

  await actionsFor(page, thread.title).click();
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  await dialog.getByRole('button', { name: 'Delete' }).click();
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  await expect(page).toHaveURL(`${populated().url}/`);
  await expect(list(page)).toHaveCount(0);
  expect(await conversations(api)).toHaveLength(0);
  await api.dispose();
});

test('an unknown conversation is said calmly, with a way back to a new question', async ({ page, playwright, problems }, testInfo) => {
  const api = await member(page, playwright, testInfo, 'none');
  const searches = searchesFrom(page);
  // A conversation that never was answers 404, which the page expects.
  problems.allow(/status of 404/);
  await page.goto(`${populated().url}/?c=no-such-conversation`);
  await expect(page.getByText('This conversation is not here any more')).toBeVisible();
  await expectNoSidewaysScroll(page);
  await capture(page, testInfo, 'unknown');
  await page.getByRole('button', { name: 'New question' }).click();
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible();
  expect(searches()).toBe(0);
  await api.dispose();
});

test('on a phone the rows keep their actions on screen and the thread fits the width', async ({ page, playwright }, testInfo) => {
  test.skip(!isPhone(testInfo), 'phone layout');
  const api = await member(page, playwright, testInfo, 'phone');
  const thread = await insuranceThread(api);
  await page.reload();

  const actions = actionsFor(page, thread.title);
  await expect(actions).toBeVisible();
  const box = await actions.boundingBox();
  expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(page.viewportSize()!.width);
  await expectNoSidewaysScroll(page);

  await list(page).getByRole('link').first().click();
  await expect(answers(page)).toHaveCount(2);
  await expect(page.getByRole('heading', { level: 1, name: thread.title })).toBeVisible();
  await expectNoSidewaysScroll(page);
  await api.dispose();
});
