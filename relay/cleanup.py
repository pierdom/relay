from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiosqlite

from . import changes, database, events, folders, history, ingest, metrics, vault
from .config import settings
from .models import ISO_Z_RE, tags_from_sentinel
from .service.attachments import drop_orphaned_embeds

logger = logging.getLogger(__name__)


def _sweep_expired_oauth_records() -> int:
    """Unlink OAuth store entries whose own `expires_at` has already passed.

    Operates on the files rather than through `AsyncKeyValue`, because that
    protocol has no enumeration or cull operation — only get/put/delete by known
    key, and the keys here are random ids nobody will ever present again. See the
    call site in `cleanup_loop` for why this is safe and why it exists.

    Deliberately conservative: an entry is removed only when it carries an
    `expires_at` that is in the past. A malformed or unreadable file is left
    alone rather than guessed at — this is an auth store, and reclaiming a few
    stale bytes is never worth deleting something we failed to parse.
    """
    root = Path(settings.mcp_oauth_storage_dir)
    if not root.is_dir():
        return 0

    now = datetime.now(UTC)
    dropped = 0
    for path in root.glob("*/*.json"):
        try:
            expires_at = json.loads(path.read_text()).get("expires_at")
            if not expires_at:  # no TTL (DCR client registrations) — never swept
                continue
            if datetime.fromisoformat(expires_at) > now:
                continue
            path.unlink()
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
        dropped += 1
    return dropped


# Tags may contain `_`, a LIKE wildcard — match them literally (a TTL on
# `my_notes` must never expire `my-notes`).
_TAG_LIKE = "tags LIKE ? ESCAPE '\\'"


def _tag_pattern(tag: str) -> str:
    return f"%,{database.escape_like(tag)},%"


async def _ids_where(db: aiosqlite.Connection, clause: str, params: list) -> set[int]:
    async with db.execute(f"SELECT id FROM posts WHERE {clause}", params) as cur:
        return {row[0] for row in await cur.fetchall()}


async def expired_ids(db: aiosqlite.Connection) -> tuple[set[int], int]:
    """Every post id the sweep would delete now, and how many of those only a
    ``keep_last`` removes."""
    async with db.execute("SELECT tag, ttl_hours, expires_at, keep_last FROM tag_config") as cur:
        tag_configs = {
            row["tag"]: {"ttl_hours": row["ttl_hours"], "expires_at": row["expires_at"], "keep_last": row["keep_last"]}
            for row in await cur.fetchall()
        }

    now = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
    # The comparison below is lexical, so only a value in the canonical shape may
    # take part. The API normalises everything to it (models.normalize_expires_at);
    # this guards hand-edited front-matter, which could otherwise sort anywhere.
    canonical = "expires_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'"
    to_delete: set[int] = set()

    # Explicit per-post expiry (overrides tag/global TTL).
    to_delete |= await _ids_where(
        db, f"id != 0 AND expires_at IS NOT NULL AND {canonical} AND expires_at < {now}", []
    )
    odd = await _ids_where(db, f"id != 0 AND expires_at IS NOT NULL AND NOT {canonical}", [])
    if odd:
        logger.warning("Ignoring non-ISO expires_at on post(s) %s — fix the front-matter", sorted(odd))

    # Global TTL for posts without their own expires_at and without a configured tag.
    if settings.default_ttl_hours:
        ttl_modifier = f"-{settings.default_ttl_hours} hours"
        configured = [t for t, c in tag_configs.items() if c["ttl_hours"] or c["expires_at"]]
        if configured:
            likes = " OR ".join([_TAG_LIKE] * len(configured))
            clause = (
                f"id != 0 AND expires_at IS NULL AND created_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?) "
                f"AND id NOT IN (SELECT id FROM posts WHERE {likes})"
            )
            params = [ttl_modifier] + [_tag_pattern(t) for t in configured]
        else:
            clause = "id != 0 AND expires_at IS NULL AND created_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)"
            params = [ttl_modifier]
        to_delete |= await _ids_where(db, clause, params)

    # Per-tag expiry (only posts without their own expires_at).
    for tag, cfg in tag_configs.items():
        if cfg["expires_at"] and not ISO_Z_RE.match(cfg["expires_at"]):
            logger.warning("Ignoring non-ISO expires_at %r on tag %r — fix .relay/tags.yml", cfg["expires_at"], tag)
        elif cfg["expires_at"]:
            to_delete |= await _ids_where(
                db,
                f"id != 0 AND expires_at IS NULL AND {_TAG_LIKE} AND ? < {now}",
                [_tag_pattern(tag), cfg["expires_at"]],
            )
        if cfg["ttl_hours"]:
            to_delete |= await _ids_where(
                db,
                f"id != 0 AND expires_at IS NULL AND {_TAG_LIKE} "
                "AND created_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
                [_tag_pattern(tag), f"-{cfg['ttl_hours']} hours"],
            )

    # Per-tag retention (relay #198, B-2): keep the newest `keep_last` posts
    # carrying the tag, by creation, and expire the rest. Same exemptions as a
    # tag TTL — #0, and posts with their own expires_at, which neither count
    # toward N nor go; their own date governs them. A post under several rules
    # goes when any of them says so, as with TTLs.
    retained_out: set[int] = set()
    for tag, cfg in tag_configs.items():
        if cfg["keep_last"]:
            retained_out |= await _ids_where(
                db,
                f"id != 0 AND expires_at IS NULL AND {_TAG_LIKE} "
                "ORDER BY created_at DESC, id DESC LIMIT -1 OFFSET ?",
                [_tag_pattern(tag), cfg["keep_last"]],
            )
    by_retention = len(retained_out - to_delete)
    return to_delete | retained_out, by_retention


