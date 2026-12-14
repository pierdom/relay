"""Posts: create/list/search/get/update/delete, wikilink index and backlinks."""
from __future__ import annotations

import re
import time
from pathlib import Path

import aiosqlite

from .. import (
    changes,
    database,
    embedding,
    events,
    folders,
    frontmatter,
    history,
    links,
    metrics,
    sections,
    vault,
    vectors,
)
from ..config import settings
from ..errors import (
    ConcurrentModification,
    EditNoChange,
    EditTextNotFound,
    EditTextNotUnique,
    InvalidSearchMode,
    PostNotFound,
    ProtectedPost,
    SemanticSearchUnavailable,
)
from ..identity import Actor
from ..models import (
    SNIPPET_CLOSE,
    SNIPPET_OPEN,
    BacklinksResponse,
    LinkIndexResponse,
    LinkTarget,
    Match,
    OutlineEntry,
    PostCreate,
    PostCreateResponse,
    PostListResponse,
    PostResponse,
    PostSummary,
    PostSummaryListResponse,
    PostUpdate,
    RelatedPostsResponse,
    SearchTiming,
    SimilarPost,
    decode_properties,
    etag_for_row,
    match_from_chunk,
    match_from_snippet,
    tags_from_sentinel,
)
from ._common import (
    MAX_PAGE_LIMIT,
    _clamp,
    _fetch,
    _require_write_scope,
    logger,
)
from .attachments import drop_orphaned_embeds, referenced_attachment_names

# ── Posts ─────────────────────────────────────────────────────────────────────


async def _similar_posts(
    db: aiosqlite.Connection, *, exclude_post_id: int, title: str, content: str
) -> list[SimilarPost]:
    """Shared by ``create_post``'s advisory duplicate-guard and
    ``get_related`` (relay #198, N-7): resolve ``vectors.find_similar_posts``'
    ``(id, distance)`` pairs into ``SimilarPost``s, dropping any id that
    vanished between the search and this lookup (theoretically possible, not
    worth failing over) rather than raising."""
    similar = await vectors.find_similar_posts(db, exclude_post_id=exclude_post_id, title=title, content=content)
    if not similar:
        return []
    ids = [pid for pid, _ in similar]
    placeholders = ",".join("?" for _ in ids)
    async with db.execute(f"SELECT id, title FROM posts WHERE id IN ({placeholders})", ids) as cur:
        title_by_id = {r["id"]: r["title"] for r in await cur.fetchall()}
    return [
        SimilarPost(id=pid, title=title_by_id[pid], score=vectors.similarity_score(distance))
        for pid, distance in similar
        if pid in title_by_id
    ]


async def create_post(
    db: aiosqlite.Connection, body: PostCreate, *, actor: Actor | None = None
) -> PostCreateResponse:
    """``actor`` (relay #198, B-7) is the identity behind this write, if any —
    who to attribute the commit's real git ``--author`` to and what to stamp
    into the new post's ``updated_by``. ``None`` (a caller that doesn't thread
    identity, e.g. tests exercising the service layer directly) behaves
    exactly as before this feature: an unattributed commit, no ``updated_by``.
    """
    _require_write_scope(actor, body.tags)
    now = vault.utcnow_iso()
    # Allocate the id and claim it in one atomic step. `allocate_id` is
    # `SELECT MAX(id)+1`, so two writers that read it before either inserts would
    # pick the same id — and the old create path used `index_upsert`, whose
    # `ON CONFLICT(id) DO UPDATE` would then *silently clobber* the first post.
    # Fix: run allocate + INSERT under `BEGIN IMMEDIATE` (the MAX read takes the
    # write lock, so a concurrent writer blocks until we commit and then reads the
    # new MAX), use a plain INSERT (a surviving collision raises instead of
    # overwriting), and retry once. `write_lock` still serialises coroutines in
    # this process; the immediate txn extends the guarantee across connections.
    async with vault.write_lock:
        for attempt in range(2):
            path: Path | None = None
            await db.execute("BEGIN IMMEDIATE")
            try:
                post_id = await vault.allocate_id(db)
                path = vault.write_file(
                    id=post_id,
                    title=body.title,
                    content=body.content,
                    tags=body.tags,
                    source=body.source,
                    created_at=now,
                    updated_at=None,
                    expires_at=body.expires_at,
                    updated_by=actor.name if actor else None,
                )
                await vault.index_insert(
                    db, id=post_id, title=path.stem, path=path, content=body.content,
                    tags=body.tags, source=body.source, created_at=now,
                    updated_at=None, expires_at=body.expires_at,
                    updated_by=actor.name if actor else None,
                )
                await db.commit()
                break
            except aiosqlite.IntegrityError:
                await db.rollback()
                if path is not None:  # drop the orphaned file this attempt wrote
                    vault.delete_file(path)
                if attempt == 1:
                    raise
            except BaseException:
                await db.rollback()
                if path is not None:
                    vault.delete_file(path)
                raise
        post = PostResponse.from_row(await _fetch(db, post_id))
        # Committing while still holding `write_lock` (K-2): `history.commit`
        # stages the *whole* work-tree, so calling it after releasing the lock
        # left a gap where a concurrent writer's own already-written, not-yet-
        # committed file could get swept into *this* commit — and then
        # `changes._ingest` attributes this commit's message/action to every
        # post it touched, including the other writer's.
        await history.commit(f"post {post_id} create: {post.title}", author=actor.git_author if actor else None)
    seq = (await changes.record_latest(db, post_ids=(post_id,))).get(post_id)
    await events.publish(post.model_dump(), seq=seq)
    # Advisory duplicate-guard (relay #198, N-7): computed after the write and
    # its SSE publish, not inside write_lock — this is a read-only enrichment
    # that must never slow down or fail the create it rides along with (see
    # vectors.find_similar_posts's own never-raises guarantee). Skipped for
    # digest-type posts: they are never embedded (O-4), and the lookup alone
    # loaded the ~570MB model for every scheduled digest and briefing (B-14).
    similar = (
        []
        if folders.is_disposable(post.tags)
        else await _similar_posts(db, exclude_post_id=post.id, title=post.title, content=post.content)
    )
    return PostCreateResponse(**post.model_dump(), similar=similar)


