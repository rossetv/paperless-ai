# Configuration

Every setting below can be changed in the web UI under **Settings**. A change takes effect within one poll cycle on every daemon, with no restart, except the search server's address and port.

The web app's first-run setup asks for the connections and tags, so no environment variable is needed. Environment variables are the other way in: set in `.env` (see [`.env.example`](../.env.example)), or under `environment:` in `docker-compose.yml`, they seed the settings on the first start. Either way, once the settings are saved, the value saved in the UI wins and later changes to the environment have no effect. These stay environment-only: `APP_DB_PATH` and `INDEX_DB_PATH`, which say where the settings database lives; `SEARCH_TLS_CERT_FILE` and `SEARCH_TLS_KEY_FILE`, which are read once when the search server starts; and the key that [encrypts secrets at rest](#encrypting-secrets-at-rest).

## Paperless

| Variable | Default | |
|:---|:---|:---|
| `PAPERLESS_URL` | `http://paperless:8000` | How the daemons reach the Paperless API. |
| `PAPERLESS_PUBLIC_URL` | `PAPERLESS_URL` | The address your browser uses, for document links in the web UI. |
| `PAPERLESS_TOKEN` | required | Paperless API token. Until it is set, here or in the first-run setup, the daemons wait and the search server serves only the setup. |
| `ALLOW_INSECURE_HTTP` | `false` | Accept plaintext `http://` to a public host for `PAPERLESS_URL` and `OLLAMA_BASE_URL`. See below. |

### Plaintext HTTP

`PAPERLESS_URL` carries the Paperless API token, and `OLLAMA_BASE_URL` receives document text, so both refuse plaintext `http://` to a host that may be on the public internet. `https://` is always accepted, and so is `http://` to:

- a loopback address: `localhost`, `127.0.0.0/8`, `::1`;
- a private or link-local address: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`, `fc00::/7`, `fe80::/10`;
- a single-label name, such as the Docker service names `paperless` and `ollama`;
- a name ending in `.local`, `.internal`, `.lan`, `.home.arpa` or `.localhost`.

Equivalent spellings of those addresses count too: an IPv4-mapped IPv6 literal such as `[::ffff:10.0.0.1]`, an IPv6 zone id such as `[fe80::1%25eth0]`, and numeric IPv4 shorthands such as `127.1` or `2130706433`. So does the unspecified address (`0.0.0.0`, `::`), as connecting to it never leaves the host.

The decision is made from the URL alone, without a DNS lookup, so a public name that happens to resolve to a private address is still refused. Documentation, benchmarking and carrier-grade NAT ranges (`192.0.2.0/24`, `198.18.0.0/15`, `100.64.0.0/10` and the like) are not treated as private.

A refused URL cannot be saved in **Settings**, and **Test** refuses to probe it. A refused `PAPERLESS_URL` also stops the daemons at startup, as does a refused `OLLAMA_BASE_URL` while some step uses Ollama; an `OLLAMA_BASE_URL` that no step uses is checked only when it is saved or tested. To keep using such a URL, put it behind HTTPS, or set `ALLOW_INSECURE_HTTP=true` (the **Allow unencrypted connections** switch in **Settings → Paperless**, which covers the Ollama URL too); the URL is then accepted and a warning is logged. `PAPERLESS_PUBLIC_URL` is exempt: it is only a link for your browser, and the token is never sent to it.

## AI provider and models

Each step can use its own provider: `openai`, `anthropic` or `ollama`. A step's provider defaults to `LLM_PROVIDER`; embeddings default to `openai` regardless and cannot use `anthropic`. There is no automatic fallback from one provider to another.

| Variable | Default | |
|:---|:---|:---|
| `LLM_PROVIDER` | `openai` | `openai`, `anthropic` or `ollama`. In **Settings → AI**, the **Provider** switch sets this and every job's provider at once, with that provider's recommended models and thinking; the search index stays where it is. Nothing changes until saved. |
| `OCR_PROVIDER`, `CLASSIFY_PROVIDER` | `LLM_PROVIDER` | Override the provider for one daemon. |
| `SEARCH_ANSWER_PROVIDER` | `LLM_PROVIDER` | Override the provider for the answering agent. |
| `OPENAI_API_KEY` | | Required while any step, or embeddings, uses OpenAI. Until the provider's key is set, here or in the first-run setup, the daemons wait. |
| `ANTHROPIC_API_KEY` | | Required while any step uses Anthropic. Create one in the Claude Console, under *API keys*. Seeds the setting on first start only; after that, paste or change it in **Settings → AI**, under *Keys and addresses*. Stored like `OPENAI_API_KEY`. |
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1/` | Must end in `/v1/`. |
| `OPENAI_FLEX_TIER` | `true` | Run OCR and classification on OpenAI's Flex tier: about half price, slower. Search always uses the standard tier. Steps on Anthropic ignore it. |
| `OCR_MODELS` | `gpt-6-luna,gpt-6.1-terra` | Fallback chain, tried in order. Anthropic: `claude-sonnet-5-5`. Ollama: `gemma3:27b,gemma3:12b`. |
| `CLASSIFY_MODELS` | `gpt-6-luna,gpt-6.1-terra` | Fallback chain. Anthropic: `claude-sonnet-5-5`. Ollama: `gemma3:27b,gemma3:12b`. |
| `SEARCH_ANSWER_MODEL` | `gpt-6.1-terra` | The answering agent: the one model that searches, reads and writes every answer. Anthropic: `claude-sonnet-5-5`. Ollama: `qwen3:30b`, which must support tool calls (`gemma3` does not). |
| `OCR_REASONING_EFFORT` | `none` | Each effort is one of `none`, `low`, `medium`, `high`, `xhigh`, or `max` (Anthropic only). Models that don't take the parameter ignore it. On Claude, `none` means low effort with thinking off. |
| `CLASSIFY_REASONING_EFFORT` | `low` | |
| `SEARCH_ANSWER_REASONING_EFFORT` | `medium` | |

