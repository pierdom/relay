"""YAML front-matter parsing/serialization and Obsidian-style filename rules.

A post on disk is a Markdown file: a YAML front-matter block (``id``, ``tags``,
``source``, ``created_at``, ``updated_at``, ``expires_at``, ``updated_by``)
followed by the body. The post *title* is NOT stored here — it is the
filename stem (Obsidian-native).
"""
from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

import yaml

# Fields carried in front-matter. ``title`` is intentionally absent — it is the
# filename. Order here is the order written to disk.
_DATETIME_FIELDS = ("created_at", "updated_at", "expires_at")
# ``updated_by`` (relay #198, B-7): the identity that made the most recent
# write — a 7th relay-owned key, alongside the six CLAUDE.md documents.
_FIELD_ORDER = ("id", "tags", "source", *_DATETIME_FIELDS, "updated_by")

_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)

# Chars Obsidian forbids in note names (filesystem-illegal + wikilink-breaking),
# plus control characters — a NUL made every file operation raise.
_ILLEGAL = re.compile(r'[/\\:*?"<>|\[\]#^\x00-\x1f\x7f]')
_MAX_STEM = 180
# Filesystems cap a name at 255 *bytes*: 180 emoji are 720. Room is left for a
# ` 9999` collision suffix and the extension.
_MAX_STEM_BYTES = 200


def _clip(text: str, max_chars: int, max_bytes: int = _MAX_STEM_BYTES) -> str:
    """``text`` cut to both limits, never mid-character."""
    return text[:max_chars].encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")


def _to_iso(value: object) -> str | None:
    """Coerce a YAML scalar (str or parsed datetime/date) back to an ISO string."""
    if value is None:
        return None
    if isinstance(value, _dt.datetime):
        s = value.astimezone(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return s
    if isinstance(value, _dt.date):
        return value.strftime("%Y-%m-%dT00:00:00Z")
    return str(value)


def _json_safe(value: object) -> object:
    """Make an arbitrary YAML-parsed value JSON-encodable, recursively.

    YAML auto-parses bare-looking scalars into ``datetime.date``/``datetime``
    objects (the same reason ``_to_iso`` exists for the known timestamp
    fields) — a custom property like ``review_date: 2024-01-15`` would
    otherwise reach ``json.dumps`` in the index and raise. Every other YAML
    safe-load type (str/int/float/bool/None, and dict/list of those) is
    already JSON-safe and passed through unchanged.
    """
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, (_dt.datetime, _dt.date)):
        return _to_iso(value)
    return value


class FrontMatterError(ValueError):
    """A note's front-matter can't be used. Callers that walk the vault skip the
    file with a warning: one typo in Obsidian — or one hostile file — must never
    stop relay from starting or abort a watcher batch."""


# Front-matter is a handful of properties. Anything near this size is not one.
_MAX_FRONT_MATTER = 64 * 1024


class _NoAliasLoader(yaml.SafeLoader):
    """SafeLoader without anchors/aliases: nested aliases expand exponentially
    (a few hundred bytes became 58 MB of index JSON at seven levels) and a
    self-referencing one recursed forever. Properties never need them."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise FrontMatterError("YAML aliases are not supported in front-matter")
        return super().compose_node(parent, index)


def parse(text: str) -> tuple[dict, str]:
    """Split a file's text into (metadata, body). No front-matter → ({}, text).
    Raises ``FrontMatterError`` for front-matter that can't be read."""
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    if len(m.group(1)) > _MAX_FRONT_MATTER:
        raise FrontMatterError("front-matter is too large")
    try:
        raw = yaml.load(m.group(1), Loader=_NoAliasLoader) or {}  # noqa: S506 — a SafeLoader subclass
    except (yaml.YAMLError, RecursionError) as exc:
        raise FrontMatterError(f"unreadable front-matter: {exc}") from exc
    if not isinstance(raw, dict):
        return {}, text
    meta: dict = {}
    if raw.get("id") is not None:
        try:
            meta["id"] = int(raw["id"])
        except (TypeError, ValueError, OverflowError):
            pass
    tags = raw.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    elif not isinstance(tags, list):
        tags = [tags]
    # A comma would split one tag into two in the index's `,a,b,` sentinel form.
    meta["tags"] = [t for t in (str(t).replace(",", "").strip() for t in tags if not isinstance(t, (dict, list))) if t]
    meta["source"] = raw.get("source")
    for f in _DATETIME_FIELDS:
        meta[f] = _to_iso(raw.get(f))
    updated_by = raw.get("updated_by")
    meta["updated_by"] = str(updated_by) if updated_by is not None else None
    # Anything else in the front-matter (Obsidian Properties like `aliases`,
    # `cssclasses`, or a custom key) isn't a relay-owned field, but a human or
    # Obsidian put it there — round-tripped verbatim by `serialize` rather than
    # silently dropped on the next relay-initiated write.
    try:
        meta["properties"] = {str(k): _json_safe(v) for k, v in raw.items() if k not in _FIELD_ORDER}
    except RecursionError as exc:
        raise FrontMatterError("front-matter is nested too deeply") from exc
    return meta, m.group(2)


