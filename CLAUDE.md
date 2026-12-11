# relay — Claude Code guide

Personal knowledge base: a plain-Markdown, **Obsidian-compatible vault** with an AI-integration layer. Agents publish/query/subscribe over MCP, REST and SSE; humans edit the *same* files in Obsidian/nvim or the browser/TUI. User-facing docs are indexed in README.md's Docs section.

## Storage model

- **One `.md` file per post** under `RELAY_VAULT_PATH`. The title *is* the filename; front-matter holds `id`, `tags`, `source`, `created_at`, `updated_at`, `expires_at`, `updated_by` (no `title`). Files are canonical.
- **Any other front-matter key round-trips verbatim** (Obsidian Properties, custom fields) and is exposed read-only as `properties`; relay's seven keys win on a name collision.
- **`id` is authoritative, survives renames, and is never reused**: `<vault>/.relay/last_id` is a high-water mark, so a deleted id can't be handed out again and silently repoint `#id` links. When it is missing, `rebuild_index` recovers it from history's `post <id> …` commits (`history.highest_post_id`).
- **The SQLite index (`<vault>/.relay/index.db`) is disposable** — rebuilt from the files at startup. `database.connect()` is the only way to open it (Row factory, `busy_timeout`, sqlite-vec).
- **History (`<vault>/.relay/history.git`) and `<vault>/.relay/mcp_oauth/` are durable** — never wipe them. History is a detached git-dir with the vault as work-tree (no `.git` in the vault root, so Syncthing can't corrupt it).
- **Dot-directories are never vault content** (`vault.is_hidden_path`): `.relay`, `.obsidian`, `.trash` (Obsidian's trash keeps ids — indexing it resurrected deletes), `.stversions`.
- **Folders** (`folders.py`): a post is filed once, by its first domain tag, into a first-level folder (`Homelab/`, `Finance/`, … `Digests/`, `Inbox/`). The domains and the series/type fallbacks are configuration (`RELAY_DOMAINS`, `RELAY_FOLDER_FALLBACKS`, parsed once per value by `folders.taxonomy()`; malformed entries skipped with a warning) — read them through `folders.domains()`/`taxonomy()`, never a list of your own (lint's `missing_domain_tag` does). Real folders are human-owned and never auto-moved; the one exception is a tag-less `Inbox` note moving to a domain folder when it gains its first domain tag.
- **Tags** are stored with sentinel commas (`,news,ai,`) and matched with `LIKE '%,tag,%'` — **always through `database.escape_like`** (`tag_folder_filters`, `cleanup._TAG_LIKE`): `_` is a legal tag character and a LIKE wildcard, and an unescaped TTL match once expired `my-notes` posts for a TTL on `my_notes`. One normal form: `models.clean_tag`.

## Running

```bash
cp .env.example .env
uv run uvicorn relay.main:app --reload       # http://localhost:8000, API docs at /docs
docker compose up -d                         # or Docker; update: docker compose pull && docker compose up -d
uv run pytest -q                             # tests (tests/ui = browser smokes; skip without Chromium)
uv run ruff check .                          # lint: E,F,I,UP,B,C4,SIM, line length 120
uvx mypy relay --ignore-missing-imports      # types
uv run playwright install chromium           # once, for the browser smokes
RELAY_EVAL_URL=... RELAY_EVAL_KEY=... uv run pytest -m eval -s   # search-quality baseline, skipped otherwise
```

CI (`tests.yml`) runs ruff, pip-audit and the full suite including the browser smokes; `docker.yml` publishes the image on pushes to `main` and version tags.

**Rules that each caused a production outage:**

- **Dependencies: `uv add`, never hand-edit `pyproject.toml`, always commit `uv.lock`.** The Dockerfile installs with `uv sync --frozen`, which trusts the lockfile literally; a dependency added without `uv lock` crashed every image on boot (v1.1.0). `uv run` self-heals a stale lock locally, so a lockfile diff is not noise — commit it. Dependabot uses the `uv` ecosystem (lockfile-aware since 2026-12; the old `pip` one left `uv.lock` stale): still check that a Dependabot PR's diff includes `uv.lock`, and CI runs on `.python-version` only, so a Python base-image bump needs a real `docker build` (3.15 once failed on onnxruntime wheels). `scripts/audit_deps.py` is the advisory gate — `audit.yml` fails weekly on anything not accepted there with a reason.
- **A new index column's `CREATE INDEX` runs after its `ALTER TABLE`**, never inside `_SCHEMA`: `CREATE TABLE IF NOT EXISTS` is a no-op on an existing table, so the index statement hit a column that didn't exist yet and crashed every upgraded deployment (v1.13.0). Add the column in the post-`_SCHEMA` migration block, its index after that, and a `tests/test_database.py` case that starts from the previous schema — the test fixtures always start from an empty index and cannot see this.

**Tests always run against a throwaway vault.** `tests/conftest.py`'s autouse `isolated_vault` repoints `settings.vault_path` under `tmp_path`; never point it elsewhere — `.env` names a live Obsidian vault and `rebuild_index` stamps ids into every file. Throwaway scripts go in `tests/`. The only exception is `tests/eval`, which reads a real vault read-only over REST behind `RELAY_EVAL_URL`/`RELAY_EVAL_KEY`; its `golden.yaml` is personal and gitignored (copy `golden.example.yaml`).

## Errors

Every caller-facing error is a `relay.errors.ServiceError` subclass carrying its HTTP status and message. REST maps them in one FastAPI exception handler (`main.py`) and MCP in one decorator (`mcp_server._tool`, which also records the tool metric) — **routes and tools never translate errors by hand**. `ConcurrentModification` carries the post's current state for the 409.

## API

All endpoints need `Authorization: Bearer <key>` (or the browser session cookie). Full reference: docs/api.md.

| Method | Path | Notes |
|---|---|---|
| POST/GET | /posts | Publish / list: `tag`, `folder`, `author`, `limit`, `offset`, `search`, `summary`, `sort`=updated\|created, `order`, `mode`=keyword\|semantic\|hybrid (503 without embeddings). A bare `42`/`#42` search is an id lookup answered as `pinned`. POST's response carries advisory `similar` |
| GET/PATCH/DELETE | /posts/{id} | `PATCH` accepts `if_match` (body or `If-Match` header, header wins) → 409 with the current post. Every single-post response carries `etag` + an `ETag` header |
| POST | /posts/{id}/edit · /append | `str_replace`-style edit (exactly one match, else 422) / append |
| GET | /posts/deleted | Restorable deleted posts — **declared before `/{id}`** or FastAPI parses `deleted` as an int |
| GET | /posts/{id}/backlinks · /related | Linking posts / similar-but-unlinked posts (503 without embeddings) |
| GET/POST | /posts/{id}/history[/{sha}] · /restore | Revisions, one revision's body (short sha ok), restore (recreates a deleted post, keeps its id). 503 when history is off |
| GET | /changes | Vault changelog `{seq,id,title,action,when,sha,author}`; `since` = seq or ISO time; `?author=` |
| GET | /lint · /links · /folders · /tags · /status · /metrics | Lint report, (id,title) index, folder counts, tag counts (+ each tag's `ttl_hours`/`expires_at`), diagnostics, Prometheus |
| POST/PATCH | /tags/{tag}/config · /tags/{tag} | Per-tag TTL and `keep_last` retention (body replaces the whole config) / rename across all posts |
| POST/GET, PUT, GET/DELETE | /attachments, /attachments/uploads[/{id}], /attachments/{path} | Upload (base64 `data`, `source_url`, or presigned `upload_id`), slot mint/fill, serve/delete |
| GET | /events | SSE; `?tag=` filter; `Last-Event-ID` is a `changes.seq` and replays every change since |
| PATCH/POST | /embeddings · /embeddings/backfill | Toggle semantic search at runtime (in-memory) / re-run the backfill (`force=true` wipes the cache) |
| GET | /id/{id} | Redirect to `/?post={id}` — a UI deep link, no auth of its own |
| POST/GET | /mcp | Streamable HTTP MCP |

## Attachments

Non-`.md` files live in `<Folder>/assets/`, embedded as `![[file.png]]`; names are vault-globally unique.

- **`vault.resolve_attachment` is the security boundary for serving *and* deleting**: it never resolves a `.md` file, a dotfile, or anything under a dot-directory (a path-form `DELETE /attachments/Folder/Note.md` once unlinked posts around every post-level check).
- **Serving is an inline allowlist by resolved MIME** (`routes/attachments._renders_inline`); everything else downloads (`Content-Disposition: attachment`) so an upload can never run script in the UI's origin. Never go back to a suffix list.
- A caller-supplied `folder` must pass `folders.is_valid_name`. Exactly one byte transport per upload; REST bodies are capped by `body_limit` (inline base64 `POST /attachments` gets the attachment cap). `source_url` fetches are SSRF-guarded at connect time (`ingest._GuardedNetworkBackend`) and happen only **after** the scope check. Upload slots are in-memory — **single-worker assumption**.
- Deleting a post removes only the attachments it embedded that no other post references.

## History and the changelog

Every write path commits to `history.git` (`core.quotePath=false` pinned — test fixtures must include non-ASCII titles), including TTL expiry and the watcher's debounced external edits. The restorable sha of a deleted post is `log -1 <delete>^ -- <path>`. Manual recovery: docs/recovery.md.

- **Commit while still holding `vault.write_lock`** — `history.commit` stages the whole work-tree, so committing after releasing it can sweep another writer's file into this commit and misattribute it.
- `changes.py`'s table is a **materialized index over `history.git`**, not a second store: `_catch_up` ingests `{last sha}..HEAD` under `changes._lock`. It must stay a range under a lock — a `-1` fetch lost rows when two commits raced, and an unlocked read-then-insert duplicated them. A rename is a `D`+`A` pair in one commit (`--no-renames`), deduped per post.
- `watcher._reconcile` and the TTL sweep publish live SSE before their commit, so those frames carry no `seq`; reconnect catch-up still finds them.

## Lint (`relay/lint.py`)

Machine-checks #0's written rules: tag axes, stale Inbox, H1 missing/mismatched, broken links / links to deleted posts / broken embeds / wikilinks to filenames (one finding per distinct target, `occurrences` + `match`), stale hub/plan posts, zero backlinks (digest-type tags exempt), empty tag configs, zero-chunk posts, #0's stated post count. #0 is exempt from everything but the link checks. Link and H1 scanning ignore code (`markdown_scan`: `strip_code` for links, `strip_fences` for H1 location); bare `#N` below 10 or above the id high-water mark is never a link. A rule needing a disabled feature is skipped and named in `skipped_rules`, never a 503. One helper per rule group (`_tag_findings`, `_h1_finding`, `_link_findings`, …); `run` only gathers the index and orchestrates — add a rule as a helper, not a branch in `run`.

## Authentication and scopes

`auth.require_api_key` accepts a bearer key or the `relay_session` cookie and returns an `identity.Actor` (name, email, scope). **`identity.resolve_bearer` is the only place a bearer is compared** (constant-time, per key, on UTF-8 bytes).

- **Keys**: `API_KEY` is the reserved identity `apikey`; `RELAY_API_KEYS` (`name:key,…`) adds named keys. Each write's actor becomes the git commit `--author`, `changes.author` and the post's `updated_by` (a mechanical side-effect write — tag rename, link retarget — carries `updated_by` over).
- **Scopes** (`RELAY_API_KEY_SCOPES`, `name:read` / `name:write:tag1+tag2` / `name:full`; absent = full) — a separate variable because key material may contain `:`. `apikey` is never scopable. Enforcement is two layers: the coarse read-only gate inside `require_api_key` (every non-GET route) and, for tag restrictions, `service._common._require_write_scope`/`_require_full_access` in the service layer (ALL-of: every tag on the post, old and new, must be allowed; an untagged target is denied to a restricted key). Vault-wide operations (tag rename/config, embeddings control) need full access. Edit/append check scope before any content matching (no oracle).
- **MCP** mirrors this: write tools carry fastmcp's `tags={"write"}` with `AuthMiddleware(restrict_tag("write", …))` (read-only keys don't even see them), and tool bodies call the same service helpers. `_current_actor()` fails closed on a token with no identity.
- **Sessions**: signed stateless cookie, re-checked on every request (`auth.still_authorized`). OIDC sessions follow `OIDC_ALLOWED_SUBS`; a pasted-key session (`key: true`, plus `kf`, an HMAC fingerprint of the key) stays valid only while that key is configured with the same value. Cookie-authenticated writes reject cross-site requests (`auth.is_cross_site`). No per-token revocation.
- **MCP OAuth** (`MCP_OAUTH_ENABLED`): `_build_auth()` wires fastmcp's `OIDCProxy` (subclassed as `_RelayOIDCProxy`) brokering to PocketID, plus `_StaticBearerAuth` as a fallback. Load-bearing details, each documented in its own docstring: `verify_id_token=True` (else every call 401s — regression-tested); PocketID's scope vocabulary is disjoint from relay's (`forward_resource=False`, overridden upstream `scope`, `_translate_scopes_from_idp`); the allowlist is re-enforced on every refresh (`_extract_upstream_claims`, `exp` essential); the refresh trigger is clamped to the id_token's `exp`; client storage is a **Fernet-encrypted** `FileTreeStore` under `.relay/mcp_oauth/` (it holds live upstream tokens); `redirect_path` is `/mcp/oauth/callback`. Keep PocketID ≥ 2.19.3 (GHSA-w6p7-2fxx-4f44 refresh bypass, GHSA-252c-qmvj-75c9 admin CSRF, GHSA-vrfp-679c-xc3x account takeover). Known accepted gaps: no refresh-token-family revocation on reuse, no access→refresh revocation cascade.

## MCP

`relay/mcp_server.py` is the only place tools are declared (27 tools, `@_tool`). `relay_mcp/server.py` is a stdio ↔ Streamable HTTP bridge that forwards verbatim — its one addition is a `path` parameter on `add_attachment` (a file on the client machine); **the in-process server must never gain `path`** (arbitrary file read on the host). The MCP SDK can't distinguish an omitted argument from `null`, so `""` clears `expires_at`/`source`. Tool list and semantics: docs/mcp.md.

## Semantic search (opt-in, `RELAY_EMBEDDING_ENABLED`)

- H2/H3-aware chunking; embeddings cached by `(model_id, chunk_body)` hash, so unchanged content is never re-embedded and a model change needs no migration. The vector table's dimension comes from `EMBEDDING_MODEL` via fastembed's registry and is rebuilt at startup on a mismatch.
- **Startup never embeds inline** — the backfill is a background task (`vault.spawn_backfill`). Inline bulk embedding once blocked `/health` for minutes on every restart.
- **Every call that touches `embedding.get_backend()` goes through `asyncio.to_thread`** — the model is idle-unloaded after `EMBEDDING_IDLE_UNLOAD_SECONDS` (it costs ~570MB RSS; `malloc_trim` returns it), so any call may pay a cold reload. **Only a real embed may load it**: chunk hashes key on `settings.embedding_model`, never `get_backend().model_id`, and digest-type creates skip the `similar` lookup. `main.py` opts the process out of transparent huge pages (`embedding.disable_transparent_huge_pages`) — on a THP `always` host khugepaged rebuilt freed model memory and the unloaded floor ratcheted to ~850MB (B-14, confirmed in #378).
- `vectors.sync_post_chunks` never raises and never commits — embeddings are derived data. Mode semantic/hybrid with embeddings *off* is a 503; a backend failure *at query time* answers keyword-ranked with `search_timing.degraded=true`.
- Digest-type posts (`folders.is_disposable`, over `DISPOSABLE_TAGS`) are never embedded. `find_similar_posts` (the advisory `similar` field) never raises; `/related` does 503 when disabled. `/status`'s `embeddings` block is the diagnostic surface.

## Browser UI (`relay/static`)

Single-page app on REST + SSE: ES modules, no build step, `marked` and `DOMPurify` vendored; `/` carries a CSP (`main.ui_csp()`, script hashes computed from `index.html`) — no inline handlers or `javascript:` URLs, use `addEventListener`.

- **Themes** (docs/themes.md, regenerated by `scripts/theme_gallery.py`): a token block in `app.css` plus a `CATALOGUE` entry in `theme.js`, nothing else. **Colour lives in tokens only** (`tests/test_css_tokens.py` rejects literals outside `:root` blocks — it reads `#feed` as a hex colour, so use `.feed`). Tested floors: `--body` ≥ 7:1 on `--surface` (house themes ≥ 9.5, text ≥ 10; `REPRODUCTIONS` below that), `--on-accent` on `--accent` and chips ≥ 4.5, every small-text role (muted on card/sidebar/tag pill, accent, red, green, hovered primary) ≥ 4.5 (`test_small_text_roles_clear_aa`, palette limits in `TEXT_ROLE_EXCEPTIONS`). Fix a shortfall with another member of the same palette, never a mix; a palette whose text can't reach 7:1 doesn't ship.
- **Typography: two faces, two jobs** (`--font-ui`/`--font-read` on `html`, not `:root` — they aren't theme tokens). IBM Plex Mono is relay's voice (chrome, metadata, ids, titles, headings, tables, code, the editor); IBM Plex Sans carries only running prose (paragraphs, list items, quotes, a table with a prose column — `render.floorProseColumns` marks it `.prose-table`; a table of short values stays mono — and link-preview text). Reading scale 15 body / 18 section / 22 title; the post column is `--measure: 40rem` (~75 characters), the post and lint panels are that plus 440px. **No `text-transform: uppercase`** except a file extension (`test_nothing_is_set_in_capitals_but_file_extensions`). Card previews end on whole lines (first block, line-clamp, item/row caps), never a pixel clip with a fade. A writer's mark (`dom.authorMark`) is one of the three accents hashed from the name.
- **Icons are inline SVG from `js/icons.js`**, never emoji or rare glyphs (blank boxes without an emoji font — `tests/test_ui_glyphs.py`).
- **Modals are wired once, by `wireModal` (`js/dialog.js`)**: ×, backdrop, swipe, Escape (always the top-most modal), an optional `confirmDiscard` on every user dismissal, `role="dialog"`, focus in/trap/return, and `closeAllModals()` on sign-out. Modules only toggle the `open` class. A new modal is wired with `wireModal` and added to `SHEETS` in `tests/ui/test_sheets.py` (`test_every_desktop_modal_shares_the_same_chrome`). The body never scrolls (the feed does), so nothing locks it.
- **Feed**: only the newest `loadPosts` response paints (`loadSeq`); paging is by offset, so a removed card decrements `query.offset`, a live insert increments it, and an appended page skips ids already shown. There is no "Load more" button: `feedEnd`, the feed's last child, loads the next page as it nears view (an IntersectionObserver) and keeps loading while it stays in view (`fillFeed` — the observer only reports changes), says Loading…, offers Retry after a failed page (never retrying on its own), and "All N posts" when complete; call `renderFeedEnd()` after anything that changes the card count. Filters are one of tag, folder or author (`setFilter`; author from a card's `updated_by` chip). The SSE stream filters by tag only — `setFilter` reconnects it whenever the tag changes; with a search, folder, author or non-default sort, live posts go to the "new posts" pill. The "all" row counts posts (`postCount()`), never summed counts. Replace cards through `replaceCard` (keeps `.pinned`). Grid tiles size to content up to 340px and stretch to their row's tallest (sized to content alone at ≤560px). The master document card is one line until opened.
- **Session**: signed-in vs signed-out is the `body.signed-out` class in CSS. Any 401 (`api.js` fires `relay:unauthorized`) or a refused SSE stream calls `signOut()` back to the login card with a reason.
- **Three-column view** (`prefs.view === 'reader'`, `js/reader.js`): sidebar · `main` clamped to ≤380px as the note list · `#readerPane`. The pane is the post modal's own `.pm-inner`, **moved** in while the view is on (`dock`/`undock`, role switched dialog↔region) — never a second renderer. `openPostModal` shows in the pane when docked, and `isPostOpen` is docked-aware. A list pick goes through `openFromFeed`, which unwinds followed links. Links push history as in the modal. A tag, folder or author change (`paneReselect`) shows the first note; other reloads keep the open one. Edit happens in the pane (`openEditor` → `buildEditForm` in `#readerEdit`), j/k select, and a delete opens the neighbour. 769–1100px moves the sidebar into the drawer; ≤768px is plain list plus modal (CSS only, `READER_MQ` re-docks).
- **Rendering is `js/render.js`** (Markdown → sanitised HTML, wikilinks, embeds, table fix-ups), shared by cards, the post modal and the editor's Preview. `stripTitleHeading` drops a leading heading only when it restates the title (compared on letters/digits — titles are filenames). Wikilinks inside `.ef-preview` are inert (they would open behind the editor sheet).
- **Writing aids are `js/editor.js`** (`enhanceEditor`, wired into Compose and `buildEditForm`): `[[`/`#` completion from `links.matchPosts`, tag completion (fetched on focus — never at wiring time, Compose is wired before sign-in), Write/Preview. The completion list is a fixed listbox driven by `aria-activedescendant`; its Escape `stopPropagation`s so only the list closes. **Compose drafts** live in `localStorage` (`relay-draft`): dropped on publish, a deliberate discard, or Disconnect; kept when the session expires.
- **`api.js`**: `apiFetch` for JSON both ways, `apiSend` for a raw body or empty reply (uploads, 204 DELETEs); both throw with the server's `detail` (`err.status`, `err.detail`). The `/links` index lives once in `links.js` — refresh it after anything that adds, removes or renames a post. Edit saves send `if_match` (409 → "save again to overwrite").
- **Feedback is inline or a toast, never `alert()`**: form problems beside the form's buttons (`.ef-gate-msg`), the rest through `js/toast.js`. Deletes toast with Undo when history is on (restore via `/posts/deleted`'s sha); with history off they confirm by name. #0 has no Delete.
- **Keyboard and a11y**: sidebar labels are `<button class="tag-name">`, card titles `<a class="post-title" href="/id/N">` (clickable `<div>`s are mouse-only); clicks on other links inside a card are the link's, and `http(s)` links open in a new tab (DOMPurify hook). Single-key shortcuts `preventDefault` (`e` once typed itself into the Title it focused); `/` search and `n` new post only with no modal open. `Ctrl/Cmd-K` (the quick switcher, `js/switcher.js`) works while typing but only over the feed or a post, never over an editor. One global reduced-motion rule shortens durations rather than removing them (`transitionend` listeners still fire); `[hidden]` is `display: none !important`.
- **Layout**: `min-width: 0` on every card grid area; tables size to content in a `.table-scroll` box (`main.wrapTables`: `<wbr>` after path joints, 10em floor for prose columns); the mobile override block lives at the **end** of `app.css` (earlier overrides lose on source order); draggables use `animation-fill-mode: backwards` with no `to` keyframe; a sheet's `touchmove` stays non-passive and calls `preventDefault` (else iOS Safari pull-to-refreshes); iOS input zoom is handled once (`@media (hover: none)`, 16px).
- **Header order is a safety property**: `+ New Post` · theme · status · disconnect. On a phone the drawer button leads the bar and New Post is a square `+` (`.np-label` stays for screen readers). The status panel holds Recovery and Recent activity (`/changes`, history on only); semantic search is a Health row while off, a section once on. The lint modal hosts the real editor (`edit-form.buildEditForm`).

## Terminal UI

`relay_tui/` (Textual). Every `relay_tui/palettes/*.toml` is registered as a Textual theme `relay-<name>` — every browser theme has one (`tests/test_tui_status.py` checks), plus a few TUI-only; `theme.is_dark` decides light/dark from `bg`. The theme switches at runtime (Ctrl+P, remembered in `settings.json`; `RELAY_PALETTE` wins). `RELAY_TRANSPARENT=1` lets the terminal background show. docs/tui.md.

- **Colour lives in theme variables only** (`$accent`, `$background`, relay's `$relay-*`), in CSS and in markup alike (`[$relay-muted]…[/]`) — never a literal or a colour name (`tests/test_tui_theme.py` rejects them), or it can't follow a theme switch. Two roles beyond accent text: `$relay-signal` (tags) and `$relay-readout` (footer keys, a focused panel's state line, the live dot); both fall back to the accent text, and a palette sets them through the `palette-*` hints `theme_for` passes (cyberdeck, ported from qobit, does). `theme.relay_variable_defaults` computes relay's variables for whatever theme is current (built-ins too) and moves each text colour until it clears 4.5:1 on every surface it sits on; `App.get_theme_variable_defaults` supplies them, so a test hosting a widget in a bare `App` must too. Panels are `.panel` (round frame, `border_title`/`border_subtitle` for title and state, lit on `:focus-within`); selection styles live in the app CSS.

- **One post renderer, `widgets/post_view.PostView`**, hosted by both `PostDetailModal` and the three-column `widgets/reader.ReaderPane` (≥ `READER_MIN_WIDTH` columns, `l` toggles). Links inside it post `PostView.OpenLink`; the modal stops it and stacks another modal, the app moves the pane. Markdown preprocessing (wikilinks, `#N`, embeds, `strip_title_heading`) is `relay_tui/render.py`.
- **One editor, `widgets/edit_form.EditForm`**, for Compose (`post=None`) and edits, in `EditModal` and in the pane. An edit saves with `if_match` = the etag it opened on; `api.Conflict` (409) keeps the form open with a notice and adopts the current etag, so the next save overwrites on purpose. Writing aids mirror `editor.js`, with the matching rules pure in `relay_tui/completion.py`: `[[`/`#` completion (the body is `_ContentArea`, whose `_on_key` gives ↑↓/Tab/Enter/Esc to the open list), `TagSuggester` on Tags, `Ctrl+T` preview. The Compose draft is a file (`relay_tui/drafts.py`, `RELAY_TUI_STATE_DIR`); `tests/conftest.py` points it under `tmp_path`.
- **Navigation** (after qobit): `widgets/topbar.TopBar` is the top row — `Breadcrumb` (crumbs from `_update_trail`: feed, filter, `ReaderPane.trail` + the open post; recomputed on `ReaderPane.Moved` and each load) and `StatusMark` (live dot, pulsed on SSE). `action_back` is the one Escape rule. `check_action` hides keys that don't apply, so the footer is contextual — call `refresh_bindings()` when that state changes without a focus change. `i` is `widgets/menu.ActionMenu`, built by `_menu()`; it dispatches with `call_later(run_action, …)` (`run_action` is a coroutine — called bare, it never runs). Lists are `widgets/lists.PagedListView`. The feed's date groups (`post_panel.date_group`) are a divider *inside* the first card of a group (`PostItem.set_group`, recomputed by `_regroup` after every mount/removal), never a row of their own — every index in the feed stays a post's. Topics' type-to-filter lives in `TagPanel.on_key` (stops the key before its own `t`/`c`/`R` bindings). The session (layout, feed filter/order, open post) is saved beside the theme (`theme.save_setting`) and restored by `_restore_session`.
- `I` is `widgets/status.StatusModal` and `L` `widgets/lint.LintModal` (the browser's status panel and lint modal); both dismiss with what to open next and the app routes it (`_open_anywhere`). App-level CSS owns the feed selection style — ListView's own rule outranks a widget's `DEFAULT_CSS`, and a `Horizontal` type selector inside a modal also hits `Select`'s internals (scope with a class).
- **Live posts only join a feed they certainly belong to** (`_plain_feed`: default order, no search/folder/writer filter; another tag's post is ignored); otherwise `_note_pending` counts them in the feed header until `r`. `PostView` also carries related posts (only with `_embeddings_on` — `/related` 503s otherwise), the outline (`g`, read off the rendered `MarkdownHeader`s — the Markdown widget's cached TOC ids can be stale), copy (`y`, OSC 52) and `#` tag filter; `widgets/picker.PickerModal` is the shared chooser. `Ctrl+O` uploads through a presigned slot (`api.upload_attachment`, `embed: false`, the form inserts the ref).
- `api.get_status()` is read once at startup: the key's scope, `history` (deletes go straight through and `u` undoes; off, they confirm by name) and `embeddings` (search modes, hybrid by default). Feed filters are one of tag, folder or writer (`b`); `Ctrl+K` is `widgets/switcher.SwitcherModal`, never over an editor.
- **ListView mounts and removals are async**: re-highlight a card only after awaiting them (`PostPanel._remove_item`/`_replace_item`) — an index set straight after `remove()` landed on the card being removed. The pane follows `PostPanel.Highlighted`; `_pane_anchor` keeps a re-highlight of the same feed post from discarding the link trail.

## Tags · master doc · TTL

- **Master document (`id=0`)**: `Master Document.md` at the vault root, seeded at startup, undeletable, TTL-exempt; it holds the taxonomy and house rules agents read first.
- **TTL** is off by default. Precedence: per-post `expires_at` > per-tag (`<vault>/.relay/tags.yml`) > `DEFAULT_TTL_HOURS`; shortest wins across tags. `expires_at` is normalised to `YYYY-MM-DDTHH:MM:SSZ` because the sweep compares it lexically (`"1 week"` once sorted below every date and got swept); the sweep only considers values in that shape. **`keep_last: N`** keeps a tag's newest N posts in the same sweep; its deletions commit under the `ttl expiry` prefix, which `history._classify` and `changes` read as expiry — keep it. Tag config is replaced whole, so client forms open pre-filled and send every field. Expiry drops the attachments only the expired posts embedded (`service.attachments.drop_orphaned_embeds`, shared with `delete_post`). **A restore that the next sweep would delete again** (`cleanup.expired_ids` — retention counts from `created_at`, which a restore keeps) gets a per-post `expires_at` from `cleanup.restore_expiry`.
- **Search** is SQLite FTS5 (porter, bm25, title/tags weighted), falling back to `LIKE`.
- **The watcher re-stamps a duplicate**: an external file carrying an id already indexed at another *existing* path gets a fresh id; a rename (old path gone) is not a duplicate.
- **Cross-links**: `[[Title]]`/`[[Title|alias]]` (case-insensitive; renames rewrite inbound links vault-wide and stream the rewritten posts) and `#NNN` (stable across renames). Stored verbatim, resolved at display; code spans/blocks are skipped.

## Configuration (.env)

Full table in docs/setup.md. Most-used: `API_KEY` (required), `RELAY_API_KEYS`, `RELAY_API_KEY_SCOPES`, `RELAY_VAULT_PATH`, `RELAY_BASE_URL`, `RELAY_HISTORY_ENABLED`, `RELAY_WATCH_ENABLED`, `RELAY_EMBEDDING_ENABLED`/`EMBEDDING_MODEL`, `DEFAULT_TTL_HOURS`, `SECURE_COOKIES` (`false` for plain HTTP), `OIDC_*`, `SESSION_SECRET`, `MCP_OAUTH_ENABLED`, `MCP_ALLOWED_REDIRECT_HOSTS` (exact hosts or `*.`-prefixed subdomain suffixes, dot-bounded, apex excluded). Malformed `RELAY_API_KEYS`/scope entries are skipped with one warning, never a startup failure; both are parsed once per value.

## Layout

```
relay/
├── main.py            FastAPI app, lifespan, ServiceError handler, UI shell + CSP
├── config.py · auth.py · identity.py · errors.py · models.py · database.py
├── vault.py           file layer: posts, attachments, ids, rebuild, tags.yml
├── frontmatter.py · folders.py · links.py · markdown_scan.py · sections.py (get_post section/outline)
├── service/           posts · revisions · attachments · tags (+ _common); routes and MCP call this
├── routes/            thin REST handlers
├── mcp_server.py      in-process MCP server (tools + auth)
├── history.py · changes.py · lint.py · watcher.py · cleanup.py · events.py · ingest.py
├── chunking.py · embedding.py · vectors.py     semantic search
├── metrics.py · status.py · body_limit.py (4 MiB REST body cap; MCP and streamed uploads keep their own)
└── static/            index.html, ui/app.css, ui/js/{main,api,icons,util,dom,links,render,editor,switcher,theme,status,edit-form,lint,post-history,deleted,sheet,dialog,toast,feed-query,view-prefs,gallery,tag-editors,link-preview,reader}.js
relay_mcp/server.py    stdio bridge (no tool definitions)
relay_tui/             Textual TUI + palettes/
scripts/               export_vault.py (pull a live relay into a vault), theme_gallery.py (docs/themes.md)
```
