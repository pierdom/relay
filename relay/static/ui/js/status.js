/* The Relay panel (the header's status button).
 *
 * Four tabs over one body: Overview (health, access, server), Activity (recent
 * changes, recovery), Vault (counts, lint) and Configuration (semantic search,
 * then every setting from GET /config, read-only). It surfaces GET /status. The counts are incidental; the point is the health block,
 * which reports what is *working* — relay can quietly lose vault history (no git),
 * full-text search (no FTS5), or external-edit pickup (watcher off), and none of
 * that is otherwise visible from the browser.
 *
 * Self-contained: it owns its own elements and needs nothing from main.js beyond
 * apiFetch, which is why it was among the first modules lifted out.
 */

import { apiFetch } from './api.js';
import { postExists } from './links.js';
import { fmtBytes, fmtUptime, relativeTime } from './util.js';
import { wireModal } from './dialog.js';
import { authorMark, el, note } from './dom.js';
import { fetchDeleted, recoverableCount, renderDeleted } from './deleted.js';
import { fetchLint, issueCount, openLintModal } from './lint.js';

/** The two pieces of /status main.js's init() gates UI on, fetched together so
 * startup makes one request instead of two: whether mode='semantic'/'hybrid'
 * is actually usable (relay #253, proof of concept, off by default
 * everywhere — a control for a search mode that might not work is worse than
 * not offering it), and the caller's own effective scope (relay #198, B-8),
 * which main.js uses to gate Compose/Save. Both fall back to their safest
 * default (no ranked-search control, no assumed scope) on any fetch failure. */
export async function fetchInitStatus() {
  try {
    const d = await apiFetch('/status');
    return {
      embeddingsEnabled: !!d.features?.search?.embeddings,
      caller: d.caller || null,
      historyEnabled: !!d.features?.history?.effective,
    };
  } catch {
    return { embeddingsEnabled: false, caller: null, historyEnabled: false };
  }
}

// ── Status / about modal ─────────────────────────────────────────────────────
const statusModal = document.getElementById('statusModal');
const statusBtn = document.getElementById('statusBtn');
const smBody = document.getElementById('smBody');
const smVersion = document.getElementById('smVersion');
const smTabs = [...document.querySelectorAll('#smTabs .sm-tab')];

// The /status the open panel was built from: switching tabs re-renders from it
// rather than fetching again. Activity and Vault fetch their own lists (changes,
// deleted posts, lint) each time they are shown, so they are never stale.
let current = null;
let activeTab = 'overview';


// Built with textContent throughout — no innerHTML for server-provided values
// like the vault path.
// A section is a title (with an optional note on the right: a count, a span)
// over a card — the feed's card, so the panel reads as part of the same app.
// `bare` skips the card for content that draws its own (the stat tiles).
function smSection(title, node, { aside = null, bare = false } = {}) {
  const wrap = el('section', 'sm-section');
  const head = el('div', 'sm-section-head');
  head.append(note(title));
  if (aside) head.append(aside instanceof Node ? aside : el('span', 'sm-section-aside', aside));
  let body = node;
  if (!bare) { body = el('div', 'sm-card'); body.append(node); }
  wrap.append(head, body);
  return wrap;
}

// Counts as tiles: the number first, what it counts under it.
function statTiles(items) {
  const grid = el('div', 'sm-stats');
  for (const [label, value, sub] of items) {
    const tile = el('div', 'sm-stat');
    tile.append(el('div', 'sm-stat-value', value), el('div', 'sm-stat-label', label));
    if (sub) tile.append(el('div', 'sm-stat-sub', sub));
    grid.append(tile);
  }
  return grid;
}

function smRows(pairs) {
  const dl = el('dl', 'sm-rows');
  for (const [label, value] of pairs) {
    const dt = document.createElement('dt'); dt.textContent = label;
    const dd = document.createElement('dd');
    if (value instanceof Node) dd.append(value); else dd.textContent = value;
    dl.append(dt, dd);
  }
  return dl;
}

