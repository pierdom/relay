"""Regressions from the December 2026 web-UI review (screenshots of every view,
desktop, tablet and phone, Relay Dark and Relay Light, against a seeded vault).

Each test pins one thing the review found:

- a grid tile with a hero image cut its last line of text in half;
- the login card's mark stayed on the dark-theme file and all but vanished on
  light themes;
- the quick switcher let a long title run off the edge and push its #id out;
- a table's short values ("64 GB") wrapped onto two lines beside a prose column;
- list cards put tags at the far right, every other view under the title;
- the opened master document stretched its badge into a full-width banner;
- the Files tab named its first row "All files" where Tags and Tree say "all";
- the status panel broke the vault path mid-name.
"""
from __future__ import annotations

import base64
import struct
import zlib

import pytest

from .conftest import _logged_in
from .test_bug_pass import _api, _filter_tag, _open_post, _tag, _unique

pytestmark = pytest.mark.ui


def _png(w: int, h: int) -> str:
    raw = b"".join(b"\x00" + b"\x46\x78\xb4" * w for _ in range(h))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return base64.b64encode(data).decode()


_PROSE = ("Relay keeps every note as a plain Markdown file, so the same text opens in Obsidian, "
          "nvim and the browser. Agents publish over MCP while humans edit the files directly. ") * 3


def test_a_grid_tile_with_an_image_ends_its_text_on_a_whole_line(page, relay_server):
    tag = _tag()
    name = f"tile-{tag}.png"
    _api(relay_server, "POST", "/attachments", {"filename": name, "data": _png(480, 240), "folder": "Homelab"})
    # The worst case: a two-line title, and a body that opens on a heading.
    post = _api(relay_server, "POST", "/posts", {
        "title": _unique("A pictured tile whose title is long enough to wrap"),
        "content": f"## Section\n\n![[{name}]]\n\n{_PROSE}", "tags": [tag],
    })
    page.set_viewport_size({"width": 1400, "height": 900})
    _filter_tag(page, tag)
    page.locator("#vtGrid").click()
    tile = page.locator(f'#feed.grid .post[data-id="{post["id"]}"]')
    tile.locator(".post-media img").wait_for()
    page.wait_for_timeout(400)
    clip = tile.evaluate("""t => {
        const wrap = t.querySelector('.post-body-wrap').getBoundingClientRect();
        const shown = [...t.querySelectorAll('.post-body > *')].filter(e => getComputedStyle(e).display !== 'none');
        return { wrapBottom: wrap.bottom, bottoms: shown.map(e => e.getBoundingClientRect().bottom) };
    }""")
    assert clip["bottoms"] and max(clip["bottoms"]) <= clip["wrapBottom"] + 1, clip
    page.locator("#vtList").click()


def test_the_login_mark_follows_a_light_theme(relay_server, seed, browser):
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    try:
        page = context.new_page()
        page.add_init_script("localStorage.setItem('relay-theme', 'light')")
        page.goto(relay_server)
        page.locator("#apiKeyInput").wait_for(state="visible")
        src = page.locator(".login-mark").get_attribute("src")
        assert src.endswith("/relay-mark.svg"), src
    finally:
        context.close()


def test_the_switcher_cuts_a_long_title_and_keeps_its_id(page, relay_server):
    post = _api(relay_server, "POST", "/posts", {
        "title": _unique("Switcher " + "overlong title " * 8), "content": "x", "tags": ["homelab"],
    })
    page.reload()   # the switcher reads the link index, loaded with the page
    page.locator(".feed .post").first.wait_for()
    page.keyboard.press("Control+k")
    page.locator("#switcherModal.open input").fill("Switcher overlong")
    item = page.locator(".sw-item", has_text=f"#{post['id']}")
    item.wait_for()
    box = item.evaluate("""li => {
        const r = li.getBoundingClientRect(), hint = li.querySelector('.ac-hint').getBoundingClientRect();
        const label = li.querySelector('.ac-label');
        return { right: r.right, hintRight: hint.right, hintWidth: hint.width,
                 cut: label.scrollWidth > label.clientWidth, ellipsis: getComputedStyle(label).textOverflow };
    }""")
    assert box["hintWidth"] > 0 and box["hintRight"] <= box["right"] + 0.5, box
    assert box["cut"] and box["ellipsis"] == "ellipsis", box
    page.keyboard.press("Escape")


