# Contributing

You need Python 3.11, the image's version, and Node 22.

## Run it

```bash
pip install --require-hashes -r requirements-build.txt
pip install --require-hashes -r requirements.txt
pip install --require-hashes -r requirements-dev.txt
pip install --no-deps --no-build-isolation -e .

cd web && npm ci && npm run build && cd ..
python -m tests.browser.stage populated
```

The last command opens the whole app on an invented archive, with a fake Paperless and a fake AI: no key, no network. It prints the address and the sign-in. More in [the browser stage](tests/browser/README.md).

## Where things are

| Folder | Holds |
|---|---|
| `src/ocr`, `src/classifier`, `src/indexer`, `src/search` | the [four services](docs/install.md#what-runs) |
| `src/store`, `src/appdb` | the search index, and accounts and settings |
| `src/common` | what they share: settings, AI providers, the Paperless client |
| `web` | the web app |

## Before a pull request

```bash
pytest -n auto
ruff check src tests scripts && ruff format --check src tests scripts
mypy src

cd web && npm run typecheck && npm run lint && npm test
```

## Change a dependency

Edit the source, never the lock, then regenerate all three in this order with Python 3.11. CI fails if they disagree.

| Source | Lock |
|---|---|
| `requirements-build.in` | `requirements-build.txt` |
| `pyproject.toml` | `requirements.txt` |
| `requirements-dev.in` | `requirements-dev.txt` |

```bash
pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements-build.txt requirements-build.in
pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements.txt pyproject.toml
pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements-dev.txt requirements-dev.in
```

Add `--upgrade-package <name>` to move one existing pin. Dependabot does not see the BuildKit, cosign and syft versions in `.github/workflows/ci.yml`: bump those by hand.
