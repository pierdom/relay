"""The view toggle offers only what a width can show, and Delete lives in the
opened note rather than on every feed card.

Below 769px the three-column view is the list, so its button did nothing; on a
phone the grid is one column as well, so the toggle goes and the feed is the
list whatever view was saved. A red Delete on every hovered card was heavy for a
feed; the opened note (modal or pane) keeps it, beside its Undo toast.
"""
from __future__ import annotations

import uuid

from .test_bug_pass import _api


def _toggle_buttons(page) -> dict[str, bool]:
    return {b: page.locator(f"#{b}").is_visible() for b in ("vtList", "vtGrid", "vtReader")}


def _active(page) -> list[str]:
    return page.eval_on_selector_all(".view-toggle .vt-btn.active", "els => els.map(e => e.id)")


def test_a_phone_has_no_view_toggle_and_shows_the_list(mobile_page):
    page = mobile_page
    assert _toggle_buttons(page) == {"vtList": False, "vtGrid": False, "vtReader": False}
    page.evaluate("localStorage.setItem('relay-view', 'grid')")
    page.reload()
    page.locator(".feed .post").first.wait_for()
    assert not page.locator("#feed.grid").count()

    # The saved grid comes back once the window is wide again, toggle and all.
    page.set_viewport_size({"width": 1280, "height": 900})
    page.locator("#feed.grid").wait_for(timeout=5_000)
    assert _toggle_buttons(page) == {"vtList": True, "vtGrid": True, "vtReader": True}
    assert _active(page) == ["vtGrid"]


def test_a_narrow_window_offers_list_and_grid_but_not_three_columns(page):
    page.set_viewport_size({"width": 700, "height": 900})
    page.wait_for_timeout(200)
    assert _toggle_buttons(page) == {"vtList": True, "vtGrid": True, "vtReader": False}

    # A saved three-column view is the list here, and the toggle says so.
    page.evaluate("localStorage.setItem('relay-view', 'reader')")
    page.reload()
    page.locator(".feed .post").first.wait_for()
    assert _active(page) == ["vtList"]
    page.locator("#vtGrid").click()
    page.locator("#feed.grid").wait_for()
    assert _active(page) == ["vtGrid"]
    # The grid's last button keeps the group's rounded end.
    radius = page.eval_on_selector("#vtGrid", "e => getComputedStyle(e).borderTopRightRadius")
    assert radius == "4px", radius


def test_feed_cards_have_no_delete_but_the_opened_note_does(page, relay_server):
    title = f"No card delete {uuid.uuid4().hex[:6]}"
    post = _api(relay_server, "POST", "/posts", {"title": title, "content": "x", "tags": ["homelab"]})
    page.reload()
    card = page.locator(f'.post[data-id="{post["id"]}"]')
    card.wait_for()
    card.hover()
    card.locator(".btn-edit").wait_for(state="visible")
    assert page.locator(".feed .btn-delete").count() == 0

    card.locator("a.post-title").click()
    page.locator("#postModal.open").wait_for()
    page.locator("#pmDelete").click()
    card.wait_for(state="detached", timeout=10_000)
    page.locator(".toast", has_text=title).wait_for()
