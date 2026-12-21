"""The Relay panel's Configuration tab: semantic search, then every server
setting from GET /config, read-only. Secrets show as set/not set only."""
from __future__ import annotations

import pytest

from .conftest import AGENT_KEY, API_KEY

pytestmark = pytest.mark.ui


def _open_config(page):
    page.locator("#statusBtn").click()
    page.locator("#smBody .sm-feat").first.wait_for(timeout=10_000)
    page.locator("#smTabConfig").click()
    page.locator(".sm-conf").first.wait_for(timeout=10_000)


def test_the_configuration_tab_lists_settings_by_group_without_secrets(page):
    _open_config(page)
    titles = [t.strip() for t in page.locator("#smBody .sm-section-title").all_inner_texts()]
    for group in ("Vault organisation", "Semantic search", "API keys", "Browser sign-in", "MCP"):
        assert group in titles, f"no {group!r} group: {titles}"
    rows = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.sm-conf')].map(r => [
        r.querySelector('.sm-conf-name').textContent,
        { value: r.querySelector('.sm-conf-value').textContent,
          src: r.querySelector('.sm-conf-src').textContent }]))""")
    assert rows["API_KEY"] == {"value": "set", "src": ".env"}
    assert rows["RELAY_API_KEYS"]["value"] == "claude-code", "named keys should show their names only"
    assert rows["DEFAULT_TTL_HOURS"]["src"] == "default"
    text = page.locator("#smBody").inner_text()
    assert API_KEY not in text and AGENT_KEY not in text, "a key reached the page"
    assert page.locator("#smBody").evaluate("b => b.scrollWidth <= b.clientWidth + 1"), "the tab scrolls sideways"


def test_the_four_tabs_fit_a_phone(mobile_page):
    mobile_page.locator("#statusBtn").click()
    mobile_page.locator("#smBody .sm-feat").first.wait_for(timeout=10_000)
    strip = mobile_page.evaluate("""() => { const s = document.getElementById('smTabs');
        const last = s.lastElementChild.getBoundingClientRect(), box = s.getBoundingClientRect();
        return { over: last.right > box.right + 1, n: s.children.length }; }""")
    assert strip == {"over": False, "n": 4}, strip


def test_the_env_filter_shows_only_what_env_sets(page):
    _open_config(page)
    page.locator(".sm-seg-btn[data-filter=env]").click()
    shown = page.evaluate("""() => [...document.querySelectorAll('.sm-conf')]
        .filter(r => r.offsetParent).map(r => r.querySelector('.sm-conf-src').textContent)""")
    assert shown and set(shown) == {".env"}, shown
    # A group with nothing from .env disappears rather than showing an empty card.
    assert page.locator(".sm-section", has_text="Vault organisation").is_hidden()
    page.locator(".sm-seg-btn[data-filter=all]").click()
    assert page.locator(".sm-section", has_text="Vault organisation").is_visible()


def test_list_settings_show_one_chip_per_entry(page):
    _open_config(page)
    row = page.locator(".sm-conf", has=page.locator(".sm-conf-name", has_text="RELAY_DOMAINS")).first
    assert row.locator(".sm-chip").count() > 1