# bm25 column weights (title, content, source, tags) — title/tags outrank body
# so the canonical post for a term surfaces above passing mentions of it.
_BM25_WEIGHTS = "10.0, 1.0, 2.0, 5.0"
_FTS_TOKEN_RE = re.compile(r"[^\w]+", re.UNICODE)
_MAX_FTS_TERMS = 64


# Sort keys → SQL column. "updated" falls back to created_at for never-edited
# posts (updated_at is NULL), so it reads as a true "last modified" order.
_SORT_COLUMNS = {
    "created": "posts.created_at",
    "updated": "COALESCE(posts.updated_at, posts.created_at)",
}


def _order_clause(sort: str, order: str) -> str:
    col = _SORT_COLUMNS.get(sort, _SORT_COLUMNS["updated"])
    direction = "ASC" if order == "asc" else "DESC"
    return f"{col} {direction}, posts.id {direction}"


# A bare `123` or `#123` search means "find this post by id", not free text —
# the id column was never indexed by FTS. Same `#NNN` convention and 1-5 digit
# bound `links.IDREF_RE` resolves in-content, so a query and a #-mention agree
# on what counts as an id.
_ID_QUERY_RE = re.compile(r"^#?(\d{1,5})$")


def _id_query(search: str) -> int | None:
    m = _ID_QUERY_RE.match(search.strip())
    return int(m.group(1)) if m else None


def _fts_query(search: str) -> str | None:
    """Turn free text into a safe FTS5 MATCH string, or ``None`` if it has no
    searchable tokens. Every token is stripped to word characters (neutralising
    ``"`` ``*`` ``:`` ``-`` ``(`` and other FTS operators that would raise a
    syntax error), quoted as a literal, and prefix-matched, OR-joined so any
    term can hit — bm25 (see ``_BM25_WEIGHTS``) still ranks a post matching
    every term above one matching only some.

    Was implicit AND (every term required) until an eval harness showed that
    fails almost all natural-language recall queries ("what did we decide
    about the notes backend"): AND requires literal co-occurrence of every
    word including stopwords, which is rarely true even in the right post —
    and short tokens (single-letter Italian "e", "il", "la"…), prefix-matched,
    are so permissive that AND still "succeeds" against irrelevant giant posts
    that merely contain those letters somewhere, silently returning garbage
    instead of nothing. OR-with-ranking degrades gracefully instead.

    Capped at ``_MAX_FTS_TERMS``: neither transport bounds ``search``, and a
    pasted document became one MATCH of thousands of OR'd prefix terms."""
    terms: list[str] = []
    for tok in _FTS_TOKEN_RE.split(search):
        if tok and any(c.isalnum() for c in tok):
            terms.append(f'"{tok}"*')
            if len(terms) == _MAX_FTS_TERMS:
                break
    return " OR ".join(terms) if terms else None


async def _keyword_ranked_ids(
    db: aiosqlite.Connection,
    search: str,
    *,
    limit: int,
    tag: str | None = None,
    folder: str | None = None,
    author: str | None = None,
) -> list[int]:
    """Top-``limit`` post ids by keyword relevance — feeds the RRF input list
    for ``mode="hybrid"``. Empty if FTS5 is unavailable or the query has no
    searchable tokens (no LIKE fallback here; the semantic list still carries
    the search on its own in that case).

    ``tag``/``folder`` (relay #253 usage report, Issue 4) / ``author`` (relay
    #198, B-7) use the exact same condition shape as the unranked path below
    (``posts.tags LIKE '%,tag,%'`` / ``posts.path LIKE 'folder/%'`` /
    ``posts.updated_by = ?``) so a filtered hybrid query fuses two lists that
    agree on which posts are even eligible."""
    if not database.FTS_ENABLED:
        return []
    match = _fts_query(search)
    if match is None:
        return []
    conditions = ["posts_fts MATCH ?"]
    params: list[str | int] = [match]
    f_conds, f_params = database.tag_folder_filters(tag, folder, author=author)
    conditions += f_conds
    params += f_params
    params.append(limit)
    async with db.execute(
        f"SELECT posts.id FROM posts JOIN posts_fts ON posts_fts.rowid = posts.id "
        f"WHERE {' AND '.join(conditions)} ORDER BY bm25(posts_fts, {_BM25_WEIGHTS}) LIMIT ?",
        params,
    ) as cur:
        return [row[0] for row in await cur.fetchall()]