// A path breaks after a `/` (a `<wbr>`, no added character, so a copy stays
// exact) instead of mid-name: `…/vaul` + `t` once ended the Vault section.
function pathNode(path, joints = /(?<=\/)/) {
  const span = document.createElement('span');
  path.split(joints).forEach((part, i) => {
    if (i) span.append(document.createElement('wbr'));
    span.append(part);
  });
  return span;
}

// `display: contents` on the row, so the dot+label and the note land in the same
// two grid columns `.sm-rows` uses. Health used to be a flex row with the note
// pushed right by `margin-left: auto`, which put the value at the far edge of a
// 560px panel while Vault and Server sat their values next to the label — two
// alignment systems in one panel, and the reason it read as unbalanced.
function smFeature(label, state, note) {
  const row = el('div', 'sm-feat');
  const name = el('span', 'sm-feat-name');
  const dot = el('span', `sm-dot ${state}`);
  const text = document.createElement('span');
  text.textContent = label;
  name.append(dot, text);
  const hint = el('div', 'sm-feat-note', note);   // a div: it can hold the semantic-search switch
  row.append(name, hint);
  return row;
}

/** "never run" / "running — N/M checked" / "N/M checked, finished <time>" —
 * the three states vault.backfill_status() (relay #253) can report. */
function fmtBackfill(b) {
  if (b.running) return `running — ${b.checked}/${b.total} checked`;
  if (b.completed_at) return `${b.checked}/${b.total} checked, finished ${b.completed_at}`;
  return 'never run';
}

/* Semantic search is one row of Health while it is off (with the switch to turn
 * it on) and a section of its own once on. Every production question the
 * embedding work hit — which model, is the backfill still going, how much of the
 * vault is covered — needed a shell before /status grew the `embeddings` object
 * (relay #253) to answer them; the section is that object. The controls are the
 * pause/resume and catch-up that used to mean editing .env and restarting. */
function embeddingControls(e) {
  const controls = el('div', 'sm-embed-controls');
  const err = el('div', 'sm-error');
  err.hidden = true;

  // Both actions re-fetch and re-render the whole panel on success rather than
  // patching this section alone — the health dot and the Vault section's post
  // count can move too (an enable auto-triggers a backfill). The action and the
  // refresh are caught separately: fn() failing means nothing happened, so show
  // the real error and let the button be clicked again. refresh() failing means
  // the action *did* happen but this copy of the panel doesn't know it yet —
  // re-enabling the button there would invite a second, opposite-direction
  // click against state the user can no longer see, so it stays disabled.
  const runAction = async (btn, fn) => {
    err.hidden = true;
    btn.disabled = true;
    try {
      await fn();
    } catch (ex) {
      err.textContent = ex.message;
      err.hidden = false;
      btn.disabled = false;
      return;
    }
    try {
      renderStatus(await apiFetch('/status'));
    } catch {
      err.textContent = 'Done, but the panel could not refresh — close and reopen it to see the latest state.';
      err.hidden = false;
    }
  };

  const toggleBtn = el('button', 'btn-edit', e.enabled ? 'Turn off' : 'Turn on');
  toggleBtn.title = e.enabled
    ? 'Pause semantic search until re-enabled or restarted'
    : 'Resume — a restart is not needed';
  toggleBtn.onclick = () => runAction(toggleBtn, () => apiFetch('/embeddings', {
    method: 'PATCH',
    body: JSON.stringify({ enabled: !e.enabled }),
  }));
  controls.append(toggleBtn);

  if (e.enabled) {   // a backfill can only ever be disabled while off
    const backfillBtn = el('button', 'btn-edit', e.backfill.running ? 'Running…' : 'Re-run backfill');
    backfillBtn.disabled = !e.available || e.backfill.running;
    backfillBtn.title = e.available
      ? 'Re-embed anything the content-addressed cache does not already cover'
      : 'Enable semantic search first';
    backfillBtn.onclick = () => runAction(backfillBtn, () => apiFetch('/embeddings/backfill', { method: 'POST' }));
    controls.append(backfillBtn);
  }
  const wrap = document.createElement('div');
  wrap.append(controls, err);
  return wrap;
}

