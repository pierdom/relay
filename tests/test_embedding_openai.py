"""EMBEDDING_PROVIDER=openai: any OpenAI-compatible ``/embeddings`` endpoint.

Every test talks to an ``httpx.MockTransport``, never the network. The fake
provider returns hash-derived vectors (one direction per word bag) so a search
for a post's own words finds it, and answers ``data`` in reverse order to prove
the backend re-sorts by ``index``.
"""
from __future__ import annotations

import hashlib
import json
import os

os.environ.setdefault("API_KEY", "test-key")

import aiosqlite
import httpx
import pytest

from relay import database, embedding, service, status, vectors
from relay.config import settings
from relay.embedding import EmbeddingProviderError, OpenAIBackend
from relay.models import PostCreate

DIM = 8
BASE = "https://emb.example.test:8443/v1/?x=1"
LONG_SECTION = "content word " * 60  # over chunking's 50-word runt floor


def _vector(text: str, dim: int = DIM) -> list[float]:
    digest = hashlib.sha256(text.encode()).digest()
    return [b / 255.0 for b in digest[:dim]]


class Provider:
    """A scripted OpenAI-compatible server: ``replies`` is consumed one per
    request (an int is an HTTP status, ``"down"`` a connection error), then it
    answers normally."""

    def __init__(self, dim: int = DIM, replies: list | None = None) -> None:
        self.dim = dim
        self.replies = list(replies or [])
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.replies:
            reply = self.replies.pop(0)
            if reply == "down":
                raise httpx.ConnectError("refused", request=request)
            return httpx.Response(reply, headers={"Retry-After": "1"}, text="slow down")
        inputs = json.loads(request.content)["input"]
        data = [{"object": "embedding", "index": i, "embedding": _vector(t, self.dim)} for i, t in enumerate(inputs)]
        return httpx.Response(200, json={"object": "list", "data": list(reversed(data)), "model": "m"})

    def inputs(self, n: int = -1) -> list[str]:
        return json.loads(self.requests[n].content)["input"]


@pytest.fixture
def openai_settings(monkeypatch):
    monkeypatch.setattr(settings, "embedding_provider", "openai")
    monkeypatch.setattr(settings, "embedding_api_base", BASE)
    monkeypatch.setattr(settings, "embedding_api_key", "sk-secret-value")
    monkeypatch.setattr(settings, "embedding_model", "text-embed-small")
    monkeypatch.setattr(settings, "embedding_dimensions", DIM)
    monkeypatch.setattr(settings, "embedding_query_prefix", "")
    monkeypatch.setattr(settings, "embedding_document_prefix", "")
    monkeypatch.setattr(settings, "embedding_batch_size", 64)
    sleeps: list[float] = []
    monkeypatch.setattr(embedding.time, "sleep", sleeps.append)
    return sleeps


def _backend(provider: Provider) -> OpenAIBackend:
    return OpenAIBackend(transport=httpx.MockTransport(provider))


# ── configuration ────────────────────────────────────────────────────────────


def test_fastembed_stays_the_default_and_keeps_its_cache_key():
    """An existing deployment's cache is keyed on the bare model id; the new
    seam must not change that key, or every vault would re-embed on upgrade."""
    assert settings.embedding_provider == "fastembed"
    assert embedding.model_key() == settings.embedding_model
    assert embedding.endpoint() is None
    assert embedding.target_dim() == embedding.resolve_dim(settings.embedding_model)


@pytest.mark.parametrize("field,value,message", [
    ("embedding_api_base", "", "EMBEDDING_API_BASE"),
    ("embedding_api_base", "emb.example.test/v1", "EMBEDDING_API_BASE"),
    ("embedding_dimensions", 0, "EMBEDDING_DIMENSIONS"),
    ("embedding_model", " ", "EMBEDDING_MODEL"),
    ("embedding_provider", "cohere", "EMBEDDING_PROVIDER"),
])
def test_an_incomplete_remote_config_is_a_value_error(openai_settings, monkeypatch, field, value, message):
    monkeypatch.setattr(settings, field, value)
    with pytest.raises(ValueError, match=message):
        embedding.target_dim()


def test_endpoint_drops_credentials_query_and_trailing_slash(openai_settings, monkeypatch):
    monkeypatch.setattr(settings, "embedding_api_base", "https://user:pw@emb.example.test:8443/v1/?api-key=k")
    assert embedding.endpoint() == "https://emb.example.test:8443/v1"
    assert "pw" not in embedding.model_key() and "api-key" not in embedding.model_key()
    assert embedding.target_dim() == DIM


def test_the_cache_key_names_the_endpoint_model_and_prefixes(openai_settings, monkeypatch):
    key = embedding.model_key()
    assert "emb.example.test" in key and "text-embed-small" in key
    assert "sk-secret" not in key and "pw" not in key
    monkeypatch.setattr(settings, "embedding_document_prefix", "search_document: ")
    assert embedding.model_key() != key


# ── requests ─────────────────────────────────────────────────────────────────


def test_documents_are_batched_prefixed_and_reordered_by_index(openai_settings, monkeypatch):
    monkeypatch.setattr(settings, "embedding_batch_size", 2)
    monkeypatch.setattr(settings, "embedding_document_prefix", "search_document: ")
    provider = Provider()
    vectors_out = _backend(provider).embed_documents(["a", "b", "c"])

    assert [provider.inputs(0), provider.inputs(1)] == [
        ["search_document: a", "search_document: b"], ["search_document: c"],
    ]
    assert vectors_out == [_vector(f"search_document: {t}") for t in "abc"]
    req = provider.requests[0]
    assert str(req.url) == "https://emb.example.test:8443/v1/embeddings?x=1"
    assert req.headers["authorization"] == "Bearer sk-secret-value"
    assert json.loads(req.content)["model"] == "text-embed-small"