def test_a_short_table_column_stays_on_one_line(page, relay_server):
    post = _api(relay_server, "POST", "/posts", {"title": _unique("Hosts"), "tags": ["homelab"], "content": (
        "| Host | Role | RAM | Notes |\n|---|---|---|---|\n"
        "| bespin | Docker host, reverse proxy, relay | 64 GB | Runs every public service behind the proxy, "
        "with a long note that has to wrap across several lines in the column |\n"
    )})
    page.set_viewport_size({"width": 900, "height": 900})
    _open_post(page, relay_server, post["id"])
    ram = page.locator("#pmBody td", has_text="64 GB")
    lines = ram.evaluate("""td => { const r = document.createRange(); r.selectNodeContents(td);
        return new Set([...r.getClientRects()].map(x => Math.round(x.top))).size; }""")
    assert lines == 1
    page.keyboard.press("Escape")


def test_list_cards_put_tags_under_the_title_like_every_other_view(page, relay_server):
    tag = _tag()
    post = _api(relay_server, "POST", "/posts", {"title": _unique("Tagged"), "content": "x", "tags": [tag, "homelab"]})
    page.set_viewport_size({"width": 1440, "height": 900})
    _filter_tag(page, tag)
    card = page.locator(f'#feed:not(.grid) .post[data-id="{post["id"]}"]')
    card.wait_for()
    pos = card.evaluate("""c => ({ title: c.querySelector('.post-title').getBoundingClientRect(),
                                   tag: c.querySelector('.tag-pill').getBoundingClientRect() })""")
    assert pos["tag"]["top"] >= pos["title"]["bottom"] - 1, pos
    assert abs(pos["tag"]["left"] - pos["title"]["left"]) < 2, pos


def test_the_opened_master_document_badge_is_the_size_of_its_words(page, relay_server):
    _open_post(page, relay_server, 0)
    widths = page.evaluate("""() => ({
        badge: document.querySelector('#postModal .pm-master-badge').getBoundingClientRect().width,
        body: document.querySelector('#pmBody').getBoundingClientRect().width })""")
    assert widths["badge"] < widths["body"] / 2, widths
    page.keyboard.press("Escape")


def test_the_files_tab_names_its_first_row_all_like_tags_and_tree(page):
    page.locator("#tabFiles").click()
    page.locator("#attachmentsView").wait_for(state="visible")
    first = page.locator("#tagList .folder-item").first.locator(".tag-name")
    first.wait_for()
    assert first.text_content().strip() == "all"
    page.locator("#tabTags").click()
    page.locator("#newPostBtn").wait_for(state="visible")


def test_the_status_panel_breaks_the_vault_path_at_slashes(relay_server, seed, browser):
    context, page = _logged_in(relay_server, browser, viewport={"width": 1280, "height": 900})
    try:
        page.locator("#statusBtn").click()
        page.locator("#smBody .sm-feat").first.wait_for()
        page.locator("#smTabVault").click()
        dd = page.locator("#smBody dt", has_text="Path").locator("xpath=following-sibling::dd[1]")
        dd.wait_for()
        assert dd.locator("wbr").count() >= 2
        assert dd.text_content().startswith("/")
    finally:
        context.close()


def test_list_cards_form_a_centred_column_on_a_wide_screen(page, relay_server):
    """Full width, a list card's text stopped at its measure and its thumbnail
    and actions sat at the far edge, an empty band between."""
    page.set_viewport_size({"width": 1600, "height": 900})
    page.locator("#vtList").click()
    card = page.locator("#feed:not(.grid) > .post:not(.pinned)").first
    card.wait_for()
    box = card.bounding_box()
    feed = page.locator("#feed").bounding_box()
    assert box["width"] <= 54 * 16 + 1, box
    left_margin = box["x"] - feed["x"]
    right_margin = feed["x"] + feed["width"] - (box["x"] + box["width"])
    assert abs(left_margin - right_margin) < 12, (left_margin, right_margin)


def test_theme_swatches_show_background_and_accent(page):
    page.locator("#themeBtn").click()
    swatch = page.locator('.theme-swatch[data-theme="gruvbox"]')
    swatch.wait_for()
    image = swatch.evaluate("s => getComputedStyle(s).backgroundImage")
    assert image.startswith("linear-gradient"), image
    page.keyboard.press("Escape")