# Body tokens of context around a keyword hit in a summary's ``match``.
_SNIPPET_TOKENS = 32


async def _keyword_matches(db: aiosqlite.Connection, search: str, ids: list[int]) -> dict[int, Match]:
    """``post_id → match`` for the posts in ``ids`` whose body hits ``search``:
    one FTS5 ``snippet()`` query over just the page, so it costs the same
    whichever ranker ordered the page."""
    match = _fts_query(search) if database.FTS_ENABLED else None
    if not ids or match is None:
        return {}
    placeholders = ",".join("?" for _ in ids)
    async with db.execute(
        f"SELECT rowid, snippet(posts_fts, 1, ?, ?, '…', ?) FROM posts_fts "
        f"WHERE posts_fts MATCH ? AND rowid IN ({placeholders})",
        [SNIPPET_OPEN, SNIPPET_CLOSE, _SNIPPET_TOKENS, match, *ids],
    ) as cur:
        snippets = {row[0]: match_from_snippet(row[1]) for row in await cur.fetchall()}
    return {pid: m for pid, m in snippets.items() if m}


# Both rankers' candidate pool must cover offset+limit or pagination silently
# dead-ends past whatever the pool happened to hold — but sqlite-vec's KNN
# cost scales with k, so the pool can't just track an unbounded caller-
# supplied offset either (REST caps limit at 100 but not offset; MCP callers
# aren't validated at all). This caps how deep semantic/hybrid pagination can
# reach — a page past it comes back empty, same as any pagination end state.
_RANKED_POOL_CAP = 200


async def _list_posts_ranked(
    db: aiosqlite.Connection,
    *,
    search: str,
    mode: str,
    limit: int,
    offset: int,
    summary: bool,
    tag: str | None = None,
    folder: str | None = None,
    author: str | None = None,
) -> PostListResponse | PostSummaryListResponse:
    """``mode="semantic"``/``"hybrid"`` path (relay #253 phases 2-5). Ranks by
    vector similarity, RRF-fused with keyword for hybrid. ``tag``/``folder``
    (relay #253 usage report, Issue 4) / ``author`` (relay #198, B-7) are
    pushed into both rankers —
    ``vectors.semantic_search`` and ``_keyword_ranked_ids`` — rather than
    applied to the fused list afterward, so a filtered page doesn't need a
    wider pool to make up for candidates dropped post-fusion.

    Raises ``SemanticSearchUnavailable`` if sqlite-vec isn't loaded or
    embeddings are off — callers must not silently fall back to keyword-only,
    since that would look identical to "no matches" for this query.

    ``total`` in the response is the size of the fused candidate pool
    actually considered (bounded by ``_RANKED_POOL_CAP``), not an exact
    corpus-wide match count like the keyword path's ``SELECT COUNT(*)`` —
    "matches" isn't binary for a similarity ranking the way it is for FTS.

    A bare-id search (``_id_query``) never reaches this function — ``list_posts``
    answers it directly with ``_id_lookup`` before branching on mode, so a
    query that's just an id never pays for a ranking (or FTS) pass whose
    result would be discarded anyway."""
    if not (database.VEC_ENABLED and settings.embedding_enabled):
        raise SemanticSearchUnavailable
    metrics.search_queries.inc()
    pool_size = min(max(offset + limit, 50), _RANKED_POOL_CAP)

    # Cold-start observability (relay #253 usage report, Issue 5): sampled
    # *before* the call, since embedding.get_backend() (inside
    # vectors.semantic_search's to_thread hop) is what would load the model —
    # after the call it's unconditionally loaded, so "was it cold" only has a
    # signal if read first.
    cold_start = not embedding.is_loaded()
    t0 = time.monotonic()
    degraded = False
    try:
        chunk_results = await vectors.semantic_search_chunks(
            db, search, limit=pool_size, tag=tag, folder=folder, author=author
        )
    except Exception:
        # The feature is on but the backend failed *now* (model download blocked,
        # OOM, corrupt cache). Answer the query keyword-ranked and say so, rather
        # than 500 — "configured off" stays a loud 503 above (AUDIT.md, Q3).
        logger.warning("Semantic search failed at query time — answering keyword-only", exc_info=True)
        chunk_results = []
        degraded = True
    embedding_ms = round((time.monotonic() - t0) * 1000, 1)
    search_timing = SearchTiming(cold_start=cold_start, embedding_ms=embedding_ms, degraded=degraded)

    semantic_results = [(pid, distance) for pid, distance, _ in chunk_results]
    semantic_ranked = [pid for pid, _ in semantic_results]
    if degraded:
        ordered_ids = await _keyword_ranked_ids(db, search, limit=pool_size, tag=tag, folder=folder, author=author)
    elif mode == "semantic":
        ordered_ids = semantic_ranked
    else:
        keyword_ranked = await _keyword_ranked_ids(db, search, limit=pool_size, tag=tag, folder=folder, author=author)
        # Per-query adaptive weight, not a fixed ratio — a fixed global ratio
        # measured zero-sum (relay #253 phase 4): it fixes queries where
        # semantic is strong and breaks queries where keyword is strong
        # instead. Weight semantic by its own top-1 confidence for *this*
        # query so it dominates only when it actually has a signal.
        weight_b = vectors.semantic_confidence_weight(semantic_results)
        ordered_ids = vectors.reciprocal_rank_fusion(
            keyword_ranked, semantic_ranked, weight_a=1.0, weight_b=weight_b
        )

    page_ids = ordered_ids[offset : offset + limit]
    rows_by_id: dict[int, aiosqlite.Row] = {}
    if page_ids:
        placeholders = ",".join("?" for _ in page_ids)
        async with db.execute(f"SELECT * FROM posts WHERE id IN ({placeholders})", page_ids) as cur:
            rows_by_id = {row["id"]: row for row in await cur.fetchall()}
    rows = [rows_by_id[pid] for pid in page_ids if pid in rows_by_id]

    # A hybrid hit quotes its keyword passage when the body has one — the
    # literal terms are the easier thing to judge — else its closest section.
    # Full posts carry it too: the browser shows it in place of the card's opening.
    keyword = await _keyword_matches(db, search, page_ids) if mode == "hybrid" or degraded else {}
    best_chunk = {pid: cid for pid, _, cid in chunk_results if pid in rows_by_id and pid not in keyword}
    chunk_text = await vectors.matched_chunks(db, best_chunk, rows)
    matches = {
        pid: keyword.get(pid) or (match_from_chunk(*chunk_text[pid]) if pid in chunk_text else None)
        for pid in page_ids
    }
    if summary:
        return PostSummaryListResponse(
            items=[PostSummary.from_row(r, matches.get(r["id"])) for r in rows],
            total=len(ordered_ids), limit=limit, offset=offset, pinned=None,
            search_timing=search_timing,
        )
    return PostListResponse(
        items=[PostResponse.from_row(r, matches.get(r["id"])) for r in rows],
        total=len(ordered_ids), limit=limit, offset=offset, pinned=None,
        search_timing=search_timing,
    )