function renderEmbeddings(e) {
  const wrap = document.createElement('div');
  // A remote provider has no model in memory: where the text goes replaces the
  // size, residency, unload and thread rows, which describe the local model.
  const where = e.endpoint
    ? [['Provider', 'OpenAI-compatible'], ['Endpoint', e.endpoint]]
    : [
      ['Model size', e.model_size_mb != null ? `${e.model_size_mb} MB` : '—'],
      ['Backend', e.backend_loaded ? 'loaded (resident)' : 'unloaded'],
      ['Idle unload', e.idle_unload_seconds > 0 ? `${e.idle_unload_seconds}s` : 'never'],
      ['Threads', String(e.threads)],
    ];
  wrap.append(smRows([
    ['Model', e.model || '—'],
    ['Dimension', e.dimension != null ? `${e.dimension}d` : '—'],
    ...where,
    ['Coverage', `${e.posts_embedded} / ${e.posts_total} posts (${e.posts_missing} missing)`],
    ['Chunks', String(e.chunks_total)],
    ['Cache entries', String(e.cache_entries)],
    ['Backfill', fmtBackfill(e.backfill)],
  ]), embeddingControls(e));
  return smSection('Semantic search', wrap);
}

/* Who changed what, newest first — `/changes`, the changelog over vault
 * history, so it is shown only while history works. A post still in the
 * vault opens from here; a deleted one is named but not a link. */
const ACTIONS = {
  create: 'created', update: 'edited', edit: 'edited', append: 'appended to',
  delete: 'deleted', restore: 'restored', tag_rename: 'retagged', refile: 'refiled',
  external_edit: 'edited outside relay', external_delete: 'deleted outside relay', expiry: 'expired',
};

function renderActivity() {
  const list = el('ul', 'sm-activity');
  list.append(el('li', 'sm-act-note', 'Loading…'));
  apiFetch('/changes?limit=25').then(({ items }) => {
    if (!items.length) { list.replaceChildren(el('li', 'sm-act-note', 'Nothing changed yet.')); return; }
    list.replaceChildren(...items.map(c => {
      const row = el('li', 'sm-act');
      const title = el(postExists(c.id) ? 'button' : 'span', 'sm-act-title', c.title);
      if (title.tagName === 'BUTTON') {
        title.type = 'button';
        title.onclick = () => openPost(c.id);
      }
      const who = c.author ? ` by ${c.author}` : '';
      const verb = Object.hasOwn(ACTIONS, c.action) ? ACTIONS[c.action] : c.action;
      const top = el('div', 'sm-act-top');
      const when = el('time', 'sm-act-when', relativeTime(c.when));
      when.dateTime = c.when;
      top.append(title, when);
      const meta = el('span', 'sm-act-meta', `${verb}${who}`);
      if (c.author) meta.prepend(authorMark(c.author));
      row.append(top, meta);
      return row;
    }));
  }).catch(() => list.replaceChildren(el('li', 'sm-error', 'Could not read recent changes.')));
  return smSection('Recent activity', list, { aside: 'latest 25' });
}

/* Recovery lives here because this is the panel that already answers "does
 * vault history work". When it does not, there is nothing to recover, and this
 * section says so rather than offering a button that cannot help. */
