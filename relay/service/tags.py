"""Tags and folders: counts, per-tag TTL config, rename across the vault."""
from __future__ import annotations

from collections import Counter

import aiosqlite

from .. import changes, database, events, folders, history, vault
from ..errors import InvalidTag, PostNotFound
from ..identity import Actor
from ..models import (
    FolderCount,
    FolderListResponse,
    PostResponse,
    RefileMove,
    RefileResponse,
    TagConfigCreate,
    TagConfigResponse,
    TagCount,
    TagListResponse,
    clean_tag,
    decode_properties,
    tags_from_sentinel,
)
from ._common import _fetch, _require_full_access
from .attachments import relocate_note_attachments

# ── Tags ──────────────────────────────────────────────────────────────────────


async def list_folders(db: aiosqlite.Connection) -> FolderListResponse:
    """First-level vault folders with post counts (for the sidebar tree view)."""
    async with db.execute("SELECT path FROM posts") as cur:
        rows = await cur.fetchall()
    counter: Counter[str] = Counter()
    for row in rows:
        path = row["path"]
        if "/" in path:  # root files (e.g. the master doc) are not a folder
            counter[path.split("/", 1)[0]] += 1
    return FolderListResponse(
        folders=[FolderCount(folder=f, count=c) for f, c in sorted(counter.items())]
    )



def _misfiled(rows) -> tuple[list[RefileMove], list[RefileMove]]:
    """Posts whose file is not in the folder their tags call for now: those that
    can move, and those blocked by a file of the same name already there."""
    moves: list[RefileMove] = []
    blocked: list[RefileMove] = []
    for row in rows:
        here = folders.folder_of(row["path"])
        wanted = folders.folder_for(row["id"], tags_from_sentinel(row["tags"]))
        if here != wanted:
            move = RefileMove(id=row["id"], title=row["title"], from_folder=here, to_folder=wanted)
            (moves if vault.move_target_free(row["path"], wanted) else blocked).append(move)
    return moves, blocked


async def refile_posts(
    db: aiosqlite.Connection,
    ids: list[int] | None = None,
    *,
    dry_run: bool = True,
    actor: Actor | None = None,
) -> RefileResponse:
    """Move posts into the folder their tags call for now (``folders.folder_for``:
    the first domain tag's, else a fallback, else Inbox) — the explicit,
    on-demand counterpart of filing at creation, for after a taxonomy change
    or a retag. Relay never does this by itself: real folders are human-owned.

    ``ids`` limits it to those posts (unknown ids are a 404 before anything
    moves); none means the whole vault. The master document stays at the root.
    A move is a plain file move under the same name: front-matter,
    ``updated_at`` and ``updated_by`` are untouched (a post whose name is taken
    in the target folder is reported as ``blocked``, never renamed), and the
    post's own attachments (embedded by no other post) follow it. One history
    commit for the whole run.

    Full access only: it can move any post anywhere a domain points, so a
    tag-scoped key could empty folders outside its tags."""
    _require_full_access(actor)
    wanted_ids = sorted(set(ids)) if ids is not None else None
    async with vault.write_lock:
        params: tuple[int, ...] = ()
        if wanted_ids is None:
            sql = "SELECT * FROM posts WHERE id != 0 ORDER BY id"
        else:
            marks = ",".join("?" * len(wanted_ids))
            sql, params = f"SELECT * FROM posts WHERE id IN ({marks}) ORDER BY id", tuple(wanted_ids)
        async with db.execute(sql, params) as cur:
            rows = await cur.fetchall()
        if wanted_ids is not None:
            missing = sorted(set(wanted_ids) - {r["id"] for r in rows})
            if missing:
                raise PostNotFound(f"Post #{missing[0]} not found")
        rows = [r for r in rows if r["id"] != 0]
        moves, blocked = _misfiled(rows)
        if dry_run or not moves:
            return RefileResponse(dry_run=dry_run, moves=moves, blocked=blocked, checked=len(rows))
        by_id = {r["id"]: r for r in rows}
        for move in moves:
            row = by_id[move.id]
            new_path = vault.move_file(vault.abspath(row["path"]), move.to_folder)
            await db.execute("UPDATE posts SET path = ? WHERE id = ?", (vault.relpath(new_path), move.id))
            await relocate_note_attachments(db, row["content"], move.from_folder, move.to_folder, move.id)
        await db.commit()
        # K-2: commit while still holding `write_lock` — see posts.create_post.
        await history.commit(
            f"refile: {len(moves)} post(s)", author=actor.git_author if actor else None
        )
    seqs = await changes.record_latest(db, post_ids=tuple(m.id for m in moves))
    for move in moves:
        post = PostResponse.from_row(await _fetch(db, move.id))
        await events.publish(post.model_dump(), seq=seqs.get(move.id))
    return RefileResponse(dry_run=False, moves=moves, blocked=blocked, checked=len(rows))