async def _id_lookup(
    db: aiosqlite.Connection, post_id: int, *, limit: int, offset: int, summary: bool
) -> PostListResponse | PostSummaryListResponse:
    """A bare-id search (``_id_query``) means "find this post", full stop — not
    "also rank the digits as text". Answered directly, mode-independent: no
    FTS query, no ``vectors.semantic_search`` call, so it can't pay for (or
    trigger a cold reload of) a ranking pass whose result would be discarded
    the moment it came back, and it works the same whether or not this relay
    even has embeddings enabled — a plain lookup by id has nothing to do with
    ``mode``. ``tag``/``folder`` are deliberately not applied either: the
    point is finding a specific post regardless of where it's filed. ``items``
    is always empty and ``total`` always 0 — there is no paginated result
    here, only the single ``pinned`` post (and only on the first page,
    matching the master-doc pin's own convention) — so the UI's "load more"
    never appears for one. Still counts toward ``metrics.search_queries``: it
    is a search-box interaction, even though it resolves via a row fetch
    rather than FTS or a ranking pass."""
    metrics.search_queries.inc()
    pin_row = await _fetch(db, post_id) if offset == 0 else None
    if summary:
        return PostSummaryListResponse(
            items=[], total=0, limit=limit, offset=offset,
            pinned=PostSummary.from_row(pin_row) if pin_row is not None else None,
        )
    return PostListResponse(
        items=[], total=0, limit=limit, offset=offset,
        pinned=PostResponse.from_row(pin_row) if pin_row is not None else None,
    )