Any Claude model id can be entered in a model field; the Anthropic entries above are the defaults.

**Prompt caching** is on for both cloud providers. Anthropic requests mark the stable start (instructions, response format, taxonomy) for caching; OpenAI requests send a stable `prompt_cache_key` per step. The line under an answer shows what caching saved, and costs use cache prices. The daily per-key cap (`SEARCH_KEY_DAILY_TOKEN_QUOTA`) counts every processed token, cached ones included.

## Pipeline tags

Tag IDs are the numbers Paperless shows for each tag. The defaults are examples; set them to your own tags.

| Variable | Default | |
|:---|:---|:---|
| `PRE_TAG_ID` | `443` | Documents to OCR. |
| `POST_TAG_ID` | `444` | Added when OCR finishes. |
| `CLASSIFY_PRE_TAG_ID` | `POST_TAG_ID` | Documents to classify, so OCR hands straight over to classification. |
| `CLASSIFY_POST_TAG_ID` | unset | Added when classification finishes. |
| `ERROR_TAG_ID` | `552` | Added when a document fails. |
| `OCR_PROCESSING_TAG_ID`, `CLASSIFY_PROCESSING_TAG_ID` | unset | Lock tags, needed only when several copies of a daemon run at once. |
| `STALE_LOCK_RECOVERY` | `true` | On start, re-queue documents left holding a lock tag by a crash. Set `false` when running several copies, or a restarting copy takes its peers' work. |

## OCR

