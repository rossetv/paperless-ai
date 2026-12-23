# The browser stage

The real app and its services on an invented archive, with a fake Paperless and a fake AI. Everything stays on `127.0.0.1`, and no key is real.

## Open it

From the repository root, after `npm run build` in `web/`:

```sh
python -m tests.browser.stage populated fresh
```

It prints each address and sign-in, and runs until Ctrl-C.

| State | What you get |
|---|---|
| `populated` | an admin, a member, a read-only user and 2,424 documents (`--documents 300` starts faster) |
| `fresh` | the setup page, with its token printed; `fresh-1`, `fresh-2` … are more installs |
| `rebuilding` | an index rebuild stopped part-way |
| `paperless-down` | Paperless stops answering |
| `ai-quota` | the AI providers are out of credit |

In the setup of `fresh`, use the printed Paperless address, token and AI keys.

## Test it

From `web/`, with the app's Python packages installed for `python3` (or name another in `STAGE_PYTHON`):

```sh
npx playwright install chromium webkit
npx playwright test
```

It starts its own stage and runs every spec in Chromium and WebKit, on a phone and a desktop width. Screenshots land in `tests/browser/output/shots/`.

| To | Add before the command |
|---|---|
| test other widths | `VIEWPORTS=1920,440` |
| test reduced motion | `MOTION=reduce` |
| start only some states | `STAGE_STATES=populated,ai-quota` |
| use a stage already running, started with `--json /tmp/stage.json` | `STAGE_FILE=/tmp/stage.json` |

For one browser, add `--project='chromium*'` at the end.

## Write a spec

Put it in `specs/`, and import `test` and `expect` from `support/app.ts`: that `test` also fails when the page logs an error. `problems.allow(/pattern/)` lets an expected one through.

The documents, and the questions the fake AI knows, are in `sample.py` and `fakes.py`. These answer well:

- How much was the electricity bill in March 2026?
- What is the excess on the home insurance? Then: And on the car?
- How has the broadband bill changed month by month?
- What is the wifi password at the beach house? (not found)
- stuff (asks for more detail)

`pytest tests/browser` checks the fakes themselves.
