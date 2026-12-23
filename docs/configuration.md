# Settings

Change settings in the app, under **Settings**. This page is for looking one up, or for setting it in a file.

![.env fills in app.db once, on the first start. The Settings page changes app.db any time, and wins. All services pick the change up in seconds.](images/settings.svg)

What the app has saved wins over the file. A variable it has never saved still counts when you add it later. Put a variable that [`.env.example`](../.env.example) lists in `.env`; put any other under `environment:` in `docker-compose.yml`.

Two marks: **file** is only ever read from the environment. **API** is not on the Settings page: set it in the environment, or as an admin with `PUT /api/settings`.

## Paperless

| Variable | Default | What it does |
|:---|:---|:---|
| `PAPERLESS_URL` | `http://paperless:8000` | [The address](install.md#connect-paperless) the containers use. |
| `PAPERLESS_PUBLIC_URL` | same | The address your browser uses, for links. |
| `PAPERLESS_TOKEN` | | Paperless access token. |
| `ALLOW_INSECURE_HTTP` | `false` | Allow `http://` to a public address, for Paperless and Ollama. Private addresses and local names always work. |
| `SELF_HOSTED_TLS_MIN_VERSION` | `1.2` | Oldest TLS accepted from Paperless and Ollama: `1.2` or `1.3`. |

To trust a private certificate authority, point `SSL_CERT_FILE` (**file**) at a bundle with the public ones and yours. Ollama's answers ignore it.

## AI

See [AI providers](providers.md) for how to choose. A provider is `openai`, `anthropic` or `ollama`.

| Variable | Default | What it does |
|:---|:---|:---|
| `LLM_PROVIDER` | `openai` | Provider for every job but the search index. |
| `OCR_PROVIDER`, `CLASSIFY_PROVIDER`, `SEARCH_ANSWER_PROVIDER` | `LLM_PROVIDER` | Provider for one job. |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | | Needed while a job uses that provider. |
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1/` | Must end in `/v1/`. |
| `OPENAI_FLEX_TIER` | `true` | Read and sort for about half the price, more slowly. |
| `OCR_MODELS`, `CLASSIFY_MODELS` | `gpt-6-luna,gpt-6.1-terra` | Tried in order. Claude: `claude-sonnet-5-5`. Ollama: `gemma3:27b,gemma3:12b`. |
| `SEARCH_ANSWER_MODEL` | `gpt-6.1-terra` | Writes every answer. Claude: `claude-sonnet-5-5`. Ollama: `qwen3:30b`. |
| `OCR_REASONING_EFFORT` | `none` | Thinking: `none`, `low`, `medium`, `high`, `xhigh`, or `max` (Claude only). |
| `CLASSIFY_REASONING_EFFORT` | `low` | Same, for sorting. |
| `SEARCH_ANSWER_REASONING_EFFORT` | `medium` | Same, for answers. |
| `LLM_MAX_CONCURRENT` | `4` | AI calls at once, per service. `0` is no limit. |
| `REQUEST_TIMEOUT` | `180` | Seconds before an AI call gives up. |

## Tags

The number Paperless gives each tag. Setup fills in the first three.

| Variable | Default | What it does |
|:---|:---|:---|
| `PRE_TAG_ID` | `443` | Documents to read. Setup suggests `ai-queue`. |
| `POST_TAG_ID` | `444` | Added once read. Setup suggests `ai-done`. |
| `ERROR_TAG_ID` | `552` | Added when a document fails. Setup suggests `ai-failed`. |
| `CLASSIFY_PRE_TAG_ID` | `POST_TAG_ID` | Documents to sort. |
| `CLASSIFY_POST_TAG_ID` | | Added once sorted. |
| `OCR_PROCESSING_TAG_ID`, `CLASSIFY_PROCESSING_TAG_ID` | | Lock tags, needed only to run several copies of a service. |
| `STALE_LOCK_RECOVERY` | `true` | **API.** Release locks left by a crash. Set `false` with several copies. |

## Reading scans

| Variable | Default | What it does |
|:---|:---|:---|
| `OCR_SKIP_BORN_DIGITAL` | `true` | Skip PDFs that already have text. |
| `OCR_BORN_DIGITAL_MIN_CHARS` | `1` | How much text counts as having it. |
| `OCR_BORN_DIGITAL_TAG_ID` | | Tag for the PDFs it skipped. |
| `OCR_DPI` | `300` | Resolution pages are drawn at. |
| `OCR_MAX_SIDE` | `1600` | Longest side of the image sent, in pixels. |
| `OCR_IMAGE_DETAIL` | `high` | **API.** `high`, `auto` or `low`; lower is cheaper. |
| `OCR_MAX_PAGES` | `0` | Longer documents fail. `0` is no limit. |
| `MAX_DOCUMENT_MB` | `0` | Bigger files fail. `0` is no limit. |
| `OCR_REFUSAL_MARKERS` | built in | Phrases that mean the model refused, so the next one is tried. |
| `OCR_INCLUDE_PAGE_MODELS` | `false` | Name the model on each page. |
| `PAGE_WORKERS` | `8` | Pages at once, per document. |

## Sorting and tagging

| Variable | Default | What it does |
|:---|:---|:---|
| `CLASSIFY_MAX_PAGES` | `3` | Pages read from the start. `0` is all. |
| `CLASSIFY_TAIL_PAGES` | `2` | Pages read from the end. |
| `CLASSIFY_HEADERLESS_CHAR_LIMIT` | `15000` | Characters read when there are no page breaks. |
| `CLASSIFY_MAX_CHARS` | `0` | Most characters read. `0` is no limit. |
| `CLASSIFY_MAX_TOKENS` | `0` | Longest reply. `0` is the provider's own limit. |
| `CLASSIFY_TAG_LIMIT` | `5` | Most tags added to a document. |
| `CLASSIFY_TAXONOMY_LIMIT` | `40` | Existing names shown to the AI for reuse. `0` is all. |
| `CLASSIFY_PERSON_FIELD_ID` | | Paperless text field for the person a document is about. |
| `CLASSIFY_DEFAULT_COUNTRY_TAG` | | A country tag for every document. |

## Search index

The first four need a [full re-index](troubleshooting.md#rebuild-the-search-index) when changed.

| Variable | Default | What it does |
|:---|:---|:---|
| `EMBEDDING_PROVIDER` | `openai` | `openai` or `ollama`. |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | |
| `CHUNK_SIZE` | `2000` | Characters in each piece of text. |
| `CHUNK_OVERLAP` | `256` | Characters two pieces share. |
| `EMBEDDING_DIMENSIONS` | `1536` | Must match the model. |
| `EMBEDDING_MAX_CONCURRENT` | `4` | Calls at once. |
| `RECONCILE_INTERVAL` | `300` | Seconds between looks for changed documents. |
| `DELETION_SWEEP_INTERVAL` | `3600` | Seconds between looks for deleted ones. |

## Answers

| Variable | Default | What it does |
|:---|:---|:---|
| `SEARCH_IDENTITY_AWARE` | `true` | Tell the AI who is asking, so "my passport" means yours. |
| `CONVERSATION_RETENTION_DAYS` | `7` | Delete conversations unused for this long: `7`, `30`, `90`, `365`, or `0` for never. Each account keeps its newest 200 at most. |
| `SEARCH_TOP_K` | `10` | Documents one search returns. |
| `SEARCH_MAX_CONCURRENT` | `4` | Questions answered at once. |
| `SEARCH_AGENT_MAX_STEPS` | `30` | Most searches and reads for one answer. |
| `SEARCH_AGENT_MAX_SECONDS` | `240` | Longest it searches before it answers. |
| `SEARCH_AGENT_MAX_TOOL_CHARS` | `600000` | Most text it reads for one answer. |
| `SEARCH_KEY_DAILY_TOKEN_QUOTA` | `0` | **API.** AI tokens one API key may use a day. `0` is no limit. |
| `SEARCH_CACHE_TTL_SECONDS` | `14400` | **API.** How long an answer stays in memory. `0` turns it off. |
| `SEARCH_MIN_QUERY_CHARS` | `2` | **API.** Shortest question accepted. |
| `SEARCH_MAX_CHUNKS_PER_DOC` | `3` | **API.** Most pieces of one document in a search. |
| `SEARCH_PER_SPEC_K` | `SEARCH_TOP_K` | **API.** How deep each search looks. |
| `SEARCH_RELEVANCE_TIER_STRONG`, `_GOOD`, `_PARTIAL` | `0.70`, `0.66`, `0.60` | **API.** Similarity from which assistants see a result as strong, good or partial. |

## Server

| Variable | Default | What it does |
|:---|:---|:---|
| `SEARCH_SERVER_HOST`, `SEARCH_SERVER_PORT` | `0.0.0.0`, `8080` | Need a restart. A wrong value can lock you out of the app. |
| `SEARCH_SESSION_TTL` | `604800` | Seconds "keep me signed in" lasts. Otherwise it is 8 hours. |
| `SEARCH_MCP_API_KEYS_ENABLED` | `false` | Let API keys use [`/mcp`](cloudflare-access.md#another-assistant-without-cloudflare). |
| `SEARCH_FORWARDED_ALLOW_IPS` | private addresses | **API.** [Which proxies it trusts](tls.md#which-proxies-it-trusts). Needs a restart. |
| `SEARCH_TLS_CERT_FILE`, `SEARCH_TLS_KEY_FILE` | | **file.** [HTTPS without a proxy](tls.md#on-its-own). |
| `SEARCH_CF_ACCESS_TEAM_DOMAIN`, `SEARCH_CF_ACCESS_AUDIENCES`, `SEARCH_CF_ACCESS_MCP_AUDIENCES` | | **file.** [Cloudflare sign-in](cloudflare-access.md). |
| `APP_SECRET_KEY`, `APP_SECRET_KEY_FILE` | | **file.** [Encryption](encryption.md); set one, not both. |
| `APP_DB_PATH`, `INDEX_DB_PATH` | `/data/app.db`, `/data/index.db` | **file.** Where the data lives. |

## All services

| Variable | Default | What it does |
|:---|:---|:---|
| `POLL_INTERVAL` | `15` | Seconds between looks for tagged documents. |
| `DOCUMENT_WORKERS` | `4` | Documents at once. |
| `MAX_RETRIES` | `3` | Tries for a failed call. |
| `MAX_RETRY_BACKOFF_SECONDS` | `30` | Longest wait between tries. |
| `LOG_LEVEL` | `INFO` | |
| `LOG_FORMAT` | `console` | `console` or `json`. |

## Prices

The cost under each answer comes from a built-in price list. To use your own, set `PRICING_REFRESH_URL` (**API**) to a JSON file like this one. It is fetched every `PRICING_REFRESH_INTERVAL_HOURS` (`24`, **API**).

```json
{
  "as_of": "2026-06-10",
  "currency": "USD",
  "models": {
    "gpt-6.1-terra": { "input_per_mtok": 1.0, "output_per_mtok": 5.0 }
  }
}
```