| Variable | Default | |
|:---|:---|:---|
| `OCR_SKIP_BORN_DIGITAL` | `true` | Skip OCR for PDFs that already contain real text, and pass them on with `POST_TAG_ID`. |
| `OCR_BORN_DIGITAL_MIN_CHARS` | `1` | Text a PDF must hold to count as born-digital. |
| `OCR_BORN_DIGITAL_TAG_ID` | unset | Extra tag for documents that skipped OCR. |
| `OCR_DPI` | `300` | Resolution PDF pages are rendered at. |
| `OCR_MAX_SIDE` | `1600` | Longest side, in pixels, of the image sent to the model. |
| `OCR_MAX_PAGES` | `0` | Longest document, in pages, that is sent to OCR. Longer ones get the error tag and keep their text. `0` is no limit. |
| `MAX_DOCUMENT_MB` | `0` | Largest download, in megabytes. A bigger file is stopped and the document gets the error tag. `0` is no limit. |
| `OCR_IMAGE_DETAIL` | `high` | `high`, `auto` or `low`; lower is cheaper. |
| `OCR_REFUSAL_MARKERS` | built-in list | Phrases that mean the model refused; the next model is tried. |
| `OCR_INCLUDE_PAGE_MODELS` | `false` | Name the model in each page header. |
| `PAGE_WORKERS` | `8` | Pages OCR'd in parallel within one document. |

## Classification

| Variable | Default | |
|:---|:---|:---|
| `CLASSIFY_MAX_PAGES` | `3` | Pages from the start of the document the model sees; `0` for all. |
| `CLASSIFY_TAIL_PAGES` | `2` | Pages from the end it also sees. |
| `CLASSIFY_HEADERLESS_CHAR_LIMIT` | `15000` | Character cap for text without page headers. |
| `CLASSIFY_MAX_CHARS` | `0` | Hard character cap; `0` for none. |
| `CLASSIFY_MAX_TOKENS` | `0` | Output token cap; `0` for the provider's default. |
| `CLASSIFY_TAG_LIMIT` | `5` | Most optional tags kept per document. |
| `CLASSIFY_TAXONOMY_LIMIT` | `40` | Existing names per kind offered to the model for reuse; `0` for all. |
| `CLASSIFY_PERSON_FIELD_ID` | unset | A text custom field to store the person a document is about. |
| `CLASSIFY_DEFAULT_COUNTRY_TAG` | unset | A country tag added to every document, such as `Ireland`. |

## Indexing

Changing the embedding provider or model, or the chunk size or overlap, needs a full re-index from the **Index** page.

| Variable | Default | |
|:---|:---|:---|
| `INDEX_DB_PATH` | `/data/index.db` | Environment only. |
| `APP_DB_PATH` | `/data/app.db` | Environment only. Accounts, API keys and settings. |
| `EMBEDDING_PROVIDER` | `openai` | `openai` or `ollama`; Anthropic has no embeddings. |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | |
| `EMBEDDING_DIMENSIONS` | `1536` | Must match the model. |
| `EMBEDDING_MAX_CONCURRENT` | `4` | |
| `CHUNK_SIZE` | `2000` | Characters per chunk. |
| `CHUNK_OVERLAP` | `256` | Must be less than `CHUNK_SIZE`. |
| `RECONCILE_INTERVAL` | `300` | Seconds between syncs with Paperless. |
| `DELETION_SWEEP_INTERVAL` | `3600` | Seconds between checks for documents deleted in Paperless. |

## Search server

