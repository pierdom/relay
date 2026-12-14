// ── Grid view: masonry packing ───────────────────────────────────────────────
// Grid tiles keep their own height (content, up to 340px) and each one starts
// right under the tile above it, instead of stretching to the tallest tile of
// its row — that left short notes as mostly empty boxes.
//
// No browser relay targets ships CSS masonry yet, so this is the row-span
// technique: `.feed.grid` lays out fine implicit rows (`--masonry-row`, no row
// gap) and every child spans as many rows as its measured height plus the gap.
// Auto-placement then puts each tile in the first column that frees up, still
// in feed order, so DOM order (keyboard j/k, screen readers) is unchanged.
//
// Spans are set from a ResizeObserver: a tile's height doesn't depend on its
// span (`align-self: start`), so there is no feedback loop, and an image
// loading or a card being replaced re-measures only that card. Outside grid
// view `grid-row-end` is inert (the feed is a flex column), so nothing is undone.

const observed = new WeakSet();

export function initMasonry(feed) {
  const metrics = () => {
    const cs = getComputedStyle(feed);
    return {
      row: parseFloat(cs.getPropertyValue('--masonry-row')) || 2,
      gap: parseFloat(cs.getPropertyValue('--masonry-gap')) || 0,
    };
  };

  const place = (el, m) => {
    if (!feed.classList.contains('grid')) return;
    const h = el.getBoundingClientRect().height;
    // A hidden child (display: none) spans nothing.
    el.style.gridRowEnd = h ? `span ${Math.ceil((h + m.gap) / m.row)}` : '';
  };

  const resized = new ResizeObserver(entries => {
    const m = metrics();
    for (const e of entries) place(e.target, m);
  });

  const watch = el => {
    if (el.nodeType !== 1 || observed.has(el)) return;
    observed.add(el);
    resized.observe(el);   // fires once on observe, which places it
  };

  const placeAll = () => {
    const m = metrics();
    for (const el of feed.children) place(el, m);
  };

  [...feed.children].forEach(watch);
  new MutationObserver(records => {
    for (const r of records) {
      if (r.type === 'childList') {
        r.addedNodes.forEach(watch);
        r.removedNodes.forEach(el => { if (observed.has(el)) { resized.unobserve(el); observed.delete(el); } });
      }
      // Switching to grid: every tile needs a span now (sizes may be unchanged,
      // so the ResizeObserver alone would stay quiet).
      else if (r.attributeName === 'class') placeAll();
    }
  }).observe(feed, { childList: true, attributes: true, attributeFilter: ['class'] });
}