# How long a restored post lives when a rule with no TTL of its own — a
# keep_last, a tag's past expires_at — would remove it again at once.
_RESTORE_GRACE_HOURS = 7 * 24


async def restore_expiry(db: aiosqlite.Connection, tags: list[str]) -> str:
    """The ``expires_at`` for a restored post the next sweep would delete again:
    one TTL from now (the shortest of its tags', else the default), or a week.

    Retention counts from ``created_at``, which a restore keeps, so without this
    a post restored after it expired was swept straight back out. A per-post
    ``expires_at`` outranks every tag rule and ``keep_last``.
    """
    hours = None
    if tags:
        marks = ",".join("?" * len(tags))
        async with db.execute(
            f"SELECT MIN(ttl_hours) FROM tag_config WHERE tag IN ({marks}) AND ttl_hours > 0", tags
        ) as cur:
            hours = (await cur.fetchone())[0]
    hours = hours or settings.default_ttl_hours or _RESTORE_GRACE_HOURS
    return (datetime.now(UTC) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _delete_expired(db: aiosqlite.Connection) -> int:
    """Delete every expired post: unlink its file and the attachments only it
    embedded, drop the index rows, then publish an SSE ``delete`` for each.

    Files are canonical, so expiry deletes the file too (the watcher ignores it
    via self-delete suppression — which is why this path has to emit the events
    itself).
    """
    to_delete, by_retention = await expired_ids(db)
    if not to_delete:
        return 0

    # Unlink the canonical files, then drop the index rows — under the same lock
    # every other writer takes, so a concurrent rename can't race the unlink.
    async with vault.write_lock:
        async with db.execute(
            f"SELECT id, path, tags, content FROM posts WHERE id IN ({','.join('?' * len(to_delete))})",
            list(to_delete),
        ) as cur:
            expired = [(row["id"], row["path"], row["tags"], row["content"]) for row in await cur.fetchall()]
        for post_id, rel, _tags, _content in expired:
            vault.delete_file(vault.abspath(rel))
            await vault.index_delete(db, post_id)
        await db.commit()
        # As a delete does: an expired post's images went with it only on paper.
        await drop_orphaned_embeds(
            db, [(folders.folder_of(rel, default=folders.INBOX), content) for _id, rel, _t, content in expired]
        )
        # K-2: commit while still holding `write_lock` — releasing it first (as
        # this used to) left a gap where a concurrent writer's own already-
        # written, not-yet-committed file could get swept into this commit, and
        # `changes._ingest` would then attribute a "ttl expiry" action to that
        # other writer's post too.
        # The "ttl expiry" prefix is what history._classify and changes read as
        # a routine expiry — retention deletions are that too.
        detail = f" ({by_retention} over a keep_last)" if by_retention else ""
        await history.commit(f"ttl expiry: {len(expired)} post(s){detail}")
    # Tell live clients. The file unlink is self-delete-suppressed, so the watcher
    # won't emit for these — without this a TTL'd post lingers in every connected
    # UI/TUI until the next reload. Deletes stream without an SSE `id:`, so they
    # can't rewind a client's replay cursor.
    for post_id, _rel, tags, _content in expired:
        await events.publish_delete(post_id, tags_from_sentinel(tags))
    # relay #198, N-4: recorded after the fact, same reasoning as watcher.py's
    # batch commit — the changes-log row(s) don't exist until this commit
    # does, so the publishes above couldn't carry a `seq` either way. What
    # matters is a *reconnecting* client's catch-up query still finds these.
    await changes.record_latest(db)
    return len(to_delete)


async def cleanup_loop() -> None:
    interval = settings.cleanup_interval_minutes * 60
    logger.info(
        "Cleanup loop started — interval=%dm, default_ttl=%dh",
        settings.cleanup_interval_minutes,
        settings.default_ttl_hours,
    )
    while True:
        await asyncio.sleep(interval)
        try:
            async with database.connect() as db:
                count = await _delete_expired(db)
                if count:
                    metrics.cleanup_deletions.inc(count)
                    logger.info("Cleanup deleted %d expired post(s)", count)
        except Exception:
            logger.exception("Cleanup error")

        # Sweep expired presigned upload slots (staged bytes never finalized).
        try:
            dropped = ingest.registry.purge_expired()
            if dropped:
                metrics.upload_slots_purged.inc(dropped)
                logger.info("Cleanup purged %d expired upload slot(s)", dropped)
        except Exception:
            logger.exception("Upload-slot cleanup error")

        # Sweep expired OAuth records (relay #313). Phase 4 deleted this sweep on
        # the reasoning that the new store "honors the ttl= passed to every .put()
        # internally, no external sweep needed" — wrong, and caught by the Phase 5
        # audit's independent pass. `FileTreeStore` says so itself: "No built-in
        # cleanup of expired entries. Expired entries are only filtered out when
        # read." Nothing ever reads an expired authorization code or transaction
        # again — the key is a random id nobody will present twice — so the file
        # stays on disk forever. `/authorize` and `/register` are unauthenticated
        # by OAuth spec, which turns that into an unbounded write primitive against
        # the volume holding the notes, the index and history.git.
        #
        # Deleting an already-expired entry is behaviourally a no-op: the store
        # filters it out on read regardless, so this only reclaims bytes. That is
        # what makes a filesystem-level sweep safe here despite touching an auth
        # store. Records with no `expires_at` at all — DCR client registrations,
        # which fastmcp deliberately stores without a TTL — are skipped by the same
        # rule, so a live connector can never be swept out from under itself. Those
        # only exist with `MCP_OAUTH_ALLOW_DCR` on (registration is off by
        # default); then rate-limit /register at the proxy (docs/setup.md).
        if settings.mcp_oauth_active:
            try:
                dropped = _sweep_expired_oauth_records()
                if dropped:
                    logger.info("Cleanup removed %d expired OAuth record(s)", dropped)
            except Exception:
                logger.exception("OAuth cleanup error")