async def list_posts(
    db: aiosqlite.Connection,
    *,
    tag: str | None = None,
    folder: str | None = None,
    limit: int = 20,
    offset: int = 0,
    search: str | None = None,
    summary: bool = False,
    sort: str = "updated",
    order: str = "desc",
    mode: str = "keyword",
    author: str | None = None,
) -> PostListResponse | PostSummaryListResponse:
    if mode not in ("keyword", "semantic", "hybrid"):
        raise InvalidSearchMode
    # ``?tag=`` / ``?search=`` (empty) mean "no filter", not "filter on nothing";
    # without this the empty string skipped the master-doc pin while filtering
    # on nothing (AUDIT.md B-14).
    tag, folder, search, author = tag or None, folder or None, search or None, author or None
    limit = _clamp(limit, low=1, high=MAX_PAGE_LIMIT)
    offset = max(0, int(offset))
    id_query = _id_query(search) if search else None
    if id_query is not None:
        return await _id_lookup(db, id_query, limit=limit, offset=offset, summary=summary)
    if search and mode in ("semantic", "hybrid"):
        return await _list_posts_ranked(
            db, search=search, mode=mode, limit=limit, offset=offset, summary=summary,
            tag=tag, folder=folder, author=author,
        )

    conditions: list[str] = []
    params: list[str | int] = []
    joins = ""
    # Default: last-modified first; an FTS search reorders by relevance instead.
    order_by = _order_clause(sort, order)

    if search:
        metrics.search_queries.inc()
        match = _fts_query(search) if database.FTS_ENABLED else None
        if database.FTS_ENABLED and match is not None:
            joins = "JOIN posts_fts ON posts_fts.rowid = posts.id"
            conditions.append("posts_fts MATCH ?")
            params.append(match)
            order_by = f"bm25(posts_fts, {_BM25_WEIGHTS}), {_order_clause(sort, order)}"
        elif database.FTS_ENABLED:
            # Query had only punctuation/operators → no searchable tokens.
            conditions.append("0")
        else:  # FTS5 unavailable — substring fallback
            # K-7: same bug class as the already-fixed S-16 (`folder=%` matching
            # every post) — `search="%"` matched every post here too, since this
            # was the one LIKE filter in the codebase not routed through
            # `database.escape_like`.
            q = f"%{database.escape_like(search)}%"
            conditions.append(
                "(posts.title LIKE ? ESCAPE '\\' OR posts.content LIKE ? ESCAPE '\\'"
                " OR posts.source LIKE ? ESCAPE '\\')"
            )
            params.extend([q, q, q])

    f_conds, f_params = database.tag_folder_filters(tag, folder, author=author)
    conditions += f_conds
    params += f_params

    # On the unfiltered home feed, pin the master document (id=0) on top and keep
    # it out of the dated stream so pagination stays consistent across pages.
    pin_master = tag is None and search is None and folder is None and author is None
    if pin_master:
        conditions.append("posts.id != 0")

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""

    async with db.execute(f"SELECT COUNT(*) FROM posts {joins} {where}", params) as cur:
        count_row = await cur.fetchone()

    async with db.execute(
        f"SELECT posts.* FROM posts {joins} {where} ORDER BY {order_by} LIMIT ? OFFSET ?",
        params + [limit, offset],
    ) as cur:
        rows = await cur.fetchall()

    master = None
    if pin_master and offset == 0:
        master = await _fetch(db, 0)

    matches = await _keyword_matches(db, search, [r["id"] for r in rows]) if search else {}
    if summary:
        return PostSummaryListResponse(
            items=[PostSummary.from_row(r, matches.get(r["id"])) for r in rows],
            total=count_row[0],
            limit=limit,
            offset=offset,
            pinned=PostSummary.from_row(master) if master is not None else None,
        )

    return PostListResponse(
        items=[PostResponse.from_row(r, matches.get(r["id"])) for r in rows],
        total=count_row[0],
        limit=limit,
        offset=offset,
        pinned=PostResponse.from_row(master) if master is not None else None,
    )


async def get_post(
    db: aiosqlite.Connection, post_id: int, *, section: str | None = None, outline: bool = False
) -> PostResponse | None:
    """``section`` narrows ``content`` to the section that heading (or heading
    path) names; ``outline`` adds every heading with its size and, without a
    section, narrows ``content`` to the text before the first heading. See
    ``relay.sections``."""
    row = await _fetch(db, post_id)
    if row is None:
        return None
    post = PostResponse.from_row(row)
    if not section and not outline:
        return post
    parsed = sections.parse(row["title"], row["content"])
    update: dict = {}
    if outline:
        update["outline"] = [OutlineEntry(path=s.path, level=s.level, chars=s.end - s.start) for s in parsed]
        update["content"] = sections.intro(row["content"], parsed)
    if section:
        found = sections.find(parsed, section)
        update["section"] = found.path
        update["content"] = sections.text(row["content"], found)
    return post.model_copy(update=update)


