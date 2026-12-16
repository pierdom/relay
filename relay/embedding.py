"""Embedding backends — a swappable seam (relay #253) so the model is a
one-line config change, and so the default test suite never has to load one.

Two providers (``EMBEDDING_PROVIDER``): ``fastembed`` runs the model in-process
(the default), ``openai`` calls any OpenAI-compatible ``/embeddings`` endpoint
(OpenAI, a company gateway, vLLM, Ollama, LiteLLM). ``target_dim``/``model_key``
are the provider-neutral answers the vector store needs before any model loads.
"""
from __future__ import annotations

import ctypes
import gc
import hashlib
import logging
import os
import threading
import time
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

import httpx

from .config import settings

# Must run before huggingface_hub is imported anywhere in the process (fastembed
# pulls it in transitively) — HF_XET_CACHE, the xet fast-transfer backend's own
# cache/log path, is derived from HF_HOME as a plain module-level constant in
# huggingface_hub.constants, computed once at that module's import time. Setting
# HF_HOME later, or passing TextEmbedding(cache_dir=...) at all, has no effect on
# it — cache_dir only redirects the actual model snapshot, a separate mechanism.
# relay's container runs as an arbitrary host UID with no matching /etc/passwd
# entry (docker-compose.yml's `user:`), so $HOME is unset and every HOME-derived
# default resolves to an unwritable path under `/`. HF_HUB_DISABLE_XET sidesteps
# the whole native xet subsystem rather than chasing every path it might derive
# from HF_HOME — plain HTTPS downloads are plenty fast for one small model. This
# module is imported unconditionally at app startup (relay.vectors imports it
# regardless of embedding_enabled), so it's early enough even before any opt-in.
os.environ.setdefault("HF_HOME", str(Path(settings.relay_dir) / "hf-home"))
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

logger = logging.getLogger(__name__)

EMBEDDING_DIM = 384  # FakeBackend's fixed test dim; also vectors.py's schema
# default while embedding_enabled=False (nothing has resolved a real model's
# dim yet, so the schema is pre-built at the shipped default — see resolve_dim).


def _model_entry(model_id: str) -> dict:
    """Look up ``model_id`` in fastembed's static model registry — pure
    in-memory metadata (``TextEmbedding.EMBEDDINGS_REGISTRY``), no download
    and no ONNX session constructed. Shared by ``resolve_dim`` and
    ``resolve_size_mb`` so there's one lookup, not two."""
    from fastembed import TextEmbedding

    for m in TextEmbedding.list_supported_models():
        if m["model"] == model_id:
            return m
    raise ValueError(f"Unknown fastembed model: {model_id!r}")


def resolve_dim(model_id: str) -> int:
    """``model_id``'s embedding dimension. Lets ``vectors.init_vec`` learn the
    dimension a model change requires *before* paying for a model load, and
    makes a typo in ``EMBEDDING_MODEL`` fail fast at startup instead of
    surfacing later as a dimension-mismatch error on the first real embed
    call."""
    return _model_entry(model_id)["dim"]


def resolve_size_mb(model_id: str) -> float:
    """``model_id``'s on-disk size in MB, per fastembed's registry — surfaced
    in ``/status`` so choosing a bigger model (relay #253 backlog) comes with
    a concrete number, not just a dimension."""
    return round(_model_entry(model_id)["size_in_GB"] * 1024, 1)


PROVIDERS = ("fastembed", "openai")


def provider() -> str:
    """The configured provider, normalised. Raises ``ValueError`` for an unknown
    one — callers treat that like an unknown fastembed model (semantic search
    off, with a warning), never a startup failure."""
    name = settings.embedding_provider.strip().lower()
    if name not in PROVIDERS:
        raise ValueError(f"Unknown EMBEDDING_PROVIDER {settings.embedding_provider!r} (expected one of {PROVIDERS})")
    return name


def _openai_base() -> str:
    """``EMBEDDING_API_BASE`` checked, its path without a trailing slash. With the
    ``openai`` provider a missing base, model or dimension is a ``ValueError``:
    there is no registry to fill them in, and guessing a dimension would size
    the vector table wrong."""
    parts = urlsplit(settings.embedding_api_base.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("EMBEDDING_PROVIDER=openai needs EMBEDDING_API_BASE, e.g. https://api.openai.com/v1")
    if not settings.embedding_model.strip():
        raise ValueError("EMBEDDING_PROVIDER=openai needs EMBEDDING_MODEL")
    if settings.embedding_dimensions <= 0:
        raise ValueError("EMBEDDING_PROVIDER=openai needs EMBEDDING_DIMENSIONS (the model's vector width)")
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), parts.query, ""))


