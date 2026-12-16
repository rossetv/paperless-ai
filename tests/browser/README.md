# Browser stage

The real app (the search server serving the built `web/dist`, plus its daemons) running against a fake Paperless and fake AI providers on free loopback ports, with Playwright specs on top. Nothing leaves 127.0.0.1 and no key is real.

## Run the suite

From `web/`, with the app's Python dependencies installed for `python3` (or point `STAGE_PYTHON` at another interpreter):

```sh
npm ci && npm run build
npx playwright install chromium webkit
npx playwright test
```

The suite boots `fresh`, `populated`, `rebuilding`, `ai-quota`, `paperless-down` and two `fresh-N` installs per project (specs that finish setup use their own), runs every spec in Chromium and WebKit at 393 and 1440 px wide, and stops the stage when done. Step screenshots land in `tests/browser/output/shots/<project>/<test>/`.

| To | Set |
|---|---|
| Run one browser | `--project='chromium*'` |
| Use other widths (1920 and 440 are set up) | `VIEWPORTS=1920,440` |
| Run with reduced motion | `MOTION=reduce` |
| Boot other states | `STAGE_STATES=populated,ai-quota` |
| Reuse a stage you started yourself | `STAGE_FILE=/path/stage.json` |

## Boot a stage by hand

From the repository root, after `npm run build` in `web/`:

```sh
python -m tests.browser.stage populated fresh --json /tmp/stage.json
```

It prints each state's URL, the sign-in details and the fake services' URLs and keys, then runs until Ctrl-C, when it deletes its data.

| State | What you get |
|---|---|
| `fresh`, `fresh-1`, `fresh-2` ... | Never set up: the setup page, with the setup token printed; the workers run from the start and wait for setup, as in compose, so the first sync finishes and a first question gets an answer; each name is a separate install |
| `populated` | Users `admin`, `maria` (member), `tom` (read-only); 2,424 documents, 2,422 of them indexed |
| `paperless-down` | Populated, then Paperless refuses connections |
| `ai-quota` | Populated, then OpenAI and Anthropic answer with their out-of-credit errors |
| `rebuilding` | Populated, then an index rebuild held part-way by a slow Paperless |

In the setup wizard, point Paperless at the printed fake URL with token `stage-paperless-token`; the OpenAI key is `sk-stage-openai-key`, the Anthropic key `sk-ant-stage-key`.

## The sample archive

`sample.py` holds the invented documents: a household set, extremes (a very long title, correspondent and tag, one document with 40 tags, empty fields, German, Japanese and Arabic text, 4,812 pages, a 60-clause contract, a blank page, a scan the indexer always fails on, and three long home insurance documents), then generated bulk. The fake AI plays the answering agent's tool loop the same way every time: it calls `semantic_search` with the question, then `fetch_documents` for the documents it will cite, then `final_answer`. For these questions:

- "How much was the electricity bill in March 2026?" cites the March bill; a month in the question becomes a date filter on the search.
- "When does the boiler warranty end?" cites the boiler service.
- "What is the excess on the home insurance?" cites the home and car policies; the follow-up "And on the car?" is answered from those results with no new tool call.
- "How has the broadband bill changed month by month?" draws a bar chart of the monthly price, cites two documents side by side in its prose and in one table row.
- "What is the wifi password at the beach house?" searches, then answers `not_found` with no sources.
- "stuff" asks for more detail without searching.

Any other question is answered from what its search finds: the documents dated in a month it names, else the two closest. A chat call without tools (OCR, classification) gets an empty object.

The first five answers also carry blocks (a figure, a table, a chart, a timeline, facts); the insurance answer's facts hold Markdown and an HTML entity, which the app must show as typed.

`test_fakes.py` checks the fakes themselves: `pytest tests/browser`.

The `rebuilding`, `ai-quota` and `paperless-down` states index 300 generated documents instead of `--documents`, so they boot quickly.

Specs live in `specs/`, one per area. Import `test` and `expect` from `support/app.ts`: its `test` also fails a spec when the page logs a console error or throws (`problems.allow(/pattern/)` lets an expected one through).
