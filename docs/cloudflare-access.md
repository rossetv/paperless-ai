# Cloudflare Access sign-in and the Claude connector

With [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/policies/access/) in front of paperless-ai, you sign in once with Cloudflare, paperless-ai signs you in as the user with the same email, and Claude on iPhone and Mac can reach `/mcp`.

```
browser or Claude -> Cloudflare Access -> your proxy -> paperless-ai
                     (signs you in,       (passes        (checks the token,
                      adds a signed        Cf-Access-    finds your user by
                      token)               Jwt-Assertion) email)
```

## Set up

1. In Cloudflare Zero Trust, create a self-hosted Access application for `search.example.com`. Allow only your identity. Set its cookie to SameSite=Lax and HttpOnly. Copy its **Application Audience (AUD) tag**.
2. Optional, for Claude: create a second application for `search.example.com/mcp`, turn on **Managed OAuth**, allow only your identity, and copy its audience tag.
3. Set these in the search container's environment:

   ```
   SEARCH_CF_ACCESS_TEAM_DOMAIN=example.cloudflareaccess.com
   SEARCH_CF_ACCESS_AUDIENCES=<site application tag>
   SEARCH_CF_ACCESS_MCP_AUDIENCES=<mcp application tag>
   ```

   The last one is only for the second application. Set the first two together, or the server will not start; `SEARCH_CF_ACCESS_MCP_AUDIENCES` alone also stops it. None can be changed in Settings. See [configuration.md](configuration.md#search-server).
4. Make sure each person's paperless-ai user is active and has the email they sign in with. Emails must be unique, and under SSO users cannot change their own.
5. In Claude: **Settings → Connectors → Add custom connector**, enter `https://search.example.com/mcp` (no trailing slash) and sign in. The connector then appears in Claude on iPhone and Mac.

The first user of a new install must be created with SSO off. paperless-ai never creates users from a sign-in.

## What it does

- Every request is checked: the `Cf-Access-Jwt-Assertion` header must be signed by your team's keys, from your team, for one of the audiences, unexpired and carry an email. The email must match exactly one active user, ignoring case.
- There is no password login page. Health checks and static files stay open. Logout goes to Cloudflare Access's logout.
- `/mcp` offers `semantic_search`, `keyword_search`, `fetch_documents` and `list_filters`, all read-only.
- To also allow API keys at `/mcp`, turn on `SEARCH_MCP_API_KEYS_ENABLED` in Settings.

## The proxy

It must pass the `Cf-Access-Jwt-Assertion` header to paperless-ai, and should not pass the `CF_Authorization` cookie. The search container must reach `https://example.cloudflareaccess.com/cdn-cgi/access/certs`, through its outbound proxy if it uses one.

## Troubleshooting

| You see | Cause |
|:---|:---|
| "not set up for this Google sign-in" | The email does not match exactly one active user. Check the spelling, that the user is active, and that no other user has it. |
| Everyone is refused | The container cannot reach the certs address above, or the audience tag is wrong. |
| The server will not start | Only one of the team domain and audiences is set, or MCP audiences are set alone. |
| Claude connects but `/mcp` returns 401 | The tag of the `/mcp` application is missing from `SEARCH_CF_ACCESS_MCP_AUDIENCES` (or `SEARCH_CF_ACCESS_AUDIENCES`). |