def _embeddings_url() -> str:
    """``{base}/embeddings``, keeping a query the base carries (a gateway's
    ``api-version=``) after the path rather than in front of it."""
    parts = urlsplit(_openai_base())
    return urlunsplit((parts.scheme, parts.netloc, f"{parts.path}/embeddings", parts.query, ""))


def endpoint() -> str | None:
    """Where note text is sent, for ``/status`` and error messages: the API base
    without credentials or query (either may hold a key). ``None`` for the in-process provider."""
    if provider() != "openai":
        return None
    parts = urlsplit(_openai_base())
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def target_dim() -> int:
    """The vector width the configured provider produces — sizes ``vec_chunks``
    before any model loads or any request is made."""
    if provider() == "openai":
        _openai_base()
        return settings.embedding_dimensions
    return resolve_dim(settings.embedding_model)


def model_key() -> str:
    """The id embeddings are cached and tracked under (``vectors._hash``,
    ``embedding_state``). For fastembed it is the model id, unchanged, so an
    existing cache stays valid. For a remote provider it also names the
    endpoint and the prefixes: the same model name behind two gateways, or
    with a different prefix, gives different vectors, and a shared key would
    mix them in one index."""
    if provider() == "openai":
        parts = (endpoint() or "", settings.embedding_model.strip(),
                 settings.embedding_query_prefix, settings.embedding_document_prefix)
        return "|".join(("openai", *parts))
    return settings.embedding_model


def model_size_mb() -> float | None:
    """The local model's download size; ``None`` for a remote provider."""
    return resolve_size_mb(settings.embedding_model) if provider() == "fastembed" else None


