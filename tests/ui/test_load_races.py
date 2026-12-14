"""Two loading races the CI flakes were pointing at (December 2026).

- `test_ctrl_k_jumps_to_a_post_by_title` timed out: Ctrl-K pressed right after
  a reload searched the link index before the fresh one had arrived, and the
  open switcher never looked again. It now re-matches when the index lands.
- `test_the_files_list_marks_folders_and_aligns_them` timed out: Files clicked
  while sign-in's tag list was still loading, and the tags painted over the
  files list. A sidebar list now paints only if its tab is still showing.

Each test holds the slow response back on purpose, so the race is certain
rather than a matter of runner speed.
"""
from __future__ import annotations

import pytest

from .test_bug_pass import _api, _unique

pytestmark = pytest.mark.ui


def _hold(page, pattern: str) -> list:
    held: list = []
    page.route(pattern, lambda route: held.append(route))
    return held


def _release(page, pattern: str, held: list) -> None:
    for route in held:
        route.continue_()
    page.unroute(pattern)


def test_the_switcher_finds_a_post_whose_index_arrived_after_it_opened(page, relay_server):
    title = _unique("Late index")
    _api(relay_server, "POST", "/posts", {"title": title, "content": "x", "tags": ["homelab"]})
    held = _hold(page, "**/links")
    page.reload()
    page.locator("#newPostBtn").wait_for()
    page.wait_for_function("() => true")      # let the held request register
    page.keyboard.press("Control+k")
    page.locator("#switcherModal.open").wait_for()
    page.keyboard.type(title.split()[-1])
    assert page.locator(".sw-item", has_text=title).count() == 0   # not in any index yet
    page.wait_for_timeout(200)
    assert held, "the link index request was never made"
    _release(page, "**/links", held)
    page.locator(".sw-item", has_text=title).wait_for(timeout=5_000)
    assert page.locator(".sw-item").first.get_attribute("aria-selected") == "true"


def test_a_slow_tag_list_does_not_paint_over_the_files_tab(page, relay_server):
    page.locator("#tabTags").click()
    held = _hold(page, "**/tags")
    page.locator("#tabTree").click()
    page.locator("#tabTags").click()           # a /tags request now in flight, held
    page.wait_for_timeout(200)
    assert held, "the tag list request was never made"
    page.locator("#tabFiles").click()
    page.locator("#tagList .folder-item").first.wait_for()
    _release(page, "**/tags", held)
    page.wait_for_timeout(500)                 # the tag list's response has landed
    assert page.locator("#tagList .tag-item:not(.folder-item)").count() == 0
    assert page.locator("#tagList .folder-item").count() >= 1
