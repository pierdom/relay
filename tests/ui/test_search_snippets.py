"""Search results say why they matched (web-UI review, December 2026).

Searching "backup" returned "Homelab architecture", but its card showed the
note's opening, which never mentions a backup. A hit whose opening doesn't
show the match now quotes the passage that does, with the terms marked; a hit
in the opening keeps its usual preview.
"""
from __future__ import annotations

import pytest

from .test_bug_pass import _api, _unique

pytestmark = pytest.mark.ui


def test_a_deep_hit_quotes_its_passage_with_the_terms_marked(page, relay_server):
    word = f"zircon{_unique('').strip()[-6:]}"
    deep = _api(relay_server, "POST", "/posts", {
        "title": _unique("Deep hit"),
        "content": "An opening about something else entirely. " * 15
        + f"\n\nThe {word}s rotate weekly & the <i>old</i> one is kept. " + "Filler. " * 20,
    })
    early = _api(relay_server, "POST", "/posts", {"title": _unique("Early hit"), "content": f"{word} up front."})
    page.reload()
    page.locator(".feed .post").first.wait_for()
    page.locator("#searchInput").fill(word)
    # Only the two hits remain once the search has painted.
    page.wait_for_function("() => document.querySelectorAll('.feed .post').length === 2", timeout=10_000)

    card = page.locator(".feed .post", has_text=deep["title"]).first
    quote = card.locator(".post-match")
    assert quote.count() == 1
    assert "rotate weekly" in quote.inner_text()
    assert "An opening about something else" not in quote.inner_text()
    # The longer stemmed form is marked whole; the body's markup never renders.
    assert card.locator(".post-match mark").first.inner_text().lower() == f"{word}s"
    assert card.locator(".post-match i").count() == 0
    assert "& the" in quote.inner_text()

    # A hit already in the opening keeps the ordinary preview.
    other = page.locator(".feed .post", has_text=early["title"]).first
    assert other.locator(".post-match").count() == 0
    assert word in other.locator(".post-body").inner_text()

    # Clearing the search brings the opening back.
    page.locator("#searchClear").click()
    page.wait_for_function("() => !document.querySelector('.post-match')")