| Variable | Default | |
|:---|:---|:---|
| `SEARCH_SERVER_HOST` | `0.0.0.0` | Read when the search server starts, so a change needs a restart. A wrong value can leave the web UI unreachable, and as the saved value wins over the environment, it then has to be corrected in `app.db`. |
| `SEARCH_SERVER_PORT` | `8080` | As `SEARCH_SERVER_HOST`. |
| `SEARCH_FORWARDED_ALLOW_IPS` | `127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7` | Addresses and CIDR networks trusted to set `X-Forwarded-For` and `X-Forwarded-Proto`. The default covers a proxy on the same host or Docker network; if yours connects from anywhere else, list it here, or the session cookie loses its `Secure` flag and logins record the proxy's address. List every proxy hop, including upstream ones such as a CDN's published ranges: the client IP is the right-most `X-Forwarded-For` entry that is not trusted, so an unlisted CDN in front of your proxy is recorded instead of the real client. The default only stops spoofing by clients whose real public address reaches the container. If the port is published (Docker Desktop, rootless Docker and Podman forward it from a private address) or other machines on a private network can reach it, set this to your proxy's own address. Blank trusts no proxy. `*` trusts every peer and takes the left-most `X-Forwarded-For` entry, so anyone who can reach the port directly can fake their address; it logs a warning at startup. The sign-in limit counts failures per address as well as per username, and the per-address part only works when the app sees the real client address. Behind a reverse proxy, have the proxy pass the client address (`X-Forwarded-For` or its real-IP equivalent) and set this to the proxy's own address, for example `SEARCH_FORWARDED_ALLOW_IPS=172.18.0.5`. With `*` the header cannot be trusted, so the per-address limit is off and only the per-username limit applies. Without a proxy, leave it unset. |
| `SEARCH_TLS_CERT_FILE` | unset | Environment only. A PEM certificate (with its chain) for the server to serve HTTPS itself, without a reverse proxy. Set it together with `SEARCH_TLS_KEY_FILE`. See [tls.md](tls.md). |
| `SEARCH_TLS_KEY_FILE` | unset | Environment only. The unencrypted PEM private key for `SEARCH_TLS_CERT_FILE`. The server will not start if only one of the two is set, or if either file cannot be read. |
| `SEARCH_CF_ACCESS_TEAM_DOMAIN` | unset | Environment only. Your Cloudflare Zero Trust team host, for example `example.cloudflareaccess.com`. With `SEARCH_CF_ACCESS_AUDIENCES` it turns on single sign-on. See [cloudflare-access.md](cloudflare-access.md). |
| `SEARCH_CF_ACCESS_AUDIENCES` | unset | Environment only. Comma-separated audience tags of the Access application in front of the site; accepted on the web UI and `/mcp`. Setting one of these two without the other stops the server starting. |
| `SEARCH_CF_ACCESS_MCP_AUDIENCES` | unset | Environment only. Optional audience tags of a separate Access application for `/mcp`, accepted only there. Without the other two it stops the server starting. |
| `SEARCH_MCP_API_KEYS_ENABLED` | `false` | Allow API keys with the `mcp` scope at `/mcp`. Off, `/mcp` accepts only Cloudflare Access sign-in. |
| `SEARCH_SESSION_TTL` | `604800` | Seconds a "keep me signed in" session lasts. Other sessions last 8 hours. |
| `SEARCH_MAX_CONCURRENT` | `4` | Searches answered at once. |
| `SEARCH_KEY_DAILY_TOKEN_QUOTA` | `0` | LLM tokens one API key may spend per UTC day on answered searches through the web search API (`/api/search`). MCP tools are free and not counted. `0`, the default, is no limit. A key that never had a value set is unlimited; one set by hand keeps its value. The agent checks the allowance after each turn; once spent, it stops searching and writes its answer, so one answer can run a little past the quota. Signed-in users are never limited. |
| `SEARCH_CACHE_TTL_SECONDS` | `14400` | How long answers stay in memory; `0` turns answer caching off. Answers are also saved, so a repeat question is answered after a restart, until the index or an answer setting changes (or 30 days pass). |
| `SEARCH_TOP_K` | `10` | Most documents one search call (`semantic_search` or `keyword_search`) returns to the agent. It is not a cap on the documents an answer uses. |
| `CONVERSATION_RETENTION_DAYS` | `7` | Days a conversation can go unused (no question asked in it) before it is deleted automatically. `0`, `7`, `30`, `90` or `365`; `0` turns the time limit off. Each account keeps at most its newest 200 either way. Also under Settings > Search and answers > Conversations. A deleted conversation cannot be recovered; documents are never touched. |
| `SEARCH_IDENTITY_AWARE` | `true` | Tell the models who is asking, so "my passport" means yours. |
| `SEARCH_MIN_QUERY_CHARS` | `2` | Shorter queries are rejected before any LLM call. |
| `SEARCH_RELEVANCE_MIN_SIMILARITY` | `0.60` | Unused by answering; still accepted. |
| `SEARCH_JUDGE_*`, `SEARCH_GATE_JUDGE`, `SEARCH_GATE_RELEVANCE`, `SEARCH_PLANNER_*`, `SEARCH_READER_*`, `SEARCH_NOTES_*`, `SEARCH_LOOKUP_*`, `SEARCH_MAX_REFINEMENTS`, `SEARCH_SKIP_PLANNER_FOR_TRIVIAL`, `SEARCH_GATE_ADEQUACY` | | No longer used and not shown in Settings. A value still set is accepted and ignored: one agent answers every question, no cheap step removes a document, and a weak match never ends a search by itself. |
| `SEARCH_RELEVANCE_TIER_STRONG` | `0.70` | Vector similarity at or above which `semantic_search` labels a result `relevance_tier: strong`. Not on the Settings page; set in `.env` or the API. |
| `SEARCH_RELEVANCE_TIER_GOOD` | `0.66` | Vector similarity at or above which `semantic_search` labels a result `good`. A keyword-only hit has no similarity and is always labelled `good`. Not on the Settings page; set in `.env` or the API. |
| `SEARCH_RELEVANCE_TIER_PARTIAL` | `0.60` | Vector similarity at or above which `semantic_search` labels a result `partial`; below it, `weak`. Not on the Settings page; set in `.env` or the API. |
| `SEARCH_PER_SPEC_K` | `SEARCH_TOP_K` | Documents' worth read per pass: each pass (semantic, keyword) fetches this many × `SEARCH_MAX_CHUNKS_PER_DOC` chunks. |
| `SEARCH_MAX_CHUNKS_PER_DOC` | `3` | Most chunks one document may contribute to one search call. |
| `SEARCH_AGENT_MAX_STEPS` | `30` | Most tool calls the agent makes for one question. Past it, it answers from what it found. |
| `SEARCH_AGENT_MAX_TOOL_CHARS` | `600000` | Most characters of tool results the agent reads for one question. Past it, it answers from what it found. |
| `SEARCH_AGENT_MAX_SECONDS` | `240` | Most seconds the agent spends searching before it writes its answer. |

