from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from . import folders
from .markdown_scan import FENCE_RE


def etag_for_row(row) -> str:
    """Opaque version token for optimistic concurrency (relay #198, N-1) —
    changes whenever any mutable field of the post changes. Deliberately not
    derived from ``updated_at`` alone: that has one-second granularity, which
    would miss the same-second races (an agent write landing the same second
    as the watcher's debounced reconcile of a human's Obsidian edit) this
    token exists to catch. Includes ``properties`` so an external Obsidian
    edit to a Property (N-2) also invalidates a stale ``if_match``, not just
    relay-initiated field changes. Includes ``updated_by`` (relay #198, B-7)
    for the same reason — it changes exactly when a write's actor does."""
    parts = [
        row["title"], row["content"], row["tags"], row["source"] or "",
        row["updated_at"] or row["created_at"], row["expires_at"] or "", row["properties"] or "{}",
        row["updated_by"] or "",
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def tags_to_sentinel(tags: list[str]) -> str:
    """Index form of a tag list, ``,news,ai,`` — matched with ``LIKE '%,tag,%'``."""
    return "," + ",".join(tags) + "," if tags else ""


def tags_from_sentinel(value: str) -> list[str]:
    return [t for t in value.split(",") if t]


def decode_properties(value: str | None) -> dict:
    """A post's non-relay front-matter keys (Obsidian Properties, custom
    fields) from the index's JSON column — see ``frontmatter.parse``.
    Tolerant of missing/invalid JSON (e.g. a pre-upgrade index row)."""
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}

