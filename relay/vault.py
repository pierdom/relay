"""Canonical filesystem layer: posts are Markdown files in an Obsidian vault.

Files are the source of truth; the SQLite index (``relay.database``) is a
disposable mirror rebuilt from these files. Every write goes file-first, then
mirrors into the index. ``id`` lives in front-matter; the title is the filename.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import hashlib
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path

import aiosqlite

from . import folders, frontmatter, history, vectors
from .config import settings
from .errors import PathOutsideVault
from .models import tags_from_sentinel, tags_to_sentinel

logger = logging.getLogger(__name__)

# Serializes id allocation + file write + index upsert for create/update.
write_lock = asyncio.Lock()

MASTER_ID = 0
MASTER_TITLE = "Master Document"
MASTER_CONTENT = (
    "# Master Document\n\n"
    "Index, naming conventions, and instructions for AI agents interacting with this relay.\n"
)

# Self-write suppression so the watcher ignores changes relay itself made.
_written: dict[str, str] = {}   # abspath -> sha256 of the text we last wrote
_deleted: set[str] = set()      # abspaths we just unlinked


def utcnow_iso() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts, _dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value: str) -> _dt.datetime | None:
    try:
        return _dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.UTC)
    except (TypeError, ValueError):
        return None


# Slack between a stamp relay wrote and the resulting file mtime. relay stamps
# whole seconds *before* writing, so a write straddling a second boundary lands
# an mtime 1s later — without this margin every fresh post would look edited.
_MTIME_SLACK = _dt.timedelta(seconds=2)


def effective_updated_at(path: Path, meta: dict) -> str | None:
    """The post's real last-modified stamp: front-matter ``updated_at``, or the
    file's mtime when the file has changed since that stamp.

    External editors (Obsidian, nvim) rewrite the body without touching the
    front-matter, so ``updated_at`` alone goes stale the moment a human edits a
    note — the post would never rise in the default "updated" sort and the UI
    would show no edit stamp. mtime is a property of the canonical file, so
    deriving from it keeps files-are-truth intact and survives an index rebuild
    with no write-back into the note (which would fight the editor holding it).
    """
    recorded = meta.get("updated_at") or meta.get("created_at")
    parsed = _parse_iso(recorded) if recorded else None
    if parsed is None:
        return meta.get("updated_at")
    try:
        mtime = _dt.datetime.fromtimestamp(path.stat().st_mtime, _dt.UTC)
    except OSError:
        return meta.get("updated_at")
    if mtime > parsed + _MTIME_SLACK:
        return _iso(mtime.timestamp())
    return meta.get("updated_at")


def _assert_safe_under_pytest(path: Path) -> None:
    """Refuse to touch a real vault from a test run.

    ``tests/conftest.py`` repoints ``vault_path`` at ``tmp_path`` for everything it
    covers — but conftest only applies to files *under* ``tests/``, so an ad-hoc
    script run from elsewhere still resolves ``settings.vault_path`` from the
    developer's ``.env``: a live Obsidian vault. That has bitten twice, writing real
    notes both times, so the guard lives at the choke point every vault path flows
    through rather than in a fixture that can be bypassed by where a file sits.

    Inert outside pytest — ``PYTEST_CURRENT_TEST`` is set by pytest alone.
    """
    if "PYTEST_CURRENT_TEST" not in os.environ:
        return
    # Resolve symlinks on both sides: macOS /tmp is a symlink to /private/tmp,
    # so a plain startswith comparison between the two halves of the same path
    # fails when one side is resolved and the other is not.
    resolved = str(path.expanduser().resolve())
    tmpdir = str(Path(tempfile.gettempdir()).resolve())
    if not resolved.startswith(tmpdir):
        raise RuntimeError(
            f"refusing to use vault {resolved!r} from a test: it is not under "
            f"{tmpdir!r}. Point settings.vault_path at tmp_path "
            "(tests/conftest.py does this automatically for tests under tests/)."
        )


def vault_dir() -> Path:
    path = Path(settings.vault_path)
    _assert_safe_under_pytest(path)
    return path


def relpath(path: Path) -> str:
    return str(Path(path).resolve().relative_to(vault_dir().resolve()))


def _inside_vault(path: Path) -> Path:
    """``path`` resolved, refused when a symlink anywhere along it leads out of
    the vault. Every path relay writes to or deletes goes through this."""
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(vault_dir().resolve()):
        raise PathOutsideVault
    return resolved


def abspath(relpath: str) -> Path:
    return _inside_vault(vault_dir() / relpath)


def encode_properties(properties: dict | None) -> str:
    """JSON-encode unknown front-matter keys (see ``frontmatter.parse``) for the
    index's ``properties`` column. ``default=str`` is a defensive fallback, not
    the expected path — ``frontmatter.parse`` already makes every value
    JSON-safe (``_json_safe``); this only guards a write against a future type
    slipping through, the same way a post is never allowed to fail to index
    over derived data (see ``vectors.sync_post_chunks``)."""
    return json.dumps(properties or {}, ensure_ascii=False, default=str)


# ── self-write suppression (used by the watcher) ────────────────────────────


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def note_write(path: Path, text: str) -> None:
    _written[str(path.resolve())] = _sha(text)


def note_delete(path: Path) -> None:
    key = str(path.resolve())
    _deleted.add(key)
    # Forget the content hash for this path. Once the file is gone, a file
    # reappearing at it with exactly the bytes relay last wrote is a *restore* —
    # `git checkout` out of the history repo, a backup copy, a Syncthing
    # resurrection — not relay's own write. Leaving the hash behind made
    # was_self_write() suppress that restore, so the note came back on disk but
    # stayed invisible to the index (and the API) until something changed a byte
    # or the next restart rebuilt from files. That silently broke recovery for
    # exactly the case the history repo exists to cover.
    _written.pop(key, None)


def was_self_write(path: Path, current_text: str) -> bool:
    return _written.get(str(path.resolve())) == _sha(current_text)


def was_self_delete(path: Path) -> bool:
    """True if relay just unlinked this path (consumes the suppression)."""
    key = str(path.resolve())
    if key in _deleted:
        _deleted.discard(key)
        return True
    return False


# ── file I/O ────────────────────────────────────────────────────────────────


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_file(
    *,
    id: int,
    title: str,
    content: str,
    tags: list[str],
    source: str | None,
    created_at: str,
    updated_at: str | None,
    expires_at: str | None,
    old_path: Path | None = None,
    move_to_folder: str | None = None,
    properties: dict | None = None,
    updated_by: str | None = None,
) -> Path:
    """Write a post to disk; rename from ``old_path`` if the title changed.

    Folder placement: a file edited in place stays in its current directory
    (``old_path``'s parent) — relay never relocates a post on retag, *except* when
    ``move_to_folder`` is given (used only for the Inbox→domain move on first tag).
    A brand-new file (no ``old_path``) is filed by ``folders.folder_for``.

    ``properties`` are extra front-matter keys (Obsidian Properties, custom
    fields) to preserve verbatim — see ``frontmatter.parse``/``serialize``.

    Returns the (possibly new) path. Records the write for watcher suppression.
    """
    stem = frontmatter.sanitize_title(title)
    if move_to_folder is not None:
        target_dir = vault_dir() / move_to_folder
    elif old_path is not None:
        target_dir = old_path.parent
    else:
        target_dir = vault_dir() / folders.folder_for(id, tags)
    if target_dir.exists():
        target_dir = _inside_vault(target_dir)  # a folder symlinked out of the vault
    new_path = frontmatter.unique_path(target_dir, stem, exclude=old_path)
    meta = {
        "id": id,
        "tags": tags,
        "source": source,
        "created_at": created_at,
        "updated_at": updated_at,
        "expires_at": expires_at,
        "updated_by": updated_by,
    }
    text = frontmatter.serialize(meta, content, properties)
    _atomic_write(new_path, text)
    note_write(new_path, text)
    if old_path is not None and old_path.resolve() != new_path.resolve():
        try:
            os.unlink(old_path)
            note_delete(old_path)
        except OSError:
            pass
    return new_path


def move_file(old_path: Path, folder: str) -> Path:
    """Move a post's file, unchanged, into first-level ``folder`` (``""`` = the
    vault root) under the same name; returns the new path. The bytes are not
    rewritten, so front-matter a human formatted stays as it was. Raises
    ``FileExistsError`` when the name is taken there — a suffixed name would
    be a rename, breaking ``[[Title]]`` links (check ``move_target_free``
    first). Recorded for watcher suppression like any write."""
    old_path = _inside_vault(old_path)
    target_dir = vault_dir() / folder if folder else vault_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    new_path = _inside_vault(target_dir) / old_path.name
    if new_path == old_path:
        return old_path
    if new_path.exists():
        raise FileExistsError(new_path)
    note_write(new_path, old_path.read_text(encoding="utf-8"))
    os.replace(old_path, new_path)
    note_delete(old_path)
    return new_path


def move_target_free(relpath: str, folder: str) -> bool:
    """Whether ``folder`` has no file named like the post at ``relpath``."""
    name = Path(relpath).name
    return not (vault_dir() / folder / name if folder else vault_dir() / name).exists()


def delete_file(path: Path) -> None:
    try:
        os.unlink(path)
        note_delete(path)
    except FileNotFoundError:
        pass


def read_file(path: Path) -> tuple[dict, str]:
    return frontmatter.parse(Path(path).read_text(encoding="utf-8"))


def resolve_attachment(name: str) -> Path | None:
    """Resolve an attachment reference to a real file inside the vault.

    ``name`` comes from an Obsidian embed (``![[file]]`` / ``[[file.pdf]]``) or a
    vault-relative path. A bare filename is located by scanning ``*/assets/``
    dirs (the convention for attachments); a path with separators is resolved
    directly. Returns an existing file inside the vault, or ``None`` — the
    security boundary for both serving and deleting. Posts (``.md``), dotfiles
    and anything under a dot-directory (``.relay``, ``.obsidian``, ``.trash``)
    are never attachments: resolving them let ``DELETE /attachments/<path>``
    unlink a post (the master document included) around every post-level check.
    """
    name = (name or "").strip()
    if not name:
        return None
    vault = vault_dir().resolve()

    def _ok(candidate: Path) -> Path | None:
        try:
            rp = candidate.resolve()
        except (OSError, ValueError):
            return None
        if not rp.is_file() or not rp.is_relative_to(vault):
            return None
        if rp.suffix.lower() == ".md" or rp.name.startswith(".") or is_hidden_path(rp):
            return None
        return rp

    if "/" in name or "\\" in name:
        return _ok(vault / name)
    # Bare filename: look for an exact match under any ``assets/`` folder. Join the
    # literal name (never glob it — a name like ``*.png`` must not act as a pattern).
    for assets in _get_assets_dirs():
        hit = _ok(assets / name)
        if hit is not None:
            return hit
    return None


ATTACHMENTS_DIRNAME = "assets"

# Cache of resolved ``assets/`` directory paths. Keyed by vault path string so a
# monkeypatched vault_path in tests invalidates the cache automatically.
_assets_dirs_cache: tuple[str, list[Path]] | None = None


def _get_assets_dirs() -> list[Path]:
    global _assets_dirs_cache
    root = vault_dir().resolve()
    key = str(root)
    if _assets_dirs_cache is not None and _assets_dirs_cache[0] == key:
        return _assets_dirs_cache[1]
    dirs = [p for p in root.rglob(ATTACHMENTS_DIRNAME) if p.is_dir() and not is_hidden_path(p / "x")]
    _assets_dirs_cache = (key, dirs)
    return dirs


def invalidate_assets_cache() -> None:
    global _assets_dirs_cache
    _assets_dirs_cache = None


def attachment_dir_for(folder: str) -> Path:
    """The ``assets/`` directory for a first-level folder (``Inbox`` when blank)."""
    safe = folder or folders.INBOX
    if not folders.is_valid_name(safe):  # no separators, no `..`, no dot-folders
        raise ValueError(f"invalid folder name: {folder!r}")
    return vault_dir() / safe / ATTACHMENTS_DIRNAME


def _unique_attachment_name(name: str) -> str:
    """A filename free across *every* ``assets/`` dir, Obsidian-style ` N` suffixed
    before the extension. Vault-global (not per-folder) so a bare ``![[name]]``
    resolves to exactly one file — two folders can't both hold ``chart.png``."""
    taken = {n.lower() for (n, _folder, _size) in list_attachments()}
    if name.lower() not in taken:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    n = 1
    while True:
        candidate = f"{stem} {n}.{ext}" if ext else f"{stem} {n}"
        if candidate.lower() not in taken:
            return candidate
        n += 1