function renderRecovery(historyWorks) {
  const wrap = document.createElement('div');
  const line = el('div', 'sm-recovery-line');
  wrap.appendChild(line);

  if (!historyWorks) {
    line.textContent = 'Vault history is off — deleted posts cannot be recovered.';
    return smSection('Recovery', wrap);
  }

  line.textContent = 'Checking…';
  const btn = el('button', 'btn-edit');
  btn.id = 'smBrowseDeleted';
  btn.textContent = 'Browse deleted →';
  btn.disabled = true;
  wrap.appendChild(btn);

  // One request serves both the headline and the browser; the headline excludes
  // TTL expiries, which are routine, while the browser offers them as a filter.
  fetchDeleted().then(list => {
    const n = recoverableCount(list);
    line.textContent = n
      ? `${n} deleted post${n === 1 ? '' : 's'} can be restored`
      : 'Nothing deleted — or nothing left to recover.';
    btn.disabled = !list.length;
    btn.onclick = () => showDeleted();
  }).catch(() => {
    line.textContent = 'Could not read deleted posts.';
  });

  return smSection('Recovery', wrap);
}

/* The check itself is cheap (one pass over `posts` plus a few follow-up
 * queries — see relay/lint.py), so it runs on every panel open rather than on
 * demand behind a button. Skipped rules (a disabled feature, e.g. no
 * embeddings) fold into the headline count so a quiet vault doesn't need a
 * second look to notice something didn't run at all. */
function renderLintSummary() {
  const wrap = document.createElement('div');
  const line = document.createElement('div');
  // Not `.sm-recovery-line`: tests/ui/test_status_panel.py selects that class
  // expecting the Recovery section's line uniquely, and this section now sits
  // earlier in the DOM — a shared class would make it grab this one instead.
  line.className = 'lint-summary-line';
  wrap.appendChild(line);

  line.textContent = 'Checking…';
  const btn = el('button', 'btn-edit');
  btn.id = 'smBrowseLint';
  btn.textContent = 'Browse issues →';
  btn.disabled = true;
  wrap.appendChild(btn);

  fetchLint().then(r => {
    const n = issueCount(r);
    let text = n
      ? `${n} issue${n === 1 ? '' : 's'} across ${r.checked_posts} posts`
      : `No issues — ${r.checked_posts} post${r.checked_posts === 1 ? '' : 's'} checked`;
    if (r.skipped_rules.length) {
      text += ` (${r.skipped_rules.length} rule${r.skipped_rules.length === 1 ? '' : 's'} skipped)`;
    }
    line.textContent = text;
    btn.disabled = false;
    // A separate modal (lint.js), not a drill-down replacing this panel's own
    // body — a finding needs its own two-pane list+preview, and stacking a
    // second modal on top (closed on its own) is what lets Escape or its
    // close button bring you back here instead of the main feed.
    btn.onclick = () => openLintModal();
  }).catch(() => {
    line.textContent = 'Could not run the vault lint.';
  });

  return smSection('Vault lint', wrap);
}

/** Drill down into the recovery browser, replacing the panel's contents.
 *
 * The panel keeps its 560px width: the cards are built for it (the full path is
 * dropped — the title *is* the filename, so only the folder adds anything), and
 * a modal that changes size as you navigate inside it is the jump the history
 * panel's fixed height exists to prevent. */
function showDeleted() {
  renderDeleted(smBody, { onBack: () => showTab('activity') });
}

/* Always shown, even for full access — the panel should never have a
 * conspicuous gap where "what can I do here" belongs. Placed right after
 * Health: it answers the same kind of question (what's true about this
 * session right now), ahead of the feature-level diagnostics below it. */
function renderAccess(caller) {
  if (!caller) return null;
  if (caller.mode === 'full') {
    return smSection('Access', smRows([['This session', 'Full access']]));
  }
  if (caller.mode === 'read') {
    return smSection('Access', smRows([['This session', 'Read-only']]));
  }
  const tags = caller.tags && caller.tags.length ? caller.tags.join(', ') : '(none — every write will be denied)';
  return smSection('Access', smRows([
    ['This session', 'Write — restricted to tags'],
    ['Allowed tags', tags],
  ]));
}

/* One line that answers "is relay all right" before the rows that explain it.
 * Semantic search being off is a choice, not a fault, so `off` never counts. */