async def update_post(
    db: aiosqlite.Connection,
    post_id: int,
    body: PostUpdate,
    *,
    commit_message: str | None = None,
    actor: Actor | None = None,
) -> PostResponse:
    """``actor``: see ``create_post``'s docstring — threaded here so
    ``edit_post``/``append_post`` (which call this) get identical behavior."""
    # The fetch-and-derive-defaults step lives *inside* the lock (relay #198,
    # N-1): reading `row` before acquiring `vault.write_lock` leaves a gap in
    # which another writer (another caller, or the watcher reconciling an
    # external Obsidian edit) could land a change that this call would then
    # silently overwrite with stale defaults for whichever fields weren't
    # explicitly provided. Holding the lock across the read closes that gap
    # for every caller, not just ones that pass `if_match`.
    async with vault.write_lock:
        row = await _fetch(db, post_id)
        if row is None:
            raise PostNotFound(f"Post #{post_id} not found")
        # Scope check before ConcurrentModification (relay #198, B-8): a
        # scope-denied caller shouldn't learn the post's current etag as a
        # side effect of being told "conflict" instead of "not allowed".
        # Both the post's existing tags and (if this update touches tags at
        # all) its proposed new tags must pass — ALL-of, closing off both
        # "touch a post outside scope" and "retag an owned post to
        # something outside scope".
        _require_write_scope(actor, tags_from_sentinel(row["tags"]))
        if "tags" in body.model_fields_set:
            _require_write_scope(actor, body.tags or [])
        if body.if_match is not None and body.if_match != etag_for_row(row):
            raise ConcurrentModification(post_id, PostResponse.from_row(row).model_dump())

        fields = body.model_fields_set
        title: str = body.title if "title" in fields and body.title is not None else row["title"]
        # A rename rewrites `[[old title]]` in *other* posts, so each of them must
        # be within the caller's scope too — else a tag-restricted key could write
        # its new title (any text) into the master document or any post it can't
        # edit directly. Checked before anything is written; refusing beats
        # skipping, which would leave those links broken.
        relink_ids: list[int] = []
        if frontmatter.sanitize_title(title) != row["title"]:
            for r in await _inbound_link_rows(db, post_id=post_id, title=row["title"]):
                if r["id"] != post_id:
                    _require_write_scope(actor, tags_from_sentinel(r["tags"]))
                relink_ids.append(r["id"])
        content: str = body.content if "content" in fields and body.content is not None else row["content"]
        tags = body.tags if "tags" in fields else tags_from_sentinel(row["tags"])
        source = body.source if "source" in fields else row["source"]
        expires_at = body.expires_at if "expires_at" in fields else row["expires_at"]
        properties = decode_properties(row["properties"])
        now = vault.utcnow_iso()
        old_path = vault.abspath(row["path"])

        # Auto-file out of Inbox: a note created without a domain tag lands in Inbox;
        # when its first domain tag arrives, move it (and its own attachments) to that
        # folder. Only ever *out of* Inbox — other folders stay human-owned.
        old_folder = folders.folder_of(vault.relpath(old_path))
        move_to = None
        if "tags" in fields and old_folder == folders.INBOX:
            desired = folders.folder_for(post_id, tags or [])
            if desired and desired != folders.INBOX:
                move_to = desired

        # A caller that doesn't thread identity (relay #198, B-7) leaves the
        # post's existing attribution alone rather than clearing it — only a
        # caller that *does* supply an actor overwrites `updated_by`.
        updated_by = actor.name if actor is not None else row["updated_by"]
        new_path = vault.write_file(
            id=post_id, title=title, content=content, tags=tags or [], source=source,
            created_at=row["created_at"], updated_at=now, expires_at=expires_at,
            old_path=old_path, move_to_folder=move_to, properties=properties,
            updated_by=updated_by,
        )
        await vault.index_upsert(
            db, id=post_id, title=new_path.stem, path=new_path, content=content,
            tags=tags or [], source=source, created_at=row["created_at"],
            updated_at=now, expires_at=expires_at, properties=properties,
            updated_by=updated_by,
        )
        relinked: list[int] = []
        if new_path.stem != row["title"] and relink_ids:
            relinked = await _rewrite_inbound_wikilinks(
                db, ids=relink_ids, old_title=row["title"], new_title=new_path.stem
            )
        if move_to:
            await _relocate_note_attachments(db, content, old_folder, move_to, post_id)
        await db.commit()
        post = PostResponse.from_row(await _fetch(db, post_id))
        # K-2: commit while still holding `write_lock` — see create_post's comment.
        await history.commit(
            commit_message or f"post {post_id} update: {post.title}",
            author=actor.git_author if actor else None,
        )
    # Stream the edit so other live clients update in place. `seq` (relay
    # #198, N-4) is this write's changes-log row — every SSE frame carries
    # one now, monotonic by construction, so it can never rewind a
    # reconnecting client's cursor the way a re-sent post id could. Self-write
    # suppression already covers the vault write, so this is the only path
    # that propagates API/MCP edits (incl. Inbox→domain moves).
    seqs = await changes.record_latest(db, post_ids=(post_id, *relinked))
    await events.publish(post.model_dump(), seq=seqs.get(post_id))
    # Posts whose [[links]] the rename rewrote changed too — live clients need them.
    for other_id in relinked:
        other = await get_post(db, other_id)
        if other is not None:
            await events.publish(other.model_dump(), seq=seqs.get(other_id))
    return post


async def edit_post(
    db: aiosqlite.Connection,
    post_id: int,
    old_str: str,
    new_str: str,
    *,
    if_match: str | None = None,
    actor: Actor | None = None,
) -> PostResponse:
    """`str_replace`-style partial edit (relay #198, N-1): ``old_str`` must match
    exactly once in the post's current content, like a code-agent Edit tool —
    ``EditTextNotFound``/``EditTextNotUnique`` otherwise.

    Delegates the actual write to ``update_post``, passing the etag captured at
    *this* read as ``if_match`` regardless of whether the caller supplied one —
    that's what makes this function's own read-modify-write safe: if anything
    changed the post between this read and the write, ``update_post``'s own
    fresh-under-the-lock check catches it and raises ``ConcurrentModification``
    rather than silently applying the replace against stale content. A
    caller-supplied ``if_match`` is an additional fast-fail pre-check against a
    possibly-earlier-observed version.
    """
    if not old_str:
        # str.count("") is len(content)+1, not 0 — PostEdit's min_length=1
        # already rejects this on REST; MCP calls this function directly, so
        # the guard has to live here too or an empty old_str would fall
        # through to a confusing "matches N times" instead of a clear reject.
        raise EditTextNotFound
    if old_str == new_str:
        raise EditNoChange
    row = await _fetch(db, post_id)
    if row is None:
        raise PostNotFound(f"Post #{post_id} not found")
    # Before any content-matching logic (relay #198, B-8): a scope-denied
    # caller must never learn whether old_str exists in the post's content
    # via EditTextNotFound/EditTextNotUnique before being told they're
    # denied — that would be a content oracle. update_post re-checks this
    # same scope below too; harmless, not a second independently-maintained
    # rule since it's the same data/helper.
    _require_write_scope(actor, tags_from_sentinel(row["tags"]))
    row_etag = etag_for_row(row)
    if if_match is not None and if_match != row_etag:
        raise ConcurrentModification(post_id, PostResponse.from_row(row).model_dump())
    occurrences = row["content"].count(old_str)
    if occurrences == 0:
        raise EditTextNotFound
    if occurrences > 1:
        raise EditTextNotUnique(occurrences)
    new_content = row["content"].replace(old_str, new_str, 1)
    return await update_post(
        db, post_id, PostUpdate(content=new_content, if_match=row_etag),
        commit_message=f"post {post_id} edit: {row['title']}", actor=actor,
    )


