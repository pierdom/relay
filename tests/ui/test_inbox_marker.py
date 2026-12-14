"""Notes still in Inbox say so (web-UI review, December 2026).

A note with no domain tag files into Inbox, but its card showed nothing — the
tag row was simply empty — so nothing said it was waiting to be filed. It now
carries an "Inbox" marker in the tag row, on its card and in the post view,
which opens the Inbox folder. A filed note has none.
"""
from __future__ import annotations

import pytest

from .test_bug_pass import _api, _open_post, _unique

pytestmark = pytest.mark.ui


def test_an_unfiled_note_carries_an_inbox_marker_that_opens_inbox(page, relay_server):
    unfiled = _api(relay_server, "POST", "/posts", {"title": _unique("Unfiled thought"), "content": "loose end"})
    filed = _api(relay_server, "POST", "/posts", {"title": _unique("Filed note"), "content": "x", "tags": ["homelab"]})
    page.reload()
    card = page.locator(".feed .post", has_text=unfiled["title"]).first
    card.wait_for()
    marker = card.locator(".post-tags .inbox-pill")
    assert marker.inner_text().strip() == "Inbox"
    assert marker.locator("svg").count() == 1
    assert page.locator(".feed .post", has_text=filed["title"]).first.locator(".inbox-pill").count() == 0

    # The marker is the post view's too.
    _open_post(page, relay_server, unfiled["id"])
    assert page.locator("#pmMeta .inbox-pill").is_visible()
    page.keyboard.press("Escape")

    # Clicking it filters the feed to the Inbox folder, without opening the card.
    page.locator(".feed .post", has_text=unfiled["title"]).first.locator(".inbox-pill").click()
    page.locator(".search-scope").wait_for(state="visible", timeout=5_000)
    assert page.locator(".search-scope").inner_text().startswith("Inbox/")
    assert not page.locator("#postModal.open").count()
    page.wait_for_function("t => [...document.querySelectorAll('.feed .post')].some(c => c.textContent.includes(t))",
                           arg=unfiled["title"])
    assert page.locator(".feed .post", has_text=filed["title"]).count() == 0