async def list_tags(db: aiosqlite.Connection) -> TagListResponse:
    async with db.execute("SELECT tags FROM posts WHERE tags != ''") as cur:
        rows = await cur.fetchall()
    counter: Counter[str] = Counter()
    for row in rows:
        for t in tags_from_sentinel(row["tags"]):
            counter[t] += 1
    config: dict[str, dict] = {}
    async with db.execute("SELECT tag, ttl_hours, expires_at, keep_last FROM tag_config") as cur:
        for row in await cur.fetchall():
            config[row["tag"]] = {
                "ttl_hours": row["ttl_hours"] or None,
                "expires_at": row["expires_at"],
                "keep_last": row["keep_last"] or None,
            }
            if row["tag"] not in counter:
                counter[row["tag"]] = 0
    return TagListResponse(tags=[TagCount(tag=t, count=c, **config.get(t, {})) for t, c in counter.most_common()])


async def rename_tag(
    db: aiosqlite.Connection, tag: str, new_name: str, *, actor: Actor | None = None
) -> TagListResponse:
    # Vault-wide (relay #198, B-8): touches every post carrying `old` across
    # the whole vault, with no single owning tag a scoped key could be
    # checked against — full access only, same as set_tag_config below.
    _require_full_access(actor)
    old, new_name = clean_tag(tag), clean_tag(new_name)
    if not old or not new_name:
        raise InvalidTag
    if old == new_name:
        return await list_tags(db)

    async with vault.write_lock:
        conditions, params = database.tag_folder_filters(old, None, alias=None)
        async with db.execute(f"SELECT * FROM posts WHERE {conditions[0]}", params) as cur:
            affected = await cur.fetchall()
        for row in affected:
            tags = tags_from_sentinel(row["tags"])
            renamed: list[str] = []
            for t in tags:
                t = new_name if t == old else t
                if t not in renamed:
                    renamed.append(t)
            row_properties = decode_properties(row["properties"])
            # A tag rename is a taxonomy change, not a content write (relay
            # #198, B-7) — `updated_by` carries over from the row unchanged
            # rather than attributing to whoever triggered the rename.
            new_path = vault.write_file(
                id=row["id"], title=row["title"], content=row["content"], tags=renamed,
                source=row["source"], created_at=row["created_at"],
                updated_at=row["updated_at"], expires_at=row["expires_at"],
                old_path=vault.abspath(row["path"]), properties=row_properties,
                updated_by=row["updated_by"],
            )
            await vault.index_upsert(
                db, id=row["id"], title=new_path.stem, path=new_path, content=row["content"],
                tags=renamed, source=row["source"], created_at=row["created_at"],
                updated_at=row["updated_at"], expires_at=row["expires_at"], properties=row_properties,
                updated_by=row["updated_by"],
            )
        # Merging onto a tag with its own config keeps that one: `tag` is the
        # primary key, so moving old's row onto it would raise — after every
        # file above was already rewritten.
        await db.execute(
            "DELETE FROM tag_config WHERE tag = ? AND EXISTS (SELECT 1 FROM tag_config WHERE tag = ?)",
            (old, new_name),
        )
        await db.execute("UPDATE tag_config SET tag = ? WHERE tag = ?", (new_name, old))
        await vault.write_tag_config(db)
        await db.commit()
        # K-2: commit while still holding `write_lock` — see posts.create_post's
        # comment for why the two must never be split by a lock release.
        await history.commit(
            f"tag rename: {old} -> {new_name} ({len(affected)} post(s))",
            author=actor.git_author if actor else None,
        )
    # Every retagged post gets an SSE `post` event (relay #198, N-4) — this
    # never happened before, live or on reconnect: a connected client's post
    # list silently went stale on a tag rename, and a reconnecting one had no
    # way to catch up on it either since renamed posts never touched the old
    # `id > Last-Event-ID` cursor at all.
    seqs = await changes.record_latest(db, post_ids=tuple(row["id"] for row in affected))
    for row in affected:
        post = PostResponse.from_row(await _fetch(db, row["id"]))
        await events.publish(post.model_dump(), seq=seqs.get(row["id"]))
    return await list_tags(db)


async def set_tag_config(
    db: aiosqlite.Connection, tag: str, body: TagConfigCreate, *, actor: Actor | None = None
) -> TagConfigResponse:
    """Set a tag's expiry and retention — or, with none of ``ttl_hours``,
    ``expires_at`` and ``keep_last``, **remove** it. A config could be created
    but never deleted: clearing both fields left a ``ttl_hours=0`` row that
    kept the tag in ``list_tags`` at count 0 forever (AUDIT.md G-03).

    The body replaces the whole config: a field left out is cleared, so a
    client must send what it shows (every form opens pre-filled).

    ``actor`` (relay #198, B-8) is used purely for the full-access scope
    check below — this function has no commit/git-author concept of its own
    (it never touched provenance before this feature and still doesn't)."""
    _require_full_access(actor)
    tag = clean_tag(tag)
    if not tag:
        raise InvalidTag
    if body.ttl_hours is None and body.expires_at is None and body.keep_last is None:
        await db.execute("DELETE FROM tag_config WHERE tag = ?", (tag,))
    else:
        await db.execute(
            "INSERT INTO tag_config (tag, ttl_hours, expires_at, keep_last) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(tag) DO UPDATE SET ttl_hours = excluded.ttl_hours,"
            " expires_at = excluded.expires_at, keep_last = excluded.keep_last",
            (tag, body.ttl_hours or 0, body.expires_at, body.keep_last or 0),
        )
    await vault.write_tag_config(db)
    await db.commit()
    return TagConfigResponse(tag=tag, ttl_hours=body.ttl_hours, expires_at=body.expires_at, keep_last=body.keep_last)