def test_queries_get_their_own_prefix(openai_settings, monkeypatch):
    monkeypatch.setattr(settings, "embedding_query_prefix", "search_query: ")
    provider = Provider()
    assert _backend(provider).embed_query("hello") == _vector("search_query: hello")
    assert provider.inputs() == ["search_query: hello"]


def test_no_key_sends_no_authorization_header(openai_settings, monkeypatch):
    """A local Ollama or vLLM needs no key; an empty bearer would be refused by some."""
    monkeypatch.setattr(settings, "embedding_api_key", "")
    provider = Provider()
    _backend(provider).embed_query("x")
    assert "authorization" not in provider.requests[0].headers


def test_a_wrong_width_is_refused_not_stored(openai_settings):
    with pytest.raises(EmbeddingProviderError, match="16-dimensional.*EMBEDDING_DIMENSIONS is 8"):
        _backend(Provider(dim=16)).embed_documents(["x"])


def test_busy_provider_is_retried_honouring_retry_after(openai_settings):
    sleeps = openai_settings
    provider = Provider(replies=[429, "down"])
    assert _backend(provider).embed_documents(["x"]) == [_vector("x")]
    assert len(provider.requests) == 3
    assert sleeps == [1.0, 4.0]   # Retry-After, then exponential backoff


def test_a_client_error_is_not_retried_and_hides_the_key(openai_settings):
    provider = Provider(replies=[401])
    with pytest.raises(EmbeddingProviderError) as exc:
        _backend(provider).embed_documents(["x"])
    assert len(provider.requests) == 1
    assert "401" in str(exc.value) and "sk-secret" not in str(exc.value) and "pw@" not in str(exc.value)


def test_a_search_gets_one_attempt(openai_settings):
    provider = Provider(replies=[503])
    with pytest.raises(EmbeddingProviderError):
        _backend(provider).embed_query("x")
    assert len(provider.requests) == 1


def test_a_failure_cools_down_before_the_next_request(openai_settings, monkeypatch):
    """An outage must cost one timeout, not one per write, search and backfilled post."""
    clock = [1000.0]
    monkeypatch.setattr(embedding.time, "monotonic", lambda: clock[0])
    provider = Provider(replies=["down"])
    backend = _backend(provider)
    with pytest.raises(EmbeddingProviderError):
        backend.embed_query("x")
    with pytest.raises(EmbeddingProviderError, match="unavailable"):
        backend.embed_documents(["y"])
    assert len(provider.requests) == 1

    clock[0] += 61
    assert backend.embed_query("x") == _vector("x")


# ── end to end through the vector store ─────────────────────────────────────


@pytest.mark.asyncio
async def test_the_vector_table_is_sized_by_the_configured_dimension_and_search_works(
    openai_settings, monkeypatch,
):
    monkeypatch.setattr(settings, "embedding_enabled", True)
    provider = Provider()
    backend = _backend(provider)
    monkeypatch.setattr(embedding, "get_backend", lambda: backend)
    await database.init_db()
    assert database.VEC_ENABLED

    async with aiosqlite.connect(settings.database_path) as db:
        db.row_factory = aiosqlite.Row
        await vectors.load_extension(db)
        async with db.execute("SELECT sql FROM sqlite_master WHERE name = 'vec_chunks'") as cur:
            assert f"FLOAT[{DIM}]" in (await cur.fetchone())[0]
        async with db.execute("SELECT model_id, dim FROM embedding_state WHERE id = 1") as cur:
            state = await cur.fetchone()
        assert (state["model_id"], state["dim"]) == (embedding.model_key(), DIM)

        post = await service.create_post(db, PostCreate(
            title="Remote", content=f"## Section\n{LONG_SECTION}", tags=["dev"],
        ))
        assert provider.requests, "the write embedded through the provider"
        # The chunk's embed text is what the provider saw; querying with it
        # must rank the post first (the fake vectors are exact per text).
        embedded_text = provider.inputs()[0]
        hits = await vectors.semantic_search(db, embedded_text, limit=5)
        assert hits and hits[0][0] == post.id

        report = await status.embedding_status(db, 2)
    assert report.provider == "openai"
    assert report.endpoint == "https://emb.example.test:8443/v1"
    assert report.dimension == DIM and report.model_size_mb is None
    assert "sk-secret" not in report.model_dump_json()


@pytest.mark.asyncio
async def test_a_provider_outage_never_blocks_a_write(openai_settings, monkeypatch):
    monkeypatch.setattr(settings, "embedding_enabled", True)
    backend = _backend(Provider(replies=["down", "down", "down"]))
    monkeypatch.setattr(embedding, "get_backend", lambda: backend)
    await database.init_db()
    async with aiosqlite.connect(settings.database_path) as db:
        db.row_factory = aiosqlite.Row
        await vectors.load_extension(db)
        post = await service.create_post(db, PostCreate(
            title="Offline", content=f"## Section\n{LONG_SECTION}", tags=["dev"],
        ))
        assert (await service.get_post(db, post.id)).title == "Offline"
        assert post.id in await vectors.unembedded_post_ids(db)   # the backfill catches it up later


@pytest.mark.asyncio
async def test_an_incomplete_remote_config_disables_semantic_search_at_startup(openai_settings, monkeypatch, caplog):
    monkeypatch.setattr(settings, "embedding_enabled", True)
    monkeypatch.setattr(settings, "embedding_dimensions", 0)
    with caplog.at_level("WARNING"):
        await database.init_db()
    assert not database.VEC_ENABLED
    assert "EMBEDDING_DIMENSIONS" in caplog.text