function renderSummary(d, states) {
  const bad = states.filter(s => s === 'bad').length;
  const warn = states.filter(s => s === 'warn').length;
  const state = bad ? 'bad' : warn ? 'warn' : 'ok';
  const plural = n => (n === 1 ? '' : 's');
  const box = el('div', `sm-summary ${state}`);
  box.append(el('span', `sm-summary-dot ${state}`));
  const text = el('div', 'sm-summary-text');
  text.append(
    el('div', 'sm-summary-head', bad ? `${bad} check${plural(bad)} failing`
      : warn ? `${warn} check${plural(warn)} degraded` : 'Everything is working'),
    el('div', 'sm-summary-sub', `up ${fmtUptime(d.uptime_seconds)} · ${d.vault.posts} post${plural(d.vault.posts)}`
      + ` · ${d.sse_clients} live client${plural(d.sse_clients)}`),
  );
  box.append(text);
  return box;
}

function renderOverview(d) {
  const health = el('div', 'sm-rows sm-health');
  const h = d.features.history;
  health.appendChild(smFeature(
    'Vault history',
    h.effective ? 'ok' : 'bad',                       // not recoverable is a fault, not a warning
    h.effective ? `git ${h.git}` : (h.git ? 'disabled' : 'git missing'),
  ));
  health.appendChild(smFeature(
    'Full-text search',
    d.features.search.fts5 ? 'ok' : 'warn',           // degraded but still functional
    d.features.search.fts5 ? 'FTS5' : 'substring fallback',
  ));
  const e = d.embeddings;
  const semantic = smFeature(
    'Semantic search',
    e.available ? 'ok' : e.enabled ? 'warn' : 'off',   // off by default everywhere — not a fault or a degradation
    e.available ? 'on — details under Configuration' : e.enabled ? 'unavailable — sqlite-vec is not loaded'
      : 'off — search matches words only',
  );
  if (!e.enabled) semantic.querySelector('.sm-feat-note').append(embeddingControls(e));
  health.appendChild(semantic);
  health.appendChild(smFeature(
    'External edits',
    d.features.watcher.running ? 'ok' : 'warn',
    d.features.watcher.running ? 'watching' : (d.features.watcher.enabled ? 'not running' : 'disabled'),
  ));
  smBody.appendChild(renderSummary(d, [...health.querySelectorAll('.sm-dot')].map(dot => dot.classList[1])));
  smBody.appendChild(smSection('Health', health));
  const access = renderAccess(d.caller);
  if (access) smBody.appendChild(access);

  smBody.appendChild(smSection('Server', smRows([
    ['Uptime', fmtUptime(d.uptime_seconds)],
    ['Started', d.started_at || '—'],
    ['Live clients', String(d.sse_clients)],
    ['OIDC login', d.features.auth.oidc ? 'enabled' : 'off'],
    ['MCP OAuth', d.features.auth.mcp_oauth ? 'enabled' : 'off'],
  ])));
}

/* Who changed what, then what can be brought back. Recovery stays last: the
 * rest reports, it acts, and it should be reached on purpose. With history off
 * there is no changelog and nothing to recover, and the tab says so. */
function renderActivityTab(d) {
  const works = d.features.history.effective;
  if (works) smBody.appendChild(renderActivity());
  smBody.appendChild(renderRecovery(works));
}

function renderVaultTab(d) {
  const v = d.vault;
  smBody.appendChild(smSection('Vault', statTiles([
    ['Posts', String(v.posts)],
    ['Tags', String(v.tags)],
    ['Folders', String(v.folders)],
    ['Attachments', String(v.attachments), fmtBytes(v.attachment_bytes)],
  ]), { bare: true }));
  smBody.appendChild(smSection('Location', smRows([['Path', pathNode(v.path)]])));
  smBody.appendChild(renderLintSummary());
}

