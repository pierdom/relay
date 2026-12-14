"""The phone drawer's tag rows (web-UI review, December 2026).

A touch screen has no hover, so the rename and expiry controls used to show on
every row: a pencil and a clock per tag, about 26 icons for 13 tags, and a
clock even on tags that expire nothing. Now the selected tag carries both, and
the clock shows elsewhere only where a tag really does expire its posts.
"""
from __future__ import annotations

import pytest

from .test_bug_pass import _api, _tag, _unique

pytestmark = pytest.mark.ui


def _row(page, tag):
    return page.locator(".tag-item", has=page.locator("button.tag-name", has_text=tag)).first


def _shown(locator) -> bool:
    return locator.count() == 1 and locator.bounding_box() is not None


def test_drawer_tag_rows_show_controls_only_where_they_mean_something(mobile_page, relay_server):
    page = mobile_page
    plain, expiring = _tag(), _tag()
    for tag in (plain, expiring):
        _api(relay_server, "POST", "/posts", {"title": _unique("Drawer"), "content": "x", "tags": [tag]})
    _api(relay_server, "POST", f"/tags/{expiring}/config", {"ttl_hours": 48})
    page.reload()
    page.locator("#menuBtn").click()
    _row(page, plain).wait_for()

    # Unselected: a plain tag is just its name and count; an expiring one keeps its clock.
    assert not _shown(_row(page, plain).locator(".tag-rename"))
    assert not _shown(_row(page, plain).locator(".tag-config-btn"))
    assert not _shown(_row(page, expiring).locator(".tag-rename"))
    assert _shown(_row(page, expiring).locator(".tag-config-btn.has-expiry"))
    # And across the whole drawer, no row without expiry shows a clock.
    stray = page.evaluate("""() => [...document.querySelectorAll('.tag-item:not(.active)')]
        .filter(r => { const b = r.querySelector('.tag-config-btn:not(.has-expiry)');
                       return b && b.getBoundingClientRect().width > 0; }).length""")
    assert stray == 0

    # Selecting a tag brings its controls, still at thumb size.
    _row(page, plain).locator("button.tag-name").click()
    if not page.locator("#sidebarEl.open").count():
        page.locator("#menuBtn").click()
    row = _row(page, plain)
    page.wait_for_function(
        "t => document.querySelector(`.tag-item.active[data-tag='${t}'] .tag-rename`)"
        "?.getBoundingClientRect().width > 0", arg=plain)
    for sel in (".tag-rename", ".tag-config-btn"):
        box = row.locator(sel).bounding_box()
        assert box and box["width"] >= 44 and box["height"] >= 44, f"{sel} is {box}"
    row.locator(".tag-rename").click()
    assert page.locator(".tag-rename-input").is_visible()