## Pricing

The cost shown for each search comes from a bundled price table. There is no official price API, so to keep the table current, point the server at a price list you host yourself.

| Variable | Default | |
|:---|:---|:---|
| `PRICING_REFRESH_URL` | unset | An `http(s)` URL serving the JSON below. Unset means no network call. |
| `PRICING_REFRESH_INTERVAL_HOURS` | `24` | |

The list's format, with illustrative prices:

```json
{
  "as_of": "2026-06-10",
  "currency": "USD",
  "models": {
    "gpt-6.1-terra": { "input_per_mtok": 1.0, "output_per_mtok": 5.0 }
  }
}
```

## Outbound TLS

Connections to OpenAI and Anthropic always require TLS 1.3, so allow outbound HTTPS to `api.anthropic.com:443` when a step uses Claude. Connections to the services you run yourself (Paperless, Ollama and `PRICING_REFRESH_URL`) accept the version below or newer. Plain `http://` addresses are unaffected.

| Variable | Default | |
|:---|:---|:---|
| `SELF_HOSTED_TLS_MIN_VERSION` | `1.2` | `1.2` or `1.3`. Set `1.3` once every self-hosted HTTPS endpoint supports it. |

In the web UI it is under **Settings → Paperless → Connection security**. The price-list refresh reads it once at start-up, so a change reaches that refresh only after a restart.

Certificates are checked against the bundled Mozilla CA list. The standard `SSL_CERT_FILE` and `SSL_CERT_DIR` environment variables replace that list rather than add to it, so a file holding only a private CA breaks every public host that reads it. To trust a private CA, point `SSL_CERT_FILE` at a bundle containing the public CAs and yours, for example certifi's `cacert.pem` with your CA appended. These clients read the variables: Paperless (including its Settings connection test), embeddings on OpenAI or Ollama, and the price list. OpenAI and Ollama chat calls, Anthropic calls (bundled CA list, TLS 1.3) and the Settings connection tests for OpenAI and Ollama ignore them and always use the bundled list.

Each process logs its OpenSSL version at start-up, with a warning below 3.5, the first release that negotiates hybrid post-quantum key exchange (`X25519MLKEM768`) by default.

## Daemons