/* Configuration: what this relay runs with, from GET /config — read-only, set
 * in .env and read at startup. Semantic search comes first, with its live
 * state and the on/off and backfill controls, then the settings by group.
 * Each row is stacked (name and source, then the value): the variable names
 * run to 32 characters and would not fit the panel's label column. */
function fmtConfigValue(s) {
  if (s.secret && s.name !== 'RELAY_API_KEYS') return s.is_set ? 'set' : 'not set';
  if (s.value === true) return 'on';
  if (s.value === false) return 'off';
  if (s.value === null || s.value === '') return '—';
  return String(s.value);
}

// Settings whose value is a list: shown as chips, one per entry, so a domain
// list reads as domains rather than as one long comma-joined line.
const LIST_SETTINGS = new Set([
  'RELAY_DOMAINS', 'RELAY_FOLDER_FALLBACKS', 'RELAY_API_KEYS', 'RELAY_API_KEY_SCOPES',
  'OIDC_ALLOWED_SUBS', 'OIDC_ALLOWED_EMAILS', 'MCP_REQUIRED_SCOPES', 'MCP_ALLOWED_REDIRECT_HOSTS',
]);

function chipList(value) {
  const list = el('span', 'sm-chips');
  for (const item of value.split(/,\s*/).filter(Boolean)) list.append(el('span', 'sm-chip', item));
  return list;
}

function configValue(s, value) {
  if (LIST_SETTINGS.has(s.name) && typeof value === 'string' && value) return chipList(value);
  // A path or URL breaks after a slash rather than mid-name.
  return pathNode(fmtConfigValue({ ...s, value }), /(?<=[,/])/);
}

function configRow(s) {
  const row = el('div', 'sm-conf');
  row.dataset.source = s.source;
  const head = el('div', 'sm-conf-head');
  head.append(el('span', 'sm-conf-name', s.name));
  const chips = el('span', 'sm-conf-tags');
  chips.append(el('span', `sm-conf-src ${s.source}`, s.source === 'env' ? '.env' : 'default'));
  if (s.changed_at_runtime) chips.append(el('span', 'sm-conf-src runtime', 'changed until restart'));
  head.append(chips);
  const value = el('div', 'sm-conf-value');
  value.append(configValue(s, s.value));
  if (s.value === null || s.value === '' || s.secret) value.classList.add('muted');
  row.append(head, value);
  // What .env replaced, when it did: the default is the other half of "where
  // did this come from". Skipped for an empty default (nothing to compare).
  if (s.source === 'env' && !s.secret && s.default !== null && s.default !== ''
      && String(s.default) !== String(s.value)) {
    const def = el('div', 'sm-conf-default', 'default: ');
    def.append(pathNode(fmtConfigValue({ ...s, value: s.default }), /(?<=[,/])/));
    row.append(def);
  }
  return row;
}

// "All" or only what .env sets — kept while the page is open, so a reopened
// panel shows the view last chosen.
let confFilter = 'all';

function applyConfFilter(groups) {
  for (const section of groups.querySelectorAll('.sm-section')) {
    let shown = 0;
    for (const row of section.querySelectorAll('.sm-conf')) {
      row.hidden = confFilter === 'env' && row.dataset.source !== 'env';
      if (!row.hidden) shown += 1;
    }
    section.hidden = !shown;
  }
}

function confFilterBar(list, groups) {
  const all = list.flatMap(g => g.settings);
  const fromEnv = all.filter(x => x.source === 'env').length;
  const bar = el('div', 'sm-seg');
  bar.setAttribute('role', 'group');
  bar.setAttribute('aria-label', 'Show settings');
  const buttons = [['all', `All · ${all.length}`], ['env', `From .env · ${fromEnv}`]].map(([key, label]) => {
    const b = el('button', 'sm-seg-btn', label);
    b.type = 'button';
    b.dataset.filter = key;
    b.onclick = () => {
      confFilter = key;
      for (const x of buttons) x.setAttribute('aria-pressed', String(x === b));
      applyConfFilter(groups);
    };
    b.setAttribute('aria-pressed', String(confFilter === key));
    return b;
  });
  bar.append(...buttons);
  return bar;
}