def write_attachment(folder: str, filename: str, data: bytes) -> Path:
    """Write ``data`` into ``<folder>/assets/`` under a sanitized, vault-globally
    unique name. Attachments aren't `.md`, so the index/watcher ignore them — no
    self-write suppression needed. Returns the written path."""
    target_dir = attachment_dir_for(folder)
    target_dir.mkdir(parents=True, exist_ok=True)
    target_dir = _inside_vault(target_dir)  # `Homelab/assets -> /elsewhere` wrote there
    name = _unique_attachment_name(frontmatter.sanitize_attachment_name(filename))
    path = target_dir / name
    fd, tmp = tempfile.mkstemp(dir=str(target_dir), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    invalidate_assets_cache()
    return path


# Extensions mimetypes often can't guess but that relay treats as images.
_IMAGE_MIME_FALLBACK = {
    ".avif": "image/avif", ".bmp": "image/bmp", ".svg": "image/svg+xml", ".webp": "image/webp",
}


def attachment_mime(path: Path) -> str:
    import mimetypes

    mime, _ = mimetypes.guess_type(str(path))
    return mime or _IMAGE_MIME_FALLBACK.get(path.suffix.lower(), "application/octet-stream")


def list_attachments(folder: str | None = None) -> list[tuple[str, str, int]]:
    """``(filename, folder, size)`` for files under ``assets/`` dirs. ``folder``
    limits the scan to that first-level folder; ``None`` scans the whole vault."""
    root = vault_dir().resolve()
    dirs = [attachment_dir_for(folder)] if folder else _get_assets_dirs()
    results: list[tuple[str, str, int]] = []
    for d in dirs:
        if not d.is_dir():
            continue
        try:
            rel = d.resolve().relative_to(root)
        except ValueError:
            continue
        folder_name = rel.parts[0] if rel.parts else ""
        for f in sorted(d.iterdir()):
            # skip transient .tmp write artifacts (left only by a crashed write)
            if f.is_file() and f.suffix != ".tmp":
                results.append((f.name, folder_name, f.stat().st_size))
    return results


def move_attachment(from_folder: str, to_folder: str, name: str) -> bool:
    """Move ``name`` from ``from_folder/assets`` to ``to_folder/assets``. No-op
    (returns False) if the source is missing or the destination already exists."""
    src = attachment_dir_for(from_folder) / name
    if not src.is_file():
        return False
    dst_dir = attachment_dir_for(to_folder)
    dst = dst_dir / name
    if dst.exists():
        return False
    dst_dir.mkdir(parents=True, exist_ok=True)
    os.replace(src, dst)
    # A new folder's first attachment creates its assets/ dir, which the cached
    # dir list doesn't know: without this the moved file didn't resolve.
    invalidate_assets_cache()
    return True


def delete_attachment(name: str) -> Path | None:
    """Resolve and unlink an attachment (bare name or vault-relative path). Returns
    the removed path, or ``None`` if it didn't resolve inside the vault."""
    path = resolve_attachment(name)
    if path is None:
        return None
    try:
        path.unlink()
    except OSError:
        return None
    invalidate_assets_cache()
    return path


def read_attachment(name: str, *, max_bytes: int | None = None) -> tuple[Path, bytes, str] | None:
    """Resolve and read an attachment. Returns ``(path, bytes, mime)`` or ``None``.

    Stats the file before reading; raises ``ValueError`` if it exceeds ``max_bytes``
    so a huge file is never slurped into memory / an LLM context.
    """
    path = resolve_attachment(name)
    if path is None:
        return None
    if max_bytes is not None and path.stat().st_size > max_bytes:
        raise ValueError(f"attachment is larger than {max_bytes} bytes")
    return path, path.read_bytes(), attachment_mime(path)


# ── index mirror ─────────────────────────────────────────────────────────────


def id_counter_path() -> Path:
    """High-water mark of every post id ever issued.

    Lives beside the index but is **not** derived from it: the index is wiped and
    rebuilt from files at startup, and a deleted post leaves no file, so
    ``MAX(id)`` alone drops whenever the newest post is deleted and hands its id
    straight to the next post created. Reused ids silently repoint every ``#id``
    cross-link in the vault at unrelated content, and make a post's history
    ambiguous. Durable, like ``oauth.db`` and ``history.git``; excluded from git
    and from Syncthing along with the rest of ``.relay/``.
    """
    return Path(settings.relay_dir) / "last_id"


def read_id_counter() -> int:
    try:
        return int(id_counter_path().read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def write_id_counter(value: int) -> None:
    _atomic_write(id_counter_path(), f"{value}\n")


async def allocate_id(db: aiosqlite.Connection) -> int:
    """Next post id — strictly greater than any id ever issued.

    Takes the max of the live table and the persisted counter, so an id is never
    handed out twice even after the highest-numbered post is deleted. Bumping the
    counter before the caller's insert commits means a failed create burns an id
    rather than risking a reuse; ids are not required to be contiguous.
    """
    async with db.execute("SELECT COALESCE(MAX(id), 0) FROM posts") as cur:
        row = await cur.fetchone()
    new_id = max(int(row[0]), read_id_counter()) + 1
    write_id_counter(new_id)
    return new_id


async def index_upsert(
    db: aiosqlite.Connection,
    *,
    id: int,
    title: str,
    path: Path,
    content: str,
    tags: list[str],
    source: str | None,
    created_at: str,
    updated_at: str | None,
    expires_at: str | None,
    properties: dict | None = None,
    updated_by: str | None = None,
    sync_embeddings: bool = True,
) -> None:
    """``sync_embeddings=False`` skips the (possibly slow, cache-missing)
    embedding call — used by rebuild_index's bulk pass, which must stay fast
    enough to run inline at startup. A normal single-post write leaves this
    True; main.py's background backfill catches up whatever rebuild_index
    skipped (see its docstring for why the split exists)."""
    await db.execute(
        """
        INSERT INTO posts (id, title, path, content, tags, source, created_at, updated_at, expires_at,
                            properties, updated_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title=excluded.title, path=excluded.path, content=excluded.content,
            tags=excluded.tags, source=excluded.source, created_at=excluded.created_at,
            updated_at=excluded.updated_at, expires_at=excluded.expires_at, properties=excluded.properties,
            updated_by=excluded.updated_by
        """,
        (id, title, relpath(path), content, tags_to_sentinel(tags), source,
         created_at, updated_at, expires_at, encode_properties(properties), updated_by),
    )
    if sync_embeddings:
        await vectors.sync_post_chunks(db, post_id=id, title=title, content=content, tags=tags)


async def index_insert(
    db: aiosqlite.Connection,
    *,
    id: int,
    title: str,
    path: Path,
    content: str,
    tags: list[str],
    source: str | None,
    created_at: str,
    updated_at: str | None,
    expires_at: str | None,
    properties: dict | None = None,
    updated_by: str | None = None,
) -> None:
    """Plain INSERT for a brand-new post — **no** ``ON CONFLICT``.

    Unlike :func:`index_upsert`, a duplicate ``id`` raises ``IntegrityError``
    instead of silently overwriting the existing row. ``create_post`` relies on
    that so a lost allocate/insert race surfaces loudly (and is retried) rather
    than clobbering a post.
    """
    await db.execute(
        """
        INSERT INTO posts (id, title, path, content, tags, source, created_at, updated_at, expires_at,
                            properties, updated_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (id, title, relpath(path), content, tags_to_sentinel(tags), source,
         created_at, updated_at, expires_at, encode_properties(properties), updated_by),
    )
    await vectors.sync_post_chunks(db, post_id=id, title=title, content=content, tags=tags)


async def index_delete(db: aiosqlite.Connection, post_id: int) -> None:
    await db.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    await vectors.delete_post_chunks(db, post_id)


# ── startup rebuild ───────────────────────────────────────────────────────────


def is_hidden_path(path: Path) -> bool:
    """Whether ``path`` sits under a dot-directory of the vault (``.relay``,
    ``.obsidian``, ``.trash``, ``.stversions``…). Those are bookkeeping, never
    vault content: Obsidian's own trash keeps a deleted note's front-matter id,
    so indexing it resurrected deletes and could renumber the live note at
    startup (AUDIT.md B-04)."""
    try:
        rel = path.resolve().relative_to(vault_dir().resolve())
    except ValueError:
        return True
    return any(part.startswith(".") for part in rel.parts[:-1])


def _iter_notes() -> list[Path]:
    """All ``.md`` notes in the vault, recursively, skipping dot-directories."""
    return [p for p in vault_dir().rglob("*.md") if not is_hidden_path(p)]


def _ensure_master_file() -> None:
    """Create Master Document.md (id=0) if no file already claims id=0."""
    for path in _iter_notes():
        try:
            meta, _ = read_file(path)
        except (OSError, ValueError):  # ValueError: undecodable, or FrontMatterError
            continue
        if meta.get("id") == MASTER_ID:
            return
    write_file(
        id=MASTER_ID,
        title=MASTER_TITLE,
        content=MASTER_CONTENT,
        tags=[],
        source=None,
        created_at=utcnow_iso(),
        updated_at=None,
        expires_at=None,
    )


async def rebuild_index(db: aiosqlite.Connection) -> int:
    """Wipe and repopulate the index from the vault. Stamps ids into id-less files.

    Returns the number of posts indexed.
    """
    vault_dir().mkdir(parents=True, exist_ok=True)
    Path(settings.relay_dir).mkdir(parents=True, exist_ok=True)
    _ensure_master_file()

    files = sorted(
        _iter_notes(),
        key=lambda p: (p.stat().st_mtime, p.name),
    )

    parsed: list[tuple[Path, dict, str]] = []
    seen_ids: set[int] = set()
    # Seeded from the persisted high-water mark, not just the files present, so a
    # note stamped during a rebuild can't take the id of a post deleted earlier.
    max_id = read_id_counter()
    if not id_counter_path().exists() and (recovered := history.highest_post_id()):
        # The counter went with `.relay/` (the index's folder, easy to wipe):
        # without this the ids of deleted posts would be handed out again.
        logger.warning("%s is missing — recovered the id high-water mark %d from history", id_counter_path(), recovered)
        max_id = recovered
    needs_id: list[tuple[Path, dict, str]] = []

    for path in files:
        try:
            meta, body = read_file(path)
        except (OSError, ValueError) as exc:  # ValueError: undecodable, or FrontMatterError
            logger.warning("Skipping unreadable note %s: %s", path.name, exc)
            continue
        pid = meta.get("id")
        if pid is None or pid in seen_ids:
            needs_id.append((path, meta, body))
            continue
        seen_ids.add(pid)
        max_id = max(max_id, pid)
        parsed.append((path, meta, body))

    # Stamp ids into hand-created / colliding notes, rewriting their front-matter.
    for path, meta, body in needs_id:
        max_id += 1
        meta["id"] = max_id
        seen_ids.add(max_id)
        new_path = write_file(
            id=max_id,
            title=path.stem,
            content=body,
            tags=meta.get("tags") or [],
            source=meta.get("source"),
            created_at=meta.get("created_at") or utcnow_iso(),
            updated_at=meta.get("updated_at"),
            expires_at=meta.get("expires_at"),
            old_path=path,
            properties=meta.get("properties"),
            updated_by=meta.get("updated_by"),
        )
        parsed.append((new_path, meta, body))

    await db.execute("DELETE FROM posts")
    for path, meta, body in parsed:
        await index_upsert(
            db,
            id=meta["id"],
            title=path.stem,
            path=path,
            content=body,
            tags=meta.get("tags") or [],
            source=meta.get("source"),
            created_at=meta.get("created_at") or utcnow_iso(),
            updated_at=effective_updated_at(path, meta),
            expires_at=meta.get("expires_at"),
            properties=meta.get("properties"),
            updated_by=meta.get("updated_by"),
            # Embedding sync is deliberately skipped here — see index_upsert's
            # and backfill_embeddings's docstrings. This loop runs inline
            # during app startup and must stay fast; main.py's lifespan kicks
            # off backfill_embeddings as a background task once the server is
            # already serving requests.
            sync_embeddings=False,
        )
    write_id_counter(max(max_id, read_id_counter()))
    # Chunks are keyed by post id and survive the wipe above on purpose (they're
    # the cache the backfill resumes from) — but a post deleted while relay was
    # down leaves ghosts that skew coverage and ranked results (AUDIT.md B-06).
    await vectors.prune_orphan_chunks(db)
    await _load_tag_config(db)
    await db.commit()
    logger.info("Index rebuilt from %s — %d post(s)", vault_dir(), len(parsed))
    return len(parsed)


_backfill_state: dict = {
    "running": False,
    "checked": 0,
    "total": 0,
    "started_at": None,
    "completed_at": None,
}


def backfill_status() -> dict:
    """A snapshot of the current/most-recent backfill run — surfaced in
    `/status` so "is it still crunching" is one request instead of a log
    watch (relay #253's production incidents made that question a real one)."""
    return dict(_backfill_state)


_backfill_task: asyncio.Task | None = None


def spawn_backfill() -> asyncio.Task:
    """Schedule ``run_backfill_task`` as a background task — from main.py's
    lifespan at startup, or from ``POST /embeddings/backfill`` (relay #253,
    v1.3.0) to re-trigger it without a restart.

    Keeps a module-level reference to the task (asyncio only guarantees a
    scheduled task survives GC while something still refers to it) and marks
    ``_backfill_state`` as running *synchronously*, before the task has had a
    chance to actually start — a caller polling `/status` immediately after
    triggering this would otherwise race the task's first real event-loop
    turn and could observe stale "not running" state."""
    global _backfill_task
    _backfill_state.update(running=True, checked=0, total=0, started_at=utcnow_iso(), completed_at=None)
    _backfill_task = asyncio.create_task(run_backfill_task())
    # If the task is cancelled (e.g. shutdown) before it ever gets a turn to
    # run, nothing inside its body executes to clear the eager mark above —
    # a task cancelled before its first step never runs, `finally` included.
    # Without this, a process that starts and immediately shuts down (a fast
    # test, a rapid redeploy) would leave `running: true` stuck for good.
    _backfill_task.add_done_callback(
        lambda t: _backfill_state.update(running=False) if t.cancelled() else None
    )
    return _backfill_task


async def run_backfill_task() -> None:
    """Open a fresh connection and run ``backfill_embeddings`` to completion,
    logging start/complete/failure. The connection-management + logging half
    of what used to be ``main.py``'s ``_embedding_backfill`` — factored out
    here so ``spawn_backfill`` (and thus ``POST /embeddings/backfill``) can
    reuse it instead of duplicating it."""
    from . import database  # deferred: database imports vault

    logger.info("Embedding backfill starting")
    try:
        async with database.connect() as db:
            count = await backfill_embeddings(db)
        logger.info("Embedding backfill complete — %d post(s) checked", count)
    except Exception:
        logger.exception("Embedding backfill failed")
        # K-8: the only other place `running` is cleared is the normal-completion
        # path at the end of `backfill_embeddings` — an exception anywhere before
        # that (most concretely, `database.connect()` itself failing: a disk
        # error, exceeded busy-timeout, sqlite-vec extension failure) skips it
        # entirely. `spawn_backfill` marks `running` eagerly and this except was
        # the only place that could still clear it on a genuine crash; without
        # this, `/status`'s `embeddings.backfill.running` is stuck `true` forever
        # and every future `POST /embeddings/backfill` 409s until a restart.
        _backfill_state.update(running=False, completed_at=utcnow_iso())


async def backfill_embeddings(db: aiosqlite.Connection) -> int:
    """Catch up whatever rebuild_index's startup pass skipped (relay #253).

    Content-addressed (relay.vectors._hash), so a post whose embedding is
    already cached from a prior run costs one cheap SQL lookup, not a re-embed
    — the expensive model call only happens for genuinely new/changed content.
    Committed per post rather than once at the end, so a mid-run crash (OOM,
    restart) doesn't lose progress already made; the next run resumes from
    the cache exactly where this one stopped.

    Meant to run as a background task (main.py's lifespan, or
    ``spawn_backfill`` from ``POST /embeddings/backfill``), never inline
    during startup — sequentially embedding a real vault's worth of posts
    blocked the ASGI lifespan's `await init_db()`, and with it every HTTP
    route including /health, until the whole backlog finished. No-ops
    immediately (no query at all) when embeddings aren't enabled — also
    clearing ``running`` in case ``spawn_backfill`` marked it eagerly, so a
    caller that raced disabling embeddings against triggering a backfill
    doesn't leave `/status` stuck reporting one in progress forever."""
    if not settings.embedding_enabled:
        _backfill_state["running"] = False
        return 0
    async with db.execute("SELECT id, title, content, tags FROM posts") as cur:
        rows = await cur.fetchall()
    total = len(rows)
    _backfill_state.update(running=True, checked=0, total=total, started_at=utcnow_iso(), completed_at=None)
    last_logged = time.monotonic()
    failed = 0
    for i, row in enumerate(rows, start=1):
        # sync_post_chunks never raises (see its docstring), but a SQL error
        # here must not abort the whole run either — one bad post is one bad post.
        try:
            tags = tags_from_sentinel(row["tags"])
            await vectors.sync_post_chunks(db, post_id=row["id"], title=row["title"], content=row["content"], tags=tags)
            await db.commit()
        except Exception:
            failed += 1
            logger.exception("Embedding backfill: post %s skipped", row["id"])
        _backfill_state["checked"] = i
        # Time-based, not count-based: a cache-hit-heavy run flies through
        # hundreds of posts in milliseconds, while a cold run can spend real
        # seconds on a single post — a fixed post-count interval would either
        # spam the log or go silent for minutes depending on which.
        now = time.monotonic()
        if now - last_logged >= 15:
            logger.info("Embedding backfill progress: %d/%d posts checked", i, total)
            last_logged = now
    _backfill_state.update(running=False, completed_at=utcnow_iso())
    if failed:
        logger.warning("Embedding backfill: %d post(s) could not be embedded", failed)
    return total


# ── tag config (.relay/tags.yml is canonical, mirrored to the index) ──────────


async def _load_tag_config(db: aiosqlite.Connection) -> None:
    import yaml

    await db.execute("DELETE FROM tag_config")
    cfg_path = Path(settings.tags_config_path)
    if not cfg_path.exists():
        return
    try:
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Could not read %s: %s", cfg_path, exc)
        return
    for tag, cfg in (data.items() if isinstance(data, dict) else []):
        cfg = cfg or {}
        tag = re.sub(r"[^a-z0-9_-]", "", str(tag).strip().lower())
        if not tag:
            continue
        ttl_hours, keep_last = _count_field(cfg.get("ttl_hours")), _count_field(cfg.get("keep_last"))
        if ttl_hours is None or keep_last is None:
            logger.warning("Ignoring tags.yml entry for %r — ttl_hours/keep_last must be whole numbers", tag)
            continue
        await db.execute(
            "INSERT OR REPLACE INTO tag_config (tag, ttl_hours, expires_at, keep_last) VALUES (?, ?, ?, ?)",
            (tag, ttl_hours, cfg.get("expires_at"), keep_last),
        )


def _count_field(value: object) -> int | None:
    """A tags.yml count (0 when absent), or None when it isn't a whole number.

    Strict on purpose: YAML reads `yes` as True and int(True) is 1, so a loose
    int() turned `keep_last: yes` into "keep one post" — and 2.9 into 2."""
    if value is None:
        return 0
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return None


async def write_tag_config(db: aiosqlite.Connection) -> None:
    """Dump the index's tag_config back out to .relay/tags.yml (canonical)."""
    import yaml

    async with db.execute("SELECT tag, ttl_hours, expires_at, keep_last FROM tag_config ORDER BY tag") as cur:
        rows = await cur.fetchall()
    data: dict = {}
    for row in rows:
        entry: dict = {}
        if row["ttl_hours"]:
            entry["ttl_hours"] = row["ttl_hours"]
        if row["expires_at"]:
            entry["expires_at"] = row["expires_at"]
        if row["keep_last"]:
            entry["keep_last"] = row["keep_last"]
        data[row["tag"]] = entry
    Path(settings.relay_dir).mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(data, sort_keys=True, allow_unicode=True, default_flow_style=False)
    _atomic_write(Path(settings.tags_config_path), text)