def serialize(meta: dict, body: str, properties: dict | None = None) -> str:
    """Render front-matter + body. ``meta`` uses the same keys ``parse`` returns.

    ``properties`` are extra front-matter keys to preserve verbatim (see
    ``parse``) — appended after the relay-owned fields, which always win on a
    name collision.
    """
    ordered: dict = {}
    for key in _FIELD_ORDER:
        val = meta.get(key)
        if key == "tags":
            ordered[key] = list(val or [])
        elif val is not None:
            ordered[key] = val
    for key, val in (properties or {}).items():
        if key not in _FIELD_ORDER:
            ordered[key] = val
    fm = yaml.safe_dump(
        ordered,
        sort_keys=False,
        default_flow_style=None,  # scalars block-style, the tags list inline
        allow_unicode=True,
    )
    body = body or ""
    if body and not body.endswith("\n"):
        body += "\n"
    return f"---\n{fm}---\n\n{body}"


def sanitize_title(title: str) -> str:
    """Turn a title into an Obsidian-safe filename stem (no extension)."""
    stem = _ILLEGAL.sub(" ", title or "")
    stem = re.sub(r"\s+", " ", stem).strip()
    stem = stem.strip(". ")  # Windows forbids trailing dot/space
    stem = _clip(stem, _MAX_STEM).rstrip(". ")
    return stem or "Untitled"


def sanitize_attachment_name(name: str) -> str:
    """Turn a user-supplied attachment filename into a safe basename (keeps the
    extension). Strips any path, replaces illegal chars, never traverses."""
    base = Path(name or "").name  # drop any directory component
    base = _ILLEGAL.sub("_", base)
    base = re.sub(r"\s+", " ", base).strip().strip(". ")
    if len(base) > _MAX_STEM or len(base.encode("utf-8")) > _MAX_STEM_BYTES:
        stem, dot, ext = base.rpartition(".")
        if dot and len(ext.encode("utf-8")) < 32:
            room = len(ext) + 1
            base = _clip(stem, _MAX_STEM - room, _MAX_STEM_BYTES - len(ext.encode("utf-8")) - 1) + dot + ext
        else:
            base = _clip(base, _MAX_STEM)
    base = base or "attachment"
    # `.md` would be indexed as a post (any front-matter it carries — id, tags,
    # updated_by — taken at face value, and the attachment API can't delete it),
    # and `.tmp` is relay's own write-artifact suffix (hidden from listings, and
    # unique-naming never sees one, so a second upload overwrote the first).
    if base.lower().endswith((".md", ".tmp")):
        base += ".txt"
    return base


def unique_path(vault_dir: Path, stem: str, *, exclude: Path | None = None) -> Path:
    """First free ``<stem>.md`` in ``vault_dir``, Obsidian-style ` 2`, ` 3` suffixing.

    ``exclude`` is treated as free (so renaming a file onto its own name is a no-op).
    """
    candidate = vault_dir / f"{stem}.md"
    if not candidate.exists() or (exclude and candidate == exclude):
        return candidate
    n = 2
    while True:
        candidate = vault_dir / f"{stem} {n}.md"
        if not candidate.exists() or (exclude and candidate == exclude):
            return candidate
        n += 1
