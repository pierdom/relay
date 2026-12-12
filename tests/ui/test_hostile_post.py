"""A post body is written by agents and is hostile by assumption (2026-12 audit).

CSP stops script; these check what CSP doesn't: a post must not restyle the app,
carry a one-click form, clobber the app's own element ids, sign the owner out
through an <img>, or open an off-site link in the app's own tab.
"""

from __future__ import annotations

import time

from .test_smoke import _api_post

HOSTILE = """
<style>.brand-name{color:rgb(1,2,3)!important}</style>
<form action="/embeddings/backfill" method="post"><button id="overlay">click</button></form>
<input id="cpSource" value="evil">
<div id="pmRelated">clobbered</div>
<p style="position:fixed;inset:0">overlay</p>

![](/auth/logout)

[protocol-relative](//evil.example/phish)
"""


def test_a_hostile_post_body_is_inert(page, relay_server):
    post = _api_post(relay_server, {"title": f"Hostile {time.time_ns()}", "content": HOSTILE, "tags": ["homelab"]})
    page.goto(f"{relay_server}/?post={post['id']}")
    page.locator("#postModal.open").wait_for(timeout=10_000)
    body = page.locator("#pmBody")

    # #pmBacklinks/#pmRelated are the modal's own sections inside #pmBody.
    own = ":not(#pmBacklinks):not(#pmRelated)"
    for selector in ("style", "form", "button", "input", f"[id]{own}", "[style]"):
        assert body.locator(selector).count() == 0, selector
    assert "clobbered" not in page.evaluate("document.getElementById('pmRelated').textContent")
    assert page.evaluate("document.getElementById('cpSource').value") != "evil"
    assert page.evaluate(
        "getComputedStyle(document.querySelector('.brand-name')).color"
    ) != "rgb(1, 2, 3)"

    link = body.locator("a", has_text="protocol-relative")
    assert link.get_attribute("target") == "_blank"
    assert link.get_attribute("rel") == "noopener noreferrer"

    # The <img src=/auth/logout> fired on render; logout is POST-only, so the
    # session survives a reload.
    # The feed renders bodies too, so it fires again there.
    page.reload()
    page.locator(f'.post[data-id="{post["id"]}"]').wait_for(timeout=10_000)
    page.wait_for_load_state("networkidle")
    page.reload()
    page.locator(f'.post[data-id="{post["id"]}"]').wait_for(timeout=10_000)
    assert page.evaluate("document.body.classList.contains('signed-out')") is False


TRACKERS = """
![pixel](https://tracker.invalid/p.png)

<img src="https://tracker.invalid/html.png" srcset="https://tracker.invalid/2x.png 2x" alt="html">

[![badge](https://tracker.invalid/badge.svg)](https://example.org/project)

![inline](data:image/gif;base64,R0lGODlhAQABAAAAACw=)
"""


def test_remote_images_never_load_and_become_links(page, relay_server):
    """A remote image is a tracking pixel (2026-12 audit, P-5): nothing in a post
    may fetch from another origin on render, in the feed or the post modal."""
    requested: list[str] = []
    page.on("request", lambda r: requested.append(r.url) if "tracker.invalid" in r.url else None)
    post = _api_post(relay_server, {"title": f"Trackers {time.time_ns()}", "content": TRACKERS, "tags": ["homelab"]})
    page.goto(f"{relay_server}/?post={post['id']}")
    page.locator("#postModal.open").wait_for(timeout=10_000)
    page.wait_for_load_state("networkidle")
    body = page.locator("#pmBody")

    assert body.locator("img[src*='tracker.invalid'], img[srcset]").count() == 0
    pixel = body.locator("a.remote-img", has_text="pixel")
    assert pixel.get_attribute("href") == "https://tracker.invalid/p.png"
    assert pixel.get_attribute("target") == "_blank"
    assert pixel.get_attribute("rel") == "noopener noreferrer"
    assert "tracker.invalid" in pixel.inner_text()
    assert body.locator("a.remote-img", has_text="html").count() == 1
    # A linked image keeps its link; the image inside becomes a plain label.
    badge = body.locator("a[href='https://example.org/project'] span.remote-img")
    assert badge.count() == 1
    # A data: image is local and still renders.
    assert body.locator("img[src^='data:']").count() == 1

    page.locator("#pmClose").click()
    page.locator(f'.post[data-id="{post["id"]}"]').wait_for(timeout=10_000)
    page.wait_for_load_state("networkidle")
    assert requested == []
