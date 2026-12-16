"""Chunk-level embeddings: schema, content-addressed cache, sync, and
semantic/hybrid search (relay post #253, phases 2-4 — proof of concept).

Embeddings are derived data, never canonical — deleting every row here must be
a no-op recoverable by re-running sync. Everything in this module no-ops
unless both ``database.VEC_ENABLED`` (sqlite-vec extension loaded) and
``settings.embedding_enabled`` (explicit opt-in, off by default everywhere —
this is a proof of concept, not yet a shipped feature) are true, so importing
it costs the existing test suite nothing.
"""
from __future__ import annotations

import array
import asyncio
import hashlib
import logging

import aiosqlite
import sqlite_vec

from . import chunking, embedding, folders
from .config import settings
from .embedding import EMBEDDING_DIM
from .models import tags_from_sentinel

logger = logging.getLogger(__name__)

# vec_chunks (the vec0 virtual table) isn't in here — its column width is the
# embedding dimension, which varies by configured model, so it's created
# separately in init_vec once that dimension is known.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS embeddings_cache (
    content_hash TEXT PRIMARY KEY,
    model_id     TEXT NOT NULL,
    embedding    BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id           INTEGER PRIMARY KEY,
    post_id      INTEGER NOT NULL,
    chunk_index  INTEGER NOT NULL,
    heading_path TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    UNIQUE(post_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_chunks_post_id ON chunks(post_id);
CREATE TABLE IF NOT EXISTS embedding_state (
    id       INTEGER PRIMARY KEY CHECK (id = 1),
    model_id TEXT NOT NULL,
    dim      INTEGER NOT NULL
);
"""


async def load_extension(db: aiosqlite.Connection) -> None:
    """Load the sqlite-vec extension into ``db``. A SQLite extension is loaded
    **per-connection**, not per-database-file — the schema it creates persists,
    but every fresh ``aiosqlite.connect(...)`` needs this called again before
    it can touch ``vec_chunks`` (a `no such module: vec0` error otherwise).
    Every module that opens its own connection (database.get_db, cleanup,
    mcp_server, watcher) calls this — same pattern already followed for
    ``PRAGMA busy_timeout``."""
    await db.enable_load_extension(True)
    await db.load_extension(sqlite_vec.loadable_path())
    await db.enable_load_extension(False)


async def _table_exists(db: aiosqlite.Connection, name: str) -> bool:
    async with db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)) as cur:
        return await cur.fetchone() is not None


async def init_vec(db: aiosqlite.Connection) -> bool:
    """Load the extension + create the schema, once, at startup. Mirrors
    ``database._init_fts``: catch, warn, degrade to disabled rather than crash.

    Runs *before* ``vault.rebuild_index`` (unlike FTS, which rebuilds in bulk
    after) — embedding sync is per-row via the same hook writes already use, so
    the tables must exist first. See relay/vault.py's index_upsert/index_insert.

    ``vec_chunks`` (the vec0 virtual table) is created here, not in the static
    ``_SCHEMA`` script, because its column width — the embedding dimension —
    depends on whichever model ``EMBEDDING_MODEL`` currently names, and
    ``CREATE VIRTUAL TABLE IF NOT EXISTS`` silently keeps an existing table's
    *old* width if the model (and thus dimension) has changed since it was
    created — there is no ALTER for a vec0 column. ``embedding_state`` tracks
    the dimension a previous run actually built the table at, so a change is
    detected and the table (plus the now-stale ``chunks`` rows that point into
    it) is dropped and rebuilt. No explicit re-embed is needed after that: the
    content-addressed cache already keys each chunk on ``(model_id, body)``
    (see ``_hash``), so *any* model change already makes every existing chunk
    a cache miss — dropping the vector table just lets the unconditional
    per-startup ``vault.backfill_embeddings`` background task (relay #253,
    v1.1.0) re-fill it against the new, correctly-sized schema instead of
    erroring on the first mismatched insert.

    The dimension check only ever runs while ``embedding_enabled`` is true.
    Toggling the flag off doesn't touch an existing table at all — the
    disabled state has no real dimension of its own to compare against
    (nothing embeds while off), and treating the placeholder default as if it
    were a genuine target would misfire a rebuild on every disable/re-enable
    cycle even when the configured model never changed.
    """
    try:
        await load_extension(db)
        await db.executescript(_SCHEMA)

        vec_chunks_exists = await _table_exists(db, "vec_chunks")

        if settings.embedding_enabled:
            target_model = embedding.model_key()
            target_dim = embedding.target_dim()
            async with db.execute("SELECT model_id, dim FROM embedding_state WHERE id = 1") as cur:
                state = await cur.fetchone()
            if state is not None:
                stored_dim = state["dim"]
            elif vec_chunks_exists:
                # No embedding_state row yet, but a vec_chunks table already
                # exists — either upgrading from before this table existed, or
                # embeddings were enabled once before embedding_state existed.
                # Either way it was built at the old hardcoded default.
                stored_dim = EMBEDDING_DIM
            else:
                stored_dim = target_dim  # first-ever enable, nothing to compare against

            if stored_dim != target_dim:
                logger.warning(
                    "Embedding dimension changed (%sd -> %sd, model now %r) — "
                    "rebuilding vector schema; every post will be re-embedded",
                    stored_dim,
                    target_dim,
                    target_model,
                )
                await db.executescript("DROP TABLE IF EXISTS vec_chunks; DELETE FROM chunks;")

            await db.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(embedding FLOAT[{target_dim}])"
            )
            await db.execute(
                """
                INSERT INTO embedding_state (id, model_id, dim) VALUES (1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET model_id = excluded.model_id, dim = excluded.dim
                """,
                (target_model, target_dim),
            )
        elif not vec_chunks_exists:
            # Never enabled on this vault — pre-build the schema at the
            # shipped default so it's ready the moment the flag flips true,
            # same as before EMBEDDING_MODEL was configurable.
            await db.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(embedding FLOAT[{EMBEDDING_DIM}])"
            )

        await db.commit()
        return True
    except ValueError as exc:
        # An unknown model or provider, or an incomplete EMBEDDING_* config.
        logger.warning("Embedding configuration unusable — semantic search disabled: %s", exc)
        return False
    except (aiosqlite.Error, AttributeError, OSError) as exc:
        logger.warning("sqlite-vec unavailable — semantic search disabled (%s)", exc)
        return False


def _hash(model_id: str, body: str) -> str:
    """Content-addressed cache key. Hashes the raw chunk ``body`` only — *not*
    the title-qualified ``embed_text`` — so a rename doesn't invalidate the
    cache (relay #253: "rename/move a post costs nothing"). The stored vector
    for an unchanged chunk still reflects whatever title was current the last
    time it was actually embedded; accepted tradeoff, not a bug to "fix" here.
    """
    return hashlib.sha256(f"{model_id}\0{body}".encode()).hexdigest()


def _normalize(vec: list[float]) -> list[float]:
    """L2-normalize so sqlite-vec's L2 distance ranks identically to cosine
    similarity (‖a-b‖² = 2 − 2·cos(a,b) for unit vectors) — applied uniformly
    regardless of whether a given backend already normalizes its output."""
    norm = sum(x * x for x in vec) ** 0.5
    return [x / norm for x in vec] if norm else vec


def _embed_documents(texts: list[str]) -> list[list[float]]:
    """Sync helper run off the event loop via asyncio.to_thread (see
    sync_post_chunks)."""
    return embedding.get_backend().embed_documents(texts)


async def sync_post_chunks(
    db: aiosqlite.Connection, *, post_id: int, title: str, content: str, tags: list[str]
) -> None:
    """Re-chunk a post and reconcile ``chunks``/``vec_chunks`` against it.
    **Never raises**: embeddings are derived data, and this runs inline in every
    write — a model that cannot load (download blocked, OOM) used to roll the
    post's create back and 500 every update, turning the vault read-only while
    embeddings were on (AUDIT.md B-02). A failure is logged; the backfill
    catches the post up later. Commits are the caller's (B-07)."""
    try:
        await _sync_post_chunks(db, post_id=post_id, title=title, content=content, tags=tags)
    except Exception:
        logger.warning("Embedding sync skipped for post %s — will be retried by the backfill", post_id, exc_info=True)


async def _sync_post_chunks(
    db: aiosqlite.Connection, *, post_id: int, title: str, content: str, tags: list[str]
) -> None:
    """Re-chunk a post and reconcile ``chunks``/``vec_chunks`` against it.
    A chunk whose body hash is already in ``embeddings_cache`` skips the model
    call entirely; only genuinely new/changed chunks get embedded. Stale chunk
    rows (edited/removed sections) are deleted.

    Called inline from the write path (index_upsert/insert), not backgrounded
    like vault.backfill_embeddings — so the model call below goes through
    asyncio.to_thread, same as semantic_search's _embed_query. Before
    idle-unload (relay #253, v1.1.3) this rarely mattered: the backend loaded
    once on the first write after startup and stayed resident. With
    idle-unload the model can now go cold again after any quiet period, so an
    edit arriving after one would otherwise reconstruct it (~570MB, several
    seconds) directly on the event loop, stalling every other in-flight
    request for the duration — the same class of bug semantic_search's own
    fix closed, just on the write side instead of search."""
    from . import database  # deferred: database imports vault imports this module

    if not (database.VEC_ENABLED and settings.embedding_enabled):
        return

    if folders.is_disposable(tags):
        # relay #198, O-4: months of near-identical digests/briefings pollute
        # similarity ranking far more than they'd ever usefully match against.
        # Drop any chunks embedded before the post carried this tag (a retag
        # can move a post into this set after it was already embedded) rather
        # than leave stale vectors behind.
        await delete_post_chunks(db, post_id)
        return

    chunks = chunking.chunk_post(title, content)
    # The configured model's key (embedding.model_key, which init_vec keys
    # embedding_state on too), never the backend's: asking the backend
    # loaded the whole model (~570MB) on every write just to hash — even when
    # every chunk was already cached and nothing got embedded (relay #198 B-14,
    # #378: nearly every load on bespin was a write). The model now loads only
    # below, when a chunk is actually missing.
    model_id = embedding.model_key()
    hashed = [(c, _hash(model_id, c.body)) for c in chunks]

    new_hashes = {h for _, h in hashed}
    if new_hashes:
        placeholders = ",".join("?" for _ in new_hashes)
        async with db.execute(
            f"SELECT content_hash FROM embeddings_cache WHERE content_hash IN ({placeholders})",
            list(new_hashes),
        ) as cur:
            cached = {row[0] for row in await cur.fetchall()}
    else:
        cached = set()

    missing = [(c, h) for c, h in hashed if h not in cached]
    if missing:
        embedded = await asyncio.to_thread(_embed_documents, [c.embed_text for c, _ in missing])
        for (_, h), vec in zip(missing, embedded, strict=True):
            blob = sqlite_vec.serialize_float32(_normalize(vec))
            await db.execute(
                "INSERT OR IGNORE INTO embeddings_cache(content_hash, model_id, embedding) VALUES (?, ?, ?)",
                (h, model_id, blob),
            )

    # Drop this post's chunk rows that no longer correspond to any current chunk.
    async with db.execute("SELECT id, content_hash FROM chunks WHERE post_id = ?", (post_id,)) as cur:
        old_rows = await cur.fetchall()
    for row in old_rows:
        if row["content_hash"] not in new_hashes:
            await db.execute("DELETE FROM vec_chunks WHERE rowid = ?", (row["id"],))
            await db.execute("DELETE FROM chunks WHERE id = ?", (row["id"],))

    for idx, (c, h) in enumerate(hashed):
        async with db.execute(
            """
            INSERT INTO chunks (post_id, chunk_index, heading_path, content_hash)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(post_id, chunk_index) DO UPDATE SET
                heading_path=excluded.heading_path, content_hash=excluded.content_hash
            RETURNING id
            """,
            (post_id, idx, c.heading_path, h),
        ) as cur:
            chunk_id = (await cur.fetchone())[0]

        async with db.execute("SELECT embedding FROM embeddings_cache WHERE content_hash = ?", (h,)) as cur:
            cached_vector = (await cur.fetchone())[0]
        await db.execute("DELETE FROM vec_chunks WHERE rowid = ?", (chunk_id,))
        await db.execute("INSERT INTO vec_chunks(rowid, embedding) VALUES (?, ?)", (chunk_id, cached_vector))


async def delete_post_chunks(db: aiosqlite.Connection, post_id: int) -> None:
    """Remove a post's chunk rows. ``embeddings_cache`` rows are left alone —
    another post's chunk may share the same hash, and derived data is never
    eagerly pruned (relay #253: deleting every vector must be a recoverable
    no-op, not the other way around)."""
    from . import database

    if not database.VEC_ENABLED:
        return
    async with db.execute("SELECT id FROM chunks WHERE post_id = ?", (post_id,)) as cur:
        rows = await cur.fetchall()
    for row in rows:
        await db.execute("DELETE FROM vec_chunks WHERE rowid = ?", (row[0],))
    await db.execute("DELETE FROM chunks WHERE post_id = ?", (post_id,))


async def prune_orphan_chunks(db: aiosqlite.Connection) -> int:
    """Drop chunk/vector rows whose post no longer exists in the index. Run after
    ``vault.rebuild_index``, which wipes ``posts`` but keeps ``chunks`` as the
    cache the backfill resumes from — a post deleted while relay was down would
    otherwise leave ghosts (negative ``posts_missing``, ranked results pointing
    at ids no longer in ``posts``). Returns the number of chunk rows removed."""
    from . import database

    if not database.VEC_ENABLED:
        return 0
    async with db.execute("SELECT id FROM chunks WHERE post_id NOT IN (SELECT id FROM posts)") as cur:
        orphans = [row[0] for row in await cur.fetchall()]
    for chunk_id in orphans:
        await db.execute("DELETE FROM vec_chunks WHERE rowid = ?", (chunk_id,))
        await db.execute("DELETE FROM chunks WHERE id = ?", (chunk_id,))
    return len(orphans)


async def coverage(db: aiosqlite.Connection) -> tuple[int, int, int]:
    """``(posts_with_chunks, chunks_total, cache_entries)`` — the counts behind
    ``/status``'s embeddings section. ``posts_with_chunks`` is distinct
    ``post_id`` in ``chunks``, not a re-chunk-and-compare: the write path keeps
    a post's chunk rows in sync with its current content on every save (see
    ``sync_post_chunks``), so "has a chunk row" already means "embedded as of
    its last write" without redoing the chunking work here. ``cache_entries``
    can exceed ``chunks_total`` — old rows from a prior model or a deleted
    post's chunks are never eagerly pruned (see ``delete_post_chunks``)."""
    from . import database

    if not database.VEC_ENABLED:
        return (0, 0, 0)
    async with db.execute("SELECT COUNT(DISTINCT post_id) FROM chunks") as cur:
        posts_with_chunks = (await cur.fetchone())[0]
    async with db.execute("SELECT COUNT(*) FROM chunks") as cur:
        chunks_total = (await cur.fetchone())[0]
    async with db.execute("SELECT COUNT(*) FROM embeddings_cache") as cur:
        cache_entries = (await cur.fetchone())[0]
    return (posts_with_chunks, chunks_total, cache_entries)


async def unembedded_post_ids(db: aiosqlite.Connection, *, limit: int = 50) -> list[int]:
    """Up to ``limit`` ids behind ``/status``'s ``posts_missing`` count — the
    concrete list a caller needs to go investigate, not just a number (relay
    #253 usage report: "posts_missing: 1 ... there is no tool or field
    returning the offending post ID(s)").

    The only way a post ends up here while every write path (and the startup/
    triggered backfill) runs cleanly is ``chunking.chunk_post`` returning zero
    chunks for it — e.g. a body that's entirely a fenced code block, stripped
    before chunking ever sees it (``chunking._strip_code_fences``) — not a
    race and not a partial failure: ``sync_post_chunks`` is awaited inline on
    every write, and ``backfill_embeddings``'s loop has no per-post
    try/except to swallow an error silently. So there's exactly one root
    cause to report, and it doesn't need computing per id here.

    Excludes posts carrying a ``folders.DISPOSABLE_TAGS`` tag (relay #198,
    O-4) — those are never embedded on purpose (see ``_sync_post_chunks``),
    so listing them here would misreport a deliberate exclusion as a
    diagnosable failure. See ``excluded_post_count`` for that count instead.
    Filtered in Python rather than in SQL (tags are a sentinel-comma string,
    not a joinable column) — fine at this vault's scale (hundreds of posts)."""
    from . import database

    if not database.VEC_ENABLED:
        return []
    async with db.execute(
        "SELECT id, tags FROM posts WHERE id NOT IN (SELECT DISTINCT post_id FROM chunks) ORDER BY id"
    ) as cur:
        rows = await cur.fetchall()
    result = []
    for row in rows:
        if folders.is_disposable(tags_from_sentinel(row["tags"])):
            continue
        result.append(row["id"])
        if len(result) >= limit:
            break
    return result


async def excluded_post_count(db: aiosqlite.Connection) -> int:
    """Posts deliberately never embedded because of a ``folders.DISPOSABLE_TAGS``
    tag (relay #198, O-4) — subtracted out of ``/status``'s ``posts_missing``
    so an intentional exclusion doesn't read as an embedding failure."""
    from . import database

    if not database.VEC_ENABLED:
        return 0
    async with db.execute("SELECT tags FROM posts") as cur:
        rows = await cur.fetchall()
    return sum(1 for row in rows if folders.is_disposable(tags_from_sentinel(row["tags"])))


async def current_schema_dim(db: aiosqlite.Connection) -> int:
    """The dimension ``vec_chunks`` was actually built at — the
    ``embedding_state`` row if one exists, else the disabled-state default
    (mirrors ``init_vec``'s own fallback). Used to guard a runtime enable
    (``PATCH /embeddings``, relay #253 v1.3.0) against a model whose
    dimension doesn't match the schema already on disk: that migration only
    runs in ``init_vec`` at startup, so enabling live can't safely rebuild
    the table out from under any in-flight reads."""
    async with db.execute("SELECT dim FROM embedding_state WHERE id = 1") as cur:
        row = await cur.fetchone()
    return row["dim"] if row is not None else EMBEDDING_DIM


async def reset(db: aiosqlite.Connection) -> None:
    """Wipe every embedded chunk, vector, and cache row — a full re-embed
    from scratch, not relying on the content-addressed cache at all. For
    ``POST /embeddings/backfill?force=true`` (relay #253, v1.3.0): a plain
    re-trigger is a fast no-op in steady state precisely because the cache is
    trusted; ``force`` is for when it's specifically the cache that's
    suspected stale or wrong. No-ops if ``VEC_ENABLED`` is false."""
    from . import database

    if not database.VEC_ENABLED:
        return
    await db.executescript("DELETE FROM vec_chunks; DELETE FROM chunks; DELETE FROM embeddings_cache;")
    await db.commit()


def _embed_query(query: str) -> list[float]:
    """Sync helper run off the event loop via asyncio.to_thread (see
    semantic_search) — get_backend()'s lazy model construction belongs in the
    same thread hop as the inference call, not just embed_query itself."""
    return embedding.get_backend().embed_query(query)


async def semantic_search(
    db: aiosqlite.Connection,
    query: str,
    *,
    limit: int = 50,
    tag: str | None = None,
    folder: str | None = None,
    author: str | None = None,
) -> list[tuple[int, float]]:
    """``semantic_search_chunks`` without the chunk ids."""
    results = await semantic_search_chunks(db, query, limit=limit, tag=tag, folder=folder, author=author)
    return [(pid, distance) for pid, distance, _ in results]


async def semantic_search_chunks(
    db: aiosqlite.Connection,
    query: str,
    *,
    limit: int = 50,
    tag: str | None = None,
    folder: str | None = None,
    author: str | None = None,
) -> list[tuple[int, float, int]]:
    """(post_id, best_distance, best_chunk_id) triples, ascending distance (=
    descending similarity); the chunk id is what a search result quotes as its
    ``match`` (``matched_chunks``). Chunk→post aggregation uses **max similarity / min distance**,
    not mean — a post is relevant if *any* section is (relay #253).

    ``tag``/``folder`` (relay #253 usage report, Issue 4) restrict the result
    to matching posts. ``vec_chunks`` has no partition/metadata columns, so
    sqlite-vec can't push a WHERE down into the KNN index itself — the filter
    is applied as an ordinary SQL join instead, *after* the k-nearest chunks
    are pulled. That only stays correct if k is large enough that filtering
    can't starve it: a small k tuned for the unfiltered case could return k
    nearest chunks that all happen to belong to excluded posts, silently
    under-filling or emptying a filtered page. So when a filter is present, k
    widens to the full chunk count instead of the usual `limit`-derived
    multiple — full-corpus KNN is fine at this vault's scale (proof of
    concept, hundreds of chunks) but is a real cost that would need
    revisiting before this filters a much larger vault."""
    from . import database

    if not (database.VEC_ENABLED and settings.embedding_enabled):
        return []

    # get_backend() + embed_query() are both synchronous CPU work (ONNX
    # inference, plus a model load/download on the very first call ever) —
    # relay is single-worker, so running them inline would stall every other
    # in-flight request (other API/MCP calls, SSE delivery) for the duration.
    # to_thread hands the whole chain to a worker thread instead.
    query_embedding = await asyncio.to_thread(_embed_query, query)
    query_vec = sqlite_vec.serialize_float32(_normalize(query_embedding))
    return await _nearest_chunks(db, query_vec, limit=limit, tag=tag, folder=folder, author=author)


async def _nearest_chunks(
    db: aiosqlite.Connection,
    query_vec: bytes,
    *,
    limit: int,
    tag: str | None = None,
    folder: str | None = None,
    author: str | None = None,
) -> list[tuple[int, float, int]]:
    """``semantic_search_chunks``'s ranking for an already-serialized unit
    query vector — the part that needs no model."""
    from . import database

    # Request more chunks than `limit` posts: several top chunks can share a
    # post, so a 1:1 chunk:post k would under-fill the post-level ranking.
    chunk_k = max(limit * 4, 100)

    joins = ""
    conditions = ["v.embedding MATCH ?", "k = ?"]
    params: list = [query_vec, chunk_k]
    if tag or folder or author:
        async with db.execute("SELECT COUNT(*) FROM chunks") as cur:
            total_chunks = (await cur.fetchone())[0]
        params[1] = chunk_k = max(total_chunks, chunk_k)
        joins = "JOIN posts p ON p.id = c.post_id"
        f_conds, f_params = database.tag_folder_filters(tag, folder, alias="p", author=author)
        conditions += f_conds
        params += f_params

    async with db.execute(
        f"""
        SELECT c.post_id, v.distance, c.id FROM vec_chunks v
        JOIN chunks c ON c.id = v.rowid
        {joins}
        WHERE {" AND ".join(conditions)}
        ORDER BY v.distance
        """,
        params,
    ) as cur:
        rows = await cur.fetchall()

    best: dict[int, tuple[float, int]] = {}
    for post_id, distance, chunk_id in rows:
        if post_id not in best or distance < best[post_id][0]:
            best[post_id] = (distance, chunk_id)
    ranked = sorted(best.items(), key=lambda kv: kv[1][0])[:limit]
    return [(pid, distance, chunk_id) for pid, (distance, chunk_id) in ranked]


async def matched_chunks(db: aiosqlite.Connection, chunk_ids: dict[int, int], rows) -> dict[int, tuple[str, str]]:
    """``post_id → (heading_path, chunk body)`` for each post's best chunk
    (``chunk_ids``: post_id → chunk id from ``semantic_search_chunks``; ``rows``:
    the posts' index rows). The index stores only a chunk's hash, not its text,
    so the post is re-chunked and the chunk found by hash — a post edited since
    its chunks were synced has no chunk with that hash and simply gets none."""
    if not chunk_ids:
        return {}
    placeholders = ",".join("?" for _ in chunk_ids)
    async with db.execute(
        f"SELECT id, post_id, content_hash FROM chunks WHERE id IN ({placeholders})", list(chunk_ids.values())
    ) as cur:
        wanted = {r["post_id"]: r["content_hash"] for r in await cur.fetchall()}
    model_id = embedding.model_key()
    out: dict[int, tuple[str, str]] = {}
    for row in rows:
        content_hash = wanted.get(row["id"])
        if content_hash is None:
            continue
        for chunk in chunking.chunk_post(row["title"], row["content"]):
            if _hash(model_id, chunk.body) == content_hash:
                out[row["id"]] = (chunk.heading_path, chunk.body)
                break
    return out


def similarity_score(distance: float) -> float:
    """L2 distance between unit vectors -> cosine similarity
    (‖a-b‖² = 2 − 2·cos(a,b), see ``_normalize``): 1.0 identical, 0 orthogonal,
    negative dissimilar. Friendlier for a caller than raw distance — used
    wherever a similarity is surfaced outside this module (relay #198, N-7)."""
    return round(1 - (distance**2) / 2, 4)


# Advisory duplicate-guard / related-posts threshold (relay #198, N-7).
# Provisional: unlike _CONFIDENT_DISTANCE below, this has no golden-set sweep
# behind it yet — there is no labeled "these posts are duplicates" dataset to
# tune against. Picked conservatively tight (well inside the "confident match"
# threshold) because the cost of a false positive here is a human glancing at
# an unrelated suggestion, not a wrong search result — revisit once real usage
# shows whether it's too tight or too loose.
_SIMILAR_DISTANCE_THRESHOLD = 0.9
_SIMILAR_LIMIT = 5


async def find_similar_posts(
    db: aiosqlite.Connection,
    *,
    exclude_post_id: int,
    title: str,
    content: str,
    limit: int = _SIMILAR_LIMIT,
    threshold: float = _SIMILAR_DISTANCE_THRESHOLD,
) -> list[tuple[int, float]]:
    """``(post_id, distance)`` pairs close enough to ``title``/``content`` to be
    worth a human glance, ascending distance — the shared lookup behind
    ``create_post``'s advisory duplicate-guard and ``GET /posts/{id}/related``
    (relay #198, N-7). ``exclude_post_id`` drops the post itself (a caller
    reusing its own title/content, or checking an already-created post's own
    row, would otherwise always rank as its own closest match at distance 0).

    **Never raises** — this must never fail a publish over an unrelated
    embedding hiccup ("a 3am digest must not fail", relay #198 backlog). Empty
    (not an error) when embeddings aren't enabled at all, distinct from a
    query-time backend failure, which is also swallowed to empty here: unlike
    ``_list_posts_ranked``'s ranked search, there is no caller who explicitly
    asked for semantic-only results and needs to know it degraded — this is
    pure advisory enrichment on top of an otherwise-successful write or read.

    When ``exclude_post_id``'s stored chunks match ``title``/``content`` (the
    usual case: the write path syncs them inline), the query is the mean of
    those chunk vectors — no model call, and it covers the whole post, where
    embedding the text as one query read only what fit in the model's input
    window. Otherwise (a draft not yet indexed, a failed sync) it falls back
    to embedding the text."""
    from . import database

    if not (database.VEC_ENABLED and settings.embedding_enabled):
        return []
    try:
        centroid = await _post_centroid(db, exclude_post_id, title, content)
        if centroid is not None:
            results = [(pid, d) for pid, d, _ in await _nearest_chunks(db, centroid, limit=limit + 1)]
        else:
            results = await semantic_search(db, f"{title}\n\n{content}", limit=limit + 1)
    except Exception:
        logger.warning("Similar-posts lookup failed — continuing without it", exc_info=True)
        return []
    return [(pid, d) for pid, d in results if pid != exclude_post_id and d <= threshold][:limit]


async def _post_centroid(db: aiosqlite.Connection, post_id: int, title: str, content: str) -> bytes | None:
    """The normalized mean of ``post_id``'s stored chunk vectors, serialized for
    a KNN query — or ``None`` when its stored chunks aren't exactly the ones
    ``title``/``content`` chunk into (none yet, or a sync that failed after an
    edit), so a caller never ranks against a stale version of the post."""
    model_id = embedding.model_key()
    wanted = [_hash(model_id, c.body) for c in chunking.chunk_post(title, content)]
    if not wanted:
        return None
    async with db.execute(
        """SELECT c.content_hash, e.embedding FROM chunks c
           JOIN embeddings_cache e ON e.content_hash = c.content_hash WHERE c.post_id = ?""",
        (post_id,),
    ) as cur:
        stored = {r[0]: r[1] for r in await cur.fetchall()}
    if set(wanted) != set(stored):
        return None
    total = [0.0] * (len(stored[wanted[0]]) // 4)
    for h in wanted:
        for i, x in enumerate(array.array("f", stored[h])):
            total[i] += x
    return sqlite_vec.serialize_float32(_normalize(total))


# Semantic's top-1 L2 distance (unit-normalized vectors, so 0=identical,
# 2=opposite) is a per-query confidence signal — and unlike a raw bm25 score,
# it's actually comparable *across* queries, since it doesn't depend on corpus
# term statistics. Threshold 1.1 confirmed by a golden-set sweep (relay #253
# phase 4) as the plateau peak of a 0.90-1.40 grid — 1.10/1.15 tie for best,
# recall@5 drops on either side. _WEIGHT_WHEN_CONFIDENT was swept 2.0-100.0 at
# that threshold: recall@5 plateaus at 0.687 from 5.0 up, MRR keeps climbing
# to 0.714 by 25.0 then flattens — but weights that high turn the "confident"
# branch into a near-total override of keyword rather than a blend, which
# risks fitting the shape of this one 21-query golden set. 8.0 is the
# conservative pick: it already clears semantic-only's own recall (0.687 vs
# 0.659) and matches its MRR (0.667), while still meaningfully blending
# keyword's ranking rather than discarding it.
_CONFIDENT_DISTANCE = 1.1
_WEIGHT_WHEN_CONFIDENT = 8.0
_WEIGHT_WHEN_UNSURE = 0.5


def semantic_confidence_weight(results: list[tuple[int, float]]) -> float:
    """How much to weight semantic's list in RRF fusion — based on semantic's
    *own* top-1 distance for this query, not a fixed global ratio.

    A fixed global ratio is zero-sum (relay #253 phase 4, measured): weighting
    toward semantic fixes queries where it's strong and breaks queries where
    keyword is strong instead — e.g. a literal multi-document cluster query
    keyword nailed perfectly (recall@5=1.00) dropped to 0.20 under a 2:1
    semantic weight, because semantic was confidently *wrong* about it.
    Gating on semantic's own confidence lets it dominate only when it has a
    real signal, and defer to keyword otherwise."""
    if not results:
        return _WEIGHT_WHEN_UNSURE
    _, top_distance = results[0]
    return _WEIGHT_WHEN_CONFIDENT if top_distance < _CONFIDENT_DISTANCE else _WEIGHT_WHEN_UNSURE


def reciprocal_rank_fusion(
    list_a: list[int], list_b: list[int], *, k: int = 60, weight_a: float = 1.0, weight_b: float = 1.0
) -> list[int]:
    """RRF over two ranked id lists — not score normalisation, since BM25 and
    cosine distance aren't on comparable scales (relay #253). Pure function.

    Equal weights are the naive form and have a real failure mode, measured in
    relay #253's phase 4 eval: RRF sums reciprocal ranks blind to *how good*
    each list is for a given query, so a post that's mediocre-but-present in
    both lists can out-accumulate one that's perfect in one list and absent
    from the other. ``weight_a``/``weight_b`` let a caller lean the fusion
    toward whichever list measured more reliable overall."""
    scores: dict[int, float] = {}
    for rank, post_id in enumerate(list_a, start=1):
        scores[post_id] = scores.get(post_id, 0.0) + weight_a / (k + rank)
    for rank, post_id in enumerate(list_b, start=1):
        scores[post_id] = scores.get(post_id, 0.0) + weight_b / (k + rank)
    return [post_id for post_id, _ in sorted(scores.items(), key=lambda kv: kv[1], reverse=True)]
