<div align="center">

# Paperless-ngx AI

**Reads your scans, files them for you, and answers questions about them.**

[![GitHub Container Registry](https://img.shields.io/badge/image-ghcr.io%2Frossetv%2Fpaperless--ai-blue)](https://github.com/rossetv/paperless-ai/pkgs/container/paperless-ai)
[![CI](https://img.shields.io/github/actions/workflow/status/rossetv/paperless-ai/ci.yml?branch=main&label=CI)](https://github.com/rossetv/paperless-ai/actions)

<img src="docs/how-it-works.svg" width="830" alt="A blurry scan with no title or tags is read and filed as 'March electricity bill' from City Power, then the question 'How much was my last electricity bill?' is answered with a link to that document.">

</div>

An add-on for [Paperless-ngx](https://github.com/paperless-ngx/paperless-ngx). It runs as containers beside your Paperless and writes everything it learns back into it. It works with OpenAI or Anthropic (Claude), or entirely on your own machine with Ollama.

## What's inside

One Docker image that runs as four services. Start the ones you want.

| Service | Command | It… |
|:---|:---|:---|
| **OCR** | *(default)* | reads the text off every page of a scan |
| **Classifier** | `paperless-classifier-daemon` | gives it a title, sender, type, tags and date |
| **Indexer** | `paperless-indexer-daemon` | makes your documents searchable by meaning |
| **Search** | `paperless-search-server` | answers questions, in the web UI, over an API, or to an AI assistant |

OCR and the classifier on their own already file your documents in Paperless. Add the indexer and search to ask questions.

## Get started

You need Paperless-ngx and its API token (*Settings → Users & Groups → API Token*), plus an OpenAI or Anthropic (Claude) API key. For Ollama instead, see [Run it locally with Ollama](#run-it-locally-with-ollama).

**1. Start it.** No secrets needed:

```bash
curl -fsSLO https://raw.githubusercontent.com/rossetv/paperless-ai/main/docker-compose.yml
docker compose up -d
```

**2. Open `http://localhost:8080`.** It asks for a setup token, which the search service prints in its log. The token changes on every restart, so copy the latest:

```bash
docker compose logs search | grep "SETUP TOKEN"
```

**3. Set it up in the browser.** Each step is done once:

1. Paste the setup token and create your admin account.
2. Connect Paperless: its address and API token. Test the connection before you go on. The address is how the containers reach Paperless, not how your browser does:
   - Paperless in the same compose file or network: `http://paperless:8000` (its service name and port).
   - Paperless in another compose stack: put both on one shared external Docker network, then use its service name there.
   - Paperless on the host or another machine: `http://host.docker.internal:8000` on Docker Desktop, or the host's IP address (on Linux, always the IP).

   `localhost` inside a container is that container itself, so `http://localhost:8000` never reaches Paperless.
3. Connect an AI provider: OpenAI, Anthropic or Ollama, with its key. Test it too.
4. Pick the three tags the pipeline uses, *needs OCR*, *OCR done* and *failed*, or let it create them in Paperless.

**4. Try it.** Tag a document *needs OCR*. Within a minute it has text, then a title and tags, then you can ask about it.

The first start also builds a word-form copy of the keyword index, once, in a few seconds. It takes about as much disk again as the keyword index.

The web port is bound to `127.0.0.1`, because the server speaks plain HTTP. To use it from another machine, put it [behind HTTPS](#reach-it-over-https) first.

### Configure with `.env` instead

Every value the steps above ask for can come from a `.env` file beside `docker-compose.yml`. Copy [`.env.example`](.env.example) to `.env` and fill in what you want; start with no `.env` and nothing is assumed. A `.env` is read on the first start only. It fills in the settings, so you skip the connection steps, but you still create your admin account with the setup token.

## Settings

After the first start, everything is changed in the web UI under **Settings**, and takes effect within seconds, without a restart. A value saved there wins over `.env` and `docker-compose.yml`. Every setting is listed in [docs/configuration.md](docs/configuration.md). To keep the stored Paperless, OpenAI and Anthropic tokens encrypted in `app.db`, see [encrypting secrets at rest](docs/configuration.md#encrypting-secrets-at-rest).

## Reach it over HTTPS

The search server speaks plain HTTP on port 8080, which `docker-compose.yml` publishes on `127.0.0.1` only. From any other machine, passwords, API keys and answers would cross the network unencrypted, so put it behind a reverse proxy that adds HTTPS, or give it a certificate to serve HTTPS itself. [docs/tls.md](docs/tls.md) has recipes for nginx, Caddy and Traefik, with post-quantum key exchange.

## Use Claude

Paste your key (from the Claude Console, under *API keys*) into **Settings → AI**, under *Keys and addresses*, or set `ANTHROPIC_API_KEY` in `.env`, which fills it in on first start. Then pick **Anthropic** in the **Provider** switch at the top of the same page. The switch moves reading scans, sorting and the three question jobs together, at Claude's recommended models and thinking; nothing changes until you save. Any job can still be set to another provider under *What each job uses*.

Embeddings stay on OpenAI or Ollama, so keep an `OPENAI_API_KEY` (or point embeddings at Ollama). The container needs outbound HTTPS to `api.anthropic.com:443`. There is no automatic fallback between providers. Settings are in [docs/configuration.md](docs/configuration.md#ai-provider-and-models).

## Run it locally with Ollama

Point everything at Ollama, embeddings included, and no OpenAI key is needed. Add these under `environment:` in `docker-compose.yml` before the first start:

```yaml
    LLM_PROVIDER: ollama
    EMBEDDING_PROVIDER: ollama
    OLLAMA_BASE_URL: http://ollama:11434/v1/
    EMBEDDING_MODEL: nomic-embed-text
    EMBEDDING_DIMENSIONS: "768"
```

Pull `gemma3:27b` and `gemma3:12b` (OCR and classification) and `qwen3:30b` (answering questions) into Ollama first; they are the default models.

## Connect an AI assistant

The search server is an [MCP](https://modelcontextprotocol.io) server at `https://search.example.com/mcp`, once it is [behind HTTPS](docs/tls.md). It offers four free, read-only tools: `semantic_search`, `keyword_search`, `fetch_documents` and `list_filters`. `deep_search`, where the server writes the answer, is in the web UI only.

To use it from Claude on iPhone and Mac, put the site behind Cloudflare Access and add it as a connector: see [docs/cloudflare-access.md](docs/cloudflare-access.md).

For another assistant, turn on **Allow API keys on /mcp** (`SEARCH_MCP_API_KEYS_ENABLED`) under Settings, create a key under **Settings → API keys** with the `mcp` scope and send it as `Authorization: Bearer sk-pls-…`. Never send the key to a plain `http://` address on another machine: anyone on the network could read it. With neither Cloudflare Access nor that setting on, `/mcp` has no way in.

## Verifying the image

Images are built from `main` on every push, and rebuilt from its latest commit every Monday to pick up Debian security fixes, so `:latest`, its UTC date tag (`YYYY.MM.DD`) and that commit's `sha-` tag can move to a new digest with the same code. They are signed by digest with [Sigstore cosign](https://docs.sigstore.dev/) keyless signing, tied to this repository's CI workflow. Tags published before signing was added are unsigned, so the check below fails for them. To check an image, [install cosign](https://docs.sigstore.dev/cosign/system_config/installation/) v3 or later (older versions look for signatures in the legacy location and report none), then run:

```bash
cosign verify ghcr.io/rossetv/paperless-ai:latest \
  --certificate-identity-regexp '^https://github\.com/rossetv/paperless-ai/\.github/workflows/ci\.yml@refs/heads/main$' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Each architecture's image also carries a signed SPDX SBOM. Find its digest with `docker buildx imagetools inspect ghcr.io/rossetv/paperless-ai:latest`, then run the same command with `cosign verify-attestation --type spdxjson` against `ghcr.io/rossetv/paperless-ai@sha256:<digest>`.

The signatures are ECDSA today, which is not quantum-safe. The aim is to have the signing pipeline in place, ready to move to ML-DSA once Sigstore supports it.

## If something goes wrong

`GET /api/healthz` returns `ok` when search is ready, `unconfigured` until the first-run setup is done, `index-not-ready` while the first index is still being built, and `index-corrupt` if the index file is damaged. The compose file's healthcheck on `search` calls it, so `docker compose ps` shows `healthy` once search is ready, waiting for setup, or building its first index.

The index can always be rebuilt from Paperless. Stop the indexer, delete `index.db` and `index.db.lock` from the `/data` volume, and start it again. Your accounts and settings, kept in `app.db`, are not touched.

## Development

```bash
pip install --require-hashes -r requirements-build.txt
pip install --require-hashes -r requirements.txt
pip install --require-hashes -r requirements-dev.txt
pip install --no-deps --no-build-isolation -e .
pytest -n auto
ruff check src tests scripts && mypy src
python scripts/check_pq_tls.py   # does this Python's TLS offer post-quantum key exchange?

cd web && npm ci
npm run dev        # the web UI, with hot reload
npm test
```

The BuildKit pin in `.github/workflows/ci.yml` and the cosign and syft versions there are bumped by hand; Dependabot does not see them. GitHub pauses the weekly scheduled rebuild after 60 days without repository activity.

Every Python package, in the image and in CI, comes from a lock with every version pinned and every file's hash. Each lock is generated from a source:

| Lock | Source | Holds |
|---|---|---|
| `requirements.txt` | `pyproject.toml` | what the app runs on |
| `requirements-build.txt` | `requirements-build.in` | pip and setuptools |
| `requirements-dev.txt` | `requirements-dev.in` | test, lint and lock tools |

After changing a source, regenerate the locks in this order under Python 3.11, the image's version, and commit them with it; CI fails while they disagree:

```bash
pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements-build.txt requirements-build.in
pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements.txt pyproject.toml
pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements-dev.txt requirements-dev.in
```

Existing pins are kept; add `--upgrade-package <name>` to move one, or `--upgrade` to move them all.
