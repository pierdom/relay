"""Two loading races the CI flakes were pointing at (December 2026).

- `test_ctrl_k_jumps_to_a_post_by_title` timed out: Ctrl-K pressed right after
  a reload searched the link index before the fresh one had arrived, and the
  open switcher never looked again. It now re-matches when the index lands.
- `test_the_files_list_marks_folders_and_aligns_them` timed out: Files clicked
  while sign-in's tag list was still loading, and the tags painted over the
  files list. A sidebar list now paints only if its tab is still showing.

Each test holds the slow response back on purpose, so the race is certain
rather than a matter of runner speed. The hold lives in the page (a wrapped
`fetch` waiting on a promise), not in a Playwright route: a route left
unanswered by a failing assertion hung the whole CI job at teardown.
"""
from __future__ import annotations

import pytest

from .test_bug_pass import _api, _unique

pytestmark = pytest.mark.ui

# Wraps fetch so a request whose path is exactly `path` waits until
# window.__release() — or 5 seconds, so nothing can wait forever.
HOLD = """(path) => {
  if (window.__held) return;
  let release;
  const gate = new Promise(r => { release = r; setTimeout(r, 5000); });
  window.__held = 0;
  window.__release = release;
  const real = window.fetch.bind(window);
  window.fetch = async (input, opts) => {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (url.pathname === path) { window.__held++; await gate; }
    return real(input, opts);
  };
}"""


def test_the_switcher_finds_a_post_whose_index_arrived_after_it_opened(page, relay_server):
    title = _unique("Late index")
    _api(relay_server, "POST", "/posts", {"title": title, "content": "x", "tags": ["homelab"]})
    page.add_init_script(f"({HOLD})('/links')")
    try:
        page.reload()
        page.locator("#newPostBtn").wait_for()
        page.wait_for_function("() => window.__held > 0", timeout=5_000)
        page.keyboard.press("Control+k")
        page.locator("#switcherModal.open").wait_for()
        page.keyboard.type(title.split()[-1])
        assert page.locator(".sw-item", has_text=title).count() == 0   # not in any index yet
    finally:
        page.evaluate("() => window.__release && window.__release()")
    page.locator(".sw-item", has_text=title).wait_for(timeout=5_000)
    assert page.locator(".sw-item").first.get_attribute("aria-selected") == "true"


def test_a_slow_tag_list_does_not_paint_over_the_files_tab(page, relay_server):
    page.evaluate(f"({HOLD})('/tags')")
    try:
        page.locator("#tabTree").click()
        page.locator("#tabTags").click()           # a /tags request now in flight, held
        page.wait_for_function("() => window.__held > 0", timeout=5_000)
        page.locator("#tabFiles").click()
        page.locator("#tagList .folder-item").first.wait_for()
    finally:
        page.evaluate("() => window.__release()")
    page.wait_for_timeout(500)                     # the tag list's response has landed
    assert page.locator("#tagList .tag-item:not(.folder-item)").count() == 0
    assert page.locator("#tagList .folder-item").count() >= 1
