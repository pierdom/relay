"""The status panel reads as one panel, not three stacked ones.

It had drifted into running **three** alignment systems down a single 560px
column, which is what made it feel unbalanced without any one thing looking
wrong:

  * Health was a flex row with its value pushed by `margin-left: auto`, so
    "git 2.55.0" sat hard against the right edge, ~400px from its own label;
  * Vault and Server were `auto 1fr` grids that each sized their own label
    column, so their values started at two *different* x positions;
  * Recovery inherited `.sm-feat-note` and came out right-aligned — an override
    meant to stop that existed but was declared earlier in the file at equal
    specificity, so it lost on source order and never applied. (The same trap as
    `.em-inner`/`.hm-inner`; the fix is that no element needs the override now.)

So this measures the rendered geometry: every label shares one left edge, every
value shares one left edge, and the recovery block sits on the label edge like
everything else. Asserting they *agree* rather than what they agree on, so a
deliberate change to the layout only has to be made in one place.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.ui

MEASURE = """() => {
  const left = el => Math.round(el.getBoundingClientRect().left);
  return {
    labels: [...new Set([...document.querySelectorAll('.sm-rows dt, .sm-feat-name')].map(left))],
    values: [...new Set([...document.querySelectorAll('.sm-rows dd, .sm-feat-note')].map(left))],
    recoveryLine: document.querySelector('.sm-recovery-line') && left(document.querySelector('.sm-recovery-line')),
    recoveryBtn: document.getElementById('smBrowseDeleted') && left(document.getElementById('smBrowseDeleted')),
    // The widest value must still fit; a long vault path wraps rather than
    // widening the panel (the same min-width:0 lesson as the grid tiles).
    overflows: document.querySelector('.sm-body').scrollWidth
             > document.querySelector('.sm-body').clientWidth + 1,
  };
}"""


def _open(page, tab="overview"):
    page.locator("#statusBtn").click()
    page.locator("#statusModal.open").wait_for(timeout=10_000)
    page.locator("#smBody .sm-feat").first.wait_for(timeout=10_000)
    if tab != "overview":
        page.locator(f"#smTabs [data-tab={tab}]").click()
    if tab == "activity":
        page.locator("#smBrowseDeleted").wait_for(timeout=10_000)
    page.wait_for_timeout(300)


def _labels_values(page):
    """The label and value edges across all three tabs — each tab's body is
    measured in turn, since only the shown tab is in the DOM."""
    labels, values = set(), set()
    for tab in ("overview", "activity", "vault"):
        page.locator(f"#smTabs [data-tab={tab}]").click()
        page.wait_for_timeout(200)
        m = page.evaluate(MEASURE)
        labels.update(m["labels"])
        values.update(m["values"])
        assert not m["overflows"], f"the {tab} tab scrolls sideways — a value widened it"
    return labels, values


def test_every_section_shares_one_label_and_value_column(page):
    """Across tabs too: Overview's values and Vault's must start at the same x,
    or switching tabs makes the column jump."""
    _open(page)
    labels, values = _labels_values(page)
    assert len(labels) == 1, f"labels start at {len(labels)} different x positions: {sorted(labels)}"
    assert len(values) == 1, f"values start at {len(values)} different x positions: {sorted(values)}"


def test_recovery_sits_on_the_same_left_edge_as_everything_else(page):
    """Recovery is prose plus a button, not a label/value pair, so it hangs off
    the label edge. It was right-aligned by an inherited class."""
    _open(page)
    edge = page.evaluate(MEASURE)["labels"][0]
    page.locator("#smTabs [data-tab=activity]").click()
    page.locator("#smBrowseDeleted").wait_for(timeout=10_000)
    page.wait_for_timeout(200)
    m = page.evaluate(MEASURE)
    assert m["recoveryLine"] == edge, f"recovery text at {m['recoveryLine']}, labels at {edge}"
    assert m["recoveryBtn"] == edge, f"recovery button at {m['recoveryBtn']}, labels at {edge}"


def test_the_label_column_narrows_on_a_phone(mobile_page):
    """A 150px label column of a ~350px sheet leaves the vault path wrapping
    every few characters, so the token shrinks rather than the layout breaking."""
    _open(mobile_page)
    labels, values = _labels_values(mobile_page)
    assert len(labels) == 1 and len(values) == 1, "the sheet lost the shared columns"
    gutter = min(values) - min(labels)
    assert gutter < 150, f"label column is still {gutter}px wide in a phone sheet"


def test_tabs_switch_without_the_panel_changing_size(page):
    """One height for every tab: a panel that resizes as you click through its
    tabs is the jump the fixed height exists to prevent."""
    _open(page)
    heights = set()
    for tab in ("overview", "activity", "vault", "overview"):
        page.locator(f"#smTabs [data-tab={tab}]").click()
        page.wait_for_timeout(150)
        heights.add(round(page.locator("#statusModal .sm-inner").bounding_box()["height"]))
        assert page.locator(f"#smTabs [data-tab={tab}]").get_attribute("aria-selected") == "true"
    assert len(heights) == 1, f"the panel changed height across tabs: {sorted(heights)}"


def test_arrow_keys_move_between_tabs_and_the_panel_reopens_on_overview(page):
    _open(page)
    page.locator("#smTabOverview").focus()
    page.keyboard.press("ArrowRight")
    page.locator("#smBrowseDeleted").wait_for(timeout=10_000)
    assert page.evaluate("document.activeElement.id") == "smTabActivity"
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")   # wraps past Overview to the last tab
    page.locator(".sm-conf").first.wait_for(timeout=10_000)
    assert page.evaluate("document.activeElement.id") == "smTabConfig"
    page.keyboard.press("Escape")
    page.locator("#statusModal.open").wait_for(state="detached", timeout=5_000)
    page.locator("#statusBtn").click()
    page.locator("#smBody .sm-feat").first.wait_for(timeout=10_000)
    assert page.locator("#smTabOverview").get_attribute("aria-selected") == "true"


def test_overview_opens_with_the_verdict(page):
    """One line answers "is relay all right" before the rows explaining it;
    semantic search being off is a choice, not a degradation."""
    _open(page)
    summary = page.locator("#smBody > .sm-summary")
    assert summary.get_attribute("class").split() == ["sm-summary", "ok"]
    assert summary.locator(".sm-summary-head").inner_text() == "Everything is working"