| Variable | Default | |
|:---|:---|:---|
| `POLL_INTERVAL` | `15` | Seconds between checks for tagged documents. |
| `DOCUMENT_WORKERS` | `4` | Documents processed in parallel. |
| `LLM_MAX_CONCURRENT` | `4` | LLM calls in flight per process; `0` for no limit. |
| `MAX_RETRIES` | `3` | Attempts for a failed network call. |
| `MAX_RETRY_BACKOFF_SECONDS` | `30` | Longest wait between attempts. |
| `REQUEST_TIMEOUT` | `180` | Seconds before a model call times out. Search answers on OpenAI use at most 60 per attempt. |
| `LOG_LEVEL` | `INFO` | |
| `LOG_FORMAT` | `console` | `console` or `json`. |

## Encrypting secrets at rest

`PAPERLESS_TOKEN`, `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` are saved in `app.db`. Without a key they are stored in clear, and each process logs a warning at startup saying so; a secret starting with `enc:` is then refused, since it would read back as an encrypted value. With a key they are encrypted with AES-256-GCM, each value bound to the name of its setting.

| Variable | Default | |
|:---|:---|:---|
| `APP_SECRET_KEY` | unset | Environment only. The base64 of exactly 32 random bytes. |
| `APP_SECRET_KEY_FILE` | unset | Environment only. A file holding the key instead, such as a Docker secret. Set one or the other, not both. |

**What it protects.** A copy of `app.db` on its own (a leaked `/data` volume, a backup, a disk image) no longer gives away your tokens. That holds only while the key is kept somewhere else: in the environment or a Docker secret, never in `/data` and never in the same backup as `app.db`. It does not protect against anyone who can read the running containers' environment or open a shell in them, and an admin can still reveal the secrets under **Settings**. Tokens left in your `.env` or `docker-compose.yml` are in clear there too; once `app.db` holds them, the environment copies are only a fallback and can be removed.

**Generate a key** and keep a copy somewhere safe, apart from your `app.db` backups:

```bash
openssl rand -base64 32
```

**Give the same key to every container**, since every daemon reads the settings. From `.env`, beside your other secrets:

```yaml
x-paperless-ai: &paperless-ai
  image: ghcr.io/rossetv/paperless-ai:latest
  environment:
    APP_SECRET_KEY: ${APP_SECRET_KEY}
    # ...the rest as before
```

Or as a Docker secret (the file must be readable by the container's user):

```yaml
x-paperless-ai: &paperless-ai
  image: ghcr.io/rossetv/paperless-ai:latest
  environment:
    APP_SECRET_KEY_FILE: /run/secrets/paperless_ai_key
    # ...the rest as before
  secrets:
    - paperless_ai_key

secrets:
  paperless_ai_key:
    file: ./paperless-ai.key
```

**Turning it on** for an existing install: add the key to every container and restart them all together. The first to start encrypts the stored secrets; nothing needs re-entering. From then on a container started without the key, or with a different one, refuses to start with an error naming the setting, and the stored value is left untouched; give it the right key and start it again. Removing the key later does not decrypt anything.

**If you lose the key**, the stored secrets cannot be recovered and must be entered again. Stop everything, give every container a new key, then replace the secrets in `app.db`. This one-off command prompts for each (leave a provider's key blank if you don't use it) and stores them encrypted with the new key:

```bash
docker compose stop
docker compose run --rm --no-deps --entrypoint python search -c "
import getpass
from appdb import config
from appdb.connection import connect, transaction
keys = ('PAPERLESS_TOKEN', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY')
values = {k: getpass.getpass(k + ' (blank if unused): ') for k in keys}
conn = connect('/data/app.db')
with transaction(conn):
    conn.executemany('DELETE FROM config WHERE key = ?', [(k,) for k in keys])
    config.set_many_in_transaction(conn, {k: v for k, v in values.items() if v})
"
docker compose up -d
```

Putting the secrets back in the environment instead is not enough on its own: environment values are only a fallback, they are never written back to `app.db`, and the containers stop working again once they are removed. After this, the secrets can be changed under **Settings** as before.
