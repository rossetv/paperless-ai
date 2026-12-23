# Claude and Cloudflare

Put [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/policies/access/) in front, and you sign in once with Cloudflare, in the browser and from Claude on your phone or Mac.

![You, or Claude, go through Cloudflare Access, which signs you in and adds a signed token. Your proxy passes it on. Paperless AI checks it and finds the one user with that email: you are in. If no user has it, you are refused.](images/access.svg)

## Set up sign-in

1. Finish setup first, and give every user the email they sign in with. Turn Cloudflare on before there is a user, and nobody can get in.
2. In Cloudflare Zero Trust, create a self-hosted Access application for `search.example.com`. Allow only your people, set its cookie to SameSite=Lax and HttpOnly, and copy its audience (AUD) tag.
3. Under `environment:` in `docker-compose.yml`, add:

   ```yaml
       SEARCH_CF_ACCESS_TEAM_DOMAIN: example.cloudflareaccess.com
       SEARCH_CF_ACCESS_AUDIENCES: <the application's AUD tag>
   ```

4. Have your proxy pass the `Cf-Access-Jwt-Assertion` header on, and let the search container reach `https://example.cloudflareaccess.com`, where it fetches the signing keys.
5. Run `docker compose up -d`.

The password page is now gone, and signing out signs you out of Cloudflare.

## Add Claude

1. Create a second Access application for `search.example.com/mcp`, with **Managed OAuth** on.
2. Add its tag as `SEARCH_CF_ACCESS_MCP_AUDIENCES`, and run `docker compose up -d`.
3. In Claude, open **Settings → Connectors → Add custom connector**, enter `https://search.example.com/mcp` with no slash at the end, and sign in.

Claude can search and read your documents, and change nothing. It writes the answers itself, so its questions cost you next to nothing here.

## Another assistant, without Cloudflare

Any [MCP](https://modelcontextprotocol.io) client can use `https://search.example.com/mcp` with a key. Turn on **Allow API keys on /mcp** in Settings, create a key with the MCP scope under **Settings → API keys**, and send it as `Authorization: Bearer sk-pls-…`. Only over [HTTPS](tls.md).
