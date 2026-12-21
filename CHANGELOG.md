# Changelog

All notable changes to relay are documented here. Releases follow [semantic versioning](https://semver.org): minor bumps add capability, patches fix bugs or correct docs within a minor line.

---

## [1.42.1] — 2026-12-21

### Changed
- **The Relay panel, redrawn** in the feed's card style: each section is a titled card. Overview opens with a one-line verdict (everything working, or how many checks are degraded or failing) with uptime, post count and live clients. Vault shows its counts as tiles, with the path below. Activity is a divided list with each change's time on the right. Configuration rows carry where the value came from as a chip (`.env` highlighted), list settings (domains, fallbacks, key names, redirect hosts…) show one chip per entry, each group notes how many of its settings come from `.env`, and an All / From .env switch hides the defaults. On a phone the tabs keep their 44px tap area with a slim pill. The deleted-posts view's back control now reads "← Activity", where it returns

---

## [1.42.0] — 2026-12-17

### Added
- **A read-only view of the configuration** — the Relay panel's new Configuration tab, and `GET /config`. Every server setting, by group (vault organisation, features, semantic search, attachments, API keys, browser sign-in, MCP), with its value, whether it came from `.env` or is relay's default, the default it replaced, and a mark on a value changed at runtime (the semantic-search switch). Secrets show only as set or not set; `RELAY_API_KEYS` shows key names, never keys. Full-access keys only. Semantic search's details and controls moved here from Overview. The terminal UI's `I` panel has the same tab

### Changed
- **The status panel is now the Relay panel, in tabs**: Overview (health, access, server), Activity (recent changes, now the last 25, and recovery), Vault (the vault's counts and the lint) and Configuration (above). One long column had grown to eight sections. It opens on Overview, keeps one height across tabs, and arrow keys move between them. The terminal UI's `I` panel has the same tabs

---

## [1.41.0] — 2026-12-17

### Added
- **Refile posts into the folder their tags call for** — `POST /folders/refile` and the MCP tool `refile_posts`. Relay files a post only when it is created, so after a new domain in `RELAY_DOMAINS` or a retag, existing posts stayed where they were. A dry run by default (it lists the moves); `dry_run=false` makes them, `ids` limits the run. A move keeps the post's id, title, links, content and `updated_at`, takes its own attachments along and is one history commit; a post whose name is already taken in the target folder is reported as `blocked` and left alone. Full-access keys only

### Fixed
- An attachment moved into a folder that had no `assets/` yet (a note leaving Inbox on its first domain tag) could not be served or embedded until restart: the cached list of assets directories didn't include the new one

---

## [1.40.0] — 2026-12-16

### Added
- **Embeddings from any OpenAI-compatible endpoint** (`EMBEDDING_PROVIDER=openai`), opt-in. Semantic search can use OpenAI, a company gateway such as LiteLLM, a self-hosted vLLM/Ollama/text-embeddings-inference, or Voyage AI (Anthropic's recommended embeddings provider) instead of the in-process model, with no model held in relay's memory. Set `EMBEDDING_API_BASE`, `EMBEDDING_API_KEY`, `EMBEDDING_MODEL` and `EMBEDDING_DIMENSIONS` (required, checked on every response); optional query/document prefixes for models trained with them. Note text is sent to that endpoint — see docs/setup.md "Remote embedding provider"
- A provider outage never blocks a write (the backfill catches up), searches fall back to keyword, busy answers are retried for writes, and after a failure calls fail at once for 60 s instead of each waiting on a timeout
- `/status` → `embeddings.provider` and `embeddings.endpoint` (never with credentials or the URL's query); the status panels show them in place of the local model's memory rows

### Changed
- The in-process model stays the default and its existing embeddings stay valid — nothing re-embeds on upgrade. Switching provider, remote model, endpoint or a prefix re-embeds the vault
- httpx no longer logs every outgoing request at INFO (one line per post during a remote backfill, and a URL's query can hold a key)

---

## [1.39.2] — 2026-12-15

### Changed
From the same web UI review as 1.38.4:
- **Delete moved off the feed cards.** A hovered card shows only Edit; Delete is in the opened note (post window or three-column pane), where its Undo toast already was. A red Delete on every card was heavy for a feed and one slip away from a misclick
- **The view toggle offers only what the screen can show.** Below 769px the three-column button is gone (the view there was always the list). On a phone (≤560px) the whole toggle is gone and the feed is the list; a grid or three-column view chosen on a wider window is kept and comes back when the window is wide again

---

## [1.39.1] — 2026-12-14

### Changed
From the same web UI review as 1.38.4:
- **Search results show why they matched.** When a hit's opening doesn't contain what you searched for, its card quotes the passage that does, with the search terms marked. Searching "backup" no longer shows "Homelab architecture" with an opening that never mentions a backup. Full posts in a search result carry the same `match` passage that summaries already had (`null` when the opening already shows it)
- **Notes waiting to be filed say so.** A note in Inbox (no domain tag yet) shows a dashed **Inbox** marker where its tags go, on the card and in the opened post; clicking it opens the Inbox folder. Every post now reports its `folder`
- **The phone tag drawer is quieter.** A touch screen showed a pencil and a clock on every tag, about 26 icons for 13 tags, the clock even on tags that expire nothing. Now the selected tag carries both, and elsewhere only a tag that really expires its posts shows its clock

### Fixed
- **Ctrl-K pressed straight after loading** finds posts as soon as the link index arrives, instead of keeping the empty result it opened with
- **Switching to Files while the sidebar is still loading** keeps the files list; the tag list's late response used to paint over it
- Two CI flakes these caused, and two browser smokes that failed whenever another test had added a post with the same tag

---

## [1.39.0] — 2026-12-14

### Changed
From the same web UI review as 1.38.4:
- **Grid view packs as masonry.** Each card keeps its own height (up to 340px) and starts right under the card above it, instead of stretching to the tallest card in its row and leaving short notes as mostly empty boxes. Order is unchanged: newest first, left to right, and j/k still follow it
- **List view is a centred column on wide screens.** Cards are as wide as their text plus a thumbnail, so the thumbnail and the Edit/Delete buttons sit next to the text instead of at the far edge of the window. A long title wraps onto a second line instead of being cut
- **The theme menu's swatches show two colours**: each theme's background with its accent in one corner, so similar dark themes are easier to tell apart

---

## [1.38.4] — 2026-12-13

### Fixed
Found in a review of the web UI (every view, desktop, tablet and phone, dark and light):
- **A grid card with an image ends its text on a whole line.** The image took room the preview still counted on, so the last line was cut in half. Such a card now previews three lines (two when the note opens on a heading)
- **The login logo is visible on light themes.** It always used the dark-theme file and was nearly invisible on Relay Light
- **The quick switcher (Ctrl-K) cuts a long title with "…"** and keeps its `#id` in view. The `[[` link completion gets the same fix
- **Short table values stay on one line.** "64 GB" or "Debian 13" no longer wrap beside a wide prose column
- **Tags sit under the title in list view too**, as in grid view, the three-column view and the opened post, instead of at the card's far right edge
- **The opened master document's badge is the size of its words**, not a banner as wide as the column
- **The Files tab's first row says "all"**, as on Tags and Tree, not "All files"
- **The status panel breaks the vault path after a `/`**, never in the middle of a name

---

## [1.38.3] — 2026-12-13

### Changed
- **Dependencies:** fastapi 0.141.1 → 0.168.0, fastmcp 4.1.4 → 4.2.9, uvicorn 0.53.0 → 0.56.0, pydantic-settings 2.16.2 → 2.16.4, ruff 0.17.3 → 0.17.7 (dev). Replaces Dependabot #228–#232. Every fastmcp internal relay's OAuth proxy overrides still exists in 4.2.9, and the tests that pin their behaviour (allowlist on refresh, id-token verification, registration off) pass

---

## [1.38.2] — 2026-12-13

### Fixed
- **A note whose filename holds a double quote, a backslash or a control character keeps its history.** git prints such names escaped and in quotes, so relay matched them to no file: the note showed no revisions, never appeared among deleted posts, couldn't be restored and was missing from `/changes`. relay never names a file that way, but a script or another sync client can. A newline in such a name could also have shifted the deleted list's contents onto other posts

---

## [1.38.1] — 2026-12-13

### Fixed
- **A `briefing`-only post no longer files into `Finance/`.** The built-in `RELAY_FOLDER_FALLBACKS` sent `briefing` (and the retired `financial-analyst` series) to the finance folder, so a key scoped to other tags plus `briefing` could place notes among the finance ones. Both entries are gone: such a post now goes to `Inbox/`. Existing notes don't move. If you relied on them, set `RELAY_FOLDER_FALLBACKS` yourself

---

## [1.38.0] — 2026-12-12

### Changed
- **OAuth dynamic client registration (`POST /register`) is off by default.** It was the only unauthenticated write in relay, and every registration was stored on the vault volume forever. Claude.ai doesn't use it: it identifies itself with a client ID metadata document, which still works. A client that can only register itself needs `MCP_OAUTH_ALLOW_DCR=true` (then rate-limit `/register` at your proxy, as before)

---

## [1.37.0] — 2026-12-12

### Security
- **Remote images no longer load in the browser UI.** An image from another site in a post was fetched as soon as its card appeared, telling that site when, and from which IP, you read relay: any agent with a write key could plant a tracking pixel. A remote image now shows as a small chip naming its host; clicking it opens the image in a new tab. The UI's Content-Security-Policy allows images from relay itself only (`img-src 'self' data: blob:`). Vault attachments (`![[file.png]]`) are unaffected

---

## [1.36.0] — 2026-12-11

Security audit (2026-12). Several defaults change — read **Changed** before upgrading.

### Security
- **Vault content can no longer run code**: relay's git history ran with whatever config a nested repository in the vault carried, so a folder with its own `.git` and `core.fsmonitor` ran a program on every write. Every git setting that can execute is now pinned off; a vault `.gitattributes` can no longer stop history either
- **Tag-scoped keys stay in scope**: renaming a post rewrote `[[links]]` in every other post — including the master document — without checking the key could write them; a newer post with an existing title took over that title's links; deleting an attachment merged the embedders' tags, so an untagged embedder didn't count, and could reach files outside `assets/`. All closed; a shared title now resolves to the oldest post everywhere
- **Hostile post content in the browser**: post bodies can no longer carry `<style>`, forms, buttons, inputs, frames or `id`/`name` attributes (restyling, one-click POSTs, clobbering the app's own elements); DOMPurify 3.2.5 → 3.5.1; protocol-relative links open in a new tab; logout is POST-only (an `<img>` pointing at it signed you out on every feed load)
- **Startup and the event loop**: one malformed note (bad YAML, a YAML alias bomb, odd types) stopped relay from starting; it is now skipped with a warning. Link and heading scans are linear-time (20 KB of `[[` froze the server for seconds)
- **Files**: writes and deletes never follow a symlink out of the vault; an attachment named `*.md` can no longer become a post; control characters in a filename no longer reach history (they hid commits and once passed git an argument)
- **OAuth / sessions**: removing someone from the allowlist now ends their MCP session at the next refresh (fastmcp's server-side refresh skipped the check); `/register` bodies capped at 16 KiB; `POST /session` refuses cross-site requests and non-string keys; the SSE stream re-checks credentials on a clock; upload slots belong to the key that minted them (one PUT, 16 open per key)
- **Headers**: every response carries `nosniff`, `Referrer-Policy` and `X-Frame-Options`; non-HTML responses and attachments get a script-less sandbox CSP
- **Dependencies**: pyjwt, joserfc, urllib3, filelock, dnspython, msgpack and opentelemetry-api upgraded past open advisories; a weekly `audit.yml` run now *fails* on any advisory not accepted with a reason in `scripts/audit_deps.py`; Dependabot uses the `uv` ecosystem, so its PRs carry `uv.lock`

### Changed
- **An empty OIDC allowlist refuses every login** (browser and MCP OAuth) instead of admitting any account your identity provider knows. Set `OIDC_ALLOWED_SUBS`
- **`source_url` no longer fetches private, docker or Tailscale addresses**; set `RELAY_FETCH_ALLOW_PRIVATE=true` to allow a homelab file server
- **`/docs` and `/redoc` are off** (they load CDN script into relay's origin); `RELAY_API_DOCS=true` turns them on. `/openapi.json` stays
- **Startup refuses an empty or placeholder (`change-me…`) `API_KEY`**
- The stdio bridge's `path` uploads only non-hidden files under `RELAY_MCP_UPLOAD_ROOTS` (default: your home directory)

---

## [1.35.0] — 2026-11-17

### Added
- **The vault's domains are configuration**: `RELAY_DOMAINS` lists the domain tags, each with its folder (`tag`, filed under the tag capitalised, or `tag:Folder`), and `RELAY_FOLDER_FALLBACKS` says where a post without one files by a series or type tag (`tag:domain-or-folder`). They were hard-coded in `folders.py`. The defaults are the previous lists, so nothing changes until you set them; lint's *Missing domain tag* follows the same list. As before, a new post files by its first domain tag and existing files are never moved, so adding a domain doesn't relocate the posts already carrying its tag

---

## [1.34.0] — 2026-11-17

### Added
- **Relay Cyberdeck**, qobit's signature theme, in the browser and the TUI alike, for one look across relay, qobit and the terminal: cyan chrome on a violet-black night, neon pink for signal, amber for readouts, magenta for the hover fill. In the browser it sits in the Relay group of the theme picker, beside Relay Dark and Light; in the TUI it is `relay-cyberdeck` (`RELAY_PALETTE=cyberdeck` or `Ctrl+P` → *Change theme*), where the pink marks tags and the amber the footer keys, a panel's order and count, and the live dot. Both carry qobit's values unchanged — all of them clear relay's own contrast targets
- **Palettes can say more**: besides the accent, background, border and status colours, a palette may set its own `accent` apart from Textual's `primary`, `secondary`, `foreground`, `surface`, `panel`, `boost`, secondary text (`muted`), a `signal` colour for tags, a `readout` colour for state and keys, and the selection's strength. Every text colour is still checked against WCAG AA and moved if it doesn't read; other themes are unchanged

---

## [1.33.0] — 2026-11-16

### Added
- **The TUI's feed in date groups**: Today, Yesterday, Earlier this week, Earlier this month, then by month and by year, by whichever date it's sorted on, with a divider opening each group. Search results, ranked rather than dated, aren't grouped
- **Filter Topics as you type**: `/` with Topics focused narrows the tags or folders to those matching, with `/ que_` in the panel's frame; `Enter` picks one, `Esc` clears the filter
- **The TUI starts where it last stopped**: the layout, the feed's tag, folder or writer filter and its order, and the post that was open (a search isn't kept)

### Changed
- The TUI starts with the feed focused, where `j`/`k`, `Enter` and `i` act, instead of Topics

---

## [1.32.0] — 2026-11-16

### Added
- **A trail in the TUI's top row** shows where you are: `All posts › #homelab › Docker Services › Home Network Map` — the feed, its filter, the open post and the links followed from it. Click a crumb to go back there. The row's right end shows `● live` (the dot lights as changes arrive), the key's scope, and `◢◤ relay`; it replaces Textual's header
- **`i` opens a menu** of everything you can do with what's highlighted — a post (edit, delete, follow a link, history, outline, copy, filter by its tag or writer, open in the browser) or a tag in Topics (show its posts, expiry and retention, rename) — then the vault-wide actions. Each shows its own key and a number to pick it
- **Page keys in the TUI's lists**: PageUp, PageDown, Home and End move the selection (they scrolled the view and left the selection behind)

### Changed
- **`Esc` goes back one level, always the same way**: along the links followed, then out of the post to the feed, then off the search, then off the filter
- **The TUI's footer lists only the keys that apply** where you are — `f Links` once a post is open, `[ Back` after following a link, `u Undo` after a delete — and leaves the rest to the `i` menu
- **Status moved from `i` to `I`** (it's also in the `i` menu)

---

## [1.31.0] — 2026-11-16

### Added
- **Change the TUI's theme while it runs**: `Ctrl+P` → *Change theme* lists every palette (as `relay-<name>`) and Textual's own themes, and switches at once. The choice is remembered for next time; an explicit `RELAY_PALETTE` still wins

### Changed
- **A new look for the TUI**, after the music player qobit: Topics, the feed and the open post are framed panels with their title in the top border and their state in the bottom one. The feed names its filter (`Feed · #homelab`, `⌕ wireguard · hybrid`) and shows its order and count (`↓ updated · 42`) or the live posts waiting (`● 2 new · r shows`). The panel with focus is lit; the others step back
- **Selections read in every theme**: a focused list's selection is a solid pair whose text is chosen to read on it, an unfocused list's a faint tint, so two lists no longer both look selected. Secondary text, accent text and the health colours are computed per theme and checked against WCAG AA (4.5:1) on every surface they sit on, and a test holds every palette to it
- Rounded frames for panels, dialogs and fields (a field lights while you type in it), a thin scrollbar with no track, a footer without a bar, and only state painted (the selection, a new post, a dialog), so the transparent background looks like the opaque one

---

## [1.30.0] — 2026-11-16

### Added
- **Attach files from the TUI editor**: `Ctrl+O` (or Attach) asks for a local path, with → completing it from the filesystem, uploads the file and inserts its `![[embed]]` at the cursor. An edit files it beside the post, a new post where the post will file by its tags. The bytes stream through an upload slot, so a large file is never held in memory as base64
- **Related posts in the TUI**: with semantic search on, a post lists "Related, not linked" under its linked mentions, and `f` offers them too
- **An outline in the TUI**: `g` lists a post's H2/H3 headings and jumps to the one you pick
- **Filter by a post's tag in the TUI**: `#` filters the feed by the open post's tag, asking which when it has several — the browser's tag pills
- **Copy from the TUI**: `y` copies a post's Markdown, or one of its code blocks, to the clipboard through the terminal (OSC 52, which works over SSH)
- **Semantic-search switches in the TUI status panel**: `s` turns semantic search on or off without a restart, and `B` re-runs the embedding backfill; with it on, the panel shows the model, its coverage and the backfill

### Fixed
- **A live post landed in a TUI feed it might not belong to**: with a search, folder or writer filter on, every post arriving over the live stream went to the top of the list. It now waits behind a "● N new · r shows" note in the feed header, as the browser's "new posts" pill does

---

## [1.29.0] — 2026-11-16

### Added
- **A status panel in the TUI** (`i`), as in the browser: health (history, full-text and semantic search, external edits), this key's access, the vault and server figures, a lint summary, recent activity (Enter opens a post) and how many deleted posts can be restored
- **The vault lint in the TUI** (`L`, or from the status panel): findings on the left, filterable by rule; the finding and its post on the right. `e` fixes the post in the editor and checks again, `o` opens it
- **TUI palettes for every browser theme**: Relay Light (`light`), ANSI Dark and ANSI Light, Everforest Dark and Gruvbox Light

### Changed
- **TUI feed cards** show a line of each post's text under its title, titles use the whole width and end in an ellipsis, and tags sit with the dates. The master document is marked ✦ instead of "MASTER"
- **The TUI feed's selection is a tint with an accent bar** instead of a solid accent block, which hid a card's accent-coloured tags

### Fixed
- **Light palettes drew light text on their light background** in the TUI (Catppuccin Latte, GitHub Light, Solarized Light): the theme is now dark or light by its background

---

## [1.28.0] — 2026-11-16

### Added
- **Ctrl+K in the TUI jumps to any post** by title or `#id`, from the feed or an open post (never over an editor). In three columns the post opens in the right-hand column and `[` comes back
- **Semantic and hybrid search in the TUI**: with semantic search on, `/` offers keyword, semantic or hybrid (hybrid by default, as in the browser), and the feed header names the mode
- **Filter by writer in the TUI**: `b` shows only the posts last written by the open post's writer, and `b` again clears it. Feed cards now say who last wrote each post
- **Undo after a delete in the TUI**: with history on, `d` deletes at once and `u` brings the post back, instead of a "Delete post #N?" question up front. With history off it still asks, now by name
- **Writing aids in the TUI editor**, for new posts and edits alike: `[[` completes post titles and `#` completes post ids from the link index (Tab or Enter accepts; after a bare `#` Enter stays a new line); the Tags field suggests the vault's tags (→ accepts); `Ctrl+T` previews the text as it will read
- **The TUI keeps a draft of a new post** on disk while you write it, so Esc, a crash or quitting loses nothing; `n` brings it back. Publishing or Discard drops it

---

## [1.27.0] — 2026-11-16

### Added
- **A three-column layout in the TUI**: topics · the feed · the open post, read beside the list instead of in a full-screen modal. Moving through the feed (arrows or `j`/`k`) shows each post as you go; the first post opens on its own, and again when you pick another tag or folder. Followed links (`f`, or a click) move the pane, with `[` / `]` to go back and forward. `e` edits in the pane, `Enter` moves into it to scroll and `Esc` goes back to the list, and deleting the open post shows the next one. `l` switches between this and the list; a terminal under 110 columns keeps the list and the modal
- The TUI shows who last wrote a post (`by …`) under its title

### Fixed
- **Saving an edit in the TUI could overwrite a change made meanwhile** (an agent's append, a save in Obsidian): it sent no version token. It now sends `if_match`; a post that changed since the editor opened is left alone, the editor says who changed it and keeps your text, and saving again overwrites on purpose
- The TUI's header printed its live dot and scope badge as raw markup (`[#f59e0b]●[/]`)
- The TUI's post view no longer repeats a post's title as the first heading of its body
- Leaving the TUI editor with unsaved changes asks before discarding them

---

## [1.26.0] — 2026-11-06

### Added
- **A three-column view in the web UI**: tags and folders · a narrow list of notes · the open note, read in place instead of in a modal, like a notes app or mail client. Pick it with the third button beside list and grid. The first note of the list opens on its own (and again when you pick another tag or folder); `[[links]]` and `#ids` open in the same column with Back/Forward; Edit happens in the column; `j`/`k` step through the list; deleting the open note shows the next one. Between 769 and 1100px wide, tags and folders move into the ☰ drawer; on a phone the view is the ordinary list

### Changed
- The list / grid / three-column toggle uses three drawn icons of one weight instead of two text glyphs

### Fixed
- **Two stray rules under every open note**: an empty "Linked mentions" or "Related" block still drew its divider
- **Deleting the last note in a filtered list left the column blank**; it now says the list is empty and offers to show all posts

---

## [1.25.0] — 2026-11-03

### Added
- **Ayu Darker theme** (browser and TUI, `RELAY_PALETTE=ayu-darker`): Ayu Dark with a darker canvas, a more saturated and brighter gold and orange, and more contrast overall — text 12.1:1 (Ayu Dark 10.1), and muted text clears WCAG AA, which Ayu Dark's own grey doesn't. Ayu Dark and Ayu Darker now sit together as an "Ayu" group in the picker

---

## [1.24.4] — 2026-11-03

### Changed
- **MCP tool descriptions no longer carry internal backlog codes** ("relay #198, B-7" and the like), which every agent read on each `tools/list` without being able to use them
- Maintainability, no behaviour change: the web UI's Files tab, tag editors and wikilink hover preview moved out of `main.js` into their own modules (1778 → 1476 lines), and `mcp_server.py`'s OAuth comments dropped references to modules and migration phases that no longer exist

---

## [1.24.3] — 2026-11-03

### Security
- **A tag-restricted key can no longer delete any orphaned attachment in the vault.** Embedding a file counts as a write the key may make, so referencing an orphan from its own post made the file "owned" and deletable. A restricted key now deletes only from the folder of a post that embeds the file

### Fixed
- **Wiping `.relay/` no longer lets deleted posts' ids be reused.** The id high-water mark lives next to the disposable index; when it is missing, startup now recovers it from history's `post <id> …` commits instead of starting from the highest id on disk, which handed the newest deleted id straight to the next post

---

## [1.24.2] — 2026-11-03

### Security
- **REST request bodies are capped at 4 MiB** (413 above it), the cap MCP already applied. REST read any body whole into memory, an inline base64 attachment before its own size check ran; `POST /attachments` still takes an inline file up to `ATTACHMENT_MAX_MB`, and the presigned upload streams under that cap as before

### Fixed
- **A post restored after it expired is no longer swept straight back out.** TTLs and `keep_last` count from `created_at`, which a restore keeps, so the next cleanup pass deleted it again. A restore the next sweep would delete gets its own `expires_at` one TTL from now (the shortest of its tags', else `DEFAULT_TTL_HOURS`, else a week) — a per-post date outranks every tag rule. A revision whose own `expires_at` has passed is restored with a new one the same way
- **Expiry removes the attachments only the expired post embedded**, as a delete always did; an expired digest's images stayed on disk for good. Attachments other posts still embed, and files never embedded, stay

---

## [1.24.1] — 2026-10-31

### Security
- **Rotating an API key now signs out the browsers it was pasted into.** A pasted-key session stayed valid as long as a key of that *name* existed, so rotating a leaked key's value left every session made from it working. Sessions now carry a fingerprint of the key (an HMAC, never the key) and stop working when the value changes. Sessions made before this release are signed out once
- **The live event stream re-checks its credentials** at every keepalive (30 s), so a revoked or rotated key, or an expired session, stops receiving changes instead of streaming until it disconnects

### Fixed
- **A long non-ASCII title no longer fails to save.** Titles were capped at 180 characters, but filenames are capped at 255 *bytes*: 100 emoji crashed the create with "File name too long". Titles and attachment names are now also capped at 200 bytes
- **Renaming a tag onto one that has its own TTL/retention config** raised after every file was already retagged, leaving files and index out of step with nothing committed. The target tag's config now wins
- **An external edit that drops a note's `id:` line keeps its id.** Pasting over a whole note in Obsidian gave it a fresh id (breaking every `#id` link to it) and left a second index row on the same file until restart. A hand-changed id no longer leaves the old row behind either
- **Vault history no longer tracks dot-entries.** `.obsidian/` (including plugin code) was committed and swept into ordinary post commits; with Obsidian's "move to Obsidian trash", a delete was recorded as a move into `.trash/` and the changelog read it as an edit. Every dot-entry is excluded, the ones already tracked are untracked once at startup (files stay on disk), and the changelog and deleted-posts scan skip them
- **The web UI painted `[[links]]` as broken on some page loads**: the feed and the link index loaded in parallel, and a feed that answered first rendered every link on the page unresolved for good. The feed still loads at once but paints after the link index, and so does the feed after an undo-delete
- **A huge search is bounded**: neither transport limits `search`, and a pasted document became one full-text query of thousands of terms. It is capped at 64
- Background loop failures (cleanup, watcher) are logged with their traceback
- Test reliability: the oversized-MCP-body test no longer depends on another test having run the app lifespan, and browser tests wait for rendered content instead of fixed sleeps

---

## [1.24.0] — 2026-10-31

### Added
- **Read one section of a post.** `get_post` (and `GET /posts/{id}`) takes `section` — a heading, or a `Parent > Heading` path — and returns only that section, subsections included; `outline=true` lists every heading with its size, with `content` narrowed to the text before the first heading. A long post (the largest are 30–80 KB) no longer has to be read whole to answer one question, and a semantic search `match` names the section to ask for. An unknown or ambiguous heading is refused with the list of paths. A section read's `content` is only that section, so the tool description steers changes to `edit_post`

### Fixed
- **A search `match` that only repeats the excerpt is now `null`.** About a quarter of matches on the production vault were hits in a post's opening — the same text as the excerpt, sent twice. A keyword match counts as a repeat when the excerpt already shows the hit; a semantic one when its section starts at the top of the post
- **A semantic `match`'s heading keeps its `>` separators** (`Setup > Backups: …`, was `Setup Backups: …`) and a `#` in a heading (`C#`), so it can be passed back as `get_post`'s `section`

---

## [1.23.1] — 2026-10-31

### Fixed
- **`/posts/{id}/related` and the `similar` field on publish are about 45× faster and judge the whole post.** Both embedded the post's title and body as one query: about 240 ms with the model warm, a cold model load on top when it wasn't, and only as much of the post as fits the model's input window (the opening of a long post). The query is now the mean of the post's stored section vectors — no model call (~5 ms), every section counted. On the production vault the Master Document stopped showing up as "related" to unrelated posts. A post whose stored sections don't match its text yet (a failed embedding sync) still falls back to embedding the text

### Changed
- Dependencies: fastmcp 4.1.4, mcp 2.3.0, httpx2 2.16.0, pydantic-settings 2.16.2, sse-starlette 3.6.0, ruff 0.17.3; the Docker image builds with uv 0.13.6 and CI uses setup-uv 10.3.2

---

## [1.23.0] — 2026-10-29

### Added
- **Search results quote the passage that matched.** A summary from a search (`list_posts`, MCP's default, or `GET /posts?search=…&summary=true`) now carries `match`: the keyword hit in the body with a little context, or for semantic search the closest section as `Heading: text`; hybrid prefers the keyword passage. The excerpt only ever showed a post's opening, so an agent often had to fetch a post just to see whether it was relevant. `match` is `null` when only the title or tags matched, and absent from full-content listings

---

## [1.22.4] — 2026-10-29

### Fixed
- **Summary listings and keyword search are about 3× faster.** Excerpts were built by running six regexes over each post's whole body to keep 240 characters, which made a page of summaries slower than the same page with full bodies; only the head of the body is scanned now, with the same result
- **Backlinks are about 6× faster** (`get_backlinks`, and the link half of `/posts/{id}/related`): posts that cannot link to the target are skipped before their links are parsed, and code spans are blanked without a per-character loop
- **`lint` and `/posts/deleted` no longer take seconds on every call.** Finding deleted posts ran about three git processes per deletion each time (4–7s on a vault with ~110 deletions); the scan is now cached and extended with only the commits since, the parent sha comes from the same `git log`, and every old revision is read in one `git cat-file --batch`

---

## [1.22.3] — 2026-10-25

### Changed
- Dependencies: fastembed 0.8.1, httpx2 2.13.1, sse-starlette 3.5.0, fastmcp ≥ 4.0.10 (already locked), ruff 0.16.9; the Docker image builds with uv 0.13.5 and CI uses setup-uv 10.3.0

---

## [1.22.2] — 2026-10-24

### Fixed
- On a phone, the search-mode menu (shown once semantic search is on) cropped its label to "Hy…"; it now shows "Keyword", "Semantic" or "Hybrid" in full, like the sort menu beside it
- Changing the tag, folder or search while the next page was still loading could leave the new feed stuck on its first page behind a "Couldn’t load more posts" Retry
- Docs: `stability.md` listed 26 MCP tools and missed `get_related` and five REST routes (`/posts/{id}/related`, `/embeddings`, `/embeddings/backfill`, `/health`, `/id/{id}`); `recovery.md` dropped its v0.2.0-era caveats and now names the `external delete` commit and `keep_last` expiries; `usage.md` points agents at `append_post`/`edit_post` and `if_match`, and at tag-restricted keys to keep them off #0

---

## [1.22.1] — 2026-10-23

### Fixed
- **The memory floor after the embedding model unloads should no longer creep up** (relay #198 B-14). On a host with transparent huge pages set to `always`, the kernel rebuilt freed model memory into huge pages still charged to relay, and the unloaded floor rose from ~200MB to ~850MB over a week. relay now opts its own process out of huge pages at startup
- Writes no longer load the ~570MB embedding model when every chunk is already embedded, and digest-type posts (`digest`, `news`, `briefing`, …) no longer load it at all for the advisory `similar` check
- Reference `docker-compose.yml` sets `init: true`, so orphaned child processes are reaped instead of piling up as zombies
- Docs: `api.md` described SSE reconnect as new-posts-only and semantic search as incompatible with tag/folder filters (both long fixed), and missed `/posts/{id}/related`; `mcp.md` said 26 tools (27); `tui.md` named the wrong default palette; a dead link to the stdio bridge. Setup, API, MCP and auth docs are about a third shorter, and a test now catches links to headings that no longer exist

### Changed
- Vault lint's single 260-line pass is split into one function per rule group; reports are unchanged (verified identical against the previous implementation)

---

## [1.22.0] — 2026-10-11

### Added
- **Keep only the newest N posts per tag** (`keep_last`, relay #198 B-2): set it from a tag's clock button, the TUI's `c`, `POST /tags/{tag}/config` or MCP `set_tag_config`; the cleanup sweep expires older posts (restorable while history is on). The web form says how many posts a limit will expire before you save

### Fixed
- The TUI tag dialog opened empty, so saving one rule cleared the others; it now opens on the current config
- A `tags.yml` count of `yes` or `2.9` loaded as 1 or 2; non-whole numbers are now skipped with a warning
- Docs: reference `docker-compose.yml` pin moves to `1.22`

---

## [1.21.1] — 2026-10-11

### Changed
- **No more "Load more" bar.** It sat under the scrolling list the whole time — 51px of a phone screen — while scrolling already loaded the next page. The feed now ends in a status line that scrolls with it: "Loading…" while a page arrives, "All N posts" (or "All N matching posts" for a search) once everything is shown
- Sort menu on phones: the label no longer touches its arrow; the end of the feed has room to breathe

### Fixed
- A first page too short to scroll (a tall screen, a grid of one-line notes) could only be continued with the button; the feed now keeps loading until the screen is full
- A page that failed to load left the feed silently stuck; it now says so and offers **Retry**

---

## [1.21.0] — 2026-10-11

The visual direction from the web UI review (relay #198, B-13).

### Changed
- **A reading face for prose**: paragraphs, list items and quotes are set in IBM Plex Sans, on a 15/18/22 scale, in a column of about 75 characters; IBM Plex Mono stays for everything else — the interface, titles, headings, tables and code. The post view is sized to that column instead of 1320px
- **Sentence case** throughout: the 24 places that shouted in tracked-out capitals (buttons, tabs, section titles, badges) now don't; only file extensions stay upper-case
- **Card previews end on whole lines** — the opening block, a paragraph cut at three lines with an ellipsis, a list at three items — instead of a pixel cut faded out; list cards keep a readable line length on wide screens
- **Each writer has a mark**: a small swatch in one of the theme's accents, the same on cards, in History and in Recent activity
- The master document's badge is the card's label rather than a second box inside it
- **Ayu Dark** borders are a step stronger (its gutter grey over the card background); `ui.line` all but vanished against the cards
- The master document's star and chevron are drawn icons (the typed `▾` read as a dot at badge size)
- The terminal UI's Ayu Dark palette gets the same stronger border
- The theme gallery (docs/themes.md) is regenerated, and `scripts/theme_gallery.py` now also generates the README's browser screenshot

### Added
- **Similar posts after Publish**: when a new post reads like one already in the vault (semantic search on), the confirmation offers to open it — the server's advisory `similar` list, which the UI used to drop

### Fixed
- MCP `get_post_history`'s description lists the `author` field added in 1.20.0
- The secondary accents (`--accent-2`, `--accent-3`), now carrying identity in small text, are held to the 4.5:1 contrast floor in every theme by test
- Docs: the reference `docker-compose.yml` pin moves to `1.21`

---

## [1.20.0] — 2026-10-10

The web UI review (relay #198, B-13): what the API already knew about a post — who wrote it, what changed, what reads alike — is now in the browser, along with writing aids and a quick switcher.

### Added
- **Who wrote it**: cards and the post view name the writer of the current version (`updated_by`); clicking it lists that writer's posts. History names the writer of each revision — `GET /posts/{id}/history` and MCP `get_post_history` gain `author`, the same identity `/changes` records
- **Recent activity** in the status panel: the latest changes from `/changes`, each opening its post (with a way back to the panel)
- **Related, not linked** under a post when semantic search is on (`/posts/{id}/related`)
- **Quick switcher** (`Ctrl/Cmd-K`): jump to a post by title or `#id`. `/` focuses search, `n` starts a post
- **Writing aids** in New Post and Edit: `[[` completes a post title, `#` a post id, Tags complete from the vault; a **Preview** toggle; an unpublished post is kept in the browser until it is published, discarded, or you disconnect
- **Outline**: long posts list their sections beside the text on wide screens

### Changed
- The master document's card is one line until opened
- Grid tiles size to their content (up to 340px) and line up within a row, instead of a fixed 340px of mostly empty space
- On a phone, the drawer button leads the header and New Post is a square `+`
- The status panel shows semantic search once — as a Health row with its switch while off, as a section once on

### Fixed
- A post opening on a heading that isn't its title (say `## Part 1`) lost that heading in cards and the post view; only a heading that restates the title is dropped now, punctuation the filename lost included
- A post opened from a link (`/id/N`) could render before the app knew semantic search was on
- Docs: the reference `docker-compose.yml` pin moves to `1.20`

---

## [1.19.0] — 2026-10-10

A full audit of the web UI: every finding reproduced in Chromium first, fixed, and pinned by a browser test that was seen to fail without the fix.

### Fixed
- **Saving an edit could silently overwrite a change made elsewhere** (an Obsidian save, an agent) while the form was open — even when only Tags was touched. Saves now send `if_match`; a conflict is refused with a note, and a second Save overwrites deliberately
- **Back left the app** instead of closing an open post (the first post opened pushed no history entry), and Back/Forward onto the master document (#0) closed the modal
- An **expired session** left every request failing in place ("Invalid API key"); any 401, or a refused live stream, now returns to the login card with a reason
- The **live stream stayed filtered by the previous tag** after picking a folder or renaming the active tag, so new posts never appeared
- **Load more** repeated or skipped a post after a live insert or delete
- A **wikilink hover preview** could stick on screen over every later modal; previews also showed raw `Title|alias` syntax
- Deleting or restoring on the **Tree tab** switched the sidebar to the tag list
- Clicking a **link inside a feed card** opened the card's post too; **external links** replaced the app tab (they now open a new one)
- **History**: a slow revision could overwrite the one picked after it, Restore button included
- **New Post**: re-clicking the button discarded the draft unasked; an empty body failed silently
- The sidebar's **+ new tag** did nothing (since 1.6.0: it posted an empty config, which the server reads as "remove"); it now starts a post carrying the tag
- Pressing **`e`** to edit typed an "e" into the post's title
- Editing the master document lost its pinned layout; it no longer offers a Delete the server always refuses
- A tag named **"all"** lit two sidebar rows; the **copy** button threw on plain-HTTP deployments (no Clipboard API — it now falls back); blocked browser storage stopped the app from loading; the signed-out page kept a live sidebar and read "offline"

### Added
- **Keyboard and screen-reader access**: every modal is a real dialog (focus moves in, Tab stays inside, focus returns on close); tag rows and card titles are reachable by Tab; `prefers-reduced-motion` is honoured everywhere
- **Delete with Undo** (when vault history is on) instead of a confirm box; failures show inline or in a toast instead of `alert()`
- **Search scope chip**: the active tag or folder is shown beside the search box, and an empty result offers to search everything
- `GET /tags` and MCP `list_tags` return each tag's expiry config (`ttl_hours`, `expires_at`; `null` when unset); the expiry form opens pre-filled, can remove an expiry, and tags that expire their posts keep their clock icon visible

### Changed
- New Post is a modal sharing Edit's layout; long titles keep their row (tags wrap beneath); tag pills are muted so links stand out; sources show as a hostname; dates older than 30 days show as dates; the phone search field gets its own row; the reading column also holds backlinks and the editor; headings use the UI's monospace face; the status panel shows semantic search in one line when it is off
- Web UI code: modal plumbing in one place (`wireModal`), shared DOM helpers and link index, no dead code — about 400 lines lighter
- Docs: README and usage guide describe the browser UI's behaviour; CLAUDE.md's browser section condensed; the reference `docker-compose.yml` pin moves to `1.19` (it had been left at `1.15`)

---

## [1.18.1] — 2026-10-05

### Fixed
- **Dragging a bottom sheet down refreshed the page on iOS Safari.** The sheet's touch handlers were passive, so the downward pan also chained to the document, and at the top of the page Safari read it as pull-to-refresh: the whole app slid down under the sheet and reloaded. The drag now claims the gesture (`preventDefault` on a non-passive `touchmove`), and so does the dimmed backdrop above the sheet, for all six sheets. Covered by `test_a_drag_never_reaches_the_page`

---

## [1.18.0] — 2026-09-28

Tables that read on a phone, a theme gallery, a complete docs index, and a second deep pass over the UI.

### Fixed
- **Tables** were laid out with `table-layout: fixed` — every column the same width whatever its content (a 166px "#" beside a crushed description on desktop; on a phone words broken mid-word, "Componen/t", and ten columns reduced to one letter per line), cells middle-aligned so short ones looked empty, and a clipped last column with nothing to say the table scrolled. Tables now size columns to their content, never break a word (URLs excepted), align cells to the top, and — in feed cards as well as the modal — scroll inside a box whose edge shadows show there is more. Paths in cell code wrap at their `/`, `.`, `_` joints (`<wbr>`, so copied commands stay exact), and prose columns keep a 10em floor so an overflowing table scrolls instead of crushing them
- Every image-less feed card lost 14px of body width to a column gap reserved for a thumbnail it didn't have
- Grid view on a phone kept the 340px uniform tile height in a single column — a one-line post became a screen-tall card
- A failed login (wrong key, network error, OIDC denial) was reported in a blocking `alert()` and left nothing on the page; it now shows inline under the form
- The history panel's "Restore this version" was a full-width grey button that read as a text field; it now looks like the action it is

### Added
- **docs/themes.md**: all twenty-four themes with screenshots, grouped as in the picker, and their TUI palette names. `scripts/theme_gallery.py` regenerates the page and its screenshots from `theme.js`
- README: a complete, grouped docs index (every `docs/` page, plus CHANGELOG, CONTRIBUTING, SECURITY, CLAUDE.md), enforced by `tests/test_docs_index.py`; corrected the sample vault description

### Changed
- CLAUDE.md rewritten and condensed (372 → ~155 lines): every rule and its reason kept, incident narratives dropped, updated for errors.py, icons, tables, themes and the docs index

---

## [1.17.0] — 2026-09-28

Four more themes, the ones the 1.16.2 review named as the notable remaining gaps.

### Added
- **GitHub Dark** and **GitHub Light** (Primer "default"), grouped as a GitHub family in the picker: cards on `canvas.default` over `canvas.inset` (dark) / `canvas.subtle` (light), as github.com lays them out. Light's chips step one Primer scale down (purple-6, pink-6) — `done.fg`/`sponsors.fg` are under AA on their own tint. No contrast exceptions
- **Ayu Dark**: `editor.bg` cards on `common.bg`, the gold `common.accent`. Its brightest grey (the gutter, 3.99:1) is recorded in `TEXT_ROLE_EXCEPTIONS` as its muted tone
- **Night Owl**: the editor navy on the inactive-tab tone, periwinkle accent. Its UI grey (4.29:1) is recorded the same way
- All four as TUI palettes too (`RELAY_PALETTE=github-dark|github-light|ayu-dark|night-owl`); twenty-four themes in all

---

## [1.16.2] — 2026-09-28

Theme review: every theme rendered and compared against its upstream palette, and a contrast audit of the small-text roles no test covered. Across those roles, 48 pairs sat below WCAG AA in the 17 themes; 19 remain in 20, each a documented limit of its palette.

### Added
- Three themes: **Rosé Pine** (main), **One Dark** and **Kanagawa** (wave), each built from its own palette, in the browser UI and as TUI palettes (`RELAY_PALETTE=rose-pine|one-dark|kanagawa`). Considered and rejected: Rosé Pine Dawn and Everforest Light — their own text colours sit at or below the 7:1 body floor, and most of their accents under AA
- `test_small_text_roles_clear_aa`: muted text (on cards and on the sidebar canvas), accent text on cards and tag pills, red/green text, and hovered primary buttons must clear 4.5:1; palette limits are recorded with their measured value in `TEXT_ROLE_EXCEPTIONS`

### Fixed
- Muted text (timestamps, meta, placeholders, sidebar labels) was below AA in twelve themes — Relay Dark, the default, at 2.51:1. Raised by moving to the next tone of each palette's own ramp (Catppuccin overlay2/subtext1, Gruvbox fg4/fg3, Everforest grey2, Solarized base0/base01, Tokyo Night dark5); Dracula, Tokyo Night and Solarized Light remain recorded where the palette has nothing brighter
- Hovered primary buttons were unreadable in six themes (Catppuccin Latte 2.81:1, Nord 3.10, Relay Light and both Solarized 3.32, Gruvbox Light 3.33); each hover now uses a palette member that clears AA under the button text
- Relay Light: the accent moves to a deeper amber (#935305) with white button text — as link and tag text it was 4.16:1 on white and 3.55 on its pill
- Tag pills below AA in Catppuccin Latte/Frappé, Dracula and Gruvbox Light now sit on a fill the accent reads on
- The "expires in…" card label used the hover colour as text; it now uses the accent
- Solarized: cards are framed on base03 — Solarized's own background — with base02 borders; the base01 borders (5:1 on Light, 2.4:1 on Dark) outlined every card far harder than any other theme. The block's "nothing mixed in" claim is corrected to name the tag fills that are
- Dracula and Everforest were a single flat colour; the canvas now uses each palette's darker step (Dracula BGDark, Everforest bg_dim) so cards read as raised
- Theme picker: the eight single themes get a "More" heading, and the menu uses up to 80vh so most of the list shows without scrolling
- TUI palettes: stale headers and comments from another project ("tuidash", "Ghostfolio stat cells", "> +10 %") and the empty sections left when unused keys were removed in 1.16.0 are gone; `docs/tui.md` now lists every palette

---

## [1.16.1] — 2026-09-28

Web-UI audit: every screen captured at desktop and phone size against a seeded vault (long titles, many tags, code, tables, images, broken links, unicode), plus a read of the UI code.

### Fixed
- The sidebar's "all" count summed tag counts (Tags) or folder counts (Tree) — 44 and 27 for a 28-post vault. Both now count posts
- A slow feed response could land after a newer one and repaint stale results (e.g. clearing a search while it was still loading); two overlapping "load more" requests could append the same page twice
- Live posts arriving while a search or folder filter is active are no longer inserted into results they may not match — they go through the "new posts" pill, which reloads with the filters applied
- Every emoji/rare-glyph icon (card Edit/Delete, post-modal History/Edit/Delete, Attach, Restore, Preview, media count, file and attachment-link glyphs) rendered as a blank box without an emoji font; all are drawn SVGs now, in one style, following the theme colour
- Attachment images in the post modal sat at the panel's left edge instead of in the reading column
- Ordered-list numbers were clipped in feed cards (`1.` showed as `.`) and hung outside the modal's text column
- The Files tab left the post feed's search/sort/view controls live over a hidden feed
- A search with no hits said "No posts yet"; it now names the query
- Single-key shortcuts fired with Ctrl/Cmd/Alt held (Ctrl+J moved the feed selection) and while a `<select>` had focus
- Renaming the active tag to a name the server normalises (e.g. with spaces) left the feed filtered on the raw input

### Changed
- Blockquotes use body-coloured italic text instead of `--muted`, which sat below the body contrast floor
- Secondary Cancel buttons use body text colour — `--muted` read as disabled beside the primary button
- The `j / k` separator in the shortcuts panel is vertically centred
- Docs: docs/recovery.md and docs/usage.md name the History and Attach buttons instead of the emoji they used to carry

---

## [1.16.0] — 2026-09-27

Full-scope audit: security fixes first, then bugs, then a leaner codebase (≈600 fewer lines of application code).

### Security
- `GET`/`DELETE /attachments/<path>` (and MCP `get_attachment`/`delete_attachment`) resolved *any* vault file. A path-form delete could unlink a post — the master document included — around every post-level check and scope rule; a read could return `.obsidian/` plugin config. Attachments now never resolve to a `.md` file, a dotfile, or anything under a dot-directory
- A browser session minted by pasting a named key outlived that key: removing it from `RELAY_API_KEYS` left the cookie valid for up to 30 days. Key sessions are now checked against the configured keys on every request (and no longer get locked out by `OIDC_ALLOWED_SUBS`, which never applied to them)
- MCP: a token with no derivable identity now fails closed instead of running the tool with `actor=None`, which every scope check exempts
- `add_attachment` checks the caller's scope before fetching a `source_url` or claiming an upload slot — a denied key could still make the server fetch
- SSRF guard: also blocks `0.0.0.0/8` and IPv4 addresses tunnelled in 6to4/Teredo
- Control characters (NUL included) in a title or attachment name are stripped instead of 500ing every file operation

### Fixed
- **TTL sweep deleted the wrong posts**: per-tag expiry matched tags with an unescaped `LIKE`, and `_` is a legal tag character — a TTL on `my_notes` also expired posts tagged `my-notes`. Tag rename had the same bug (and read its rows outside the write lock)
- An externally deleted note (Obsidian) left its embedding chunks behind until restart
- Attaching a file to a post appends its `![[embed]]` through the etag-guarded `append_post` path (history action `append`, was `update`) instead of rewriting the body from a read taken before the upload — an edit landing mid-upload is no longer overwritten
- Renaming a post rewrote `[[links]]` in other posts without streaming those posts over SSE, so live clients kept the old link text
- `/events?tag=News` never matched (tags are stored lowercase), and every distinct tag ever subscribed to stayed in memory
- Malformed `RELAY_API_KEYS`/`RELAY_API_KEY_SCOPES` entries logged a warning on every authenticated request; both are now parsed once per value

### Changed
- One error hierarchy (`relay/errors.py`): each error carries its HTTP status and message, mapped once by a FastAPI exception handler and once by an MCP tool decorator, replacing ~70 hand-written translations. Every status code is unchanged; wording is lightly normalised (MCP error strings lost their trailing period, not-found errors name the post id), and `ConcurrentModification`'s 409 still carries `current`. MCP `set_tag_config` with an empty tag now returns an `error` result instead of raising
- Docs: README's MCP tool count (25 → 27), `get_related` added to docs/mcp.md's tool table, docs/recovery.md's commit-message table lists every post action, and docs/api.md/auth.md describe the attachment-resolution and key-session rules above
- Removed dead code (`auth.bearer_matches`, `auth.revoke_session`, `Settings.mcp_resource_url`, an unused upload-slot field, unused TUI palette constants) and merged duplicate helpers (tag normalisation ×4, tag sentinel encoding, properties decoding, fenced-code regex ×3, `HistoryUnavailable` ×2, backlink computation ×2)

---

## [1.15.0] — 2026-09-20

Per-key scope, surfaced (relay #198, B-8 follow-up): `GET /status` gains a `caller` field, and the browser UI and TUI both use it so a restricted key finds out up front instead of from a rejected write.

### Added
- `GET /status` and the MCP `get_status` tool gain `caller: {mode, tags}` — the authenticated key's own effective scope, threaded through from the already-resolved `Actor` at the auth boundary. REST and MCP share one `status.build(db, actor=...)` implementation
- Browser UI: the status panel's new "Access" section always shows the caller's scope. `+ New Post` hides outright for a read-only key. The compose Publish button and the shared `buildEditForm` Save button (standalone Edit modal + vault-lint pane) validate the Tags field live against a write-restricted key's allowed set — the exact ALL-of/non-empty rule the server enforces, mirrored client-side. The server remains the only real enforcement point; every existing error path stays in place as a fallback
- TUI: fetches scope on startup and shows it in the header next to the live/offline dot (`read-only`, or `write:tag1,tag2`; nothing for full access). A read-only key blocks `n`/`e`/`d` locally with a toast instead of attempting a write the server would reject. A tag-restricted key is deliberately not validated client-side in the TUI — an out-of-scope write still reaches the server and surfaces via the existing error toast
- `docs/auth.md` (new page, alongside this release): documents `RELAY_API_KEYS`/`RELAY_API_KEY_SCOPES` and how both clients surface scope — closes a real gap where neither had any operator-facing docs before this, only CLAUDE.md's internals writeup. Also fixes two stale "not yet shipped" references to per-agent identity in `docs/api.md`/`docs/mcp.md` that predated B-7 by two releases

### Fixed
- Two races only a real browser could catch, found by CI's actual Chromium run (not reproducible in a sandbox missing system libraries): scope resolves asynchronously after login, and the compose Publish gate treated "not yet resolved" the same as "full access" — briefly leaving it enabled during that window, and never handling read mode at all. Now defaults to disabled-until-known and is re-evaluated once the fetch actually resolves

---

## [1.14.0] — 2026-09-19

Per-key scopes (relay #198, B-8): the authorization half of B-7's identity work — read-only and write-restricted-to-tags API keys, on both REST and MCP. A pre-release audit of the diff found and fixed four real gaps before this ever shipped, listed under Fixed below.

### Added
- `RELAY_API_KEY_SCOPES` (`name:mode[:tags]`, comma-separated) — `read` (read-only), `write:tag1+tag2` (write-restricted to those vault tags, checked ALL-of: every tag on a post/attachment, not just one), or `full` (explicit full access, same as omitting the entry). A name absent from this variable is full access, so every key deployed before this release keeps behaving exactly as it did
- REST: a coarse read/write gate in `auth.require_api_key` covers every write route with no per-route wiring; a shared service-layer check (`service.ScopeDenied`, `_require_write_scope`/`_require_full_access`) enforces the tag restriction on `create_post`, `update_post`/`edit_post`/`append_post`/`delete_post`, `restore_post`, and `add_attachment`/`delete_attachment` (an attachment inherits its owning post's tags)
- MCP: fastmcp's `AuthMiddleware`/`restrict_tag` gates the 13 write tools by a `write` scope, granted per-key instead of the previous uniform scope — a read-only key's `tools/list` now silently omits every write tool instead of erroring on a call. The same service-layer tag check backs the fine-grained restriction, so REST and MCP share one enforcement point, not two
- `rename_tag`, `set_tag_config`, and the embeddings toggle/backfill require full access outright — none of them has a single owning tag a restricted key could be checked against

### Fixed
- The web UI's paste-login (`POST /session`) used to mint a full-access session cookie regardless of which key was pasted — a read-only or tag-scoped key holder could get full access through the browser. Now resolves the pasted key's actual identity and scope into the session
- Found in a pre-release audit, before any of these were live: (1) `add_attachment`'s `folder`-only branch was scope-checking the caller-supplied `tags` value instead of the actual target folder, letting a tag-restricted key write into any folder by pairing an in-scope `tags` value with an unrelated `folder`; (2) a mixed-case tag in `RELAY_API_KEY_SCOPES` (e.g. `write:News`) failed the lowercase-only validation and was silently dropped — leaving the key at full access instead of the intended restriction, since a config parse failure and "no entry" look identical; (3) `RELAY_API_KEY_SCOPES` had no guard against scoping the reserved `apikey` name, unlike `RELAY_API_KEYS`, so an `apikey:read` entry would silently restrict the break-glass primary key; (4) `mcp_server._current_actor()` returning `None` (a "shouldn't happen" case, documented as such) now also skips scope enforcement, not just provenance — confirmed unreachable via any current auth path, hardened with a loud error log rather than left silent

---

## [1.13.1] — 2026-09-18

Found deploying 1.13.0 to bespin, within minutes: relay crash-looped on startup with `sqlite3.OperationalError: no such column: updated_by`.

### Fixed
- `CREATE INDEX idx_posts_updated_by` lived in the same `executescript` as `CREATE TABLE IF NOT EXISTS posts`, which is a no-op against an *existing* table — so on an in-place upgrade the index statement ran before the `ALTER TABLE posts ADD COLUMN updated_by` migration below it had added the column. Never caught locally: every test starts from an empty `index.db`, where the fresh `CREATE TABLE` already includes the column, so no test ever exercised the upgrade-an-existing-database path. Moved the index creation to after the `ALTER TABLE`, and added `tests/test_database.py` (seeds the pre-migration schema by hand, upgrades it in place) so this class of bug — a new column's index outrunning its own migration — can't reach production silently again

---

## [1.13.0] — 2026-09-18

Per-agent identity and provenance (relay #198, B-7): a shared vault written by multiple agents plus a human finally has an answer to "who changed this."

### Added
- `RELAY_API_KEYS` — named bearer keys (`name:key,...`) alongside the primary `API_KEY`, each resolving to its own identity for attribution. A malformed entry, one colliding with the reserved `apikey` name, or a duplicate is skipped with a warning, not a startup failure
- Every authenticated write now threads that identity through: the git commit's real `--author` field (the committer stays the pinned `relay <relay@localhost>` identity), the `changes` table's `author` column (previously always `NULL`), and a new `updated_by` front-matter key on posts — relay's 7th reserved field, set on create and overwritten on update
- `GET /changes` / `list_changes` and `GET /posts` / `list_posts` (REST + MCP, keyword/semantic/hybrid alike) gain an `?author=`/`author=` filter
- MCP tool calls resolve identity via fastmcp's `get_access_token()` — the static-bearer path uses the matched key's name; MCP OAuth (PocketID) prefers the user's `email` claim over their opaque `sub` for readability
- A mechanical side-effect write that isn't really "by" whoever triggered it (a tag rename's bulk rewrite, an inbound-wikilink retarget on someone else's post, a restore with no actor) carries `updated_by` over from the existing value rather than clobbering it to `None`

Per-key scopes (write-only to certain tags, read-only keys) are explicitly deferred — this release is identity/provenance only, not authorization; see relay #198's own backlog for the scoping fast-follow.

---

## [1.12.0] — 2026-09-18

`MCP_OAUTH_ENABLED` now runs on fastmcp's `OIDCProxy`/`MultiAuth` instead of ~820 lines of hand-rolled OAuth 2.1 AS logic (relay #313), passing a dedicated Phase 5 security audit before merge. Live-tested against bespin's real PocketID after deploying: two more bugs found and fixed that the mock-IdP audit couldn't have caught (a PocketID scope/resource mismatch on `/authorize`, and the upstream-echoed scope leaking into relay's own token claim), plus rate limiting on `/register`/`/authorize` closed at the reverse-proxy layer. Full history in relay #313; what fastmcp 4.x unlocks beyond OAuth itself (a Skills provider, scope-based auth middleware, a built-in rate limiter, CIMD) is summarized in relay #198.

---

## [1.11.0] — 2026-09-15

MCP OAuth gains a per-client consent gate closing a confused-deputy gap in the existing hand-rolled Authorization Server (relay #313) — designed, then caught self-approvable by its own pre-merge security audit, fixed, and verified against production by simulating the attack live before shipping. Also: digest/news posts stop dominating semantic search, a `related` MCP tool, and subdomain-wildcard support for the OAuth redirect-host allowlist.

### Added
- Digest/news/briefing-shaped posts (`folders.DISPOSABLE_TAGS`) are excluded from embedding entirely (relay #198, O-4) — months of near-identical dated snapshots were dominating similarity ranking. `/status`'s `embeddings` gains `posts_excluded`, subtracted out of `posts_missing` so the exclusion doesn't read as a failure; `lint_vault`'s `zero_chunks` no longer flags them either, since it reuses the same `vectors.unembedded_post_ids`
- `GET /posts/{id}/related` / `get_related` MCP tool (relay #198, N-7): posts similar by embedding that aren't already cross-linked in either direction — an automatic to-do list of missing `[[wikilinks]]`. 503/errors if embeddings aren't enabled
- `POST /posts` / `publish_post`'s response gains `similar` (relay #198, N-7): an advisory duplicate-guard listing existing posts close enough to be worth a glance. Always empty without embeddings enabled, and never blocks or slows the publish — a lookup failure is logged and swallowed, same as `sync_post_chunks`'s own never-raises guarantee
- Per-client consent gate for MCP OAuth (relay #313): a DCR client relay hasn't seen a human approve is now routed through a new, unauthenticated `GET/POST /mcp/oauth/consent` page before ever reaching the IdP, closing a confused-deputy gap where the IdP's own skip-consent behavior let *any* relay-registered client — attacker's or legitimate — ride an already-authenticated IdP session with zero prompt. A signed, `__Host-`/`Secure`/`HttpOnly`/`SameSite=Lax` cookie binds the browser that viewed the prompt to the one that submits it. Approval is granted only after the IdP login actually completes and the identity clears the allowlist — not on the consent click itself — so a client can't be self-approved by registering it and clicking through its own prompt with no real login at all
- `MCP_ALLOWED_REDIRECT_HOSTS` accepts `*.domain` subdomain-wildcard entries (default gains `*.mistral.ai`), for a connector whose OAuth callback host varies by subdomain. Dot-boundary suffix matching only — never a bare substring check, which would also accept `evilmistral.ai` — and a wildcard entry doesn't cover its own bare apex

---

## [1.10.4] — 2026-09-14

A second real-vault run of `lint_vault` found `h1_title_mismatch` false-positiving on ~20 of 32 findings, plus duplicate findings for a repeated broken ref. Root-caused, fixed, and used as the occasion for a full audit of every lint-adjacent file touched this cycle (relay #198, N-5 follow-up round 2).

### Added
- `wikilink_to_filename` — a *plain* `[[...]]` wikilink whose target is a filename (should be an embed or attachment) is its own warning, not `broken_link`
- `LintFinding.occurrences` — the four link rules now report one finding per distinct broken target per post, not one per mention; the lint panel shows a `(×N)` suffix when it's above 1
- `link_to_deleted_post` is suppressed when the deleted post carried a rotation tag (`digest`, etc.) at deletion time — read from its last revision — since a link to a routinely-rotated post is expected to keep "breaking" forever

### Fixed
- `h1_title_mismatch`: the H1-vs-title comparison stripped inline code spans from the H1 with blanks but never touched the title, so any H1 containing backticked text (a real, common style) always compared unequal — reported drift on ~20 of 32 findings in one real vault, none of them genuine. Now compares with backticks removed (not blanked) on both sides and displays the literal raw H1 in `detail`, which used to show the corrupted blanked form
- The lint panel's `RULE_LABELS` map and the `lint_vault` MCP description hadn't been updated for the last two rounds' new rules — findings for `h1_missing`/`broken_attachment_embed` rendered with a raw rule id and no filter chip
- `edit-form.js`'s broken-link highlighter (independent of `lint_vault`, found during the audit) never excluded `![[embeds]]` or fenced/inline code — a valid image embed painted red, and a post documenting relay's own `[[wikilink]]` syntax highlighted its own examples. Now shares the same code-span exclusion (`util.js`'s `CODE_SPAN_RE`, also adopted by `main.js`) and skips embeds outright

---

## [1.10.3] — 2026-09-14

`lint_vault`'s first run against a real 132-post vault produced ~230 findings, ~70% false positives, all on `broken_link` — relay #198's N-5 follow-up (L-1..L-8).

### Added
- `broken_attachment_embed` — a dangling `![[file]]` embed, split out of `broken_link` since the fix is different (it points at a file, not a post)
- `h1_missing` — a post with no H1 at all, split out of `h1_title_mismatch` (which now only fires when an H1 is present but drifted from the title)

### Fixed
- `relay.links.extract_links` and `lint.py`'s H1 scanner now scan `markdown_scan.strip_code`-ped content (new shared helper): a post documenting relay's own link syntax, or a fenced shell/TOML snippet containing `[[...]]`, no longer gets flagged for its own examples
- The wikilink regex confined every capture group to a single line — a stray, never-closed `[[` in prose used to keep matching across paragraphs looking for the next `]]` anywhere in the file, producing a `match` field up to ~900 characters long
- `![[file.png]]` embeds were resolved against post titles (as `broken_link`) instead of the attachment table — every one of a real vault's 11 attachments was flagged as a broken post link
- A bare `#N` below 10 or above the vault's id high-water mark is no longer treated as a post reference at all — footnote markers, procedure steps and GitHub issue/PR numbers were colliding with real post ids
- `zero_chunks`'s detail text asserted a fenced-code-only body as the cause even when the body was simply empty
- Findings are now ordered by post id throughout — `zero_backlinks` used to be computed in a separate pass and landed grouped at the end regardless of which post each row was about
- `main.js`'s `extractMedia` (feed-card thumbnail picker) had none of `preprocessLinks`'s code-span exclusion — a backticked `` `![[photo.png]]` `` syntax example was promoted to the post's own card thumbnail

---

## [1.10.2] — 2026-09-14

### Fixed
- `lint_vault` and `get_backlinks` worked correctly but were unfindable by keyword search — neither tool's description ever used the word ("lint", "backlinks") that a search for it would use, only the tool's own name did. Audited all 26 MCP tools for the same pattern; these were the only two. Added a regression test scanning every tool's description for its own name's distinctive words.

---

## [1.10.1] — 2026-09-14

### Fixed
- Vault lint's editor pane had no scroll container on mobile — `#lintModal .sm-body` deliberately turns off the body-level scroll every other status-panel modal gets by default so the list and pane can scroll independently, but only `.lm-list` was ever given one. A form tall enough to overflow the pane's share of the sheet (which is most of them, once title/tags/source/expires/content/attachments/Save-Cancel are all present) was silently clipped and unreachable.

---

## [1.10.0] — 2026-09-14

The rules in #0 were enforced from memory — [relay #198](https://github.com/pierdom/relay), N-5. 132 posts and five schedulers writing to them made that untenable.

### Added
- **`GET /lint` / `lint_vault`** — checks the vault against #0's own rules: missing/zero tags, stale Inbox placement, broken `[[wikilinks]]`/`#NNN` refs (and specifically links to a deleted post), H1/title drift, stale hub/plan posts, zero backlinks, unused tag config, zero embedding chunks, and #0's own stated post count. The master document is exempt from every rule except the link checks. `broken_link`/`link_to_deleted_post` findings carry the exact broken text (`match`) for jumping straight to it.
- **Vault lint browser UI** — a two-pane modal (findings list + editor) reached from the status panel, stacking over it the way the history modal stacks over a post. Selecting a finding loads the real post editor, not a preview; saving re-checks the list live and moves to the next thing worth fixing. Broken links are highlighted red in the editor's content field — everywhere the editor appears, since it's one shared implementation.
- The post editor (`edit-form.js`) is now shared between the standalone Edit modal and the lint pane instead of duplicated, with a single dirty-check and discard guard.
- The post modal's existing "← previous post" breadcrumb now also reads "← Vault lint" when opened from there, restoring the same filter and finding on the way back.

### Fixed
- `stale_last_updated` never fired for a hub/plan post created once and never edited again — `updated_at` stays `NULL` until a post's first edit, and the rule only checked that field.
- The editor's unsaved-changes guard only checked the content field — an edit limited to Tags (the lint pane's most common fix) could be silently discarded when switching findings or closing the pane.
- `master_doc_post_count` could match an unrelated number mentioned before #0's actual stated count.
- `zero_backlinks`'s dated-snapshot exemption was missing `daily-digest`/`news-digest`.
- A post opened from the lint pane could leave a stale "← Vault lint" breadcrumb on an unrelated later post, if closed via the browser's native Back button.

---

## [1.9.2] — 2026-09-13

A 5-way parallel audit (concurrency/data-integrity, auth/security, MCP/REST parity, search/embeddings, browser UI/TUI) run the same day as 1.9.0 turned up sixteen confirmed, reproduced defects — K-1 through K-16, tracked in the vault's own known-bugs register. Every one below was verified with a concrete repro or a regression test confirmed to fail against the pre-fix code, not a style nit.

### Fixed — security
- **SSRF guard closed against DNS rebinding** (K-1): `source_url` fetch (`POST /attachments`, `add_attachment`) validated a hostname's resolved IP once, then let httpx/httpcore/anyio resolve it again independently to actually connect — an attacker controlling DNS could answer the two lookups differently, passing a safe IP to the check and a blocked one (loopback, cloud metadata) to the real connection. Fixed with a custom `httpcore.AsyncNetworkBackend` whose `connect_tcp` is the *only* resolution that happens, so the validated address and the connected-to address are always the same lookup.

### Fixed — data integrity & concurrency
- **History-commit race no longer misattributes changelog rows** (K-2): every write path released `vault.write_lock` before calling `history.commit()` (which stages the whole work-tree) — a concurrent writer's own already-written, not-yet-committed file could get swept into another writer's commit, and `changes._ingest` would then record that commit's action for both posts, including the wrong one. `write_lock` now spans the entire write-then-commit sequence on every path (posts, tags, revisions, attachments, the watcher's batch reconcile, TTL cleanup).
- **SSE reconnect no longer has a gap between catch-up and going live** (K-3): the reconnect handler ran its catch-up query to completion, then subscribed — a write landing in that gap was missed by both. `subscribe()` now runs first.
- **`list_changes` clamps `limit`** (K-4): unbounded on a direct or MCP call (`limit=-1` returned the entire changelog; SQLite treats a negative `LIMIT` as unbounded), and `limit=0` looked indistinguishable from "nothing changed." REST was already protected by FastAPI's own `Query` bounds; the underlying function now enforces the same bounds itself.

### Fixed — MCP/REST parity
- **MCP `list_attachments` reports an invalid `folder` cleanly** (K-5) instead of raising uncaught.
- **MCP `rename_tag` reports an invalid existing `tag` argument with an actual message** (K-6) instead of a blank one — `service.rename_tag` raises a message-less exception for this case, and nothing translated it to human words.

### Fixed — search & embeddings
- **The LIKE-fallback search (FTS5 unavailable) escapes `%`/`_`** (K-7) — `search="%"` used to match every post, the same bug class already fixed for `folder`/`tag` filters.
- **A crashed embedding backfill no longer gets stuck reporting `running: true` forever** (K-8) — a `database.connect()` failure (disk error, exceeded busy-timeout, sqlite-vec extension failure) was swallowed without clearing the state, 409-ing every future `POST /embeddings/backfill` until a restart.
- **`get_backend()` no longer has a window where a concurrent unload can hand a caller `None`** (K-9) — closed by capturing the backend into a local exactly once instead of re-reading the (unlocked) module global a second time.
- **A post consisting solely of headings with no body text now still embeds** (K-10) — previously produced zero chunks (same never-searchable impact as an entirely-code-fenced post, just a different cause); a bare heading now falls back to its own title as chunk content.

### Fixed — browser UI & TUI
- **A blocked delete (e.g. the protected master document) no longer looks successful** (K-11) — the delete buttons used the never-throws `apiSend` and unconditionally removed the card; they now use a new `apiSendChecked` and show the failure.
- **The history panel's "vault history is disabled" friendly message is reachable again** (K-12) — its `503` check tested the wrong thing and could never match; `apiFetch` now carries the real status code on its thrown error.
- **Ranked search (`semantic`/`hybrid`) can be combined with a tag/folder filter in the browser UI** (K-14), matching server support shipped in 1.5.0 — five places were still forcibly clearing one or the other.
- **One `innerHTML` sink now escapes its input** (K-15) — not exploitable today, but the one spot in the UI that skipped it.
- **The Textual TUI's SSE reconnect cursor is never stamped with a post id** (K-13) — three call sites confused a post's database id with a `changes.seq`, which could cause an over-wide (not lossy) reconnect replay.

### Removed
- Dead code: `rewirePost` (K-16) and `hasApiKey` in the browser UI (found in a follow-up sweep) — both defined, neither called anywhere.

---

## [1.9.0] — 2026-09-13

Agents started a session by reading the master document and guessing what moved. Git history already recorded every write, but there was no queryable feed of it ([relay #198](https://github.com/pierdom/relay), N-4) — and no cursor able to represent "an existing post changed," which is why SSE reconnect only ever replayed brand-new posts (the September 2026 audit's B-10/G-07).

### Added
- **`GET /changes` / `list_changes`** — the vault changelog, newest first: every create/update/edit/append/delete/restore/tag rename/external edit/external delete/TTL expiry, as `{seq, id, title, action, when, sha, author}`. `since` pages forward from a `seq` or filters by an ISO 8601 timestamp (e.g. "what did the schedulers publish overnight"). `author` is always `null` until per-agent identity (N-3) ships. Backed by a small materialized index over `history.git` (`relay/changes.py`) — not a second source of truth, rebuilt/caught-up from git log exactly the way the post index is rebuilt from vault files.

### Fixed
- **SSE reconnect now replays edits and deletes to posts that already existed**, not just brand-new ones (closing audit B-10/G-07). `Last-Event-ID` moves from a post id (which only ever grows on creation) to a `seq` from the new changelog table, monotonic across every kind of change — every live frame carries one now too, retiring the old "only emit `id:` for a genuinely newer post id" special-casing entirely.
- **Tag rename now publishes live SSE events for every retagged post** — found while wiring up the changelog: a connected client's post list previously went silently stale on a tag rename, since `rename_tag` never called `events.publish` at all.
- `GET /changes`/`list_changes` now 503 (`HistoryUnavailable`) when vault history is disabled, matching `/posts/{id}/history` — an empty list would otherwise look indistinguishable from "nothing has changed."

### Caught during review, before merge
- The changelog's per-write update initially fetched only the single latest commit (`git log -1`). Two real bugs followed from that, both found by manually verifying the reconnect fix end-to-end rather than by the unit tests written alongside the feature: calling it again with nothing new re-ingested the *unchanged* latest commit and duplicated its row — `history.commit()` no-ops are called unconditionally at every site, most consequentially the file watcher's debounced reconcile, which runs it even when an entire batch turned out to be self-writes; and under two close-together concurrent writes, whichever commit *wasn't* the very latest by the time either side got around to recording it was silently **lost** until the next restart's backfill — a real risk given relay's explicit multi-agent design. Both are fixed by the same change: recording a *range* of commits since the last one already recorded, rather than only ever looking at the single newest — a range is naturally idempotent (empty when nothing changed) and naturally spans however many commits landed, no matter how many callers were racing to record them.
- A third bug in the same family, caught only by testing genuine concurrent writers live (5 parallel `POST /posts` produced 13 changelog rows, several duplicated 2-3x): the range fetch above still read-then-inserted with no lock around the pair, so two truly concurrent callers could both read the same "last recorded sha" before either had inserted anything, both compute the identical range, and both redundantly re-ingest it — a duplicate-row failure the range fix alone doesn't touch. Fixed with a module-level lock around the read-and-insert, the same pattern the vault file layer and git-commit layer already use for their own critical sections; a new regression test reproduces the race deterministically with real `asyncio` concurrency.

### Compatibility note
A client holding a pre-upgrade `Last-Event-ID` (a post id) will send a stale value interpreted as a `seq` on its first reconnect after upgrading — worst case is one under- or over-replayed catch-up window, once, self-correcting from then on.

---

## [1.8.1] — 2026-09-13

The browser UI's "Diff vs current" history view diffed at line granularity, so a single changed word marked the *entire line* as removed/added rather than isolating the actual change — the case `edit_post` (v1.8.0, N-1) exists for.

### Changed
- The history panel's diff is now word-level, not line-level: a one-word `edit_post` change now highlights just that word — accent-colored with a soft highlight for additions, dimmed with strikethrough for deletions — while the rest of the line/paragraph reads as normal text. Still a hand-rolled dependency-free LCS, just retargeted at word tokens instead of lines.
- Dependency bumps: `mcp` `>=2.1.1,<3.0.0` → `>=2.2.0,<3.0.0`, `sse-starlette` `>=3.4.8` → `>=3.4.11`, and the Docker image's pinned `astral-sh/uv` base `0.12.10` → `0.12.12`.

---

## [1.8.0] — 2026-09-13

`update_post` always replaced the whole body, so editing one line of a long post meant resending the full 10-20KB verbatim — expensive, and risky, because two writers (two agents, or an agent racing the watcher's debounced reconcile of a human's Obsidian edit) could silently clobber each other with no way to detect it ([relay #198](https://github.com/pierdom/relay), N-1).

### Added
- **`edit_post(id, old_str, new_str)`** (`POST /posts/{id}/edit` on REST, a new MCP tool) — a `str_replace`-style partial edit: `old_str` must match exactly once in the post's current content, like a code-agent Edit tool. Zero matches or more than one both reject with `422` (the latter naming the match count) rather than guessing.
- **`append_post(id, content)`** (`POST /posts/{id}/append`, a new MCP tool) — appends to a post's content instead of resending the whole body; inserts a blank line separator unless the post is currently empty.
- **Optimistic concurrency**: every `PostResponse`/`PostSummary` now carries an `etag` — an opaque token that changes whenever any mutable field of the post changes (title, content, tags, source, expiry, or an Obsidian Property). Pass it back as `if_match` on `update_post`/`edit_post`/`append_post` (REST body field, MCP parameter, or a real `If-Match` request header on REST — the header wins if both are given) to reject the write with `409` (carrying the post's current state) instead of silently overwriting a concurrent change. Every single-post REST response also carries a real `ETag` response header. Omitting `if_match` keeps today's exact behavior — nothing existing changes.
- `edit_post`/`append_post` always enforce this internally using the etag from their own read, regardless of whether the caller passed `if_match` — this is what makes their read-modify-write pattern itself safe against a write landing in between, not just an opt-in nicety.

### Fixed
- `update_post` read the post and derived its "field not provided, keep current value" defaults *before* acquiring the write lock — a latent lost-update window (predating this release) where a concurrent write landing in that gap got silently reverted for whichever fields weren't part of the current request. The read now happens inside the lock, closing this for every caller, not just ones using `if_match`.

---

## [1.7.2] — 2026-09-12

`frontmatter.parse` kept only relay's own six front-matter keys, and `serialize` rewrote every file from that narrowed dict — so an Obsidian Property (`aliases`, `cssclasses`, a custom field) or any hand-added YAML key was silently destroyed the next time relay wrote the file. A real hole in the "Obsidian-compatible" claim ([relay #198](https://github.com/pierdom/relay), N-2).

### Fixed
- Unknown front-matter keys now round-trip verbatim across every write path (`update_post`, tag rename, rename's wikilink rewrite, and the id-stamping pass in `rebuild_index`/the watcher) — relay's own keys always win on a name collision. Stored in a new `properties` column on the SQLite index (a pre-existing `index.db` picks it up via a defensive `ALTER TABLE`) and exposed read-only on `PostResponse`/`PostSummary`/`PostRevisionContent`. No write API for them; edit in Obsidian or by hand.
- A custom property whose value looks like a bare date (`review_date: 2024-01-15`) is auto-parsed by YAML into a `datetime.date` — found while testing the fix above, this used to reach `json.dumps` on the index write and raise, breaking the write for any post carrying such a property. Dates found anywhere in a property value (including nested in lists/dicts) are now normalised to ISO strings, the same way `created_at`/`updated_at`/`expires_at` already were.

---

## [1.7.1] — 2026-09-07

A post's id was only useful over the API — nothing in the UI let you jump straight to one. Adds a `/id/<id>` link and teaches search to treat a bare id as "find this post", not text to rank.

### Added
- `GET /id/{id}` redirects to `/?post={id}`; the browser UI picks that up on load and opens the post directly. A link to paste, not an API call — no auth of its own, `422` on a non-numeric or negative id. Survives an OIDC login round trip (stashed in the same short-lived session authlib already uses for PKCE/state across the redirect to the IdP and back), not just the in-page API-key-paste login.
- A bare `123` or `#123` search on `GET /posts?search=` (and `list_posts` on both MCP surfaces) — the same `#NNN` convention `links.py` already resolves in-content — answers with that post directly instead of ranking it as free text: no FTS query, no embedding call, mode-independent (a lookup by id works the same whether or not this relay even has embeddings enabled, unlike a real `semantic`/`hybrid` text query). Reuses the existing `pinned` response field (previously only ever the home feed's master-doc pin) and ignores the active `tag`/`folder` filter, since the point is finding a specific post regardless of where it's filed.

### Fixed
- The Textual TUI's pagination offset and its SSE prepend ordering both special-cased the master doc's id (`0`) as *the* pinned post; generalizing `pinned` to also mean a bare-id search hit broke both — a search offset could double-count or skip a real post, and a live SSE arrival could displace the search pin from the top slot. Both now compare against whichever id the server actually pinned.

---

## [1.7.0] — 2026-09-07

The MCP SDK moves from 1.x to 2.x ([#122](https://github.com/pierdom/relay/pull/122), superseding dependabot's [#106](https://github.com/pierdom/relay/pull/106), which raises the constraint without the code that makes it import).

Minor rather than patch, though nothing is added: the dependency crosses a major version, and one user-visible limit moves with it — **`add_attachment(data=…)` over `/mcp` is now capped at 4 MiB**, the SDK's transport default, below relay's own `ATTACHMENT_MAX_MB` of 25. Base64 was always documented as the small-file transport and `source_url`/`upload_id` are untouched, so nothing that was sized sensibly breaks; but a caller that had been pushing large base64 through `/mcp` will now get a 413 from the transport before relay sees the request.

Nothing in the stable surface (`docs/stability.md`) changed shape. The tool surface is identical either side of the migration: 22 tools, same parameters, one resource.

### Changed
- The MCP SDK moves to 2.x (`mcp>=2.1.1,<3.0.0`), closing [#106](https://github.com/pierdom/relay/pull/106). Both surfaces keep the same 22 tools with the same parameters and the same one resource; the migration is mechanical, and the tests that assert the surface are unchanged.
  - `FastMCP` is now `MCPServer`, and its transport options (`stateless_http`, `streamable_http_path`, `transport_security`) moved from the constructor onto `streamable_http_app()`. The DNS-rebinding opt-out relay needs behind a reverse proxy is unchanged, just relocated.
  - The stdio bridge registers handlers through the `Server` constructor (`on_list_tools`, `on_call_tool`, …) instead of decorators; each takes `(ctx, params)` and returns the result object. Wire fields are snake_case attributes with camelCase aliases now (`tool.input_schema`, `result.is_error`), which the bridge's one rewrite of `add_attachment` had to follow.
  - The bridge's HTTP transport takes a client rather than headers, and that client must be `httpx2` — the SDK's own dependency, now declared directly. `httpx` stays for everything else in relay; the two coexist rather than dragging unrelated modules into the migration.
  - **`add_attachment(data=…)` over `/mcp` is now capped at 4 MiB**, the SDK's `max_request_body_size` default, below relay's own `ATTACHMENT_MAX_MB` of 25. Base64 was already documented as the tiny-files transport; `source_url` and `upload_id` are unaffected and remain the way to send anything real.
  - The bridge's own "provide exactly one of path/data/source_url/upload_id" rejection is now flagged `isError`, where before it came back as an ordinary text result. Same message either way.
  - Two upstream fixes relay wanted ride along: the request body limit now applies to the SSE and OAuth endpoints (python-sdk#3336), and handler exceptions are logged by kind instead of putting crash details on the wire (upstream `56af447`).

### Fixed
- `serverInfo.version` in the MCP handshake is relay's own version. Under 1.x it was the *SDK's* — a relay on 1.6.1 announced itself to clients as "1.29.0" — and unset on 2.x it would be an empty string.

---

## [1.6.1] — 2026-09-07

Dependency maintenance, plus the reason these bumps needed a release of their own.

Raising a floor in `pyproject.toml` without regenerating `uv.lock` does **not** fail the build — `uv sync --frozen`, which the Dockerfile uses, resolves the stale lock happily and installs the *old* version. Verified on this repo: with `authlib>=1.8.0` in `pyproject.toml` and 1.7.2 in the lockfile, a frozen sync exits 0 and installs 1.7.2. CI never catches it either, because CI runs a plain `uv sync` that re-resolves. So a merged bump can look applied everywhere and reach production as a no-op. This is the quiet cousin of the v1.1.0 → v1.1.1 outage, where the same lockfile/pyproject drift crashed loudly instead.

### Changed
- `authlib` floor raised to `>=1.8.0` and `ruff` to `>=0.16.6`, **each with `uv.lock` regenerated** so the versions actually ship. `authlib` backs the OIDC login and the MCP OAuth broker, so a silently un-upgraded copy is worth avoiding.
- `joserfc>=1.7.5` and `requests>=2.34.2` (#109, #110): floors only, already satisfied by the lockfile, so nothing changed on disk.
- The uv build stage moves to 0.12.10 (#117); the image is unchanged otherwise.

## [1.6.0] — 2026-09-07

A full audit of the codebase — security, bugs, structure, and the feature gaps it exposed — shipped as four reviewed PRs ([#111](https://github.com/pierdom/relay/pull/111), [#112](https://github.com/pierdom/relay/pull/112), [#113](https://github.com/pierdom/relay/pull/113), [#114](https://github.com/pierdom/relay/pull/114)) against a written findings register.

Two of these you should care about even if you skip the rest. **Any client holding the API key could store a cross-site scripting payload in your browser session** by uploading a file whose extension the old suffix-based download list missed (`.xht`, `.svgz`, `.shtml`, `.xsl`); attachments are now classified by resolved MIME type and anything a browser would execute is sent as a download. And **`expires_at` was an unvalidated string compared lexically in SQL**, so an agent guessing a relative expiry like `"1 week"` had its post deleted at the next cleanup sweep — the value is now parsed as ISO 8601 and rejected otherwise.

Minor rather than patch because the MCP surface gains a tool (`list_folders`, 22 total). Nothing in the stable surface (`docs/stability.md`) changed shape; the stdio proxy is now a bridge and answers with the server's JSON rather than hand-formatted text, which is the one behaviour change a client could notice.

### Added
- MCP `add_attachment` accepts `tags` (derive the folder as a post with those tags would be filed) and `embed` (with `post_id`, `embed=false` files the attachment without appending `![[file]]` to the body) — both were REST-only (AUDIT.md G-01).
- MCP `list_folders`: first-level folders with post counts, the vocabulary of the `folder` filter on `list_posts`/`list_attachments`; mirrors REST `GET /folders`. 22 tools now (G-02).
- A tag's expiry configuration can be removed: `POST /tags/{tag}/config` with `{}` (or `set_tag_config` with neither field) deletes the entry instead of leaving a `ttl_hours=0` row that kept the tag in `list_tags` at count 0 forever (G-03).

---

### Changed
- `relay_mcp/server.py` is a stdio ↔ Streamable HTTP bridge (≈190 lines) instead of a hand-written copy of every tool schema re-implemented over REST (923 lines). Tools, parameters, descriptions and results are the in-process server's, fetched per call, so the two surfaces cannot drift; `add_attachment(path=…)` stays as the one proxy-only addition. `tests/test_mcp_parity.py` (AST diff) is replaced by `tests/test_mcp_bridge.py` (end to end against a real uvicorn). Bridge replies are now the server's JSON rather than hand-formatted text.
- `relay/service.py` (1035 lines) is a package: `posts`, `revisions`, `attachments`, `tags`, `_common`; `relay.service` re-exports every public name, so callers are unchanged.
- `main.py` keeps the app, lifespan, static serving and mounts; `/session` lives in `routes/auth.py`, the request-metrics middleware in `metrics.py`.
- `folders.folder_of` replaces six copies of the first-path-segment expression; `models` share one title validator; the TUI imports the wikilink/id-ref patterns from `relay.links` instead of re-declaring them.
- `uvx mypy relay --ignore-missing-imports` passes (PyYAML's missing stubs are the only remaining diagnostics); no type-checker dependency added.
- `httpx` is declared as a runtime dependency (it was imported at runtime by `ingest`, `mcp_oauth.pocketid` and the bridge but only listed in the dev group, working through `mcp`'s transitive pin).

### Removed
- Dead code: `vault.path_for_id`, `mcp_oauth.pocketid.reset_cache`, `ingest.UploadRegistry.discard`, the `"in keys"` guards in `PostResponse`/`PostSummary.from_row`, the ruff `E501` exemption for the old proxy.
- Docs drift: test counts in README/CLAUDE.md/CONTRIBUTING, `docs/stability.md` (tag routes had their methods swapped, 19 → 21 MCP tools), `docs/api.md` (`GET /posts` now documents `mode`), `docs/mcp.md` (`mode` combines with tag/folder since 1.5.0).

### Fixed
- `expires_at` (posts and tag configs) is validated as ISO 8601 and normalised to `YYYY-MM-DDTHH:MM:SSZ`; offsets and date-only values are accepted, anything else is a 422. The cleanup sweep compares it lexically, so `"1 week"` sorted below every real date and **deleted the post at the next run**. The sweep now also ignores (and warns about) a non-ISO value hand-written into front-matter (AUDIT.md B-01).
- An embedding backend failure (model download blocked, OOM) no longer fails the write: `vectors.sync_post_chunks` logs and returns, the backfill skips a failing post instead of aborting, and `embedding.get_backend` takes a lock so two cold calls don't build two models (B-02, B-11). It also no longer commits from inside the caller's transaction (B-07).
- The watcher re-stamps an external file whose front-matter id is already indexed at another existing path (Obsidian "Duplicate note") instead of repointing the original's id at the copy (B-03).
- Dot-directories (`.trash`, `.obsidian`, `.stversions`…) are excluded from the startup scan, the watcher and the `assets/` scan; Obsidian's trash used to resurrect deletes and could renumber a live note at startup (B-04).
- `update_post` over the in-process MCP server can clear `expires_at` and `source` again: pass `""` (FastMCP cannot distinguish an omitted argument from `null`; the description that promised `null` was wrong on that surface). REST `PATCH` accepts `""` as a clear too (B-05).
- `rebuild_index` prunes chunk/vector rows whose post no longer exists, so a post deleted while relay was down can't leave `posts_missing` negative or ghost ids in ranked results (B-06).
- An empty tag name (`!!`) is a 422 on `POST /tags/{tag}/config` and `PATCH /tags/{tag}` instead of creating a nameless `tag_config` row (B-08); `tags.yml` keys are normalised on load (B-17).
- One `database.connect()` opens the index everywhere (Row factory, `busy_timeout`, sqlite-vec); the SSE replay and the backfill task used to skip `busy_timeout` (B-09).
- The TTL sweep runs under `vault.write_lock` like every other writer (B-13).
- `?tag=`, `?folder=`, `?search=` with an empty value mean "no filter" and keep the master doc pinned (B-14).
- A sha shorter than 4 characters cannot match a revision on the MCP `restore_post`/`get_post_revision` (REST already enforced it); `""` used to match the newest one (B-15).
- SSE subscriber queues are bounded (256); a client that stops reading gets the stream closed and replays via `Last-Event-ID` instead of growing memory forever (S-06).
- A ranked (`semantic`/`hybrid`) query whose embedding backend fails at query time answers keyword-ranked with `search_timing.degraded=true` instead of a 500. Embeddings configured off remain a 503.

### Security
- Attachments a browser would execute are forced to download, decided on the resolved MIME type instead of a suffix list. The old list missed `.xht`, `.svgz`, `.shtml` and `.xsl`, which `mimetypes` maps to active types — an uploaded `evil.xht` rendered same-origin with the owner's session (stored XSS for any key holder). `FileResponse(filename=…)` now also RFC 5987-encodes non-ASCII names, which used to 500 (AUDIT.md S-01, S-14).
- `folder` on attachment create/list must be a plain first-level folder name: `..` (which `Path(".").name` passes through) wrote and listed one level outside the vault; dot-folders (`.relay`, `.obsidian`) are rejected too (S-02).
- The browser UI ships `marked` and `DOMPurify` from `relay/static/ui/vendor/` instead of loading them from jsdelivr without integrity checks, and `/` carries a Content-Security-Policy (`script-src 'self'` plus a hash for the inline theme bootstrap, `frame-ancestors 'none'`, `img-src` any https) with `X-Content-Type-Options` and `Referrer-Policy` (S-03, S-15).
- One `auth.bearer_matches()` replaces five copies of the bearer comparison. It compares UTF-8 bytes, so `Authorization: Bearer café` is a 401 instead of a `TypeError` 500 with a stack trace (S-04). `/events` now uses the shared `require_api_key` dependency.
- Cookie-authenticated state-changing requests are rejected when `Sec-Fetch-Site` (or `Origin` vs `Host`) says cross-site — a second lock alongside `SameSite=Strict` (S-11). Bearer requests are unaffected.
- The in-process MCP server clamps `limit`/`offset` to the REST bounds (`1..100`, history `1..200`); `limit=-1` was SQLite's "unbounded" (S-07).
- `tag`/`folder` filters escape `%`/`_` (`LIKE … ESCAPE`) via one shared `database.tag_folder_filters` helper used by the list, keyword ranker, KNN join and SSE replay; `folder=%` no longer matches every post (S-16).
- Docker: both base images pinned by digest (dependabot's `docker` ecosystem refreshes them), `USER 1000:1000` in the image, a `.dockerignore`, and compose adds `read_only`, `tmpfs /tmp`, `cap_drop: ALL`, `no-new-privileges`. **Compose now pulls the current minor line** (`ghcr.io/pierdom/relay:1.6` as of this release) — it was still pinned to the stale 0.9 line (S-08).
- Startup warns when OIDC is enabled without a dedicated `SESSION_SECRET` (S-10). `docs/api.md` lists the real unauthenticated surface (S-05); `docs/usage.md` documents that post content is untrusted input to agents (S-09).

---

## [1.5.0] — 2026-09-03

Three fixes from a real vault usage report on semantic/hybrid search (relay #253): the missing pieces were diagnosability and a filter gap, not the ranking math itself — a length-normalization theory the report also raised was investigated and refuted against real vault data before any ranking code was touched (see relay #253 for the writeup; no ranking change shipped here).

### Added
- `/status`'s `embeddings.posts_missing_ids` — up to 50 concrete post ids behind `posts_missing`, instead of just a count. The only way a post lands there while a backfill runs cleanly is `chunking.chunk_post` returning zero chunks for it (e.g. a body that's entirely a fenced code block).
- `mode=semantic`/`hybrid` on `GET /posts` and `list_posts` (both MCP surfaces) can now be combined with `tag`/`folder` — previously a 400. `vectors.semantic_search` and `service._keyword_ranked_ids` both apply the filter directly (same condition shape as the unranked path) rather than the fused list silently dropping it.
- Ranked search responses (`mode=semantic`/`hybrid`) carry a `search_timing` field: whether the query triggered a cold embedding-model load, and how long the embed call took — makes a session's first (cold) ranked query distinguishable from a genuinely slow vault.

### Removed
- `RankedSearchFilterUnsupported` / the 400 it produced — superseded by real filter support above.

---

## [1.4.0] — 2026-09-03

A batch of browser-UI fixes and one new capability: the semantic-search toggle and backfill trigger (v1.3.0's REST/MCP endpoints) are now reachable from the info panel, not just curl or MCP.

### Added
- Info panel ("Semantic search" section): model, dimension, on-disk size, whether the embedding backend is currently resident in memory, idle-unload timeout, thread count, coverage (posts embedded/missing, chunk count, cache entries), and backfill state (never run / running with live counts / last completed) — the full `/status` `embeddings` object, not just the on/off dot. Two buttons alongside it: turn semantic search on/off at runtime, and re-run the backfill on demand, both wired to v1.3.0's `PATCH /embeddings` and `POST /embeddings/backfill`.
- The search bar's ranking-mode select now defaults to `hybrid` instead of `keyword` once `/status` confirms embeddings are usable — it's the mode that already beats keyword-alone on this relay's own eval. Every reset point (fresh connect, clearing the search box) routes through the same default; tag/folder selection still forces `keyword` unconditionally, since the ranked path can't combine with either.
- `apiFetch` now surfaces the server's actual error `detail` ("A backfill is already running") instead of a generic status line ("409 Conflict") — a small change to shared plumbing that improves every existing caller, not just the two new buttons above.

### Fixed
- Mobile search bar: the input had no minimum width, so on a real phone it could be squeezed to a few unusable pixels by its four siblings (ranking mode, sort field, sort direction, list/grid toggle). Gave the input a real floor (72px), capped and ellipsis-truncated the two `<select>`s instead of relying on a smaller font-size that a separate iOS zoom-prevention rule was silently overriding anyway, tightened padding throughout, and added a `flex-wrap` safety net for the narrowest supported width combined with every optional control visible at once.
- The keyboard-shortcuts modal (`?`) reused the same shell as the other settings-style modals, so it displayed a grab handle on mobile — but was never wired to the shared `attachSheetDismiss` gesture, so dragging it did nothing. Fixed, and folded into `tests/ui/test_sheets.py`'s `SHEETS` list so it's covered by the same parity tests as the other four modals going forward (`CLAUDE.md`'s "four modals share chrome" is now five).

Caught in review before shipping: `searchClear`'s reset to the new default mode didn't check for an active tag/folder filter first, which could have set `mode=hybrid` while one was still active — a combination the server rejects. And the info panel's action buttons originally shared one try/catch between the action and its follow-up refresh, so a refresh failure after a successful action would have misreported as a failed one and re-enabled the button for a redundant, wrong-direction retry. Both fixed before merge.

Full non-UI suite green (457 passed), CSS token test passes (no color literals outside the token blocks). Browser-level verification wasn't possible this round — Playwright's Chromium can't launch in this environment (missing system libs); worth a manual pass on a phone.

---

## [1.3.0] — 2026-09-03

Runtime control over semantic search: pause/resume and re-trigger the embedding backfill without a restart, on both REST and MCP. New capability, not a diagnostics tweak — cut as a minor bump per the project's own versioning rule.

### Added
- `PATCH /embeddings` (`{"enabled": bool}`) and `POST /embeddings/backfill` (`?force=true` wipes the cache first), plus `set_embeddings_enabled`/`trigger_embedding_backfill` on both MCP surfaces (in-process and stdio proxy, parity maintained). Both REST endpoints and both MCP tools return the same object `GET /status`'s `embeddings` field already returns.
- The toggle mutates `settings.embedding_enabled` in memory only — every embedding call site already re-checks it per call rather than caching it, so the effect is immediate with no new state variable, and a restart reverts to whatever `.env` says.
- Enabling validates the configured model's dimension against whatever the on-disk `vec_chunks` schema was actually built for (`vectors.current_schema_dim`, mirroring `vectors.init_vec`'s own fallback) and 409s on a mismatch rather than attempting a live schema rebuild — that migration only runs at startup (v1.2.0). Enabling that passes the check auto-triggers a backfill; disabling force-unloads the embedding backend immediately (`embedding.force_unload`) instead of waiting for `EMBEDDING_IDLE_UNLOAD_SECONDS`.
- A backfill trigger 409s if one is already running (`vault.backfill_status()["running"]`) rather than racing two runs on the same progress counters. `vault.spawn_backfill()` marks `running` synchronously before scheduling the background task, and clears it via a `done_callback` if the task is cancelled before it ever gets a turn to run — closes a real edge case where a fast shutdown right after triggering could otherwise leave `/status` reporting a phantom backfill forever.

Refactored: `main.py`'s inline `_embedding_backfill` moved into `vault.run_backfill_task`/`spawn_backfill`, now shared by startup and the new endpoint instead of duplicated. `embedding.unload_if_idle` and the new `embedding.force_unload` share a `_do_unload` helper. `embedding.resolve_dim`/`resolve_size_mb` share a `_model_entry` registry lookup.

18 new tests (9 for the REST/MCP control surface, plus `vectors.reset`/`current_schema_dim` coverage); confirmed all fail without the implementation. Verified end-to-end against the real embedding backend, not just `FakeBackend`: enabled on a real vault, watched the real model download and the auto-triggered backfill complete, ran a real semantic query, disabled and confirmed the backend unloaded, force-retriggered and confirmed the wipe was immediate and synchronous. Full suite green, ruff clean, MCP parity intact.

---

## [1.2.1] — 2026-09-03

`GET /status` and the `get_status` MCP tool report real embedding diagnostics instead of just the on/off flag — model identity, coverage, and backfill progress a shell or a log tail used to be the only way to see.

### Added
- `StatusResponse.embeddings`: `enabled`/`available` (unchanged semantics, now also nested here), `model` and `dimension` and `model_size_mb` (resolved from fastembed's registry via `embedding.resolve_dim`/`resolve_size_mb`), `backend_loaded` (`embedding.is_loaded()` — is the ~570MB model actually resident right now, or idle-unloaded per `EMBEDDING_IDLE_UNLOAD_SECONDS`), `idle_unload_seconds`/`threads` (the configured knobs), `posts_total`/`posts_embedded`/`posts_missing`/`chunks_total`/`cache_entries` (`vectors.coverage`), and `backfill` (`vault.backfill_status()`: `running`/`checked`/`total`/`started_at`/`completed_at` for the current or most recent backfill run)
- `vault.backfill_status()` — a module-level snapshot `backfill_embeddings` now updates as it runs, so "is it still crunching, and how much is left" is one request instead of a log watch
- `embedding.resolve_size_mb`, `embedding.is_loaded` — small additions alongside the existing `resolve_dim`, sharing its registry lookup (refactored into `_model_entry`) rather than duplicating it
- `vectors.coverage(db)` — `(posts_with_chunks, chunks_total, cache_entries)`, purely additive to the existing schema (no migration)

Purely additive to `StatusResponse` — `features.search.embeddings` (the existing boolean gate) is unchanged, so this isn't a breaking change to the stable surface (`docs/stability.md`). 9 new tests cover the disabled default, the enabled/covered case through a real HTTP round trip, and a completed backfill's reflected state; confirmed all 9 fail without the implementation. Full suite green, ruff clean, MCP parity intact (both `get_status` tool descriptions updated identically).

---

## [1.2.0] — 2026-09-03

Makes the embedding model's vector dimension a real config axis instead of a hardcoded constant, so relay can move to a bigger multilingual model (or back) without a manual migration.

### Added
- `embedding.resolve_dim(model_id)` looks up a fastembed model's dimension from its static registry — no download, no ONNX session, safe to call in tests/CI. `FastEmbedBackend.dim` is now resolved per-instance from whichever model `EMBEDDING_MODEL` names, instead of a fixed `384`.
- `vectors.init_vec` tracks the dimension the on-disk `vec_chunks` table (a vec0 virtual table — no `ALTER` for its column width) was actually built at, in a new `embedding_state` table. A startup where the configured model's dimension has changed since the table was created drops and rebuilds `vec_chunks` (and clears `chunks`) at the new width, logging a warning. No separate re-embed step is needed: the embedding cache is already keyed on `(model_id, chunk_body)`, so any model change — same dimension or not — already makes every existing chunk a cache miss; the background backfill that already runs on every startup just re-fills whatever's empty.
- The check only runs while `embedding_enabled=true` — toggling the flag off leaves an existing `vec_chunks` table untouched rather than comparing it against the disabled-state placeholder dimension, which would otherwise misfire a rebuild on every disable/re-enable cycle.

Confirmed against fastembed's real registry: `paraphrase-multilingual-MiniLM-L12-v2` (current default) = 384d, `paraphrase-multilingual-mpnet-base-v2` = 768d, `multilingual-e5-large` = 1024d — both bigger options are now a pure `.env` change. 7 new tests cover the dimension-change rebuild, the same-dimension no-op case, the disabled-toggle no-op case, and `resolve_dim` itself (including an unknown-model error). Full suite green, ruff clean.

---

## [1.1.4] — 2026-09-03

Closes a gap v1.1.3's idle-unload made materially worse: the write path could block the event loop on a cold model reload, same class of bug already fixed on the search path.

### Fixed
- `vectors.sync_post_chunks` (the write path — `create_post`/`update_post` → `index_upsert`/`index_insert`) called `embedding.get_backend()` and `backend.embed_documents(...)` directly on the event loop, unlike `semantic_search`'s `_embed_query`, which already offloads via `asyncio.to_thread`. Before idle-unload this rarely mattered — the backend loaded once on the first write after startup and stayed resident, so a cold ~570MB/multi-second load only ever happened once per process lifetime. With idle-unload the model can go cold again after any quiet period, so an edit arriving after one would otherwise reconstruct it directly on the event loop, stalling every other in-flight request for the duration. Both calls now go through `asyncio.to_thread`, mirroring the search path exactly.

Regression test simulates slow inference with a blocking `time.sleep` in a `FakeBackend` subclass and asserts a concurrent asyncio task keeps making progress during `sync_post_chunks`; verified it actually catches the bug (fails without the fix, via `git stash`). Full suite (432 passed) + ruff clean, plus a real end-to-end check with the actual embedding backend (create + edit a post, confirm chunks re-embed correctly through the new threaded path).

---

## [1.1.3] — 2026-09-03

The real fix for v1.1.1's memory-footprint issue — v1.1.2's thread cap measured no improvement in production, confirmed by the numbers here to have been the wrong theory.

### Fixed
- Confirmed the actual cause: constructing `FastEmbedBackend` costs ~570MB of RSS by itself (onnxruntime session + model weights, measured locally: ~67MB → ~637MB before a single embed call), and that cost is flat across usage afterward — a single query and a 20-doc batch both left RSS unchanged. Not per-call, not per-thread — `EMBEDDING_THREADS` was addressing a mechanism that was never the bottleneck.

### Added
- `EMBEDDING_IDLE_UNLOAD_SECONDS` (default `300`) unloads the embedding model after that much idle time, polled every 60s from a background task. Trades a several-second reload on the next embed call for giving the memory back to the OS. `0` disables — keeps the model resident forever, the prior behavior.
- `gc.collect()` alone only reclaimed ~200MB of the ~570MB in testing — the rest sits in glibc's malloc arenas, freed but not returned to the OS (normal glibc behavior, not a leak). `malloc_trim(0)` after the `gc.collect()` is what actually returns it: verified end-to-end through the real code path, not just a probe script — 621MB → 105MB after unload, ~640MB again after reload. Best-effort (wrapped in a broad except) for platforms without glibc's `malloc_trim`.

---

## [1.1.2] — 2026-09-03

First mitigation for v1.1.1's known memory-footprint issue.

### Changed
- `EMBEDDING_THREADS` (default `1`) caps onnxruntime's intra-op thread pool. Previously unset, so onnxruntime picked its own default sized from the host's CPU count — real memory cost on a 2-CPU production VPS, since each thread carries its own tensor-buffer overhead. Embedding here is inherently sequential (one post's chunks at a time, `vault.backfill_embeddings`/`sync_post_chunks` never run concurrently), so there was no cross-request parallelism being bought by the extra threads. Raise it via env var, no code change, on a deployment with CPU to spare that wants faster embedding instead.

### Known issue
- Effect on actual steady-state memory not yet confirmed against production — this is the cheapest, most directly-targeted lever from the candidate list, not a verified fix. Next: measure `docker stats` after deploying this, before reaching for the remaining levers (checking for a configured `mem_limit`, unloading the model between uses).

---

## [1.1.1] — 2026-09-02

Four fixes found deploying v1.1.0 to production for the first time — this path (real vault, `RELAY_EMBEDDING_ENABLED=true`, actual internet traffic) had never been exercised before. All four are internal/operational; no API or MCP surface changed.

### Fixed
- App failed to boot at all: `sqlite-vec`/`fastembed` were added to `pyproject.toml`'s dependencies (v1.1.0's own POC commit) but `uv.lock` was never regenerated to match. The Dockerfile installs via `uv sync --frozen`, which trusts the lockfile literally rather than re-resolving, so every image built from it installed a lockfile that never had those packages — `relay/vectors.py`'s unconditional `import sqlite_vec` crashed on startup regardless of `RELAY_EMBEDDING_ENABLED`. `uv lock` regenerated and committed
- Model download failed with a permission error: relay's container runs as an arbitrary host UID with no matching `/etc/passwd` entry (`docker-compose.yml`'s `user:`, deliberate — keeps vault writes host-owned), so `$HOME` is unset and `huggingface_hub`'s default cache path resolves to an unwritable location under `/`. `FastEmbedBackend` now passes an explicit `cache_dir` (`<vault>/.relay/models`) — same pattern as `uploads_dir`/`database_path`, rides the existing vault volume
- Same download still failed after that fix: `huggingface_hub`'s xet fast-transfer backend has its *own* cache/log path (`HF_XET_CACHE`), derived from `HF_HOME` as a plain module-level constant computed once at that module's import time — it never reads `cache_dir` at all, a completely separate mechanism. `HF_HOME` and `HF_HUB_DISABLE_XET=1` are now set at `embedding.py` module load, before anything can import `huggingface_hub` for the first time
- The real outage: once the model actually downloaded, the whole site 502'd — including `/health` — with CPU and memory maxed, for as long as the initial embedding backlog took. `rebuild_index`'s bulk pass called `vectors.sync_post_chunks` (real, sequential, CPU-bound inference) for every post, and it ran inline in the ASGI lifespan's `await init_db()`, before the server accepts any connection. Embedding sync is now deferred to `vault.backfill_embeddings`, a background task scheduled after startup — committed per post (a crash mid-run doesn't lose progress) and logging periodic `N/M posts checked` progress

### Known issue
- Memory footprint under a small VPS climbs during the initial backfill and doesn't come back down afterward — expected in shape (the model stays resident by design, to avoid reloading per search) but the steady-state cost on constrained hardware isn't characterized yet. Tracked as the next priority; not fixed in this release. Candidate levers: capping fastembed/onnxruntime's thread pool (`TextEmbedding(threads=...)`, never set today), confirming actual MB via `docker stats` rather than reading %, unloading the model between uses at the cost of reload latency

---

## [1.1.0] — 2026-09-02

Relay #253 phases 2-5: sqlite-vec semantic/hybrid search moves from an internal proof of concept (Python-only, reachable solely from `tests/eval`) to something reachable from REST, MCP, and the browser UI. Still off by default everywhere (`RELAY_EMBEDDING_ENABLED=false`) — this ships the surface, not a changed default.

### Added
- Semantic and hybrid search modes alongside the existing keyword/FTS5 mode: chunk-level embeddings (H2/H3-aware chunking, runt-merge, giant-split with overlap), a content-addressed embedding cache, sqlite-vec KNN search, and reciprocal rank fusion for hybrid. Measured against a real vault (21 golden queries): keyword recall@5=0.540/MRR=0.418, semantic 0.659/0.667, hybrid 0.687/0.667 — hybrid's per-query confidence gate (RRF weighted 8:1 toward semantic only when semantic's own top-1 distance is close) beats both keyword and semantic-only on recall, and ties semantic on MRR
- `mode=keyword|semantic|hybrid` is now a real parameter on `GET /posts` and the `list_posts` MCP tool (both the in-process and stdio proxy servers, kept in parity) — previously only reachable as a Python kwarg the eval harness called directly
- `GET /status` reports `features.search.embeddings`: whether semantic/hybrid ranking is actually usable on this relay, not just configured
- Browser UI: a ranking-mode select in the search bar, hidden until the client confirms via `/status` that embeddings are enabled; mutually exclusive with tag/folder filters, matching the server's own rule

### Fixed
- Semantic search ran its embedding call — and, on the very first call ever, the model load — directly on the event loop. relay is single-worker, so one semantic query would stall every other in-flight request (other API/MCP calls, SSE delivery) for the duration. Now offloaded via `asyncio.to_thread`
- The ranked-search candidate pool was a flat 50 regardless of the caller's actual `limit`/`offset`, so pagination silently dead-ended past it and the reported `total` undercounted real matches. The pool is now sized from `offset + limit`, capped at 200 to bound sqlite-vec's KNN cost
- `mode=semantic`/`hybrid` combined with `tag`/`folder` now 400s instead of silently ignoring the filter — the ranked path doesn't apply SQL filters. An invalid `mode` value now errors instead of silently falling back to keyword when called through the in-process MCP server, which has no query-parameter validation layer in front of it (REST already validated this)

---

## [1.0.0] — 2026-08-31

Baseline for post #253's "Relay 2.0 — Semantic Layer" idea: no semantics shipped here, just the fix and the measurement the sequencing plan calls for before deciding whether to build it.

### Fixed
- Search: `_fts_query` implicitly AND-joined every token including stopwords, so natural-language queries ("what did we decide about the notes backend") almost always matched nothing — and worse, a short/common token's prefix match (e.g. Italian `"e"*`) could make AND accidentally "succeed" against an irrelevant giant post that merely contained it somewhere, returning garbage instead of nothing. Now OR-joined, still bm25-ranked, so a post matching more terms still outranks one matching fewer

### Added
- `tests/eval/` — a golden-query recall@5/MRR harness, scored against a real vault snapshot pulled read-only over REST (gated behind `RELAY_EVAL_URL`/`RELAY_EVAL_KEY`, skipped otherwise; `golden.yaml` itself is gitignored — real recall queries and post ids are personal, this repo is public; `golden.example.yaml` documents the shape). Measured FTS5-only baseline: recall@5=0.540, MRR=0.414 — the number future semantic-search work is measured against

---

## [0.10.1] — 2026-08-29

### Fixed
- The 0.10.0 fix for crushed modal tables didn't actually work: `min-width` on `th`/`td` is silently ignored by `table-layout: fixed` (verified against a real Chromium render, not just the spec — the columns stayed exactly as crushed). Moved the floor to the `<table>` element itself, set inline by `main.js` from the column count when it wraps the table in `.table-scroll` — that *is* honored as a hard minimum under fixed layout, so an over-wide table now genuinely overflows into the scroll wrapper instead of imploding to unreadable columns

---

## [0.10.0] — 2026-08-29

### Fixed
- Post detail modal: many-column tables (9-10 cols) no longer crush cell text to one syllable per line on narrow/mobile widths — cells get a `min-width` floor and overflow into the existing horizontal scroll wrapper instead

---

## [0.9.6] — 2026-08-22

### Fixed
- Mobile post-header: title now stacks above its tags instead of sharing a row, so several tags no longer crush a long title down to a couple visible characters
- Mobile search bar: the search input can now actually shrink (it had no `min-width`), and the sort control and view toggle are trimmed to fit alongside it — previously they were pushed off-screen entirely
- `relay/__init__.py`'s `__version__` had drifted from `pyproject.toml` since the 0.9.5 release (dependency-bump commit missed it); both now read 0.9.6

---

## [0.9.5] — 2026-08-20

### Changed
- Dependency bumps: `fastapi` ≥0.141.1, `aiosqlite` ≥0.22.1, `textual` ≥8.2.8, `pydantic-settings` ≥2.15.0, `pytest` (dev) ≥9.1.1

---

## [0.9.4] — 2026-08-20

### Added
- `docs/stability.md` — stability policy: what the version number promises (19 MCP tools + REST surface), what is explicitly out of scope (browser UI internals, SQLite index schema, `.relay/` layout), and the versioning rules for breaking vs. additive changes (closes 1.0-D)
- Pre-1.0 surface freeze review documented: all 19 tool names and REST paths confirmed as-is; no renames needed

---

## [0.9.3] — 2026-08-20

### Added
- `aria-live="polite"` on the connection indicator (`#liveLabel`) so screen readers announce state changes; hidden `#a11yAnnouncer` region announces new SSE-inserted posts (`"New post: <title>"`); edits to existing cards are not announced (closes 1.0 should-do: `aria-live` gap)
- Theme picker now groups by family with labelled separators — Relay · ANSI · Catppuccin · Gruvbox · Solarized · ungrouped — making seventeen themes scannable without scrolling

### Fixed
- `resolve_attachment` and `list_attachments` no longer `rglob` the vault on every call; assets-directory listing is now cached (keyed by vault path) and invalidated on write/delete (closes 1.0 should-do: O(vault) rglob on hot paths)

---

## [0.9.2] — 2026-08-20

### Added
- Watcher ignores Syncthing conflict copies (`*.sync-conflict-*`) and versioned files (`.stversions/`) — both carry stale `id:` front-matter that would silently corrupt the index (closes 1.0-A)
- `CONTRIBUTING.md` — setup, test/lint commands, MCP-parity and CSS-token invariants, PR conventions
- Issue templates (bug report, feature request) and Dependabot config for pip and GitHub Actions

---

## [0.9.1] — 2026-08-19

### Added
- Single-worker startup guard: relay now refuses to start if `WEB_CONCURRENCY > 1` (see `docs/setup.md`)
- `SECURITY.md` — private disclosure path for security issues
- `CHANGELOG.md` — full release history from v0.1.0

---

## [0.9.0] — 2026-08-19

### Added
- **Keyboard navigation** in the feed (`j`/`k` to move, `Enter` to open, `Esc` to dismiss) and a shortcuts panel (`?`)
- **Post-modal navigation stack** — `[[wikilink]]` links open in-place and `←` walks back; the full chain is preserved
- **`[[wikilink]]` hover preview** — hover a link in rendered Markdown to peek at the target post without opening it
- **Code-block copy button** — one click copies the raw block contents
- **Solarized Dark / Solarized Light** themes — seventeen themes total
- TUI: post history panel, full palette overhaul aligned with web tokens (Tokyo Night, Molokai, Solarized), background-transparency toggle at runtime (`Ctrl+P` → *Draw theme background*)

### Changed
- Tokyo Night and Molokai accent colours punched up from over-pastel originals
- Catppuccin decorative chip contrasts documented and verified in `app.css`

### Fixed
- Brand mark centred in the logo; iOS given its own app icon (previously shipped as v0.8.1 in code but never tagged — reached a published image here)

---

## [0.8.0] — 2026-08-17

### Added
- **Deleted-post recovery end-to-end** — `GET /posts/deleted` lists restorable posts; `POST /posts/{id}/restore` recreates a deleted post keeping its original id; the status panel has a **Recovery** section with preview-and-restore
- **History diff view** — the history panel now diffs any revision against the current post body before restoring
- Four new MCP tools: `list_deleted_posts`, `get_post_revision`, `get_backlinks`, `rename_tag`
- `list_posts` gains `folder`, `sort`, and `order` parameters (REST and MCP)

---

## [0.7.2] — 2026-08-17

### Added
- **Theme system — fifteen themes**: Relay Dark, Relay Light, ANSI Dark, ANSI Light, Catppuccin Frappé/Macchiato/Mocha/Latte, Dracula, Everforest Dark, Gruvbox, Gruvbox Light, Molokai, Nord, Tokyo Night
- Theme picker with live colour swatches
- Reading column width for the post modal on wide displays

---

## [0.7.1] — 2026-08-16

### Fixed
- Corrected stale claims in README, `docs/api.md`, and `docs/setup.md` (`RELAY_HISTORY_ENABLED` documented; "content feed" / `sqlite` references removed from MCP instructions)
- Cut as a patch to publish the updated MCP `instructions` to a tagged image (`:0.7.0` predated the merge)

---

## [0.7.0] — 2026-08-16

### Added
- **Themeable colour-token layer** — all 37 colour literals routed through a semantic token layer in `app.css`; a theme is now a ~25-line `:root` override block, no component rules change per theme
- **`--accent-2` / `--accent-3`** secondary accent tokens
- Contrast floor enforced in CI: `--text` ≥ 10:1, `--body` ≥ 9.5:1 against `--surface`; `--on-accent` ≥ 4.5:1 against `--accent`

### Changed
- Desktop modals enlarged for readability
- Mobile modals replaced with real bottom sheets (grab handle, drag-to-dismiss, snap physics)

---

## [0.6.2] — 2026-08-15

### Fixed
- History panel no longer resizes when navigating between revisions; given additional vertical space to read long diffs

---

## [0.6.1] — 2026-08-15

### Fixed
- Static asset URLs versioned by content hash — a deploy can no longer serve a stale cached script
- `core.quotePath=false` pinned on every git call — non-ASCII post titles previously had no revision history

---

## [0.6.0] — 2026-08-15

### Added
- **Post history panel in the browser UI** — list a post's revisions, preview any revision's body, and restore to it with one click

---

## [0.5.1] — 2026-08-15

### Changed
- Feed shared state given an explicit owner (`api.js`) — imported ES bindings are read-only; shared mutable state now uses exported objects and private setters

---

## [0.5.0] — 2026-08-15

### Added
- **Browser smoke suite** — 11 Playwright tests covering the core read/write/navigation paths

### Changed
- `index.html` split from a 2,564-line monolith into a 185-line shell + ES modules under `relay/static/ui/js/`

---

## [0.4.0] — 2026-08-15

### Added
- `GET /status` — version, uptime, vault path + counts, and **effective** feature state (history off if git is missing, FTS5 fallback, watcher stopped)
- `get_status` MCP tool (both in-process and stdio-proxy servers)

---

## [0.3.0] — 2026-08-15

### Added
- `GET /posts/{id}/history` — list all revisions of a post (works for deleted posts; returns `exists: false`)
- `GET /posts/{id}/history/{sha}` — fetch the full body at any revision (short sha accepted)
- `POST /posts/{id}/restore` — roll back to any revision; recreates a deleted post keeping its original id
- `get_post_history`, `restore_post` MCP tools on both servers

### Fixed
- Post ids are never reused — a high-water mark in `.relay/last_id` prevents a deleted id from being handed to a new post and silently repointing `#id` cross-links

---

## [0.2.1] — 2026-08-15

### Fixed
- Watcher failed to re-index a deleted note restored byte-identically (self-write suppression swallowed the external edit)

---

## [0.2.0] — 2026-08-15

### Added
- **Vault history** — every write (including TTL expiry and external Obsidian/nvim edits) is committed to a detached git repo at `<vault>/.relay/history.git`. The vault is the work-tree; no `.git` in the root so Syncthing stays safe. Controlled by `RELAY_HISTORY_ENABLED` (default `true`; no-ops with a warning if git is missing)

---

## [0.1.1] — 2026-08-15

### Added
- UI: collapsible sidebar, master-doc accordion, card-overflow fix
- Feed sort toggle (created/updated · ascending/descending) in the browser UI and TUI
- CI: `ruff check` + `pytest` run on every push/PR

### Fixed
- Session allowlist (`OIDC_ALLOWED_SUBS`) now re-checked on **every** request — a revoked sub's in-wild session is invalidated immediately
- Orphan asset cleanup scoped correctly on delete (previously could remove attachments still referenced by other posts)
- External edits (Obsidian/nvim) now stamp the correct `updated_at`
- TTL deletions are now streamed to SSE subscribers

---

## [0.1.0] — 2026-07-20

Initial release.

### Added
- **Posts** — Markdown files in `RELAY_VAULT_PATH`; YAML front-matter (`id`, `tags`, `source`, timestamps, `expires_at`); id is authoritative and survives renames; `[[wikilink]]` / `#id` cross-links resolved and rewritten on rename
- **Folders** — one folder per domain; placement derived from the first domain tag; `Inbox/` holding area for tag-less posts
- **Full-text search** — SQLite FTS5 with bm25 ranking (title and tags weighted above body); `LIKE` fallback when FTS5 is unavailable
- **REST API** — `POST/GET /posts`, `GET/PATCH/DELETE /posts/{id}`, backlinks, history, folders, tags, links index, attachments, events (SSE), status, metrics
- **MCP** — in-process Streamable HTTP server at `/mcp` (19 tools); legacy stdio proxy for Claude Desktop
- **Browser UI** — single-page app over REST + SSE; no build step; ES modules
- **Terminal UI** — Textual-based TUI with post list, editor, and status display
- **Attachments** — `data` (base64), `source_url` (server-side fetch, SSRF-guarded), presigned upload slots; stored under `<Folder>/assets/`; embedded as `![[file.png]]`
- **OIDC login** — PocketID or any standard OIDC provider; signed `relay_session` cookie with live sub-allowlist re-check; PKCE/S256
- **MCP OAuth 2.1** — relay as its own authorization server brokering to PocketID; Dynamic Client Registration + PKCE; opaque tokens hashed at rest; `MCP_OAUTH_ENABLED` (default `false`)
- **TTL** — per-post `expires_at`, per-tag TTL config, global `DEFAULT_TTL_HOURS`; shortest TTL wins for multi-tag posts
- **Prometheus metrics** — `GET /metrics`, zero-dependency registry, bearer-gated
- **`GET /status`** — version, uptime, vault counts, effective feature state
- **Live watcher** — external edits (Obsidian, nvim) trigger reindex + SSE push; controlled by `RELAY_WATCH_ENABLED`
- **Export script** — `scripts/export_vault.py` pulls a live relay into a fresh vault over REST

[Unreleased]: https://github.com/pierdom/relay/compare/v0.9.5...HEAD
[0.9.5]: https://github.com/pierdom/relay/compare/v0.9.4...v0.9.5
[0.9.4]: https://github.com/pierdom/relay/compare/v0.9.3...v0.9.4
[0.9.3]: https://github.com/pierdom/relay/compare/v0.9.2...v0.9.3
[0.9.2]: https://github.com/pierdom/relay/compare/v0.9.1...v0.9.2
[0.9.1]: https://github.com/pierdom/relay/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/pierdom/relay/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/pierdom/relay/compare/v0.7.2...v0.8.0
[0.7.2]: https://github.com/pierdom/relay/compare/v0.7.1...v0.7.2
[0.7.1]: https://github.com/pierdom/relay/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/pierdom/relay/compare/v0.6.2...v0.7.0
[0.6.2]: https://github.com/pierdom/relay/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/pierdom/relay/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/pierdom/relay/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/pierdom/relay/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/pierdom/relay/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/pierdom/relay/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/pierdom/relay/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/pierdom/relay/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/pierdom/relay/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/pierdom/relay/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/pierdom/relay/releases/tag/v0.1.0
