# Paperless AI

<picture>
  <source media="(max-width: 600px)" srcset="docs/images/how-it-works-narrow.svg">
  <img src="docs/images/how-it-works.svg" width="830" alt="You tag a blurry scan ai-queue. Paperless AI reads it and files it as Electricity bill March 2026 from Acme Energy. You ask how much the electricity bill was in March, and it answers €120.00 with a link to the bill.">
</picture>

Reads your scans, files them in [Paperless-ngx](https://github.com/paperless-ngx/paperless-ngx), and answers questions about them. It runs beside your Paperless, with OpenAI, Claude, or only your own machine.

![The question "How has the broadband bill changed month by month?" answered in the app, with the prices, a bar chart and numbered links to the two documents it used.](docs/images/ask.webp)

## Start it

You need Docker, a Paperless-ngx, and an OpenAI key. For Claude you need its key as well; to use only your own machine, [set up Ollama](docs/providers.md#ollama) before you start.

```bash
curl -fsSLO https://raw.githubusercontent.com/rossetv/paperless-ai/main/docker-compose.yml
docker compose up -d
docker compose logs search | grep "SETUP TOKEN"
```

Open <http://localhost:8080> and paste the token. The app walks you through the rest: your account, your Paperless, your AI, your tags. If Docker runs on another machine, first run `ssh -L 8080:localhost:8080 you@that-machine` on yours.

Then give a document in Paperless the tag `ai-queue`, and ask about it once it is filed.

To make your documents searchable, the text of all of them goes to OpenAI once, which charges for it. With Ollama it stays on your machine.

## Read on

| I want to | Page |
|---|---|
| connect my Paperless, update, or see what runs | [Install](docs/install.md) |
| choose OpenAI, Claude or Ollama | [AI providers](docs/providers.md) |
| open it from other devices | [HTTPS](docs/tls.md) |
| ask from Claude, or sign in with Cloudflare | [Claude and Cloudflare](docs/cloudflare-access.md) |
| change a setting | [Settings](docs/configuration.md) |
| protect the stored tokens | [Encryption](docs/encryption.md) |
| fix something | [Troubleshooting](docs/troubleshooting.md) |
| change the code | [Contributing](CONTRIBUTING.md) |
| report a vulnerability, or verify the image | [Security](SECURITY.md) |