# The one shape every stored timestamp has (vault.utcnow_iso, frontmatter._to_iso,
# and the cleanup loop's strftime('now') all agree on it). expires_at is compared
# *lexically* against it in SQL, so anything else is not "unusual", it is wrong:
# "1 week" sorted below "2026-…" and was swept within the hour (AUDIT.md B-01).
ISO_Z_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def normalize_expires_at(value: str | None) -> str | None:
    """Parse an ISO 8601 datetime (offsets and date-only accepted, naive = UTC)
    and return it as ``YYYY-MM-DDTHH:MM:SSZ``; ``None``/blank clears. Raises
    ``ValueError`` on anything that is not a datetime."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if ISO_Z_RE.match(text):
        return text
    try:
        parsed = _dt.datetime.fromisoformat(text.replace("Z", "+00:00") if text.endswith("Z") else text)
    except ValueError:
        raise ValueError("expires_at must be an ISO 8601 datetime, e.g. 2026-06-30T00:00:00Z") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.UTC)
    return parsed.astimezone(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

def _clean_title(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("title must not be empty")
    return v


def clean_tag(tag: str) -> str:
    """The one tag normal form: lowercase, only letters, digits, ``_`` and ``-``."""
    return re.sub(r"[^a-z0-9_-]", "", tag.strip().lower())


def _clean_tag_list(v: list[str]) -> list[str]:
    return [t for t in map(clean_tag, v) if t]


class PostCreate(BaseModel):
    title: str = Field(min_length=1)
    content: str
    tags: list[str] = Field(default_factory=list)
    source: str | None = None
    expires_at: str | None = None

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, v: str) -> str:
        return _clean_title(v)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, v: list[str]) -> list[str]:
        return _clean_tag_list(v)

    @field_validator("expires_at")
    @classmethod
    def iso_expiry(cls, v: str | None) -> str | None:
        return normalize_expires_at(v)


class OutlineEntry(BaseModel):
    path: str = Field(description="The heading with its parents, as `Parent > Heading` — pass as get_post's section")
    level: int = Field(description="Heading level, 1–6")
    chars: int = Field(description="Size of the section in characters, subsections included")


class PostResponse(BaseModel):
    id: int
    title: str
    content: str
    tags: list[str]
    source: str | None
    created_at: str
    updated_at: str | None = None
    expires_at: str | None = None
    properties: dict = Field(
        default_factory=dict,
        description="Non-relay front-matter keys (Obsidian Properties, custom fields) — read-only here; "
        "edit them in Obsidian or hand-edit the file",
    )
    updated_by: str | None = Field(
        default=None,
        description="Identity that made the most recent write (relay #198, B-7) — a named API key or an "
        "OIDC user's email/sub. Set on create too, unlike updated_at, so a never-edited post still "
        "attributes to its creator. Null for a write history predates, or one made by an unauthenticated "
        "path (the TTL sweep, an external Obsidian edit).",
    )
    etag: str = Field(
        description="Opaque version token (relay #198, N-1) — pass back as if_match on a write to detect "
        "a concurrent change; changes whenever any mutable field of the post does"
    )
    section: str | None = Field(
        default=None,
        description="Set when the read asked for one section: its full heading path. content then holds "
        "only that section, heading line and subsections included — change it with edit_post, never "
        "update_post, which would replace the whole post with it",
    )
    outline: list[OutlineEntry] | None = Field(
        default=None,
        description="Set when the read asked for the outline: every heading, with its section's size. "
        "Without a section, content then holds only the text before the first heading",
    )
    folder: str | None = Field(
        default=None,
        description="First-level vault folder the post is filed in (derived from its path, read-only) — "
        "``Inbox`` means it has no domain tag yet",
    )
    match: str | None = Field(
        default=None,
        description="Search results only: the passage that matched, when the post's opening doesn't already "
        "show it — see PostSummary.match",
    )

    @classmethod
    def from_row(cls, row, match: Match | None = None) -> PostResponse:
        return cls(
            id=row["id"],
            title=row["title"],
            content=row["content"],
            tags=tags_from_sentinel(row["tags"]),
            source=row["source"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            expires_at=row["expires_at"],
            properties=decode_properties(row["properties"]),
            updated_by=row["updated_by"],
            etag=etag_for_row(row),
            folder=folders.folder_of(row["path"]) if "path" in row.keys() else None,  # noqa: SIM118 — sqlite3.Row
            match=None if match is None or match.repeats(make_excerpt(row["content"])) else match.text,
        )


class SimilarPost(BaseModel):
    """One entry in an advisory duplicate-guard/related-posts list (relay #198,
    N-7). ``score`` is cosine similarity derived from embedding distance
    (``vectors.similarity_score``) — 1.0 identical, 0 orthogonal, negative
    dissimilar — friendlier for a caller than raw distance."""

    id: int
    title: str
    score: float


class PostCreateResponse(PostResponse):
    """``POST /posts``'s response: a plain ``PostResponse`` plus an advisory
    ``similar`` list (relay #198, N-7) — posts already in the vault whose
    embedding is close enough to this one to be worth a glance before
    duplicating work or forgetting to cross-link. Empty, never an error, when
    embeddings aren't enabled or nothing clears the threshold — this never
    blocks or slows down the publish it rides along with; see
    ``vectors.find_similar_posts``."""

    similar: list[SimilarPost] = Field(default_factory=list)


class SearchTiming(BaseModel):
    """Cold-start observability for a ranked (semantic/hybrid) search (relay
    #253 usage report, Issue 5): with the embedding model idle-unloaded
    (``EMBEDDING_IDLE_UNLOAD_SECONDS``), the first ranked query after a quiet
    period pays a multi-hundred-MB model reload plus the query embed itself,
    indistinguishable from a slow vault without this. Only present on
    ``mode="semantic"``/``"hybrid"`` responses — plain keyword search never
    touches the embedding backend."""

    cold_start: bool = Field(description="Whether this query triggered a model load, vs. finding it already resident")
    embedding_ms: float = Field(description="Wall-clock time spent embedding the query (plus the model load, if cold)")
    degraded: bool = Field(
        default=False,
        description=(
            "True when the embedding backend failed at query time and the results are keyword-ranked "
            "instead — a runtime failure (model download, OOM), not the feature being off (that is a 503)"
        ),
    )


class PostListResponse(BaseModel):
    items: list[PostResponse]
    total: int
    limit: int
    offset: int
    pinned: PostResponse | None = None  # master doc (unfiltered home feed) or a bare-id search hit, first page only
    search_timing: SearchTiming | None = None  # set only for mode="semantic"/"hybrid"


_FRONTMATTER_RE = re.compile(r"\A---\r?\n.*?\r?\n---\r?\n", re.DOTALL)
_IMAGE_EMBED_RE = re.compile(r"!\[\[[^\]]*\]\]")
_IMAGE_MD_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK_MD_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_WIKILINK_RE = re.compile(r"\[\[(?:[^\[\]|\n]*\|)?([^\[\]\n]*)\]\]")  # linear: see links.WIKILINK_RE
# Emphasis/heading/quote/code markers. Underscores are left alone on purpose —
# this vault is full of snake_case identifiers (RELAY_VAULT_PATH, tag names) that
# an excerpt shouldn't mangle; literal `_emphasis_` surviving is the lesser evil.
_MD_SYNTAX_RE = re.compile(r"[`*>#~]")
_HEADING_SYNTAX_RE = re.compile(r"[`*~]")
_WHITESPACE_RE = re.compile(r"\s+")

# make_excerpt scans a growing head of the body, not all of it: the regexes
# below cost ~1.3ms per post on bespin's CPU, which made a 20-row summary page
# slower than the same page with full bodies. A head is accepted once its plain
# text clears ``limit`` by ``_EXCERPT_SLACK`` — enough that a link or embed cut
# in half at the head's end can't reach the characters actually kept.
_EXCERPT_HEAD = 2048
_EXCERPT_SLACK = 200


def plain_text(markdown: str, syntax: re.Pattern[str] = _MD_SYNTAX_RE) -> str:
    """Markdown with fences already removed → one line of plain text."""
    text = _IMAGE_EMBED_RE.sub(" ", markdown)
    text = _IMAGE_MD_RE.sub(" ", text)
    text = _LINK_MD_RE.sub(r"\1", text)
    text = _WIKILINK_RE.sub(r"\1", text)
    text = syntax.sub("", text)
    text = text.replace("|", " ")
    return _WHITESPACE_RE.sub(" ", text).strip()


def plain_heading(heading: str) -> str:
    """A heading (or ``Parent > Heading`` path) as plain text — ``plain_text``
    but keeping ``#`` and ``>``, so ``C#`` survives and a path stays a path
    that ``get_post``'s ``section`` accepts back."""
    return plain_text(heading, _HEADING_SYNTAX_RE)


def _truncate(text: str, limit: int) -> str:
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip() + "…"
    return text


def make_excerpt(content: str, limit: int = 240) -> str:
    """A short plain-text preview of a post body for summary listings.

    Strips YAML front-matter (defensive — index content normally excludes it),
    fenced code, Obsidian/Markdown embeds and links, inline emphasis/heading
    markers and table pipes, then collapses whitespace and truncates to ~``limit``
    characters on a word boundary. Never returns markdown syntax to render.

    Only as much of the body as the excerpt needs is scanned (``_EXCERPT_HEAD``,
    growing ×4): a head ends on a whole line, and a fence opened in the head but
    closed after it is dropped from its opener on, exactly as the full scan
    would. A body whose head never yields enough text falls through to the full
    scan, so a code-first post still gets the prose after its code.
    """
    text = _FRONTMATTER_RE.sub("", content or "")
    size = _EXCERPT_HEAD
    while size < len(text):
        cut = text.rfind("\n", 0, size)
        if cut <= 0:
            cut = size
        head = FENCE_RE.sub(" ", text[:cut])
        opener = head.find("```")
        if opener != -1 and text.find("```", cut) != -1:
            head = head[:opener]
        plain = plain_text(head)
        if len(plain) > limit + _EXCERPT_SLACK:
            return _truncate(plain, limit)
        size *= 4
    return _truncate(plain_text(FENCE_RE.sub(" ", text)), limit)


# FTS5 ``snippet()`` brackets each matched term with these; ``match_from_snippet``
# reads them to tell a body hit from a title/tag-only hit, then drops them.
SNIPPET_OPEN, SNIPPET_CLOSE = "\x02", "\x03"


@dataclass(frozen=True)
class Match:
    """A search hit's quoted passage, plus the text that shows whether the
    excerpt already quotes it: ``evidence`` must open the excerpt when
    ``anchored`` (the passage starts at the top of the post), else appear in
    it anywhere."""

    text: str
    evidence: str
    anchored: bool

    def repeats(self, excerpt: str) -> bool:
        head = excerpt.rstrip("…")
        if self.anchored:
            return head.startswith(self.evidence)
        return len(self.evidence) >= _MIN_EVIDENCE and self.evidence in head


# Below this, a mid-post snippet's text through its first hit is too short to
# tell the excerpt's copy of it from a later occurrence.
_MIN_EVIDENCE = 30
_CHUNK_EVIDENCE = 60


def _snippet_plain(text: str) -> str:
    return plain_text(FENCE_RE.sub(" ", text.replace(SNIPPET_OPEN, "").replace(SNIPPET_CLOSE, "")))


def match_from_snippet(snippet: str | None) -> Match | None:
    """A keyword hit's ``match``: the FTS5 snippet of the body as plain text,
    or ``None`` when no term matched the body (FTS5 then returns the body's
    opening instead — the excerpt already says that). Its evidence is the
    snippet through the end of the first hit: the excerpt shows the hit only
    if it holds that much."""
    if not snippet or SNIPPET_OPEN not in snippet:
        return None
    text = _snippet_plain(snippet)
    if not text:
        return None
    through_hit = snippet[: snippet.find(SNIPPET_CLOSE)] if SNIPPET_CLOSE in snippet else snippet
    mid_post = snippet.startswith("…")
    return Match(text, _snippet_plain(through_hit.lstrip("…")), anchored=not mid_post)


def match_from_chunk(heading_path: str, body: str, limit: int = 240) -> Match | None:
    """A semantic hit's ``match``: its best chunk, prefixed with the section it
    sits under. It repeats the excerpt when the chunk starts at the top of the
    post — an opening section merged forward under the next heading does."""
    body_text = plain_text(FENCE_RE.sub(" ", body))
    text = _truncate(body_text, limit)
    if not text:
        return None
    heading = plain_heading(heading_path)
    return Match(f"{heading}: {text}" if heading else text, body_text[:_CHUNK_EVIDENCE], anchored=True)


class PostSummary(BaseModel):
    """Metadata-only view of a post: everything but the full body, plus a short
    plain-text ``excerpt``. Lets agents dedupe/browse without pulling every body
    into context. See ``make_excerpt``; ``folder`` is derived from the vault path."""

    id: int
    title: str
    tags: list[str]
    source: str | None
    folder: str
    excerpt: str
    created_at: str
    updated_at: str | None = None
    expires_at: str | None = None
    properties: dict = Field(
        default_factory=dict,
        description="Non-relay front-matter keys (Obsidian Properties, custom fields) — read-only here",
    )
    updated_by: str | None = Field(
        default=None, description="See PostResponse.updated_by (relay #198, B-7)"
    )
    etag: str = Field(description="Opaque version token (relay #198, N-1) — pass back as if_match on a write")
    match: str | None = Field(
        default=None,
        description="Search results only: the passage that matched — the keyword hit in the body, or the "
        "section closest in meaning — so a caller can judge a hit without fetching the post. None when "
        "only the title or tags matched, or when the passage is the excerpt's own text",
    )

    @classmethod
    def from_row(cls, row, match: Match | None = None) -> PostSummary:
        excerpt = make_excerpt(row["content"])
        return cls(
            id=row["id"],
            title=row["title"],
            tags=tags_from_sentinel(row["tags"]),
            source=row["source"],
            folder=folders.folder_of(row["path"]),
            excerpt=excerpt,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            expires_at=row["expires_at"],
            properties=decode_properties(row["properties"]),
            updated_by=row["updated_by"],
            etag=etag_for_row(row),
            match=None if match is None or match.repeats(excerpt) else match.text,
        )


class PostSummaryListResponse(BaseModel):
    items: list[PostSummary]
    total: int
    limit: int
    offset: int
    pinned: PostSummary | None = None  # master doc (unfiltered home feed) or a bare-id search hit, first page only
    search_timing: SearchTiming | None = None  # set only for mode="semantic"/"hybrid"


class PostUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    tags: list[str] | None = None
    source: str | None = None
    expires_at: str | None = None
    if_match: str | None = Field(
        default=None,
        description="Optimistic-concurrency token from a prior response's etag (relay #198, N-1). "
        "If given and it no longer matches the post's current state, the write is rejected with a "
        "conflict instead of silently overwriting a concurrent change. Omit for today's behavior.",
    )

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, v: str | None) -> str | None:
        return None if v is None else _clean_title(v)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else _clean_tag_list(v)

    @field_validator("expires_at")
    @classmethod
    def iso_expiry(cls, v: str | None) -> str | None:
        # "" clears — the in-process MCP server cannot tell an omitted argument
        # from null, so an empty string is the documented way to clear a field.
        return normalize_expires_at(v)

    @field_validator("source")
    @classmethod
    def blank_source_clears(cls, v: str | None) -> str | None:
        return v if v is None else (v.strip() or None)


class PostEdit(BaseModel):
    """A `str_replace`-style partial edit (relay #198, N-1): `old_str` must
    match exactly once in the post's current content, like a code-agent Edit
    tool — add more surrounding context to disambiguate rather than replacing
    every occurrence."""

    old_str: str = Field(min_length=1)
    new_str: str
    if_match: str | None = Field(default=None, description="See PostUpdate.if_match")

    @model_validator(mode="after")
    def must_actually_change(self) -> PostEdit:
        if self.old_str == self.new_str:
            raise ValueError("new_str must be different from old_str")
        return self


class PostAppend(BaseModel):
    """Append to a post's content (relay #198, N-1) rather than resending the
    whole body — a blank line is inserted before `content` unless the post is
    currently empty."""

    content: str
    if_match: str | None = Field(default=None, description="See PostUpdate.if_match")


class FolderCount(BaseModel):
    folder: str
    count: int


class FolderListResponse(BaseModel):
    folders: list[FolderCount]


class RefileRequest(BaseModel):
    ids: list[int] | None = Field(
        default=None,
        description="Only these posts; omitted = every post. The master document (#0) is never moved.",
    )
    dry_run: bool = Field(default=True, description="Report the moves without making them (the default).")


class RefileMove(BaseModel):
    id: int
    title: str
    from_folder: str = Field(description="Folder the file is in now ('' = the vault root)")
    to_folder: str = Field(
        description="Folder its tags file it in: the first domain tag's, else a fallback, else Inbox"
    )


class RefileResponse(BaseModel):
    dry_run: bool
    moves: list[RefileMove] = Field(description="Posts moved (or, on a dry run, that would be), by id")
    blocked: list[RefileMove] = Field(
        default_factory=list,
        description="Posts left in place because a note of the same name is already in the target folder "
        "(moving would rename it and break [[links]]): rename or move one of the two by hand",
    )
    checked: int = Field(description="Posts considered")


class LinkTarget(BaseModel):
    id: int
    title: str


class LinkIndexResponse(BaseModel):
    items: list[LinkTarget]


class BacklinksResponse(BaseModel):
    items: list[LinkTarget]


class RelatedPostsResponse(BaseModel):
    """``GET /posts/{id}/related`` (relay #198, N-7): posts whose embedding is
    close enough to be worth a glance *and* that this post doesn't already
    cross-link in either direction — a to-do list of missing ``[[wikilinks]]``,
    not a general "more like this". Empty (never an error) when nothing clears
    the similarity threshold, or when every similar post is already linked."""

    items: list[SimilarPost]


class AttachmentCreate(BaseModel):
    # Exactly one byte source: inline base64 (`data`), a URL the server fetches
    # (`source_url`), or a presigned upload slot already filled (`upload_id`).
    filename: str | None = None  # required for data/upload_id; optional for source_url (derived from the response)
    data: str | None = Field(default=None, description="Base64-encoded file bytes")
    source_url: str | None = None  # server fetches the bytes from this http(s) URL
    upload_id: str | None = None   # id of a filled presigned upload slot
    post_id: int | None = None  # attach to this post (file under its folder)
    folder: str | None = None   # explicit first-level folder for a standalone attachment
    tags: list[str] = Field(default_factory=list)  # derive the folder from these (compose)
    embed: bool = True          # with post_id, also append ![[file]] to its body

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, v: list[str]) -> list[str]:
        return _clean_tag_list(v)

    @field_validator("filename")
    @classmethod
    def filename_not_blank(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v or None

    @field_validator("folder")
    @classmethod
    def folder_is_a_plain_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            return None
        if not folders.is_valid_name(v):
            raise ValueError("folder must be a plain first-level folder name")
        return v

    @model_validator(mode="after")
    def one_source(self) -> AttachmentCreate:
        sources = [s for s in (self.data, self.source_url, self.upload_id) if s]
        if len(sources) != 1:
            raise ValueError("provide exactly one of: data, source_url, upload_id")
        # Only source_url can derive a name (from Content-Disposition / URL path);
        # data and upload_id carry no name, so require an explicit filename.
        if (self.data is not None or self.upload_id is not None) and not self.filename:
            raise ValueError("filename is required with data or upload_id")
        return self


class UploadSlotResponse(BaseModel):
    upload_id: str
    upload_url: str          # PUT the raw bytes here (out-of-band, not through the model)
    method: str = "PUT"
    max_bytes: int
    expires_at: str          # ISO 8601; slot is purged after this


class UploadStatusResponse(BaseModel):
    upload_id: str
    bytes: int
    ready: bool


class AttachmentResponse(BaseModel):
    filename: str            # final on-disk name (may be collision-suffixed)
    ref: str                 # Obsidian embed to drop into a post, e.g. ![[file.png]]
    folder: str              # first-level folder the assets/ dir lives under
    post_id: int | None = None  # set when the embed was appended to a post


class AttachmentInfo(BaseModel):
    filename: str
    folder: str
    bytes: int
    ref: str  # ![[filename]]


class AttachmentDeleteResponse(BaseModel):
    filename: str
    referenced_by: list[int]  # post ids that still embed/link this file (now dangling)


class AttachmentListResponse(BaseModel):
    items: list[AttachmentInfo]


class TagRename(BaseModel):
    new_name: str

    @field_validator("new_name")
    @classmethod
    def clean(cls, v: str) -> str:
        v = clean_tag(v)
        if not v:
            raise ValueError("new_name must not be empty")
        return v


class TagCount(BaseModel):
    tag: str
    count: int
    # The tag's own expiry config, when it has one (absent otherwise) — so a
    # client editing it can show what is set now rather than an empty form.
    ttl_hours: int | None = None
    expires_at: str | None = None
    keep_last: int | None = None


class TagListResponse(BaseModel):
    tags: list[TagCount]


class VaultStatus(BaseModel):
    path: str
    posts: int
    tags: int
    folders: int
    attachments: int
    attachment_bytes: int


class HistoryStatus(BaseModel):
    enabled: bool = Field(description="RELAY_HISTORY_ENABLED")
    git: str | None = Field(description="git version string, or null when the binary is missing")
    effective: bool = Field(description="Whether a write would actually be recorded")


class SearchStatus(BaseModel):
    fts5: bool = Field(description="False means search fell back to LIKE substring matching")
    embeddings: bool = Field(
        description=(
            "Whether mode='semantic'/'hybrid' is available (relay #253, proof of concept, off by "
            "default) — sqlite-vec loaded and RELAY_EMBEDDING_ENABLED=true"
        )
    )


class WatcherStatus(BaseModel):
    enabled: bool
    running: bool


class AuthStatus(BaseModel):
    oidc: bool
    mcp_oauth: bool = Field(description="True only when the flag *and* an OIDC client are set")


class CallerStatus(BaseModel):
    """What the authenticated caller's own key may do (relay #198, B-8) — the
    client-facing mirror of identity.ApiKeyScope, so a UI/TUI/agent can learn
    its own restrictions up front instead of discovering them one 403 at a
    time. `tags` is only populated when `mode == "write"` — a tag list means
    nothing for "full"/"read"."""

    mode: str = Field(description='"full", "read", or "write"')
    tags: list[str] | None = Field(
        default=None, description="Allowed vault tags (ALL-of semantics) — set only when mode='write'"
    )


class FeatureStatus(BaseModel):
    history: HistoryStatus
    search: SearchStatus
    watcher: WatcherStatus
    auth: AuthStatus


class EmbeddingBackfillStatus(BaseModel):
    running: bool = Field(description="Whether the startup backfill task is active right now")
    checked: int = Field(description="Posts checked so far in the current or most recent run")
    total: int = Field(description="Posts to check in the current or most recent run")
    started_at: str | None = Field(description="Null if no backfill has run yet this process lifetime")
    completed_at: str | None = Field(description="Null while running, or before the first run has finished")


class EmbeddingToggle(BaseModel):
    enabled: bool = Field(description="Turn semantic/hybrid search on or off at runtime, without a restart")


class EmbeddingStatus(BaseModel):
    enabled: bool = Field(
        description=(
            "RELAY_EMBEDDING_ENABLED's current value — its live, in-memory state, which PATCH "
            "/embeddings can change; a restart reverts to whatever .env says"
        )
    )
    available: bool = Field(description="Same as features.search.embeddings: sqlite-vec loaded and enabled")
    model: str | None = Field(description="EMBEDDING_MODEL; null when embeddings aren't available")
    provider: str | None = Field(
        default=None,
        description="EMBEDDING_PROVIDER: `fastembed` (in-process) or `openai` (an OpenAI-compatible endpoint)",
    )
    endpoint: str | None = Field(
        default=None,
        description=(
            "Where note text is sent to be embedded — the remote provider's API base, without credentials; "
            "null for the in-process model"
        ),
    )
    dimension: int | None = Field(description="The configured model's vector width")
    model_size_mb: float | None = Field(
        description="On-disk size of the in-process model, from fastembed's registry; null for a remote provider"
    )
    backend_loaded: bool = Field(
        description="Whether the model is currently resident in memory, or unloaded (EMBEDDING_IDLE_UNLOAD_SECONDS)"
    )
    idle_unload_seconds: int = Field(description="EMBEDDING_IDLE_UNLOAD_SECONDS; 0 = never unload")
    threads: int = Field(description="EMBEDDING_THREADS")
    posts_total: int
    posts_embedded: int = Field(description="Posts with at least one chunk currently embedded")
    posts_excluded: int = Field(
        description=(
            "Posts deliberately never embedded because they carry a digest/news/briefing-shaped "
            "tag (relay #198, O-4) — near-identical, dated snapshots that would otherwise pollute "
            "similarity ranking. Not counted toward posts_missing."
        )
    )
    posts_missing: int = Field(description="posts_total minus posts_embedded minus posts_excluded")
    posts_missing_ids: list[int] = Field(
        default_factory=list,
        description=(
            "Up to 50 ids behind posts_missing. The only way a post lands here while backfill runs "
            "cleanly is chunking.chunk_post producing zero chunks for it — e.g. a body that's "
            "entirely a fenced code block, stripped before chunking ever sees it"
        ),
    )
    chunks_total: int
    cache_entries: int = Field(
        description="Rows in the embedding cache; can exceed chunks_total (old model/deleted-post rows aren't pruned)"
    )
    backfill: EmbeddingBackfillStatus


class ConfigSetting(BaseModel):
    """One server setting in ``GET /config``. A secret's ``value`` and ``default``
    are always null — only ``is_set`` says whether it has one; ``RELAY_API_KEYS``
    reports its key names, never the keys."""
    name: str = Field(description="The environment variable it is read from")
    value: str | int | float | bool | None
    default: str | int | float | bool | None
    secret: bool
    is_set: bool
    source: Literal["env", "default"] = Field(
        description="env: given a value by the environment or .env at startup; default: left at relay's default"
    )
    changed_at_runtime: bool = Field(
        description="Differs from what the process started with (PATCH /embeddings); a restart reverts it"
    )


class ConfigGroup(BaseModel):
    name: str
    settings: list[ConfigSetting]


class ConfigResponse(BaseModel):
    groups: list[ConfigGroup]


class StatusResponse(BaseModel):
    version: str
    uptime_seconds: int
    started_at: str | None
    sse_clients: int
    vault: VaultStatus
    features: FeatureStatus
    embeddings: EmbeddingStatus
    caller: CallerStatus | None = Field(
        default=None,
        description="The authenticated caller's own effective scope (relay #198, B-8). Null only "
        "for an internal caller with no resolved identity — every REST/MCP request has one.",
    )


class PostRevision(BaseModel):
    """One commit in a post's history."""

    sha: str
    short_sha: str
    when: str
    message: str
    path: str
    author: str | None = Field(
        default=None, description="Who made this write (relay #198, B-7); null for relay's own (TTL, external edit)"
    )


class PostRevisionContent(BaseModel):
    """A post as it was at one revision — the payload behind a restore preview."""

    id: int
    sha: str
    short_sha: str
    when: str
    message: str
    path: str
    title: str
    content: str
    tags: list[str]
    source: str | None
    properties: dict = Field(
        default_factory=dict,
        description="Non-relay front-matter keys as they were at this revision",
    )


class PostHistoryResponse(BaseModel):
    id: int
    exists: bool = Field(description="False when the post is deleted but recoverable")
    items: list[PostRevision]


class DeletedPost(BaseModel):
    """A post whose file is gone but which history can still put back."""

    id: int
    title: str
    sha: str = Field(description="Commit that removed it — pass to /restore")
    short_sha: str
    when: str
    reason: str = Field(description='"deleted" (API/UI), "expiry" (TTL) or "external" (Obsidian)')
    path: str


class DeletedPostsResponse(BaseModel):
    items: list[DeletedPost]


class ChangeEntry(BaseModel):
    """One row of the vault changelog (relay #198, N-4) — a materialized,
    queryable index over git history, not a second source of truth."""

    seq: int = Field(description="Monotonic cursor — pass the last one seen as `since` to page forward")
    id: int = Field(description="The post this change affects")
    title: str
    action: str = Field(
        description="create|update|edit|append|delete|restore|tag_rename|refile|external_edit|external_delete|expiry"
    )
    when: str
    sha: str = Field(description="The commit this change was recorded from")
    author: str | None = Field(
        default=None, description="Who made this write (relay #198, B-7); null for relay's own (TTL, external edit)"
    )

    @classmethod
    def from_row(cls, row) -> ChangeEntry:
        return cls(
            seq=row["seq"], id=row["post_id"], title=row["title"], action=row["action"],
            when=row["at"], sha=row["sha"], author=row["author"],
        )


class ChangeListResponse(BaseModel):
    items: list[ChangeEntry]


class PostRestore(BaseModel):
    sha: str = Field(min_length=4, description="Revision to restore, from GET /posts/{id}/history")


class TagConfigCreate(BaseModel):
    ttl_hours: int | None = Field(default=None, gt=0)
    expires_at: str | None = None
    keep_last: int | None = Field(
        default=None, gt=0,
        description="Keep only the newest N posts carrying this tag (by creation); the sweep expires the rest",
    )

    @field_validator("expires_at")
    @classmethod
    def iso_expiry(cls, v: str | None) -> str | None:
        return normalize_expires_at(v)


class TagConfigResponse(BaseModel):
    tag: str
    ttl_hours: int | None
    expires_at: str | None = None
    keep_last: int | None = None


class LintFinding(BaseModel):
    """One thing ``lint.run`` found wrong — see ``relay/lint.py`` for the rule
    set (relay #198, N-5)."""

    rule: str = Field(description="Machine-stable rule id, e.g. 'missing_domain_tag'")
    severity: str = Field(description="'error' or 'warning'")
    post_id: int | None = Field(default=None, description="Absent for vault-wide findings")
    title: str | None = None
    detail: str
    match: str | None = Field(
        default=None,
        description=(
            "The exact substring in the post's content this finding is about — e.g. the raw "
            "'[[Title]]' or '#NNN' text for broken_link/link_to_deleted_post — so a client can "
            "locate and jump to it. Absent for findings with no single in-content location."
        ),
    )
    occurrences: int = Field(
        default=1,
        description=(
            "How many times this exact (rule, match) pair appears in the post — a link rule "
            "reports one finding per distinct broken target per post, not one per mention."
        ),
    )


class LintReport(BaseModel):
    items: list[LintFinding]
    checked_posts: int
    skipped_rules: list[str] = Field(
        default_factory=list,
        description="Rules that could not run this pass, and why (e.g. history or embeddings disabled)",
    )
