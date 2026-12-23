# Troubleshooting

Start with `docker compose ps` and `docker compose logs`.

| You see | Do this |
|---|---|
| The setup token is refused | It changes on every restart. Run `docker compose logs search \| grep "SETUP TOKEN"` and take the last one. |
| Paperless cannot be reached | Check [the address](install.md#connect-paperless). `localhost` never works. |
| An `http://` address is refused | It looks public. Use `https://`, or turn on **Allow unencrypted connections** in **Settings → Paperless**. |
| A document stays on `ai-queue` | Read the log of `ocr`. It waits while a key is missing. |
| A document is tagged `ai-failed` | Read the logs of `ocr` and `classifier`, fix the cause, then remove that tag and add `ai-queue` again. |
| "This Google account isn't set up" | No active user has that email, or two do. Fix it under **Settings → Users**. |
| Cloudflare refuses everyone | The audience tag is wrong, or the container cannot reach your team's Cloudflare address. |
| Claude connects, then gets 401 | The `/mcp` application's tag is missing from `SEARCH_CF_ACCESS_MCP_AUDIENCES`. |
| The search server will not start | The last line of its log names the setting to fix. |

## Is search healthy?

`curl http://localhost:8080/api/healthz` answers with a status:

| Status | Meaning |
|---|---|
| `ok` | Ready. |
| `unconfigured` | Setup is not finished. |
| `index-not-ready` | The first index is still being built. |
| `index-corrupt` | The index is damaged: rebuild it from scratch, below. |

## Rebuild the search index

Open **Settings → Index** and press **Rebuild the index…**. Every document is indexed again: that can take hours, and a paid provider charges for it.

If the index is damaged, delete it and it is built again the same way:

```bash
docker compose stop indexer search
docker compose run --rm --no-deps --entrypoint sh indexer -c 'rm -f /data/index.db*'
docker compose up -d
```

Your documents, accounts and settings are not touched.
