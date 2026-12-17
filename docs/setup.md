# Setup

## Which setup do you need?

**Local (one machine)** — Claude Code, Claude Desktop, or the browser/TUI on the same computer. The static API key is all you need.
→ [Install locally](#installation--local), connect via the [stdio MCP proxy](mcp.md#connect-via-the-stdio-bridge).

**Remote (phone, Claude.ai, shared access)** — a server with a public HTTPS URL, an OIDC provider so remote clients can sign in, and `MCP_OAUTH_ENABLED=true` for Claude.ai's OAuth flow.
→ [Deploy with Docker](#installation--docker), then [OIDC](#oidc-login-for-the-browser-ui-and-mcp) and [MCP OAuth](#oauth-21-for-remote-mcp-clients).

**Prerequisites:** Python ≥ 3.13 + [uv](https://docs.astral.sh/uv/) (local), or Docker + Docker Compose.

## Single process only

relay must run as **one worker**: upload slots live in memory (a `PUT` and its finalise must reach the same process) and the id allocator relies on an in-process lock. More workers silently corrupt uploads and can duplicate post ids. relay refuses to start with `WEB_CONCURRENCY` > 1, and uvicorn/gunicorn `--workers` is unsupported. For more load, put a reverse proxy in front of the one process.

---

## Installation — local

```bash
cp .env.example .env        # set API_KEY at minimum
uv run python -m uvicorn relay.main:app --reload
```

Serves `http://localhost:8000`, interactive API reference in docs/api.md (`/docs` with `RELAY_API_DOCS=true`).

## Installation — Docker

```bash
docker compose up -d
docker compose pull && docker compose up -d     # update
```

Set `RELAY_BASE_URL` to your public URL first. The healthcheck probes `GET /health` (no auth) every 30 s; `docker ps` shows `healthy` when ready. The reference `docker-compose.yml` also runs relay read-only with no capabilities, and sets `init: true` so a real init reaps orphaned child processes (without it they pile up as zombies under uvicorn) — keep it if you write your own compose file.

---

## Configuration reference

Copy `.env.example` to `.env`. Only `API_KEY` is required:

```bash
echo "API_KEY=$(openssl rand -hex 32)" >> .env
```

To see what a running relay was started with, open the Relay panel (the header's status button) → **Configuration**, or `GET /config` (full-access keys). Every setting is listed by group with its value and whether it came from `.env` or is relay's default; secrets show only as set or not set, and `RELAY_API_KEYS` shows its key names. It is read-only: settings change in `.env`, and take effect on restart.

| Variable | Default | Description |
|----------|---------|-------------|
| `API_KEY` | **required** | Bearer token for all endpoints |
| `RELAY_API_KEYS` | `""` | Named keys (`name:key,…`), each attributed separately (commit author, `changes.author`, `updated_by`) — [auth.md](auth.md) |
| `RELAY_API_KEY_SCOPES` | `""` | Restrict a named key: `name:read`, `name:write:tag1+tag2`, `name:full`. No entry = full access — [auth.md](auth.md) |
| `RELAY_VAULT_PATH` | `/data/vault` | The vault; relay's index and state live in `<vault>/.relay/` |
| `RELAY_BASE_URL` | `http://localhost:8000` | Public URL (stdio proxy, OAuth redirects) |
| `RELAY_DOMAINS` | `finance,career,homelab,dev,audio,photography,music,auto,gaming,radio,watches,reading` | The vault's domain tags, one folder each: `tag` (folder = the tag capitalised) or `tag:Folder`. A new post files into the folder of its first domain tag; lint's `missing_domain_tag` checks against this list. Keep it in step with the taxonomy in master document #0. Existing posts stay where they are: after adding a domain, `POST /folders/refile` (or the `refile_posts` tool) moves them — a dry run first |
| `RELAY_FOLDER_FALLBACKS` | `daily-digest:Digests,news-digest:Digests,digest:Digests,news:Digests,meta:Inbox,index:Inbox` | Where a post with no domain tag files, by a series or type tag: `tag:target`, the target a domain tag or a folder name. Anything else goes to `Inbox/`. A fallback into a domain's folder lets any key that may write that tag file posts there, so a tag-scoped key can reach a folder its tags don't name |
| `DEFAULT_TTL_HOURS` | `0` | Global expiry; `0` = off (per-tag rules still apply) |
| `CLEANUP_INTERVAL_MINUTES` | `60` | How often expired posts are swept |
| `RELAY_WATCH_ENABLED` | `true` | Reindex + SSE for edits made outside relay (Obsidian, nvim) |
| `RELAY_HISTORY_ENABLED` | `true` | Commit every write to git so posts can be restored. Needs the `git` binary — check `features.history.effective` in `/status` |
| `RELAY_EMBEDDING_ENABLED` | `false` | Semantic/hybrid search — read [Semantic search](#semantic-search-optional) first |
| `EMBEDDING_MODEL` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | fastembed model id (no `RELAY_` prefix) |
| `EMBEDDING_THREADS` | `1` | onnxruntime threads. Embedding is sequential, so more threads mostly cost memory |
| `EMBEDDING_IDLE_UNLOAD_SECONDS` | `300` | Unload the model after this much idle time; `0` keeps it resident |
| `EMBEDDING_PROVIDER` | `fastembed` | `fastembed` runs the model in-process; `openai` calls an OpenAI-compatible endpoint — see [Remote embedding provider](#remote-embedding-provider) |
| `EMBEDDING_API_BASE` | — | With `openai`: the API base, e.g. `https://api.openai.com/v1` or `http://ollama:11434/v1` |
| `EMBEDDING_API_KEY` | — | With `openai`: sent as `Authorization: Bearer`; leave empty for a provider that needs none |
| `EMBEDDING_DIMENSIONS` | — | With `openai`, required: the model's vector width (`text-embedding-3-small` is 1536, `nomic-embed-text` 768) |
| `EMBEDDING_QUERY_PREFIX` · `EMBEDDING_DOCUMENT_PREFIX` | — | With `openai`: text put before a search / a note's chunk, for models trained with role prefixes (`nomic-embed-text`: `search_query: ` / `search_document: `) |
| `EMBEDDING_BATCH_SIZE` · `EMBEDDING_TIMEOUT_SECONDS` | `64` · `30` | With `openai`: chunks per request, and the per-request timeout |
| `SECURE_COOKIES` | `true` | `Secure` session cookie; `false` for plain HTTP |
| `ATTACHMENT_MAX_MB` | `25` | Upload limit, all transports (413 above it) |
| `ATTACHMENT_UPLOAD_TTL_SECONDS` | `3600` | Presigned upload slot lifetime |
| `ATTACHMENT_FETCH_TIMEOUT_SECONDS` | `20` | Timeout for a server-side `source_url` fetch (per read; the whole fetch gets 3×) |
| `RELAY_FETCH_ALLOW_PRIVATE` | `false` | Let `source_url` reach private, docker and Tailscale addresses (a homelab file server). Off because a fetched body is stored and readable back by any key |
| `RELAY_API_DOCS` | `false` | Serve Swagger UI (`/docs`) and ReDoc (`/redoc`). Off because both load CDN script into relay's origin; `/openapi.json` stays |
| `OIDC_ISSUER` | `""` | OIDC provider URL; with the client credentials below, enables Login with OIDC (blank = paste-a-key login) |
| `OIDC_CLIENT_ID` / `OIDC_CLIENT_SECRET` | `""` | Confidential client credentials |
| `SESSION_SECRET` | `""` | Signs the session cookie (falls back to `API_KEY`, with a startup warning when OIDC is on). `openssl rand -hex 32` |
| `SESSION_MAX_AGE_HOURS` | `720` | Session lifetime (30 days) |
| `OIDC_ALLOWED_SUBS` | `""` | `sub` allowlist — immutable ids, preferred over email |
| `OIDC_ALLOWED_EMAILS` | `""` | Verified-email allowlist. Both empty = every OIDC login is refused |
| `MCP_OAUTH_ENABLED` | `false` | OAuth 2.1 + Dynamic Client Registration on `/mcp`; `API_KEY` keeps working |
| `MCP_REQUIRED_SCOPES` | `relay` | Scope required on `/mcp` |
| `MCP_ALLOWED_REDIRECT_HOSTS` | `claude.ai,claude.com,chatgpt.com,*.mistral.ai` | OAuth client redirect hosts, https only; blank = any. `*.x` matches subdomains, not the apex — list both if needed |
| `MCP_OAUTH_ALLOW_DCR` | `false` | Dynamic Client Registration (`POST /register`). Off: clients must use a client ID metadata document (Claude.ai does). Unauthenticated and stored forever when on — rate-limit `/register` at the proxy |
| `RELAY_PALETTE` | `default` | TUI palette — names in [tui.md](tui.md) |
| `RELAY_TRANSPARENT` | `0` | TUI: let the terminal background show through |

**Docker-only** (read by `docker-compose.yml`, not relay):

| Variable | Default | Description |
|----------|---------|-------------|
| `RELAY_VAULT_DIR` | `./vault` | Host path mounted at `/data/vault` — use an absolute path in production |
| `RELAY_UID` / `RELAY_GID` | `1000` | Run as your host user so vault files stay yours (Syncthing, Obsidian, backups) |

---

## Semantic search (optional)

`RELAY_EMBEDDING_ENABLED=true` adds chunk-level embeddings (sqlite-vec + fastembed) and `mode=semantic|hybrid` beside the default `keyword` on `GET /posts`, MCP `list_posts` and the browser search bar.

- **Model download.** On first use the model downloads into `<vault>/.relay/models` (plus `.relay/hf-home`), on the vault's volume so it survives restarts.
- **Startup stays fast.** Existing posts are embedded by a background task after the server is up. Follow it in `/status` → `embeddings.backfill` or the logs (`Embedding backfill starting` · `N/M posts checked` every 15 s · `complete`). The cache is content-addressed, so an interrupted backfill resumes.
- **Memory.** The loaded model costs ~550 MB. It loads only when something actually needs embedding — a semantic/hybrid search, or a write with new or changed text. Unchanged writes and digest-type posts (`digest`, `news`, `briefing`, …) never load it. After `EMBEDDING_IDLE_UNLOAD_SECONDS` idle it unloads and the memory returns to the OS; the next embed pays a few seconds' reload. `/status` → `embeddings.backend_loaded` says whether it's resident now.
- **Transparent huge pages.** relay opts its own process out of THP at startup (visible as `THP_enabled: 0` in `/proc/<pid>/status`). On a host with THP set to `always`, huge pages made the idle floor creep up by hundreds of MB over days: the kernel rebuilt freed model memory into huge pages still charged to relay. Nothing to configure; other processes on the host are unaffected.
- **Verify** with `/status` → `features.search.embeddings` (usable, not just configured) or the Semantic search row on the Relay panel's Overview tab (details under Configuration). `/status` → `embeddings` has the model, dimension, size and coverage.
- **Changing `EMBEDDING_MODEL`** re-embeds the vault automatically. A different dimension rebuilds the vector schema at the next startup; either way the cache is keyed on the model id, so the backfill redoes every post.
- **Changing provider** (or the remote model, endpoint or a prefix) re-embeds the same way: the cache key names them.
- **At runtime:** `PATCH /embeddings` `{"enabled": bool}` toggles the feature until restart (disabling frees the model at once); `POST /embeddings/backfill` re-runs the catch-up (`?force=true` wipes the cache first). Enabling resumes against the model the on-disk schema was built for — a dimension change still needs a restart.


### Remote embedding provider

`EMBEDDING_PROVIDER=openai` sends embedding requests to any server that speaks OpenAI's `POST /embeddings`: OpenAI itself, a company gateway such as LiteLLM, or a self-hosted vLLM, Ollama or text-embeddings-inference. Nothing is loaded into relay, so the memory notes above don't apply.

```dotenv
RELAY_EMBEDDING_ENABLED=true
EMBEDDING_PROVIDER=openai
EMBEDDING_API_BASE=https://api.openai.com/v1
EMBEDDING_API_KEY=sk-...
EMBEDDING_MODEL=text-embedding-3-small
EMBEDDING_DIMENSIONS=1536
```

- **Note text leaves the machine.** Every chunk of every non-digest post, and every semantic or hybrid search, is sent to `EMBEDDING_API_BASE`. Choose a provider your data may go to. `/status` → `embeddings.endpoint` shows where (without credentials).
- **`EMBEDDING_DIMENSIONS` must match the model.** It sizes the vector table, and a response of another width is refused rather than stored. A missing base, model or dimension turns semantic search off at startup with a warning naming the setting; keyword search is unaffected.
- **Failures don't block anything.** A write whose embedding fails is saved anyway and caught up by the next backfill (`POST /embeddings/backfill`, or the next restart). A semantic or hybrid search answers keyword-ranked with `search_timing.degraded=true`. Busy answers (429, 5xx) and dropped connections are retried for writes, honouring `Retry-After`; a search tries once. After a failure, calls fail at once for 60 s, so an outage costs one timeout rather than one per request.
- **Anthropic has no embedding model of its own**; its docs point to Voyage AI, whose API has this shape: `EMBEDDING_API_BASE=https://ai.mongodb.com/v1`, a model API key from MongoDB Atlas, `EMBEDDING_MODEL=voyage-4`, `EMBEDDING_DIMENSIONS=1024`. Voyage asks for an `input_type`, which only prepends a fixed phrase, so set the prefixes to the same phrases: `EMBEDDING_QUERY_PREFIX=Represent the query for retrieving supporting documents: ` and `EMBEDDING_DOCUMENT_PREFIX=Represent the document for retrieval: `.
- **A query string on the base is kept** (`…/v1?api-version=…`) and credentials in the URL are sent as Basic auth; neither is shown in `/status`.

---

## OIDC login for the browser UI and MCP

Required for remote use; any standard OIDC provider works. For self-hosting, [PocketID](https://github.com/pocket-id/pocket-id) is a small single-container provider (keep it ≥ 2.19.3: earlier releases have an account takeover, GHSA-vrfp-679c-xc3x); Authentik, Keycloak or Authelia work too.

1. **Register a confidential client** with redirect URI `<RELAY_BASE_URL>/auth/callback`.
2. **Add to `.env`:**
   ```bash
   OIDC_ISSUER=https://your-idp.example.com
   OIDC_CLIENT_ID=relay
   OIDC_CLIENT_SECRET=<secret>
   ```
3. **Restrict who can sign in** — `OIDC_ALLOWED_SUBS=abc123,def456` (preferred: immutable) or `OIDC_ALLOWED_EMAILS=alice@example.com`. Leaving both empty refuses every login (relay warns at startup).
4. **Restart.** The login card now offers "Login with OIDC".

---

## OAuth 2.1 for remote MCP clients

Lets Claude.ai and other remote clients sign in with OAuth instead of a pasted key. Needs OIDC first. Clients identify themselves with a client ID metadata document (a URL they host; Claude.ai does this). Dynamic Client Registration (`POST /register`) is **off** unless `MCP_OAUTH_ALLOW_DCR=true`: it is unauthenticated and every registration is stored forever, so turn it on only for a client that can't connect without it.

1. Add `<RELAY_BASE_URL>/mcp/oauth/callback` to your IdP's redirect URIs.
2. Set `MCP_OAUTH_ENABLED=true`.
3. Set `OIDC_ALLOWED_SUBS` — with an empty allowlist no OAuth login succeeds. It is re-checked on every token refresh, so removing a sub ends that session within the access token's lifetime.
4. Add other clients to `MCP_ALLOWED_REDIRECT_HOSTS` if needed (e.g. `www.perplexity.ai`). A client that can only register itself (its connector fails with no `registration_endpoint`) also needs `MCP_OAUTH_ALLOW_DCR=true`.
5. Restart, then in the client's connector dialog give only a name and `<RELAY_BASE_URL>/mcp`.

**Every connection shows a consent screen first** — the client's self-reported name and redirect target, Approve/Deny — so a client can't silently ride an existing IdP session. There is no "remember this app": each attempt asks again.

> Tokens are opaque, hashed at rest, audience-bound to `/mcp`, and single-use for auth codes and refresh tokens. A replayed, already-rotated refresh token is rejected but does not revoke tokens issued after it — an accepted trade-off (relay #313). Lifetimes follow what your IdP issues (fastmcp's `OIDCProxy` owns them); `mcp_server.py` documents the overrides if you ever need to decouple.

**Rate-limit `/register` and `/authorize` at your reverse proxy.** OAuth requires them to be unauthenticated and relay has no limiter of its own. `/register` only exists with `MCP_OAUTH_ALLOW_DCR=true`, but then client registrations never expire: on the reference deployment ~280 registrations/s were accepted at ~5.6 KB each — a disk-fill risk for the volume holding your notes and `history.git`. Clients register about once, so a tight limit is invisible in normal use. The proxy is also the only layer that sees the real client IP. nginx:

```nginx
limit_req_zone $binary_remote_addr zone=relay_oauth:10m rate=10r/m;

location ~ ^/(register|authorize)$ {
    limit_req zone=relay_oauth burst=20 nodelay;
    proxy_pass http://relay;
}
```

> **nginx-proxy-manager:** don't paste that as one block into a host's *Advanced* field — `limit_req_zone` is only valid in `http {}`, and NPM silently drops the whole block (the host then stopped serving TLS at all). Split it: put the `limit_req_zone` line alone in `/data/nginx/custom/http_top.conf` (included once in `http {}`; reload nginx), and only the `location` block in the host's Advanced field.
