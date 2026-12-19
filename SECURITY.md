# Security Policy

## Reporting a vulnerability

Do **not** report security problems in a public pull request or issue. Report
them privately through GitHub's [private vulnerability reporting](https://github.com/rossetv/paperless-ai/security/advisories/new).
Include what the issue is and its impact, steps to reproduce with any relevant
configuration, and the commit or image tag (`sha-<commit>`) you ran.

We aim to acknowledge reports within five working days and to agree a fix and
disclosure timeline with you. Please give us time to ship a fix before talking
about it publicly.

## Supported versions

There are no versioned releases. Fixes land on `main`, and CI publishes each
build as `ghcr.io/rossetv/paperless-ai:latest`. Only the latest image is
supported.

## Scope

In scope: authentication, sessions, API keys and encryption of stored secrets;
request handling and input validation; document parsing, OCR and classifier
workflows; filesystem and database handling in the app; and outbound
integrations (Paperless-ngx, OpenAI, Anthropic, Ollama, IMAP).

Out of scope: self-inflicted misconfiguration (a weak `APP_SECRET_KEY`, an
exposed API port without TLS, an API key pasted into a public configuration),
and third-party services we integrate with.

## Known limitations

By design, not findings:

- The search server speaks plain HTTP on port 8080 and binds to `127.0.0.1` by
  default. Exposing it beyond localhost without a TLS-terminating proxy is
  documented in [docs/tls.md](docs/tls.md).
- Secrets left in `.env` or `docker-compose.yml` are visible there; use
  `APP_SECRET_KEY` with a separate key file to encrypt stored secrets in
  `app.db`.
