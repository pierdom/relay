"""Folder placement — a post is filed once on create by its first domain tag,
and a tag-less note in Inbox migrates to its domain folder when it gains one.
Real folders stay human-owned; moves only ever go *out of* Inbox."""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("API_KEY", "test-key")

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from relay import database, folders, vault
from relay.auth import require_api_key
from relay.config import settings
from relay.main import app

AUTH = {"Authorization": "Bearer test-key"}


@pytest_asyncio.fixture
async def vault_dir(tmp_path, monkeypatch):
    vp = tmp_path / "vault"
    monkeypatch.setattr(settings, "vault_path", str(vp))
    await database.init_db()
    return vp


@pytest_asyncio.fixture
async def client(vault_dir):
    async def override_auth():
        return None

    app.dependency_overrides[require_api_key] = override_auth
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


def _folder_of(vp: Path, pid: int) -> str:
    """First-level vault folder holding the post whose file carries ``id: pid``."""
    for p in vp.rglob("*.md"):
        if ".relay" in p.parts:
            continue
        meta, _ = vault.read_file(p)
        if meta.get("id") == pid:
            rel = p.relative_to(vp)
            return rel.parts[0] if len(rel.parts) > 1 else ""
    raise AssertionError(f"no file for id {pid}")


# ── pure policy ──────────────────────────────────────────────────────────────


def test_folder_for_policy():
    assert folders.folder_for(0, ["homelab"]) == ""              # master stays at root
    assert folders.folder_for(5, ["homelab"]) == "Homelab"       # first domain tag
    assert folders.folder_for(5, ["dev", "homelab"]) == "Dev"    # priority = first match
    assert folders.folder_for(5, ["news"]) == "Digests"          # series-tag fallback
    assert folders.folder_for(5, []) == folders.INBOX            # unfiled
    assert folders.folder_for(5, ["nope"]) == folders.INBOX      # unknown tag → Inbox


# ── create-time placement ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_files_by_first_domain_tag(client, vault_dir):
    post = (await client.post(
        "/posts", json={"title": "hl note", "content": "x", "tags": ["homelab"]}, headers=AUTH
    )).json()
    assert _folder_of(vault_dir, post["id"]) == "Homelab"


@pytest.mark.asyncio
async def test_create_untagged_lands_in_inbox(client, vault_dir):
    post = (await client.post(
        "/posts", json={"title": "loose note", "content": "x", "tags": []}, headers=AUTH
    )).json()
    assert _folder_of(vault_dir, post["id"]) == folders.INBOX


# ── Inbox → domain move on first tag ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_inbox_note_moves_to_domain_on_first_tag(client, vault_dir):
    post = (await client.post(
        "/posts", json={"title": "drifting", "content": "x", "tags": []}, headers=AUTH
    )).json()
    assert _folder_of(vault_dir, post["id"]) == folders.INBOX

    r = await client.patch(f"/posts/{post['id']}", json={"tags": ["dev"]}, headers=AUTH)
    assert r.status_code == 200
    assert _folder_of(vault_dir, post["id"]) == "Dev"


@pytest.mark.asyncio
async def test_domain_folder_not_moved_on_retag(client, vault_dir):
    # A post already filed in a real folder is human-owned: retagging it must not
    # relocate the file (only Inbox notes migrate).
    post = (await client.post(
        "/posts", json={"title": "stays put", "content": "x", "tags": ["homelab"]}, headers=AUTH
    )).json()
    assert _folder_of(vault_dir, post["id"]) == "Homelab"

    r = await client.patch(f"/posts/{post['id']}", json={"tags": ["dev"]}, headers=AUTH)
    assert r.status_code == 200
    assert _folder_of(vault_dir, post["id"]) == "Homelab"  # unchanged


@pytest.mark.asyncio
async def test_a_full_post_says_which_folder_it_is_filed_in(client, vault_dir):
    # The browser marks a note still waiting in Inbox; full posts (not only
    # summaries) carry the folder for that, on create, read and list alike.
    filed = (await client.post(
        "/posts", json={"title": "filed", "content": "x", "tags": ["homelab"]}, headers=AUTH
    )).json()
    loose = (await client.post("/posts", json={"title": "loose", "content": "x"}, headers=AUTH)).json()
    assert (filed["folder"], loose["folder"]) == ("Homelab", folders.INBOX)
    assert (await client.get(f"/posts/{loose['id']}", headers=AUTH)).json()["folder"] == folders.INBOX
    listed = {p["id"]: p["folder"] for p in (await client.get("/posts", headers=AUTH)).json()["items"]}
    assert listed[filed["id"]] == "Homelab" and listed[loose["id"]] == folders.INBOX


# ── a configurable taxonomy (RELAY_DOMAINS, RELAY_FOLDER_FALLBACKS) ──────────


def test_domains_and_fallbacks_come_from_configuration(monkeypatch):
    monkeypatch.setattr(settings, "relay_domains", "olimar, homelab:Home Lab, finance")
    monkeypatch.setattr(settings, "relay_folder_fallbacks", "digest:Digests, briefing:finance, meta:inbox")
    assert folders.domains() == ["olimar", "homelab", "finance"]
    assert folders.folder_for(5, ["profile", "olimar"]) == "Olimar"       # capitalised by default
    assert folders.folder_for(5, ["homelab"]) == "Home Lab"               # an explicit folder name
    assert folders.folder_for(5, ["dev"]) == folders.INBOX                # no longer a domain
    assert folders.folder_for(5, ["briefing"]) == "Finance"               # fallback to a domain's folder
    assert folders.folder_for(5, ["digest"]) == "Digests"                 # fallback to a folder
    assert folders.folder_for(5, ["meta"]) == folders.INBOX


def test_no_default_fallback_files_into_a_domain_folder():
    """A fallback into a domain folder is a way in for any key that may write the
    fallback tag: `briefing:finance` let a key scoped to homelab+briefing file a
    `briefing`-only post into Finance/ (security audit 2026-12, P-9)."""
    tax = folders.taxonomy()
    assert not set(tax.fallbacks.values()) & {folders.folder_for(5, [d]) for d in folders.domains()}
    assert folders.folder_for(5, ["briefing"]) == folders.INBOX
    assert folders.folder_for(5, ["financial-analyst"]) == folders.INBOX


def test_a_malformed_entry_is_skipped_with_a_warning(monkeypatch, caplog):
    monkeypatch.setattr(settings, "relay_domains", "finance, Bad Tag, ../x:..,finance:Again,dev")
    monkeypatch.setattr(settings, "relay_folder_fallbacks", "digest, news:../up, finance:Digests, digest:Digests")
    with caplog.at_level("WARNING"):
        assert folders.domains() == ["finance", "dev"]
        assert folders.taxonomy().fallbacks == {"digest": "Digests"}
    text = caplog.text
    assert "RELAY_DOMAINS: skipping malformed entry 'Bad Tag'" in text
    assert "duplicate domain 'finance'" in text
    assert "RELAY_FOLDER_FALLBACKS: 'finance' is a domain already" in text


@pytest.mark.asyncio
async def test_a_configured_domain_files_new_posts_and_satisfies_lint(client, vault_dir, monkeypatch):
    monkeypatch.setattr(settings, "relay_domains", settings.relay_domains + ",olimar")
    r = await client.post("/posts", json={"title": "Olimar notes", "content": "x", "tags": ["olimar", "profile"]})
    post = r.json()
    assert _folder_of(vault_dir, post["id"]) == "Olimar"
    report = (await client.get("/lint")).json()
    assert not [i for i in report["items"] if i["rule"] == "missing_domain_tag" and i["post_id"] == post["id"]]