async def append_post(
    db: aiosqlite.Connection,
    post_id: int,
    content: str,
    *,
    if_match: str | None = None,
    actor: Actor | None = None,
) -> PostResponse:
    """Append to a post's content (relay #198, N-1) instead of resending the
    whole body. See ``edit_post`` for why the read-time etag is always passed
    through to ``update_post`` as ``if_match``."""
    row = await _fetch(db, post_id)
    if row is None:
        raise PostNotFound(f"Post #{post_id} not found")
    # Same reasoning/ordering as edit_post (relay #198, B-8) — check before
    # any of this function's own content-derived work.
    _require_write_scope(actor, tags_from_sentinel(row["tags"]))
    row_etag = etag_for_row(row)
    if if_match is not None and if_match != row_etag:
        raise ConcurrentModification(post_id, PostResponse.from_row(row).model_dump())
    sep = "\n\n" if row["content"].strip() else ""
    new_content = row["content"].rstrip("\n") + sep + content
    return await update_post(
        db, post_id, PostUpdate(content=new_content, if_match=row_etag),
        commit_message=f"post {post_id} append: {row['title']}", actor=actor,
    )


async def _relocate_note_attachments(
    db: aiosqlite.Connection, content: str, from_folder: str, to_folder: str, post_id: int
) -> None:
    """Move the note's own attachments from ``from_folder`` to ``to_folder`` when the
    note is relocated. Only files this note references and no *other* post does are
    moved — shared assets stay put (refs still resolve by global-unique name)."""
    wanted = referenced_attachment_names(content)
    if not wanted:
        return
    async with db.execute("SELECT content FROM posts WHERE id != ?", (post_id,)) as cur:
        rows = await cur.fetchall()
    used_elsewhere: set[str] = set()
    for r in rows:
        used_elsewhere |= referenced_attachment_names(r["content"])
    for name, _folder, _size in vault.list_attachments(from_folder):
        if name.lower() in wanted and name.lower() not in used_elsewhere:
            vault.move_attachment(from_folder, to_folder, name)


async def _inbound_link_rows(db: aiosqlite.Connection, *, post_id: int, title: str) -> list[aiosqlite.Row]:
    """Posts holding a ``[[title]]`` that resolves to ``post_id`` — what renaming
    it away from ``title`` would rewrite. Empty when ``title`` resolves to another
    post (a shared title, see ``links.title_index``): those links aren't ours.
    Call before the rename is indexed."""
    async with db.execute("SELECT id, title FROM posts") as cur:
        if links.title_index(await cur.fetchall()).get(links.norm_title(title)) != post_id:
            return []
    async with db.execute("SELECT * FROM posts WHERE content LIKE '%[[%'") as cur:
        rows = await cur.fetchall()
    return [r for r in rows if links.rewrite_wikilink_targets(r["content"], title, title + "\0")[1]]


async def _rewrite_inbound_wikilinks(
    db: aiosqlite.Connection, *, ids: list[int], old_title: str, new_title: str
) -> list[int]:
    """Point ``[[old_title]]`` in posts ``ids`` (from ``_inbound_link_rows``,
    scope-checked by the caller) at ``new_title`` (rename).

    Mirrors Obsidian's rename behaviour. ``#NNN`` id-refs need no rewrite — the id
    is stable. Runs inside the caller's ``write_lock``; commit is the caller's.
    Rows are re-read here, so the renamed post's own fresh content is used.
    Returns the ids of the posts it rewrote.
    """
    rewritten: list[int] = []
    marks = ",".join("?" * len(ids))
    async with db.execute(f"SELECT * FROM posts WHERE id IN ({marks})", ids) as cur:  # noqa: S608 — placeholders only
        rows = await cur.fetchall()
    for row in rows:
        new_content, changed = links.rewrite_wikilink_targets(row["content"], old_title, new_title)
        if not changed:
            continue
        row_tags = tags_from_sentinel(row["tags"])
        row_properties = decode_properties(row["properties"])
        # Mechanical side-effect of someone else's rename, not this post's own
        # write (relay #198, B-7) — carry `updated_by` over unchanged, same as
        # tags.rename_tag's own bulk rewrite.
        new_path = vault.write_file(
            id=row["id"], title=row["title"], content=new_content, tags=row_tags,
            source=row["source"], created_at=row["created_at"],
            updated_at=row["updated_at"], expires_at=row["expires_at"],
            old_path=vault.abspath(row["path"]), properties=row_properties,
            updated_by=row["updated_by"],
        )
        await vault.index_upsert(
            db, id=row["id"], title=new_path.stem, path=new_path, content=new_content,
            tags=row_tags, source=row["source"], created_at=row["created_at"],
            updated_at=row["updated_at"], expires_at=row["expires_at"], properties=row_properties,
            updated_by=row["updated_by"],
        )
        rewritten.append(row["id"])
    return rewritten


