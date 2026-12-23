# Security

## Report a vulnerability

Use GitHub's [private reporting](https://github.com/rossetv/paperless-ai/security/advisories/new), never a public issue or pull request. Say what the issue is, how to reproduce it, and which image you ran (its `sha-` tag).

We aim to answer within five working days and to agree a date for the fix with you. Please keep it private until the fix is out.

Only the latest image is supported. Fixes land on `main`, which publishes `ghcr.io/rossetv/paperless-ai:latest`.

## What counts

In scope: sign-in, sessions, API keys, stored tokens, input handling, document parsing, and the connections to Paperless, OpenAI, Anthropic, Ollama and Cloudflare Access.

Not a vulnerability, because it works this way by design:

- The app speaks plain HTTP, on `127.0.0.1` only, until you [add HTTPS](docs/tls.md).
- Tokens in `app.db` are in the clear until you [set a key](docs/encryption.md), and tokens in `.env` always are.

## Verify the image

Every image is built from `main` by CI and signed. With [cosign](https://docs.sigstore.dev/cosign/system_config/installation/) 3 or later:

```bash
cosign verify ghcr.io/rossetv/paperless-ai:latest \
  --certificate-identity-regexp '^https://github\.com/rossetv/paperless-ai/\.github/workflows/ci\.yml@refs/heads/main$' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Each architecture's image also has a signed list of its parts (SBOM). Find its digest with `docker buildx imagetools inspect ghcr.io/rossetv/paperless-ai:latest`, then run the same command as `cosign verify-attestation --type spdxjson` on `ghcr.io/rossetv/paperless-ai@sha256:<digest>`.

Images are rebuilt every Monday for Debian's security fixes, so a tag can move to a new digest with the same code.
