# HTTPS

The app speaks plain HTTP, and only to the machine it runs on. To open it from other devices, add HTTPS first; otherwise passwords, keys and answers cross your network in the clear.

![Either a reverse proxy holds the certificate and passes plain HTTP to the search container over a private network, or the search server holds the certificate and serves HTTPS itself.](images/https.svg)

## With a proxy

Put the proxy on the same Docker network as `search`, and remove the `ports:` of `search` so nothing else can reach it. If the proxy runs on the host, keep `ports:` as it is and use `127.0.0.1:8080` below.

<details>
<summary><b>Caddy</b>, which gets the certificate by itself</summary>

```caddyfile
search.example.com {
	reverse_proxy search:8080
}
```

</details>

<details>
<summary><b>nginx</b></summary>

```nginx
server {
    listen 443 ssl;
    server_name search.example.com;

    ssl_certificate     /etc/nginx/certs/fullchain.pem;
    ssl_certificate_key /etc/nginx/certs/privkey.pem;
    ssl_protocols       TLSv1.3;
    # Post-quantum first. Needs nginx built with OpenSSL 3.5 (nginx -V).
    ssl_ecdh_curve      X25519MLKEM768:X25519:prime256v1;

    location / {
        proxy_pass http://search:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # Answers stream as they are written.
        proxy_buffering off;
        proxy_read_timeout 300s;
    }
}
```

</details>

<details>
<summary><b>Traefik</b>, as labels on the <code>search</code> service</summary>

```yaml
    labels:
      traefik.enable: "true"
      traefik.http.routers.paperless-search.rule: Host(`search.example.com`)
      traefik.http.routers.paperless-search.entrypoints: websecure
      traefik.http.routers.paperless-search.tls.certresolver: letsencrypt
      traefik.http.services.paperless-search.loadbalancer.server.port: "8080"
```

`websecure` and `letsencrypt` are the names in your own Traefik configuration.

</details>

### Which proxies it trusts

The app takes the visitor's address, and whether they came over HTTPS, from your proxy. It trusts proxies on private addresses. If yours is elsewhere, or other machines on your network can reach port 8080, set `SEARCH_FORWARDED_ALLOW_IPS` to the proxy's own address, and list every hop, a CDN included. `*` trusts everyone, so anyone could fake their address.

It is not on the Settings page: add it under `environment:` and run `docker compose up -d`. If it was already there on the first start, it was saved then: change it as an admin with `PUT /api/settings`, and restart `search`.

## On its own

Change `search` in `docker-compose.yml`, with your certificate in `./certs`:

```yaml
    ports:
      - "443:8080"
    volumes:
      - paperless-ai-data:/data
      - ./certs:/certs:ro
```

and add to the shared `environment:`

```yaml
    SEARCH_TLS_CERT_FILE: /certs/fullchain.pem
    SEARCH_TLS_KEY_FILE: /certs/privkey.pem
    SEARCH_FORWARDED_ALLOW_IPS: ""
```

The key must not have a password, and the container's user must be able to read it: `docker compose run --rm search id` shows its number, for `chown`. After renewing the certificate, run `docker compose restart search`.

The healthcheck in `docker-compose.yml` still calls `http://`, so replace its script:

```python
import ssl, urllib.error, urllib.request
try:
    urllib.request.urlopen('https://127.0.0.1:8080/api/healthz', timeout=5, context=ssl._create_unverified_context())
except urllib.error.HTTPError as e:
    raise SystemExit(0 if e.code == 503 and b'index-not-ready' in e.read() else 1)
```

## Check it

Sign in, then look at the cookie in your browser's developer tools. If it is not marked **Secure**, the proxy is not sending `X-Forwarded-Proto`, or is not trusted.

<details>
<summary>Check post-quantum key exchange</summary>

It keeps traffic recorded today safe from future quantum computers. Caddy 2.10, Traefik built with Go 1.24, and the app on its own have it by default. With OpenSSL 3.5 on your machine, this connects only if it works:

```bash
openssl s_client -connect search.example.com:443 -servername search.example.com -groups X25519MLKEM768 </dev/null
```

</details>