async def link_index(db: aiosqlite.Connection) -> LinkIndexResponse:
    """All (id, title) pairs — clients build a title→id map to resolve wikilinks."""
    async with db.execute("SELECT id, title FROM posts ORDER BY id") as cur:
        rows = await cur.fetchall()
    return LinkIndexResponse(items=[LinkTarget(id=r["id"], title=r["title"]) for r in rows])


async def _link_graph(db: aiosqlite.Connection) -> tuple[list[aiosqlite.Row], dict[str, int], set[int]]:
    """Every post plus the title→id and id sets ``links.target_ids`` resolves against."""
    async with db.execute("SELECT id, title, content FROM posts ORDER BY id") as cur:
        rows = list(await cur.fetchall())
    return rows, links.title_index(rows), {r["id"] for r in rows}


def _could_link_to(content: str, idref: str, title: str | None) -> bool:
    """Cheap necessary condition for ``content`` linking to a post, so a
    backlinks scan only runs ``links.target_ids`` on candidates: a ``#N`` ref
    contains ``#N``; a ``[[Title]]`` contains ``[[`` and the title itself. The
    title test needs an ASCII title — ``str.lower`` is per-character there,
    while non-ASCII lowering is contextual (a final sigma) — and is skipped
    otherwise, leaving ``[[`` alone as the filter."""
    if idref in content:
        return True
    if "[[" not in content:
        return False
    return title is None or title in content.lower()


def _linking_to(post_id: int, rows, title_to_id: dict[str, int], ids: set[int]) -> list[aiosqlite.Row]:
    idref = f"#{post_id}"
    title = next((t for t, i in title_to_id.items() if i == post_id), None)
    if title is not None and not title.isascii():
        title = None
    return [
        r for r in rows
        if r["id"] != post_id
        and _could_link_to(r["content"], idref, title)
        and post_id in links.target_ids(r["content"], title_to_id, ids)
    ]


async def get_backlinks(db: aiosqlite.Connection, post_id: int) -> BacklinksResponse:
    """Posts that link to ``post_id`` via ``[[title]]`` or ``#id`` (linked mentions)."""
    if await _fetch(db, post_id) is None:
        raise PostNotFound(f"Post #{post_id} not found")
    rows, title_to_id, ids = await _link_graph(db)
    return BacklinksResponse(
        items=[LinkTarget(id=r["id"], title=r["title"]) for r in _linking_to(post_id, rows, title_to_id, ids)]
    )


async def get_related(db: aiosqlite.Connection, post_id: int) -> RelatedPostsResponse:
    """``GET /posts/{id}/related`` (relay #198, N-7): posts similar enough to
    be worth a glance that ``post_id`` doesn't already cross-link, in either
    direction — an automatic to-do list of missing ``[[wikilinks]]``, not a
    general "more like this" (a post already linked has already had its
    relationship made explicit; that's not a gap to flag).

    Raises ``SemanticSearchUnavailable`` rather than answering an empty list
    (same distinction ``mode=semantic`` search draws) — a caller asking for
    this on a relay with no embeddings enabled should see a loud "not
    available", not an indistinguishable "nothing similar"."""
    row = await _fetch(db, post_id)
    if row is None:
        raise PostNotFound(f"Post #{post_id} not found")
    if not (database.VEC_ENABLED and settings.embedding_enabled):
        raise SemanticSearchUnavailable

    candidates = await _similar_posts(db, exclude_post_id=post_id, title=row["title"], content=row["content"])
    if not candidates:
        return RelatedPostsResponse(items=[])

    rows, title_to_id, ids = await _link_graph(db)
    already_linked = links.target_ids(row["content"], title_to_id, ids) | {
        r["id"] for r in _linking_to(post_id, rows, title_to_id, ids)
    }
    return RelatedPostsResponse(items=[c for c in candidates if c.id not in already_linked])



async def delete_post(db: aiosqlite.Connection, post_id: int, *, actor: Actor | None = None) -> None:
    if post_id == 0:
        raise ProtectedPost
    async with vault.write_lock:
        # Read and scope-checked under the lock, like update_post: a row read
        # before it could be stale (re-tagged out of scope, or renamed so its
        # old path is gone) by the time the delete runs.
        row = await _fetch(db, post_id)
        if row is None:
            raise PostNotFound(f"Post #{post_id} not found")
        _require_write_scope(actor, tags_from_sentinel(row["tags"]))
        folder = folders.folder_of(row["path"], default=folders.INBOX)
        vault.delete_file(vault.abspath(row["path"]))
        await vault.index_delete(db, post_id)
        await db.commit()
        # Shared assets (still referenced elsewhere) stay. Stays under
        # `write_lock` (K-2) along with the commit below, same reasoning as
        # create_post's comment — otherwise these deletes could land uncommitted
        # on disk for another writer's commit to sweep up and misattribute.
        await drop_orphaned_embeds(db, [(folder, row["content"])])
        # After the orphan sweep, so the note and the assets it took with it are one
        # commit — restoring the post restores its images in the same revert.
        await history.commit(f"post {post_id} delete: {row['title']}", author=actor.git_author if actor else None)
    seq = (await changes.record_latest(db, post_ids=(post_id,))).get(post_id)
    await events.publish_delete(post_id, tags_from_sentinel(row["tags"]), seq=seq)
