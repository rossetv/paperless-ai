# HTTPS for the search server

The search server listens for plain HTTP on port 8080. That is fine on `localhost`, but across any network, your Wi-Fi included, everything it sends and receives can be read and altered on the way: passwords at sign-in, session cookies, API keys sent as `Authorization: Bearer sk-pls-…`, and every question, answer and document excerpt. Before you open the web UI or connect an AI assistant from another machine, put HTTPS in front of it.

There are two ways:

- **A reverse proxy** (recommended): nginx, Caddy or Traefik terminates HTTPS and forwards plain HTTP to the search container over the Docker network. Recipes are below.
- **Native TLS**: give the search server a certificate and it serves HTTPS itself. Simpler, but with fewer knobs. See [Native TLS](#native-tls).

## Post-quantum key exchange

The recipes below use TLS 1.3 and prefer the hybrid key exchange `X25519MLKEM768`, which combines the classical X25519 with ML-KEM-768 (NIST FIPS 203). Traffic recorded today could be decrypted later by a quantum computer able to break X25519 alone ("harvest now, decrypt later"); the hybrid stays secure as long as either half holds. Clients that do not support it fall back to classical X25519.

The hybrid protects the key exchange, which is what keeps recorded traffic confidential. Certificates are still signed with classical algorithms.

| | `X25519MLKEM768` needs | Check with |
|:---|:---|:---|
| nginx | Built with OpenSSL 3.5 or later. | `nginx -V` |
| Caddy | 2.10 or later (built with Go 1.24 or later). On by default. | `caddy build-info` |
| Traefik | A release built with Go 1.24 or later. On by default. | `traefik version` |
| Native TLS | Nothing: the image's OpenSSL (3.5, from Debian 13) enables it by default. | See [Native TLS](#native-tls). |

## Keep the plain port private

Behind a proxy, only the proxy should reach port 8080:

- Remove the `ports:` entry from the `search` service, and put the proxy on the same Docker network so it can reach `search:8080`. If the proxy runs on the host instead, keep the port on loopback only, as `docker-compose.yml` does: `"127.0.0.1:8080:8080"`.
- `SEARCH_FORWARDED_ALLOW_IPS` lists the peers trusted to set `X-Forwarded-For` and `X-Forwarded-Proto`. The server needs these from the proxy: `X-Forwarded-Proto: https` is what marks the session cookie `Secure`, and `X-Forwarded-For` is the client address recorded against sessions and used to throttle sign-in attempts. The default trusts loopback and the private address ranges, which covers a proxy on the same host or Docker network. If machines on your own network can also reach port 8080, set it to the proxy's address.

Like most settings, `SEARCH_FORWARDED_ALLOW_IPS`, if you add it under `environment:` in `docker-compose.yml`, only seeds the first start, and it is not on the web UI's **Settings** page. Set it before the first start, or later as an admin with `PUT /api/settings`. It is read when the search server starts, so restart the server after changing it.

All three proxies below send both headers.

## nginx

Needs nginx built with OpenSSL 3.5 or later; `nginx -V` prints the OpenSSL version it was built with. With an older OpenSSL, nginx refuses to start on the `ssl_ecdh_curve` line rather than silently going without the hybrid.

```nginx
server {
    listen 443 ssl;
    server_name search.example.com;

    ssl_certificate     /etc/nginx/certs/fullchain.pem;
    ssl_certificate_key /etc/nginx/certs/privkey.pem;

    # The post-quantum hybrid exists only in TLS 1.3.
    ssl_protocols TLSv1.3;
    # Hybrid first, then classical fallbacks for older clients.
    ssl_ecdh_curve X25519MLKEM768:X25519:prime256v1;

    location / {
        proxy_pass http://search:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # Search answers stream as they are written; do not hold them back.
        proxy_buffering off;
        proxy_read_timeout 300s;
    }
}

server {
    listen 80;
    server_name search.example.com;
    return 301 https://$host$request_uri;
}
```

The redirect helps browsers. It does not protect an API key: a client configured with an `http://` address has already sent the key in the clear before it sees the redirect, so always give clients the `https://` address.

## Caddy

Caddy 2.10 or later negotiates `X25519MLKEM768` by default, and obtains and renews the certificate itself.

```caddyfile
search.example.com {
	tls {
		protocols tls1.3
		curves x25519mlkem768 x25519 secp256r1
	}
	reverse_proxy search:8080
}
```

The `tls` block only makes the choice explicit; Caddy's defaults already include the hybrid, and its documentation recommends leaving `curves` alone. If you keep the `curves` line, keep `x25519mlkem768` in it: the list replaces the default rather than adding to it. `reverse_proxy` sets `X-Forwarded-For` and `X-Forwarded-Proto`, and passes streamed answers on as they arrive.

## Traefik

Traefik built with Go 1.24 or later negotiates `X25519MLKEM768` by default; `traefik version` prints the Go version. To require TLS 1.3, add TLS options in a dynamic configuration file:

```yaml
tls:
  options:
    default:
      minVersion: VersionTLS13
      curvePreferences:
        - X25519MLKEM768
        - X25519
        - CurveP256
```

The `default` options apply to every router that names none. `curvePreferences` replaces Go's default list, so keep `X25519MLKEM768` in it; Go applies its own preference order whatever order you list. If your Traefik does not accept the name, leave `curvePreferences` out and the default list, which already includes the hybrid, applies.

Then route to the search container with labels:

```yaml
  search:
    <<: *paperless-ai
    command: paperless-search-server
    labels:
      traefik.enable: "true"
      traefik.http.routers.paperless-search.rule: Host(`search.example.com`)
      traefik.http.routers.paperless-search.entrypoints: websecure
      traefik.http.routers.paperless-search.tls: "true"
      traefik.http.routers.paperless-search.tls.certresolver: letsencrypt
      traefik.http.services.paperless-search.loadbalancer.server.port: "8080"
```

`websecure` and `letsencrypt` stand for the entry point and certificate resolver names in your Traefik static configuration.

## Native TLS

Set both `SEARCH_TLS_CERT_FILE` and `SEARCH_TLS_KEY_FILE` and the search server serves HTTPS itself on its usual port. They are environment-only: the files are read once at start, so they are never stored with the other settings.

- `SEARCH_TLS_CERT_FILE` is a PEM certificate, with any intermediate certificates after it (a `fullchain.pem`).
- `SEARCH_TLS_KEY_FILE` is its unencrypted PEM private key.

The server refuses to start, with a message naming the variable, if only one is set, if either file cannot be read, if the key does not match the certificate, or if the key is encrypted.

Mount the files read-only into the search container:

```yaml
  search:
    <<: *paperless-ai
    command: paperless-search-server
    ports:
      - "443:8080"
    volumes:
      - paperless-ai-data:/data
      - ./certs:/certs:ro
```

and add the two variables to the shared `environment:` block (a service's own `environment:` would replace the shared one, not add to it):

```yaml
    SEARCH_TLS_CERT_FILE: /certs/fullchain.pem
    SEARCH_TLS_KEY_FILE: /certs/privkey.pem
```

The other services ignore them. The server runs as an unprivileged user, so both files must be readable by it: `docker compose run --rm search id` prints its uid, and `chown <uid> certs/privkey.pem && chmod 600 certs/privkey.pem` makes the key readable by that user alone.

Native TLS accepts TLS 1.2 and 1.3. With a TLS 1.3 client that offers it, the image's OpenSSL negotiates `X25519MLKEM768` without any configuration; older clients get a classical exchange. To confirm the version in your image:

```bash
docker compose exec search python -c "import ssl; print(ssl.OPENSSL_VERSION)"
```

It should print OpenSSL 3.5 or later. There are no options to require TLS 1.3 or to choose the key exchange; use a reverse proxy if you need them.

Some things to know:

- With no proxy in front, nothing should be trusted to set `X-Forwarded-*`. Set `SEARCH_FORWARDED_ALLOW_IPS` to an empty value (see [Keep the plain port private](#keep-the-plain-port-private) for how), so a client cannot claim another address. The session cookie stays `Secure`, because the connection itself is HTTPS.
- The certificate is loaded only at start. After renewing it, run `docker compose restart search`.
- Anything that calls the port directly must now use `https://`. That includes the `healthcheck:` in `docker-compose.yml`, which reports `unhealthy` until its test is changed to the script below. It keeps the compose file's rule, that a 503 `index-not-ready` while the first index builds is healthy, and the certificate cannot match a loopback address, so it skips the check on a call that never leaves the container.

  ```yaml
  test:
    - CMD
    - python
    - -c
    - |
      import ssl, urllib.error, urllib.request
      try:
          urllib.request.urlopen('https://127.0.0.1:8080/api/healthz', timeout=5, context=ssl._create_unverified_context())
      except urllib.error.HTTPError as e:
          raise SystemExit(0 if e.code == 503 and b'index-not-ready' in e.read() else 1)
  ```

## Check it works

With OpenSSL 3.5 or later on your own machine:

```bash
# Completes only if the server negotiates the post-quantum hybrid.
openssl s_client -connect search.example.com:443 -servername search.example.com -groups X25519MLKEM768 </dev/null

# The classical fallback, for older clients.
openssl s_client -connect search.example.com:443 -servername search.example.com -groups X25519 </dev/null
```

`-groups` restricts the client to the groups named, so a server without the hybrid ends the first handshake with an alert instead of quietly falling back.

In a Chromium-based browser, open the web UI, then **DevTools → Security**: the connection's key exchange should read `X25519MLKEM768`. After signing in, **DevTools → Application → Cookies** should show the session cookie with **Secure** ticked. If it is not, the proxy is not sending `X-Forwarded-Proto`, or `SEARCH_FORWARDED_ALLOW_IPS` does not include the proxy.

Then point AI assistants at `https://search.example.com/mcp`.
