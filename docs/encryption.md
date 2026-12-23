# Encrypt the stored tokens

![Without a key, a copy of app.db shows your tokens. With a key kept elsewhere, the copy holds only encrypted values.](images/encryption.svg)

Your Paperless token and AI keys live in `app.db`. To encrypt them, make a key:

```bash
openssl rand -base64 32
```

Put it in `.env` as `APP_SECRET_KEY=…` and run `docker compose up -d`. Tokens already saved are encrypted on that start.

Keep a copy of the key, but never beside a backup of `app.db`. To use a Docker secret, set `APP_SECRET_KEY_FILE` to its path in every service instead.

It does not protect against someone who can open a shell in the containers, and admins can still reveal the tokens in Settings.

## If you lose the key

The containers refuse to start, and the tokens cannot be recovered. Put a new key in `.env`, then enter the tokens again:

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
