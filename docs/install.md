# Install

Start it with the three commands in the [README](../README.md#start-it), then come here if a step needs more.

## Connect Paperless

![Which address reaches Paperless from the containers: its service name in the same compose file; its name on a shared network for another stack; host.docker.internal or an IP address on the host. localhost never works.](images/address.svg)

The access token is in Paperless, under **My Profile**.

If Paperless is in another stack, join its network: find the name with `docker network ls`, often `paperless_default`, and add this at the end of `docker-compose.yml`:

```yaml
networks:
  default:
    name: paperless_default
    external: true
```

If links to documents should use another address than this one, set **Address for links** in **Settings → Paperless**.

## What runs

![Four services around Paperless-ngx. A document tagged ai-queue is read by ocr, which tags it ai-done; classifier files it; indexer picks it up every five minutes; search answers your question. If a step fails the document is tagged ai-failed.](images/pipeline.svg)

The tag names are the ones setup suggests; use your own if you like. To only read and file documents, remove `indexer`. Keep `search`: it is also where you set everything up.

## Fill it in from a file

Setup can take its answers from a `.env` file next to `docker-compose.yml`. Start from [`.env.example`](../.env.example). Your settings are read from it on the first start only, and you still create your account with the setup token.

## Update

```bash
docker compose pull
docker compose up -d
```

## Back up

Back up `app.db` in the `paperless-ai-data` volume: it holds your accounts, API keys and settings. The search index can always be [rebuilt](troubleshooting.md#rebuild-the-search-index), and your documents stay in Paperless.