class EmbeddingBackend(Protocol):
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedBackend:
    """In-process ONNX inference via fastembed. intfloat's e5 family *requires*
    asymmetric prefixes (query: / passage:) — applied structurally here, in the
    two separate methods, so a call site can't forget one (relay #253's
    explicit gotcha: omitting them degrades quality silently, with no error).

    Applied only when the configured model is actually e5 — a non-e5 model
    (the current default; e5-small isn't in fastembed 0.8.0's registry, see
    Settings.embedding_model) wasn't trained with this convention, and forcing
    the prefixes on it would silently degrade quality the same way omitting
    them does on a model that needs them."""

    def __init__(self) -> None:
        from fastembed import TextEmbedding

        self.model_id = settings.embedding_model
        # dim is per-instance, not a fixed class constant — EMBEDDING_MODEL is
        # a one-line .env change to any fastembed model, and different models
        # carry different dims (relay #253 backlog: bigger multilingual models
        # are 768d/1024d, not 384d). vectors.init_vec resolves the same value
        # ahead of constructing this backend, to size vec_chunks before the
        # model ever loads.
        self.dim = resolve_dim(self.model_id)
        self._e5_prefixes = "e5" in self.model_id.lower()
        # Explicit cache_dir — see Settings.embedding_cache_dir's docstring.
        # Without it, huggingface_hub's snapshot_download falls back to a
        # HOME-based default that's unwritable under relay's actual runtime UID.
        Path(settings.embedding_cache_dir).mkdir(parents=True, exist_ok=True)
        # threads caps onnxruntime's own thread pool — see Settings.embedding_threads.
        self._model = TextEmbedding(
            model_name=self.model_id,
            cache_dir=settings.embedding_cache_dir,
            threads=settings.embedding_threads,
        )

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self._e5_prefixes:
            texts = [f"passage: {t}" for t in texts]
        return [v.tolist() for v in self._model.embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        if self._e5_prefixes:
            text = f"query: {text}"
        return next(iter(self._model.embed([text]))).tolist()


class EmbeddingProviderError(RuntimeError):
    """A remote provider failed or answered something unusable. Callers already
    treat any backend error as "embeddings unavailable right now": a write logs
    and leaves the post to the backfill, a search answers keyword-ranked."""


# After a failure every call fails at once for this long, so a provider outage
# costs one timeout, not one per write, per search and per backfilled post.
_COOLDOWN_SECONDS = 60.0
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_WAIT = 10.0


class OpenAIBackend:
    """Any OpenAI-compatible ``POST {base}/embeddings``. Nothing is loaded, so
    the memory work around fastembed (idle unload, malloc_trim) is moot here —
    unloading just drops the instance and its HTTP client.

    Documents are sent in batches of ``EMBEDDING_BATCH_SIZE`` and retried on
    429/5xx/connection errors (honouring ``Retry-After``, capped). A query gets
    one attempt: a search waiting on retries is worse than the keyword answer
    it falls back to. Any failure opens a cooldown (``_COOLDOWN_SECONDS``).

    The API key is sent as a bearer header and never logged or reported; an
    error message carries the status and a short excerpt of the body only."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.url = _embeddings_url()
        self.model_id = model_key()
        self.model = settings.embedding_model.strip()
        self.dim = settings.embedding_dimensions
        headers = {"Content-Type": "application/json"}
        if settings.embedding_api_key:
            headers["Authorization"] = f"Bearer {settings.embedding_api_key}"
        self._client = httpx.Client(
            timeout=settings.embedding_timeout_seconds, headers=headers, transport=transport,
        )
        self._down_until = 0.0

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        prefix = settings.embedding_document_prefix
        size = max(1, settings.embedding_batch_size)
        out: list[list[float]] = []
        for i in range(0, len(texts), size):
            out.extend(self._embed([prefix + t for t in texts[i:i + size]], attempts=3))
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._embed([settings.embedding_query_prefix + text], attempts=1)[0]

    def _embed(self, inputs: list[str], *, attempts: int) -> list[list[float]]:
        if not inputs:
            return []
        wait = self._down_until - time.monotonic()
        if wait > 0:
            raise EmbeddingProviderError(f"embedding provider unavailable; next try in {wait:.0f}s")
        try:
            vectors = self._request(inputs, attempts)
        except EmbeddingProviderError:
            self._down_until = time.monotonic() + _COOLDOWN_SECONDS
            raise
        self._down_until = 0.0
        return vectors

    def _request(self, inputs: list[str], attempts: int) -> list[list[float]]:
        url = self.url
        problem = "no attempt made"
        retry_after = 0.0
        for attempt in range(attempts):
            if attempt:
                time.sleep(min(_MAX_RETRY_WAIT, retry_after or 2.0 ** attempt))
            retry_after = 0.0
            try:
                resp = self._client.post(url, json={"model": self.model, "input": inputs})
            except httpx.HTTPError as exc:
                problem = f"{type(exc).__name__} calling {endpoint()}"
                continue
            if resp.status_code in _RETRY_STATUSES:
                problem = f"HTTP {resp.status_code} from {endpoint()}"
                retry_after = _retry_after(resp)
                continue
            if resp.status_code >= 400:
                raise EmbeddingProviderError(f"HTTP {resp.status_code} from {endpoint()}: {resp.text[:200]}")
            return self._parse(resp, len(inputs))
        raise EmbeddingProviderError(problem)

    def _parse(self, resp: httpx.Response, expected: int) -> list[list[float]]:
        try:
            data = sorted(resp.json()["data"], key=lambda d: d.get("index", 0))
            vectors = [[float(x) for x in d["embedding"]] for d in data]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise EmbeddingProviderError(f"unreadable embeddings response from {endpoint()}") from exc
        if len(vectors) != expected:
            raise EmbeddingProviderError(f"{endpoint()} returned {len(vectors)} vectors for {expected} inputs")
        for v in vectors:
            if len(v) != self.dim:
                raise EmbeddingProviderError(
                    f"{endpoint()} returned {len(v)}-dimensional vectors; EMBEDDING_DIMENSIONS is {self.dim}"
                )
        return vectors


def _retry_after(resp: httpx.Response) -> float:
    try:
        return max(0.0, float(resp.headers.get("Retry-After", "")))
    except ValueError:
        return 0.0


class FakeBackend:
    """Deterministic hash-derived unit vectors — no model, no I/O. Covers every
    plumbing test fast and offline (relay #253's CI strategy). ``dim`` matches
    the real backend so both write into the same fixed vec0 schema."""

    dim = EMBEDDING_DIM

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)

    def _vector(self, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode()).digest()
        tiled = (digest * (self.dim // len(digest) + 1))[: self.dim]
        raw = [b / 255.0 for b in tiled]
        norm = sum(x * x for x in raw) ** 0.5 or 1.0
        return [x / norm for x in raw]


_backend: EmbeddingBackend | None = None
_last_used: float = 0.0
# Every caller reaches get_backend() from a worker thread (asyncio.to_thread), so
# two cold calls — a search and a write landing together after an idle unload —
# would each build a ~570MB backend without this (AUDIT.md B-11).
_load_lock = threading.Lock()


def _make_backend() -> EmbeddingBackend:
    return OpenAIBackend() if provider() == "openai" else FastEmbedBackend()


def get_backend() -> EmbeddingBackend:
    """Lazy singleton — constructing (and thus model-loading) the backend
    only happens on first real call. Tests monkeypatch this function directly.

    Records ``_last_used`` on every call (not just the first) — see
    ``unload_if_idle``, which reads it to decide whether the model has been
    sitting unused long enough to give its memory back.

    K-9: reads the module-level ``_backend`` into a local exactly once and
    uses that local for the rest of the call, rather than checking it (fast
    path) and then separately re-reading it at ``return _backend`` — the
    module global has no lock guarding it at all on the unload side
    (``unload_if_idle``/``force_unload`` can run ``_do_unload()`` from a
    different thread at any point), so that second, independent read could
    observe a backend an unload had already cleared to ``None`` in between,
    handing a caller ``None`` to call ``.embed_documents()`` on. Returning the
    locally-captured instance instead means a concurrent unload can still
    drop the *module's* reference, but never this call's already-in-hand one
    — it keeps working for this call, at worst delaying that unload's memory
    reclaim until this instance is no longer referenced.
    """
    global _backend, _last_used
    backend = _backend
    if backend is None:
        with _load_lock:
            backend = _backend
            if backend is None:
                backend = _make_backend()
                _backend = backend
    _last_used = time.monotonic()
    return backend


def is_loaded() -> bool:
    """Whether the backend is currently resident in memory — surfaced in
    ``/status`` so the idle-unload cycle (relay #253, v1.1.3) is observable
    instead of only inferred from RSS."""
    return _backend is not None


def unload_if_idle() -> bool:
    """Drop the loaded backend if nothing has used it in
    ``settings.embedding_idle_unload_seconds``. Returns whether it actually
    unloaded something. Meant to be polled periodically from a background
    task (main.py's lifespan), never from a request path.

    Constructing FastEmbedBackend costs ~570MB of RSS by itself (onnxruntime
    session + model weights, measured locally: ~67MB -> ~637MB before a
    single embed call), and that cost doesn't grow with usage afterward — a
    single query and a 20-doc batch both left RSS flat. So capping
    embedding_threads (a thread-pool size) never touched this: the memory is
    the model being loaded at all, not per-call or per-thread. Unloading
    between uses trades that ~570MB for a several-second reload delay on the
    next embed call — a real tradeoff, tuned via
    ``settings.embedding_idle_unload_seconds`` (default 300s; 0 disables and
    keeps the model resident forever, the pre-v1.1.3 behavior).

    ``gc.collect()`` alone only gave back ~200MB of that ~570MB in local
    testing — the rest sat in glibc's malloc arenas as free-but-not-returned-
    to-the-OS memory (normal glibc behavior, not a leak). ``malloc_trim(0)``
    is what actually returns it: same test dropped to within ~65MB of the
    pre-load baseline. Best-effort — wrapped in a broad except so a platform
    without glibc's malloc_trim (musl, non-Linux dev boxes) still unloads the
    Python object correctly, just without the extra reclaim."""
    if _backend is None or settings.embedding_idle_unload_seconds <= 0:
        return False
    if time.monotonic() - _last_used < settings.embedding_idle_unload_seconds:
        return False
    _do_unload()
    return True


def force_unload() -> bool:
    """Unconditionally drop the backend, bypassing the idle-time check —
    for ``PATCH /embeddings`` (relay #253, v1.3.0) disabling the feature: if
    you're explicitly turning it off, you want the ~570MB back now, not
    after ``EMBEDDING_IDLE_UNLOAD_SECONDS`` next elapses. Returns whether
    anything was actually unloaded."""
    if _backend is None:
        return False
    _do_unload()
    return True


def _libc() -> ctypes.CDLL:
    """glibc, for the two memory calls Python doesn't expose. Raises on a
    platform without it (musl, macOS); both callers treat that as best-effort."""
    return ctypes.CDLL("libc.so.6")


_PR_SET_THP_DISABLE = 41


def disable_transparent_huge_pages() -> bool:
    """Opt this process out of transparent huge pages. Returns whether the
    kernel accepted it. Called once at app import (main.py), before the model
    can load; the flag is inherited by threads and children.

    relay #198 B-14: on bespin (THP ``enabled=always``, khugepaged
    ``max_ptes_none=511``) relay's unloaded floor ratcheted from ~183MB to
    ~850MB of cgroup anon over a week, while RSS dropped normally at each
    unload. The cause is huge pages: ``malloc_trim`` returns 4KB sub-ranges,
    a partly freed 2MB page stays charged to the container, and khugepaged
    later collapses those ranges back with no faults by the process —
    confirmed on bespin (#378: +298MB of collapses against +295MB RSS in the
    hour after an unload, with no model load). Hosts on ``madvise`` (most
    desktops) never show it.

    Best-effort, like malloc_trim: a non-Linux box or a kernel without the
    prctl just keeps the default."""
    try:
        return _libc().prctl(_PR_SET_THP_DISABLE, 1, 0, 0, 0) == 0
    except Exception:
        logger.debug("PR_SET_THP_DISABLE unavailable on this platform", exc_info=True)
        return False


def _do_unload() -> None:
    """The actual reclaim, shared by ``unload_if_idle`` and ``force_unload``
    — only the trigger condition differs between them."""
    global _backend
    # Never closes anything: a caller may still hold this backend mid-call
    # (get_backend's K-9 note). A remote provider's HTTP client goes with GC.
    _backend = None
    gc.collect()
    try:
        _libc().malloc_trim(0)
    except Exception:
        logger.debug("malloc_trim unavailable on this platform — unloaded anyway", exc_info=True)
