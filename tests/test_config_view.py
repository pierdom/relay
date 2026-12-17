"""`GET /config` — the read-only configuration view (relay/config_view.py):
every server setting, grouped, with where its value came from. Secrets never
leave the process; full access only."""
from __future__ import annotations

import os

os.environ.setdefault("API_KEY", "test-key")

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from relay import config_view
from relay.config import Settings, settings
from relay.main import app

AUTH = {"Authorization": "Bearer test-key"}


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def _rows(body: dict) -> dict[str, dict]:
    return {s["name"]: s for g in body["groups"] for s in g["settings"]}


def test_every_setting_is_catalogued_or_deliberately_hidden():
    """A new field in Settings must be placed in a group (or hidden on purpose),
    or the view silently stops covering the configuration."""
    fields = set(Settings.model_fields)
    placed = set(config_view.CATALOGUE) | config_view.HIDDEN
    assert fields - placed == set(), f"settings missing from config_view.CATALOGUE: {sorted(fields - placed)}"
    assert placed - fields == set(), f"config_view names settings that don't exist: {sorted(placed - fields)}"
    assert not set(config_view.CATALOGUE) & config_view.HIDDEN
    assert {s.group for s in config_view.CATALOGUE.values()} == set(config_view.GROUPS)


def test_rows_are_named_by_their_environment_variable():
    assert config_view.env_name("api_keys") == "RELAY_API_KEYS"
    assert config_view.env_name("vault_path") == "RELAY_VAULT_PATH"
    assert config_view.env_name("relay_domains") == "RELAY_DOMAINS"
    assert config_view.env_name("default_ttl_hours") == "DEFAULT_TTL_HOURS"


@pytest.mark.asyncio
async def test_secrets_never_leave_the_process(client, monkeypatch):
    secrets = {
        "embedding_api_key": "sk-embed-zq9x-1",
        "oidc_client_secret": "oidc-zq9x-2",
        "session_secret": "session-zq9x-3",
        "api_keys": "olimar:sk-olimar-zq9x-4,diag:sk-diag-zq9x-5",
    }
    for field, value in secrets.items():
        monkeypatch.setattr(settings, field, value)
    r = await client.get("/config", headers=AUTH)
    assert r.status_code == 200, r.text
    assert "zq9x" not in r.text and "test-key" not in r.text, "a secret reached the response"

    rows = _rows(r.json())
    for name in ("API_KEY", "EMBEDDING_API_KEY", "OIDC_CLIENT_SECRET", "SESSION_SECRET"):
        assert rows[name]["secret"] and rows[name]["value"] is None and rows[name]["default"] is None
        assert rows[name]["is_set"] is True, name
    # The key names are identities (commit authors, updated_by); the keys are the secret.
    assert rows["RELAY_API_KEYS"]["value"] == "olimar, diag"


@pytest.mark.asyncio
async def test_an_unset_secret_says_so(client, monkeypatch):
    monkeypatch.setattr(settings, "embedding_api_key", "")
    rows = _rows((await client.get("/config", headers=AUTH)).json())
    assert rows["EMBEDDING_API_KEY"]["is_set"] is False


@pytest.mark.asyncio
async def test_values_defaults_and_where_they_came_from(client, monkeypatch):
    monkeypatch.setattr(config_view, "STARTUP_FIELDS_SET", frozenset({"relay_domains"}))
    monkeypatch.setattr(settings, "relay_domains", "homelab,olimar")
    rows = _rows((await client.get("/config", headers=AUTH)).json())
    assert rows["RELAY_DOMAINS"]["source"] == "env"
    assert rows["RELAY_DOMAINS"]["value"] == "homelab,olimar"
    assert rows["RELAY_DOMAINS"]["default"] == Settings.model_fields["relay_domains"].default
    assert rows["DEFAULT_TTL_HOURS"]["source"] == "default"
    assert "RELAY_PALETTE" not in rows, "a terminal-UI setting the server doesn't use is shown"


@pytest.mark.asyncio
async def test_a_runtime_change_is_flagged(client, monkeypatch):
    """PATCH /embeddings flips embedding_enabled in memory; the view says the
    value differs from what the process started with (a restart reverts it)."""
    monkeypatch.setattr(config_view, "STARTUP_VALUES", {**config_view.STARTUP_VALUES, "embedding_enabled": False})
    monkeypatch.setattr(settings, "embedding_enabled", True)
    rows = _rows((await client.get("/config", headers=AUTH)).json())
    assert rows["RELAY_EMBEDDING_ENABLED"]["changed_at_runtime"] is True
    assert rows["ATTACHMENT_MAX_MB"]["changed_at_runtime"] is False


@pytest.mark.asyncio
async def test_groups_come_in_display_order(client):
    body = (await client.get("/config", headers=AUTH)).json()
    assert [g["name"] for g in body["groups"]] == list(config_view.GROUPS)


@pytest.mark.asyncio
async def test_restricted_and_read_only_keys_are_refused(client, monkeypatch):
    monkeypatch.setattr(settings, "api_keys", "news-agent:sk-news,ro:sk-ro")
    monkeypatch.setattr(settings, "api_key_scopes", "news-agent:write:news,ro:read")
    for key in ("sk-news", "sk-ro"):
        r = await client.get("/config", headers={"Authorization": f"Bearer {key}"})
        assert r.status_code == 403, key
    assert (await client.get("/config")).status_code == 401
