"""Browser smokes for the single-page UI.

`relay/static/index.html` is the biggest single file in the repo and the only one
with no automated coverage — 18 of its commits are `fix(ui)`. These are the safety
net that has to exist *before* it gets broken into modules: they assert the flows
a restructuring would plausibly break, not implementation details.

Deliberately shallow and few. They should stay fast enough that nobody is tempted
to skip them.
"""
from __future__ import annotations

import base64
import json
import urllib.request

import pytest

from .conftest import API_KEY

pytestmark = pytest.mark.ui

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nhello").decode()


def _api_patch(base_url: str, post_id: int, payload: dict) -> dict:
    req = urllib.request.Request(
        f"{base_url}/posts/{post_id}",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
        method="PATCH",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def _api_post(base_url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"{base_url}/posts",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def _api_delete(base_url: str, post_id: int) -> None:
    req = urllib.request.Request(
        f"{base_url}/posts/{post_id}",
        headers={"Authorization": f"Bearer {API_KEY}"},
        method="DELETE",
    )
    with urllib.request.urlopen(req, timeout=10):
        pass


def _api_attachment(base_url: str, filename: str) -> dict:
    req = urllib.request.Request(
        f"{base_url}/attachments",
        data=json.dumps({"filename": filename, "data": PNG}).encode(),
        headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def test_feed_renders_seeded_posts(page):
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    assert page.locator(".feed .post").count() >= 4
    # Searching rather than relying on default-page visibility: the seed
    # fixture's posts are the vault's oldest (created once, never updated),
    # and the session-scoped vault is shared with every other UI test file —
    # by the time this file's own later tests keep adding posts, "Smoke Post
    # 0" can fall off the feed's default updated-desc page.
    page.locator("#searchInput").fill("Smoke Post 0")
    page.wait_for_function(
        "() => [...document.querySelectorAll('.feed .post')].some(p => p.textContent.includes('Smoke Post 0'))",
        timeout=10_000,
    )
    assert page.get_by_text("Smoke Post 0").first.is_visible()


def test_backticked_attachment_embed_syntax_is_not_rendered_as_an_image(page, relay_server):
    """relay #198 N-5 follow-up, L-7: extractMedia (the feed-card thumbnail
    picker) used to scan raw post content with no code-span exclusion at
    all, unlike preprocessLinks (the full post-body renderer, which already
    excluded code). A post documenting embed syntax as a literal example —
    `` `![[photo.png]]` `` — had that example resolved as a real embed and
    promoted to its own card's thumbnail."""
    made = _api_post(relay_server, {
        "title": "Embed Syntax Card Check",
        "content": "Attachment embeds look like `![[chart.png]]` in the raw file.",
        "tags": ["homelab"],
    })
    page.reload()
    card = page.locator(f'.feed .post[data-id="{made["id"]}"]')
    card.wait_for(timeout=10_000)
    assert card.locator(".post-media img").count() == 0, "backticked embed rendered as a card thumbnail"
    assert "![[chart.png]]" in card.inner_text(), "literal syntax example should still read as plain text"


# The server is shared by the whole session, so other tests add posts too
# (test_ui_audit tags one `radio`): these check what a filter means — every
# card carries the tag, or the term — never how many posts there are.
def test_tag_filter_narrows_the_feed(page):
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    page.locator(".tag-item", has=page.locator("button.tag-name", has_text="radio")).first.click()
    page.wait_for_function(
        "() => { const cards = [...document.querySelectorAll('.feed .post')];"
        " return cards.length > 0 && cards.every(c => c.querySelector('.tag-pill[data-tag=\"radio\"]')); }",
        timeout=10_000,
    )
    assert page.get_by_text("Radio Log").first.is_visible()


def test_search_filters_the_feed(page):
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    page.locator("#searchInput").fill("Radio")
    page.wait_for_function(
        "() => { const cards = [...document.querySelectorAll('.feed .post')];"
        " return cards.length > 0 && cards.every(p => p.textContent.toLowerCase().includes('radio')); }",
        timeout=10_000,
    )
    assert page.get_by_text("Radio Log").first.is_visible()


def test_post_modal_opens_with_the_body(page):
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    # Same pagination fragility as test_feed_renders_seeded_posts above —
    # search for it rather than assuming it's on the default first page.
    page.locator("#searchInput").fill("Smoke Post 1")
    page.wait_for_function(
        "() => [...document.querySelectorAll('.feed .post')].some(p => p.textContent.includes('Smoke Post 1'))",
        timeout=10_000,
    )
    page.get_by_text("Smoke Post 1").first.click()
    page.locator("#postModal.open").wait_for(timeout=10_000)
    assert "Smoke Post 1" in page.locator("#pmTitle").inner_text()
    assert "body number 1" in page.locator("#pmBody").inner_text()
    page.locator("#pmClose").click()
    page.locator("#postModal.open").wait_for(state="detached", timeout=5_000)


def test_grid_tiles_do_not_paint_outside_their_card(page):
    """Pins the constraint CLAUDE.md calls the tight one.

    A grid tile has a `1fr` inner track whose automatic minimum is its items'
    min-content width, so any child that cannot shrink widens the track past the
    card border and everything inside then paints outside the frame. Every card
    grid area carries `min-width: 0` to prevent that — this is what notices if a
    future element forgets.
    """
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    page.locator("#vtGrid").click()
    page.wait_for_function("() => document.querySelector('.feed').classList.contains('grid')")
    page.wait_for_timeout(200)  # let the grid settle before measuring

    overflowing = page.evaluate(
        """() => {
            const bad = [];
            for (const card of document.querySelectorAll('.feed.grid .post')) {
                const cb = card.getBoundingClientRect();
                for (const el of card.querySelectorAll('*')) {
                    const r = el.getBoundingClientRect();
                    if (r.width === 0 && r.height === 0) continue;
                    // Content of a scroll box is clipped to it, not painted
                    // outside the card; the box itself is still checked.
                    if (el.parentElement.closest('.table-scroll')) continue;
                    if (r.right > cb.right + 1 || r.left < cb.left - 1) {
                        bad.push(`${el.className || el.tagName}: ${Math.round(r.left)}..${Math.round(r.right)}`
                                 + ` vs card ${Math.round(cb.left)}..${Math.round(cb.right)}`);
                    }
                }
            }
            return bad;
        }"""
    )
    assert not overflowing, "content painted outside its grid tile:\n  " + "\n  ".join(overflowing)


def test_view_toggle_persists_across_a_reload(page):
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    page.locator("#vtGrid").click()
    page.wait_for_function("() => document.querySelector('.feed').classList.contains('grid')")
    page.reload()
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    assert page.locator(".feed.grid").count() == 1, "grid view was not restored from localStorage"


def test_sse_prepends_a_post_created_elsewhere(page, relay_server):
    """The live feed is the piece most likely to break silently in a refactor."""
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    page.wait_for_function("() => document.getElementById('liveLabel').textContent === 'Live'",
                           timeout=15_000)
    _api_post(relay_server, {"title": "Pushed Live", "content": "arrived over SSE", "tags": ["homelab"]})
    page.get_by_text("Pushed Live").first.wait_for(timeout=15_000)


def test_status_panel_reports_version_and_health(page):
    page.locator("#statusBtn").click()
    page.locator("#statusModal.open").wait_for(timeout=10_000)
    body = page.locator("#smBody")
    body.locator(".sm-feat").first.wait_for(timeout=10_000)

    assert page.locator("#smVersion").inner_text().strip(), "no version rendered"
    text = body.inner_text()
    for label in ("Vault history", "Full-text search", "Semantic search", "External edits", "Uptime"):
        assert label in text, f"status panel missing {label!r}"
    page.locator("#smTabVault").click()
    body.get_by_text("Posts", exact=True).wait_for(timeout=10_000)
    page.locator("#smTabOverview").click()
    body.locator(".sm-feat").first.wait_for(timeout=10_000)
    # The suite runs with RELAY_HISTORY_ENABLED=true (the post-history panel needs
    # real revisions) and CI installs git, so vault history/FTS5/watcher should all
    # be green. Semantic search is off by default everywhere (relay #253, proof of
    # concept, not enabled in this suite) — that dot is `off`, not `ok` or `bad`.
    # A `bad` dot here means the server genuinely lost a capability.
    assert body.locator(".sm-dot").count() == 4
    assert body.locator(".sm-dot.bad").count() == 0, "a health check regressed"
    assert body.locator(".sm-dot.ok").count() == 3
    assert body.locator(".sm-dot.off").count() == 1
    page.locator("#smClose").click()
    page.locator("#statusModal.open").wait_for(state="detached", timeout=5_000)


def test_search_mode_select_stays_hidden_without_embeddings(page):
    """Same off-by-default gate as the status panel's 'Semantic search' dot above
    (relay #253) — main.js checks GET /status itself before ever revealing the
    ranking-mode control, so this suite's relay_server (embeddings never turned
    on) must never show a mode that would just 503 if picked."""
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    page.wait_for_timeout(300)  # let init()'s fetchEmbeddingsEnabled() resolve
    assert not page.locator("#modeSelect").is_visible()


def test_status_panel_closes_on_backdrop_and_escape(page):
    """Its close paths live in a different module from the key handler that calls
    them, so they are worth pinning explicitly rather than assuming."""
    page.locator("#statusBtn").click()
    page.locator("#statusModal.open").wait_for(timeout=10_000)
    # Near the corner: the backdrop spans the viewport but its centre sits behind
    # the panel, so a default (centre) click is intercepted by .sm-inner.
    page.locator("#smBackdrop").click(position={"x": 5, "y": 5})
    page.locator("#statusModal.open").wait_for(state="detached", timeout=5_000)

    page.locator("#statusBtn").click()
    page.locator("#statusModal.open").wait_for(timeout=10_000)
    page.keyboard.press("Escape")
    page.locator("#statusModal.open").wait_for(state="detached", timeout=5_000)


def test_sidebar_tabs_switch_views(page):
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    page.locator("#tabTree").click()
    page.wait_for_function("() => document.getElementById('tabTree').classList.contains('active')")
    page.locator("#tabFiles").click()
    page.wait_for_function("() => document.getElementById('tabFiles').classList.contains('active')")
    page.locator("#tabTags").click()
    page.wait_for_function("() => document.getElementById('tabTags').classList.contains('active')")
    assert page.locator(".feed .post").count() >= 4


def test_stylesheet_is_served_and_applied(page, relay_server):
    """The stylesheet now lives in /static/app.css instead of a <style> block.

    Added with that extraction, because the other smokes are geometry- and
    behaviour-based and all nine of them passed with the stylesheet entirely
    missing — an unstyled page still renders posts, filters tags and opens modals.
    This is the one that notices.
    """
    with urllib.request.urlopen(f"{relay_server}/static/app.css", timeout=10) as r:
        assert r.status == 200
        css = r.read().decode()
    assert ".feed" in css and "--accent" in css, "served file does not look like the app stylesheet"

    # Computed values that only exist if the sheet actually applied.
    applied = page.evaluate(
        """() => {
            const body = getComputedStyle(document.body);
            const card = document.querySelector('.feed .post');
            return {
                bg: body.backgroundColor,
                font: body.fontFamily,
                radius: card ? getComputedStyle(card).borderRadius : null,
            };
        }"""
    )
    assert applied["bg"] not in ("rgba(0, 0, 0, 0)", "rgb(255, 255, 255)"), (
        f"body has no themed background ({applied['bg']}) — stylesheet did not apply"
    )
    assert "Plex" in applied["font"] or "mono" in applied["font"].lower(), applied["font"]
    assert applied["radius"] and applied["radius"] != "0px", "cards lost their border radius"


# ── post history panel ───────────────────────────────────────────────────────


def test_history_panel_lists_revisions_and_previews_one(page, relay_server):
    post = _api_post(relay_server, {"title": "Revised Note", "content": "first draft", "tags": ["homelab"]})
    page.reload()
    page.get_by_text("Revised Note").first.wait_for(timeout=10_000)
    page.get_by_text("Revised Note").first.click()
    page.locator("#postModal.open").wait_for(timeout=10_000)
    page.locator("#pmHistory").click()

    page.locator("#historyModal.open").wait_for(timeout=10_000)
    rows = page.locator("#hmBody .hm-rev")
    rows.first.wait_for(timeout=10_000)
    assert rows.count() >= 1
    assert f"#{post['id']}" in page.locator("#hmTitle").inner_text()

    rows.first.click()
    # `:not(.hm-diff)` — the diff pane shares `.hm-body-text` on purpose, so both
    # panes measure identically and switching cannot resize the panel.
    page.locator("#hmBody .hm-body-text:not(.hm-diff)").wait_for(timeout=10_000)
    assert "first draft" in page.locator("#hmBody .hm-body-text:not(.hm-diff)").inner_text()
    assert page.locator(".hm-restore").is_visible()


def test_restoring_from_the_panel_undoes_a_clobber(page, relay_server):
    """The whole point, end to end and through the browser."""
    post = _api_post(relay_server, {"title": "Clobbered Note", "content": "THE GOOD VERSION", "tags": ["homelab"]})
    pid = post["id"]
    req = urllib.request.Request(
        f"{relay_server}/posts/{pid}",
        data=json.dumps({"content": "ruined by a bad rewrite"}).encode(),
        headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
        method="PATCH",
    )
    urllib.request.urlopen(req, timeout=10)

    page.reload()
    page.get_by_text("Clobbered Note").first.wait_for(timeout=10_000)
    page.get_by_text("Clobbered Note").first.click()
    page.locator("#postModal.open").wait_for(timeout=10_000)
    page.locator("#pmHistory").click()
    page.locator("#historyModal.open").wait_for(timeout=10_000)

    # oldest revision = the create, before the clobber
    rows = page.locator("#hmBody .hm-rev")
    rows.first.wait_for(timeout=10_000)
    rows.last.click()
    page.locator("#hmBody .hm-body-text:not(.hm-diff)").wait_for(timeout=10_000)
    assert "THE GOOD VERSION" in page.locator("#hmBody .hm-body-text:not(.hm-diff)").inner_text()

    page.on("dialog", lambda d: d.accept())
    page.locator(".hm-restore").click()
    page.locator("#historyModal.open").wait_for(state="detached", timeout=10_000)

    # the feed reloads, and the good body is back
    page.wait_for_function(
        """(id) => {
            const card = document.querySelector(`[data-id="${id}"]`);
            return card && card.textContent.includes('THE GOOD VERSION');
        }""",
        arg=pid,
        timeout=15_000,
    )

    # The post modal stays open behind the history panel, and the restore streams
    # back over SSE — so it refreshes in place rather than showing the version we
    # just undid. Worth pinning: it depends on the SSE handler continuing to treat
    # a `post` event for the open modal as an in-place update.
    assert page.locator("#postModal.open").count() == 1
    assert "THE GOOD VERSION" in page.locator("#pmBody").inner_text()


def test_history_panel_does_not_resize_when_switching_revisions(page, relay_server):
    """The panel used to be sized by its contents, so selecting a revision
    collapsed it to the height of the loading line and re-inflated when the body
    arrived — a visible jump on every click. Panes now exist up front and scroll
    internally, so the shell must not move at all."""
    post = _api_post(relay_server, {"title": "Steady Panel", "content": "SHORT", "tags": ["homelab"]})
    _api_patch(relay_server, post["id"], {"content": "A MUCH LONGER BODY\n" * 60})
    _api_patch(relay_server, post["id"], {"content": "tiny again"})

    page.reload()
    page.get_by_text("Steady Panel").first.wait_for(timeout=10_000)
    page.get_by_text("Steady Panel").first.click()
    page.locator("#postModal.open").wait_for(timeout=10_000)
    page.locator("#pmHistory").click()
    page.locator("#historyModal.open").wait_for(timeout=10_000)
    page.locator("#hmBody .hm-rev").first.wait_for(timeout=10_000)
    page.wait_for_timeout(400)  # let the 0.18s modalIn entry animation settle

    def size():
        box = page.locator(".hm-inner").bounding_box()
        return (round(box["width"]), round(box["height"]))

    seen = {size()}
    rows = page.locator("#hmBody .hm-rev")
    assert rows.count() >= 3, "need several revisions of differing length"
    for i in range(rows.count()):
        rows.nth(i).click()
        page.wait_for_timeout(120)   # catch it mid-load, where the collapse used to happen
        seen.add(size())
        page.locator("#hmBody .hm-body-text:not(.hm-diff)").wait_for(timeout=10_000)
        seen.add(size())
    assert len(seen) == 1, f"panel changed size while switching revisions: {sorted(seen)}"


def test_history_panel_keeps_the_revision_list_visible_while_previewing(page, relay_server):
    """Two panes, not a stacked list-then-preview: the list has to stay on screen
    so versions can actually be compared."""
    _api_post(relay_server, {"title": "History Layout Check", "content": "v1", "tags": ["homelab"]})
    page.reload()
    page.get_by_text("History Layout Check").first.wait_for(timeout=10_000)
    page.get_by_text("History Layout Check").first.click()
    page.locator("#postModal.open").wait_for(timeout=10_000)
    page.locator("#pmHistory").click()
    page.locator("#historyModal.open").wait_for(timeout=10_000)
    rows = page.locator("#hmBody .hm-rev")
    rows.first.wait_for(timeout=10_000)
    rows.first.click()
    page.locator("#hmBody .hm-body-text:not(.hm-diff)").wait_for(timeout=10_000)
    assert rows.first.is_visible(), "the revision list was pushed out of view by the preview"


def test_history_revision_rows_show_the_whole_message(page, relay_server):
    """The row put sha, message and timestamp on one line, so the message was
    squeezed between them and ellipsized to a couple of characters — "post 86
    update: …" rendered as "va…", which identifies nothing. Choosing which
    revision to restore is the entire job of this list."""
    post = _api_post(
        relay_server,
        {"title": "Scarif — Server Build Project", "content": "v1", "tags": ["homelab"]},
    )
    _api_patch(relay_server, post["id"], {"content": "v2"})

    page.reload()
    page.get_by_text("Scarif — Server Build Project").first.wait_for(timeout=10_000)
    page.get_by_text("Scarif — Server Build Project").first.click()
    page.locator("#postModal.open").wait_for(timeout=10_000)
    page.locator("#pmHistory").click()
    page.locator("#historyModal.open").wait_for(timeout=10_000)
    page.locator("#hmBody .hm-rev").first.wait_for(timeout=10_000)

    rows = page.evaluate(
        """() => [...document.querySelectorAll('.hm-msg')].map(m => ({
            text: m.textContent,
            // Both axes: line-clamp overflows vertically, a single-line ellipsis
            // horizontally. Checking only one made this test pass either way.
            clipped: m.scrollHeight > m.clientHeight + 1 || m.scrollWidth > m.clientWidth + 1,
        }))"""
    )
    assert rows, "no revisions listed"
    for row in rows:
        assert not row["clipped"], f"message clipped in the list: {row['text']!r}"
        assert len(row["text"]) > 12, f"suspiciously short message: {row['text']!r}"
    # the newest is marked so the current state is identifiable at a glance
    assert page.locator("#hmBody .hm-badge").count() == 1


def test_history_panel_closes_on_escape(page, relay_server):
    _api_post(relay_server, {"title": "History Escape Check", "content": "v1", "tags": ["homelab"]})
    page.reload()
    page.get_by_text("History Escape Check").first.wait_for(timeout=10_000)
    page.get_by_text("History Escape Check").first.click()
    page.locator("#postModal.open").wait_for(timeout=10_000)
    page.locator("#pmHistory").click()
    page.locator("#historyModal.open").wait_for(timeout=10_000)
    page.keyboard.press("Escape")
    page.locator("#historyModal.open").wait_for(state="detached", timeout=5_000)
    # the post modal it opened over is still there
    assert page.locator("#postModal.open").count() == 1


# ── tag config form (sidebar) ────────────────────────────────────────────────


def _open_tag_config(page, tag: str):
    row = page.locator(".tag-item", has_text=tag).first
    row.hover()
    row.locator(".tag-config-btn").click()
    page.wait_for_timeout(150)


def test_tag_config_form_stays_inside_the_sidebar(page):
    """It used to spill out of the sidebar, taking its controls off-screen with it
    — the row could then only be closed by reloading the page.

    `datetime-local` has a wide min-content width, and a flex child's automatic
    minimum is min-content unless `min-width: 0` says otherwise. How wide that
    widget renders depends on browser, locale and zoom, so the sidebar is forced
    narrow here rather than trusting this browser to reproduce it: without the
    fix the form measures ~196px inside a 149px sidebar, with it ~123px. A test
    that only ran at the default width passed either way and proved nothing.
    """
    page.locator(".tag-item").first.wait_for(timeout=10_000)
    page.add_style_tag(
        content="#sidebarEl, .sidebar { width: 150px !important; min-width: 150px !important; }"
    )
    _open_tag_config(page, "homelab")
    page.locator(".tag-config-form").wait_for(timeout=5_000)

    fits = page.evaluate(
        """() => {
            const bar = document.getElementById('sidebarEl');
            const form = document.querySelector('.tag-config-form');
            return { available: bar.clientWidth, needed: form.scrollWidth };
        }"""
    )
    assert fits["needed"] <= fits["available"], (
        f"form needs {fits['needed']}px in a {fits['available']}px sidebar — it will spill out"
    )

    overflowing = page.evaluate(
        """() => {
            const bar = document.getElementById('sidebarEl').getBoundingClientRect();
            const bad = [];
            for (const el of document.querySelectorAll('.tag-config-form, .tag-config-form *')) {
                const r = el.getBoundingClientRect();
                if (r.width && (r.right > bar.right + 1 || r.left < bar.left - 1)) {
                    bad.push(`${el.className || el.tagName}: ${Math.round(r.left)}..${Math.round(r.right)}`);
                }
            }
            return bad;
        }"""
    )
    assert not overflowing, "tag config form spilled outside the sidebar:\n  " + "\n  ".join(overflowing)
    assert page.locator(".tc-save").is_visible()
    assert page.locator(".tc-cancel").is_visible()


def test_only_one_tag_config_form_can_be_open(page):
    """Opening a second used to stack another form over the tag list."""
    page.locator(".tag-item").first.wait_for(timeout=10_000)
    _open_tag_config(page, "homelab")
    assert page.locator(".tag-config-form").count() == 1
    _open_tag_config(page, "radio")
    assert page.locator(".tag-config-form").count() == 1, "a second form stayed open"


def test_tag_config_form_can_be_dismissed(page):
    page.locator(".tag-item").first.wait_for(timeout=10_000)

    _open_tag_config(page, "homelab")
    page.locator(".tc-cancel").click()
    page.wait_for_timeout(150)
    assert page.locator(".tag-config-form").count() == 0, "Cancel did not close it"

    _open_tag_config(page, "homelab")
    page.keyboard.press("Escape")
    page.wait_for_timeout(150)
    assert page.locator(".tag-config-form").count() == 0, "Escape did not close it"

    _open_tag_config(page, "homelab")
    page.locator("#feed").click(position={"x": 5, "y": 5})
    page.wait_for_timeout(200)
    assert page.locator(".tag-config-form").count() == 0, "clicking away did not close it"


def test_the_tag_row_is_restored_after_closing_its_config(page):
    """The form replaces the row's contents, so the gear is gone while it is open
    — that is why closing is done with Cancel/Escape/click-away rather than by
    clicking the gear again. The row must come back intact afterwards, or the tag
    becomes unusable until a reload."""
    page.locator(".tag-item").first.wait_for(timeout=10_000)
    row = page.locator(".tag-item", has_text="homelab").first

    _open_tag_config(page, "homelab")
    assert row.locator(".tag-config-btn").count() == 0, "the gear survived inside the form"

    page.locator(".tc-cancel").click()
    page.wait_for_timeout(150)
    assert row.locator(".tag-name").inner_text() == "homelab"
    assert row.locator(".tag-config-btn").count() == 1, "the gear did not come back"
    assert row.locator(".tag-rename").count() == 1, "the rename control did not come back"

    # and it still works a second time
    _open_tag_config(page, "homelab")
    assert page.locator(".tag-config-form").count() == 1


def test_tag_row_controls_are_drawn_icons_with_labels(page):
    """The rename control was ✏︎ with a text-presentation selector, which renders
    as a thin horizontal stroke at this size — read as a minus, i.e. "remove tag".
    Drawn SVGs cannot degrade into a glyph the font happens to pick, and the
    accessible names say what each does."""
    page.locator(".tag-item").first.wait_for(timeout=10_000)
    row = page.locator(".tag-item", has_text="homelab").first
    row.hover()

    rename, expiry = row.locator(".tag-rename"), row.locator(".tag-config-btn")
    assert rename.locator("svg").count() == 1, "rename control is not a drawn icon"
    assert expiry.locator("svg").count() == 1, "expiry control is not a drawn icon"
    assert rename.get_attribute("aria-label") == "Rename tag"
    assert expiry.get_attribute("aria-label") == "Expiry settings"

    # a real hit area, not a 10px glyph
    for control, name in ((rename, "rename"), (expiry, "expiry")):
        box = control.bounding_box()
        assert box["width"] >= 15 and box["height"] >= 15, f"{name} control is {box} — too small to hit"


# ── editing ──────────────────────────────────────────────────────────────────


def _edit_first_card(page, title: str):
    card = page.locator(".feed .post", has_text=title).first
    card.hover()
    card.locator(".btn-edit").click()
    page.locator("#editModal.open").wait_for(timeout=10_000)
    page.wait_for_timeout(300)


def test_editing_opens_a_roomy_modal_in_both_views(page, relay_server):
    """Editing used to replace the card's contents. In grid view that is a ~200px
    column, so the textarea was a few words wide and a long note unusable."""
    _api_post(relay_server, {"title": "Roomy Edit", "content": "line\n" * 40, "tags": ["homelab"]})
    page.reload()
    page.get_by_text("Roomy Edit").first.wait_for(timeout=10_000)

    for view in ("#vtGrid", "#vtList"):
        page.locator(view).click()
        page.wait_for_timeout(250)
        _edit_first_card(page, "Roomy Edit")
        box = page.locator("#emBody .ef-content").bounding_box()
        assert box["width"] > 600, f"{view}: editor only {round(box['width'])}px wide"
        assert box["height"] > 200, f"{view}: editor only {round(box['height'])}px tall"
        # and nothing is being edited inside a card any more
        assert page.locator(".feed .post .edit-form").count() == 0
        page.locator("#emBody .btn-cancel").click()
        page.locator("#editModal.open").wait_for(state="detached", timeout=5_000)


def test_broken_link_highlight_ignores_a_valid_attachment_embed(page, relay_server):
    """The highlighter's WIKILINK_RE used to match a leading "!" too, so a
    genuine ![[attachment]] embed — checked against post titles, since the
    overlay has no attachment list — always read as broken and painted every
    valid image/file embed red (relay #198 N-5 follow-up, found auditing the
    editor alongside the lint_vault false-positive fixes)."""
    _api_attachment(relay_server, "chart.png")
    _api_post(relay_server, {
        "title": "Embed Highlight Check", "tags": ["homelab"],
        "content": "See the chart: ![[chart.png]]\n",
    })
    page.reload()
    page.get_by_text("Embed Highlight Check").first.wait_for(timeout=10_000)
    _edit_first_card(page, "Embed Highlight Check")
    page.locator("#emBody .ef-content").wait_for(timeout=10_000)
    page.wait_for_timeout(500)   # loadLinkIndex() + repaint
    assert page.locator("#emBody .ef-broken-link").count() == 0


def test_broken_link_highlight_ignores_a_backticked_syntax_example(page, relay_server):
    """Same false positive the lint scanner had (relay #198 N-5 follow-up):
    a post documenting relay's own [[wikilink]] syntax must not have its own
    examples painted as broken links."""
    _api_post(relay_server, {
        "title": "Syntax Highlight Check", "tags": ["dev"],
        "content": "Wikilinks look like `[[Nonexistent Post]]`.\n",
    })
    page.reload()
    page.get_by_text("Syntax Highlight Check").first.wait_for(timeout=10_000)
    _edit_first_card(page, "Syntax Highlight Check")
    page.locator("#emBody .ef-content").wait_for(timeout=10_000)
    page.wait_for_timeout(500)
    assert page.locator("#emBody .ef-broken-link").count() == 0


def test_editing_from_the_modal_saves_and_updates_the_card(page, relay_server):
    post = _api_post(relay_server, {"title": "Save Me", "content": "before", "tags": ["homelab"]})
    page.reload()
    page.get_by_text("Save Me").first.wait_for(timeout=10_000)
    _edit_first_card(page, "Save Me")

    page.locator("#emBody .ef-content").fill("after the edit")
    page.locator("#emBody .btn-save").click()
    page.locator("#editModal.open").wait_for(state="detached", timeout=10_000)

    page.wait_for_function(
        """(id) => {
            const card = document.querySelector(`[data-id="${id}"]`);
            return card && card.textContent.includes('after the edit');
        }""",
        arg=post["id"],
        timeout=10_000,
    )


def test_cancelling_an_untouched_edit_closes_without_a_prompt(page, relay_server):
    _api_post(relay_server, {"title": "Untouched Edit Check", "content": "v1", "tags": ["homelab"]})
    page.reload()
    page.get_by_text("Untouched Edit Check").first.wait_for(timeout=10_000)
    _edit_first_card(page, "Untouched Edit Check")
    page.locator("#emBody .btn-cancel").click()
    page.locator("#editModal.open").wait_for(state="detached", timeout=5_000)


# Left to right, and the order is a safety property rather than a preference:
# "+ New Post" used to sit directly beside Disconnect, so one slipped click
# ended the session instead of opening the composer. The two icon buttons are
# the buffer.
HEADER_CONTROLS = ["newPostBtn", "themeBtn", "statusBtn", "disconnectBtn"]

_HEADER_BOXES = """
(ids) => ids.map(id => {
  const el = document.getElementById(id);
  if (!el) return { id, missing: true };
  const r = el.getBoundingClientRect();
  return {
    id,
    w: Math.round(r.width), h: Math.round(r.height),
    top: Math.round(r.top), left: Math.round(r.left),
    label: el.getAttribute('aria-label') || el.textContent.trim(),
    title: el.getAttribute('title') || '',
    svgs: el.querySelectorAll('svg').length,
    text: el.textContent.trim(),
  };
})
"""


def test_header_controls_are_one_visual_set(page):
    """Every control in the header row shares a height and a baseline.

    They used to be sized by their contents: a text "i", an emoji sun and the
    word "disconnect" in the same row rendered at three different optical
    weights, and only two of them had a box at all. Compared as a set — the
    point is that they agree, not what they agree on, so a future restyle is
    made in one place.
    """
    page.set_viewport_size({"width": 1200, "height": 500})
    page.locator("#newPostBtn").wait_for(timeout=10_000)
    boxes = page.evaluate(_HEADER_BOXES, HEADER_CONTROLS)

    missing = [b["id"] for b in boxes if b.get("missing")]
    assert not missing, f"header controls absent: {missing}"

    assert len({b["h"] for b in boxes}) == 1, f"heights differ: {[(b['id'], b['h']) for b in boxes]}"
    assert len({b["top"] for b in boxes}) == 1, f"not on one baseline: {[(b['id'], b['top']) for b in boxes]}"

    order = [b["id"] for b in sorted(boxes, key=lambda b: b["left"])]
    assert order == HEADER_CONTROLS, f"header order changed: {order}"
    # The invariant behind the order, stated separately so it survives a future
    # rearrangement: nothing destructive may border the primary action.
    assert abs(order.index("newPostBtn") - order.index("disconnectBtn")) > 1, (
        "Disconnect is adjacent to + New Post — one slipped click ends the session"
    )

    icons = [b for b in boxes if b["id"] != "newPostBtn"]
    assert all(b["w"] == b["h"] for b in icons), f"icon buttons not square: {icons}"
    assert len({b["w"] for b in icons}) == 1, f"icon buttons differ in size: {icons}"

    # Every control needs an accessible name. A tooltip is required only of the
    # ones with no visible text — an icon with neither is a mystery, which is
    # what "disconnect" would have become the moment it lost its word. The
    # labelled primary action does not need one.
    for b in boxes:
        assert b["label"], f"{b['id']} has no accessible name"
        if not b["text"]:
            assert b["title"], f"{b['id']} is icon-only and has no tooltip"


def test_the_theme_control_is_a_menu_button_not_a_toggle(page):
    """It opens a picker, so it must not look like a two-state switch.

    It shipped as ☀/☾ that swapped on click — correct when there were two themes
    and a toggle, actively misleading once it became a three-item menu. The icon
    is now a drawn palette that does not change with the theme; only the label
    does, and it names the theme in use.
    """
    btn = page.locator("#themeBtn")
    assert btn.get_attribute("aria-haspopup") == "menu"
    assert page.evaluate("() => document.getElementById('themeBtn').textContent.trim()") == "", (
        "the theme button renders text — a glyph here reads as a toggle"
    )
    assert page.evaluate("() => document.getElementById('themeBtn').querySelectorAll('svg').length") == 1

    def icon() -> str:
        return page.evaluate("() => document.getElementById('themeBtn').innerHTML")

    before = icon()
    btn.click()
    page.locator('.theme-opt[data-theme-id="light"]').click()
    page.wait_for_timeout(300)
    assert page.evaluate("() => document.documentElement.getAttribute('data-theme')") == "light"
    assert icon() == before, "the icon changed with the theme — that is toggle behaviour"
    assert "Relay Light" in (btn.get_attribute("title") or ""), "the tooltip does not name the live theme"


def test_the_reading_column_holds_every_block(page, relay_server):
    """One centred column: prose, headings, rules, tables — all of it.

    This arrived in three wrong shapes before it was right, and each is a
    distinct failure the assertions below cover.

    * Capping the measure fixed the reading *width* and left the placement
      wrong: in a 1320px panel the text sat 20px from the left with ~600px of
      dead space. Hence the centring check.
    * Centring the body alone was worse — the title, tags and id pill stayed
      hard left while the prose floated away. Hence the title check.
    * A measure in `ch` resolves against each element's *own* font, so
      sans-serif headings got a wider column than the monospace prose and hung
      out to its left. Hence the shared-edge check, and the heading in the
      fixture: without one it cannot see that at all.

    Wide blocks were then let out of the column — first centred, then anchored
    left and spilling right — and both read as unbalanced. Everything is capped
    now, so a table that still cannot fit scrolls *inside* the column.
    """
    # Deliberately hostile: a heading (different font), a rule, and a table with
    # cells long enough to overflow if it were left to size itself. With tame
    # content most of these assertions are vacuous.
    body = (
        "## A section heading\n\n"
        + "Relay keeps posts as plain Markdown files in an Obsidian-compatible vault. " * 6
        + "\n\n---\n\n### A smaller heading\n\nMore prose under it.\n"
        + "\n| Conto | Rendimento lordo | Netto | Ruolo | E deployabile? |\n|---|---|---|---|---|\n"
        "| MedioCredito liquido a scadenza | 1.90% lordo annuo | 1.41% (ritenuta IT 26%) "
        "| eccedenza sopra la soglia dei 25k a target | Si, unica fonte di deployment corrente |\n"
        "| Trading 212 conto remunerato | 2.20% lordo annuo | 1.78% il miglior liquido "
        "| runway della pie piu emergenza di terzo livello | No, non si trasferisce su IBKR |\n"
    )
    _api_post(relay_server, {"title": "Reading Column", "content": body, "tags": ["homelab"]})

    page.set_viewport_size({"width": 1800, "height": 1000})
    page.reload()
    page.get_by_text("Reading Column").first.wait_for(timeout=10_000)
    page.get_by_text("Reading Column").first.click()
    page.locator("#postModal.open").wait_for(timeout=10_000)
    page.wait_for_timeout(400)

    m = page.evaluate(
        """() => {
          const body = document.querySelector('#pmBody').getBoundingClientRect();
          const kids = [...document.querySelectorAll('#pmBody .post-body > *')];
          const box = e => e.getBoundingClientRect();
          const title = box(document.querySelector('.pm-title'));
          const wraps = [...document.querySelectorAll('#pmBody .table-scroll, #pmBody pre')];
          return {
            panel: Math.round(body.width),
            tags: kids.map(e => e.tagName),
            edges: [...new Set(kids.map(e => Math.round(box(e).left - body.left)))],
            widths: [...new Set(kids.map(e => Math.round(box(e).width)))],
            rights: [...new Set(kids.map(e => Math.round(body.right - box(e).right)))],
            titleLeft: Math.round(title.left - body.left),
            clipped: wraps.filter(w => w.scrollWidth > w.clientWidth + 1).length,
          };
        }"""
    )

    assert len(m["tags"]) >= 4, f"fixture did not render enough blocks: {m['tags']}"
    assert len(m["edges"]) == 1, (
        f"blocks do not share a left edge — {m['tags']} at {m['edges']}; "
        "a font-relative measure gives each element its own column"
    )
    assert len(m["widths"]) == 1, f"blocks are not one column wide: {m['tags']} at {m['widths']}"
    assert abs(m["edges"][0] - m["rights"][0]) <= 4, (
        f"the column is not centred: {m['edges'][0]} left vs {m['rights'][0]} right"
    )
    assert m["edges"][0] > 60, f"no meaningful centring happened: {m}"
    assert m["widths"][0] < m["panel"] * 0.75, (
        f"the column is not narrower than the panel: {m['widths'][0]} of {m['panel']}"
    )
    assert abs(m["titleLeft"] - m["edges"][0]) <= 6, (
        f"the title does not share the column ({m['titleLeft']} vs {m['edges'][0]}) — "
        "centring the body alone is a failure this test exists to catch"
    )
    # Horizontal overflow carries no affordance, so a clipped column does not
    # look clipped, it looks absent — and the one that goes is the rightmost.
    assert m["clipped"] == 0, "a table or code block is clipped with nothing to say so"


def test_every_form_control_has_an_accessible_name(page):
    """A `<label>` next to a field is not attached to it.

    The compose panel and the edit form both rendered `<label>Title</label>`
    followed by an unassociated `<input>`: correct visually, invisible to
    assistive tech, which then falls back to the placeholder — and the
    placeholder disappears the moment you type. `for`/`id` on all nine, plus an
    `aria-label` on the search field, which had no label at all.
    """
    find_unnamed = """() => [...document.querySelectorAll('input, textarea, select')]
         .filter(e => e.getBoundingClientRect().width > 0 && e.type !== 'hidden')
         .filter(e => !(e.labels && e.labels.length) && !e.getAttribute('aria-label'))
         .map(e => e.id || e.className || e.tagName)"""

    # New Post is a modal now (it was an inline panel), so the two forms are
    # checked one at a time rather than both open at once.
    page.locator("#newPostBtn").click()
    page.locator("#composePanel.open").wait_for(timeout=10_000)
    page.wait_for_timeout(250)
    unnamed = page.evaluate(find_unnamed)
    assert not unnamed, f"controls with no accessible name (placeholder is not one): {unnamed}"
    page.keyboard.press("Escape")
    page.locator("#composePanel.open").wait_for(state="detached", timeout=5_000)

    page.locator(".post-title").nth(2).click()
    page.locator("#postModal.open").wait_for(timeout=10_000)
    page.locator("#pmEdit").click()
    page.locator("#editModal.open").wait_for(timeout=10_000)
    page.wait_for_timeout(250)
    unnamed = page.evaluate(find_unnamed)
    assert not unnamed, f"controls with no accessible name (placeholder is not one): {unnamed}"


def test_the_sidebar_is_thumb_sized_on_a_phone(mobile_page):
    """The sidebar is a drawer on mobile, so its controls are touch targets.

    Measured before this: the tab strip 41x22, the tag row's rename and expiry
    icons 17x17, the add button 22x18 — all well under the 44px floor the sheets
    and the header already hold. The floor was applied where it was visible and
    not where it was behind a drawer.
    """
    mobile_page.wait_for_timeout(400)
    small = mobile_page.evaluate(
        """() => {
          const sels = ['.sb-tab', '.sidebar-add-btn', '.tag-rename', '.tag-config-btn', '.tag-item'];
          const out = [];
          for (const sel of sels) {
            for (const e of document.querySelectorAll(sel)) {
              const r = e.getBoundingClientRect();
              if (!r.width || !r.height) continue;
              if (r.width < 44 || r.height < 44) {
                out.push(sel + ' ' + Math.round(r.width) + 'x' + Math.round(r.height));
              }
            }
          }
          return [...new Set(out)];
        }"""
    )
    assert not small, f"sidebar controls below the 44px touch floor: {small}"


def test_the_phone_menus_show_their_whole_label(mobile_page):
    """On a phone the search field takes its own row, so neither menu needs the
    66px ellipsis cap any more — it once cut "Hybrid" to "Hy…"."""
    page = mobile_page
    page.locator(".feed .post").first.wait_for(timeout=10_000)
    page.evaluate("""() => {
        const m = document.getElementById('modeSelect');
        m.style.display = '';
        m.value = 'semantic';   // the longest option
    }""")
    for sel in ("#modeSelect", "#sortField"):
        # A <select>'s scrollWidth never reports a clipped label: measure the
        # selected option's text against the box between its paddings.
        room, text = page.locator(sel).evaluate("""el => {
            const cs = getComputedStyle(el);
            const ctx = document.createElement('canvas').getContext('2d');
            ctx.font = `${cs.fontSize} ${cs.fontFamily}`;
            const room = el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
            return [room, ctx.measureText(el.selectedOptions[0].text).width];
        }""")
        assert text <= room, f"{sel} label is cropped ({text:.0f}px of text in {room:.0f}px)"