function renderConfigTab(d) {
  const intro = el('div', 'sm-conf-bar');
  intro.append(el('div', 'sm-conf-intro',
    'Read-only. Set in .env and read when relay starts; a change needs a restart.'));
  smBody.appendChild(intro);
  if (d.embeddings.enabled) smBody.appendChild(renderEmbeddings(d.embeddings));
  const groups = el('div', 'sm-conf-groups');
  groups.append(note('loading…'));
  smBody.appendChild(groups);
  apiFetch('/config').then(({ groups: list }) => {
    groups.replaceChildren(...list.map(g => {
      const rows = el('div', 'sm-conf-list');
      rows.append(...g.settings.map(configRow));
      const n = g.settings.filter(x => x.source === 'env').length;
      return smSection(g.name, rows, { aside: n ? `${n} from .env` : 'all defaults' });
    }));
    intro.append(confFilterBar(list, groups));
    applyConfFilter(groups);
  }).catch(err => {
    groups.replaceChildren(note(err.status === 403
      ? 'The configuration is shown to full-access keys only.'
      : `Could not read the configuration: ${err.message}`, err.status === 403 ? 'sm-conf-intro' : 'sm-error'));
  });
}

const TAB_RENDERERS = {
  overview: renderOverview, activity: renderActivityTab, vault: renderVaultTab, config: renderConfigTab,
};

function selectTabButton(name) {
  for (const b of smTabs) {
    const on = b.dataset.tab === name;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
  }
  const btn = smTabs.find(b => b.dataset.tab === name);
  if (btn) smBody.setAttribute('aria-labelledby', btn.id);
}

/** Show one tab of the open panel, from the /status it was built from. */
function showTab(name) {
  activeTab = name;
  selectTabButton(name);
  if (!current) return;
  smBody.replaceChildren();
  smBody.scrollTop = 0;
  TAB_RENDERERS[name](current);
}

function renderStatus(d) {
  current = d;
  smVersion.textContent = d.version;
  showTab(activeTab);
}

for (const b of smTabs) b.addEventListener('click', () => showTab(b.dataset.tab));
// Arrow keys move between tabs (the WAI-ARIA tabs pattern); Tab leaves the strip.
document.getElementById('smTabs').addEventListener('keydown', ev => {
  const step = { ArrowRight: 1, ArrowLeft: -1 }[ev.key];
  const i = smTabs.indexOf(document.activeElement);
  if (!step || i < 0) return;
  ev.preventDefault();
  const next = smTabs[(i + step + smTabs.length) % smTabs.length];
  next.focus();
  showTab(next.dataset.tab);
});

let openPost = () => {};

/** main.js supplies how the activity list opens a post. */
export function initStatus(hooks) { openPost = hooks.openPost; }

/** Open the panel, on Overview unless told otherwise — a post opened from the
 * Activity tab comes back to Activity. */
export async function openStatusModal(tab = 'overview') {
  statusModal.classList.add('open');
  current = null;
  activeTab = typeof tab === 'string' && tab in TAB_RENDERERS ? tab : 'overview';
  selectTabButton(activeTab);
  smVersion.textContent = '';
  smBody.replaceChildren(note('loading…'));
  try {
    renderStatus(await apiFetch('/status'));
  } catch (err) {
    smBody.replaceChildren(note(`Could not load status: ${err.message}`, 'sm-error'));
  }
}

export function closeStatusModal() {
  statusModal.classList.remove('open');
  smBody.innerHTML = '';
  current = null;
}

export function isStatusOpen() {
  return statusModal.classList.contains('open');
}

statusBtn.onclick = openStatusModal;
wireModal(statusModal, { close: closeStatusModal });
