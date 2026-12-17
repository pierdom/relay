"""Refile — `POST /folders/refile` and the `refile_posts` MCP tool move posts
into the folder their tags call for now, on demand (relay files a post only at
creation). A dry run by default; full access only; a pure file move."""
from __future__ import annotations

import base64
import os
import subprocess

os.environ.setdefault("API_KEY", "test-key")

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from relay import database, history, mcp_server, vault
from relay.config import settings
from relay.main import app

AUTH = {"Authorization": "Bearer test-key"}
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nhello").decode()


@pytest.fixture(autouse=True)
def _reset_probe():
    history.reset_state_for_tests()
    yield
    history.reset_state_for_tests()


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setattr(settings, "history_enabled", True)  # conftest turns it off
    await database.init_db()
    await history.init()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _create(client, title, tags, content="body") -> dict:
    r = await client.post("/posts", json={"title": title, "content": content, "tags": tags}, headers=AUTH)
    assert r.status_code == 201, r.text
    return r.json()


async def _folder(client, pid) -> str:
    return (await client.get(f"/posts/{pid}", headers=AUTH)).json()["folder"]


def _log() -> list[str]:
    r = subprocess.run(
        ["git", f"--git-dir={settings.history_dir}", f"--work-tree={settings.vault_path}", "log", "--format=%s"],
        capture_output=True, text=True, check=True,
    )
    return r.stdout.splitlines()


async def _refile(client, **body):
    r = await client.post("/folders/refile", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.asyncio
async def test_a_new_domain_dry_run_reports_and_a_real_run_moves(client, monkeypatch):
    p = await _create(client, "Olimar master note", ["olimar", "profile"])
    keep = await _create(client, "Plain dev note", ["dev", "reference"])
    assert await _folder(client, p["id"]) == "Inbox"  # olimar wasn't a domain yet
    path = vault.abspath("Inbox/Olimar master note.md")
    before = path.read_bytes()
    monkeypatch.setattr(settings, "relay_domains", settings.relay_domains + ",olimar")

    dry = await _refile(client)
    assert dry["dry_run"] is True
    assert [(m["id"], m["from_folder"], m["to_folder"]) for m in dry["moves"]] == [(p["id"], "Inbox", "Olimar")]
    assert dry["checked"] == 2  # the master document is not considered
    assert await _folder(client, p["id"]) == "Inbox"
    commits = len(_log())

    done = await _refile(client, dry_run=False)
    assert done["dry_run"] is False and [m["id"] for m in done["moves"]] == [p["id"]]
    moved = (await client.get(f"/posts/{p['id']}", headers=AUTH)).json()
    assert moved["folder"] == "Olimar" and moved["title"] == "Olimar master note"
    assert moved["updated_at"] == p["updated_at"]  # a move is not an edit
    assert (vault.vault_dir() / "Olimar" / "Olimar master note.md").read_bytes() == before  # bytes untouched
    assert not path.exists()
    assert await _folder(client, keep["id"]) == "Dev"
    assert _log()[0] == "refile: 1 post(s)" and len(_log()) == commits + 1
    folders = {f["folder"]: f["count"] for f in (await client.get("/folders", headers=AUTH)).json()["folders"]}
    assert folders.get("Olimar") == 1 and "Inbox" not in folders

    again = await _refile(client, dry_run=False)
    assert again["moves"] == [] and len(_log()) == commits + 1  # nothing to do, no empty commit


@pytest.mark.asyncio
async def test_a_retag_out_of_a_real_folder_is_refiled(client):
    p = await _create(client, "Connettori", ["homelab", "reference"])
    assert await _folder(client, p["id"]) == "Homelab"
    r = await client.patch(f"/posts/{p['id']}", json={"tags": ["finance", "reference"]}, headers=AUTH)
    assert r.json()["folder"] == "Homelab"  # a retag alone never moves a real folder's post
    done = await _refile(client, dry_run=False)
    assert [(m["from_folder"], m["to_folder"]) for m in done["moves"]] == [("Homelab", "Finance")]
    assert await _folder(client, p["id"]) == "Finance"


@pytest.mark.asyncio
async def test_ids_limit_the_run_and_an_unknown_id_moves_nothing(client):
    a = await _create(client, "A", ["dev"])
    b = await _create(client, "B", ["dev"])
    for p in (a, b):
        await client.patch(f"/posts/{p['id']}", json={"tags": ["finance"]}, headers=AUTH)

    r = await client.post("/folders/refile", json={"ids": [a["id"], 9999], "dry_run": False}, headers=AUTH)
    assert r.status_code == 404
    assert await _folder(client, a["id"]) == "Dev"

    done = await _refile(client, ids=[a["id"], 0], dry_run=False)
    assert [m["id"] for m in done["moves"]] == [a["id"]] and done["checked"] == 1  # #0 is never a candidate
    assert await _folder(client, a["id"]) == "Finance" and await _folder(client, b["id"]) == "Dev"
    assert (await client.get("/posts/0", headers=AUTH)).json()["folder"] == ""


@pytest.mark.asyncio
async def test_a_name_taken_in_the_target_folder_is_blocked_not_renamed(client):
    await _create(client, "Notes", ["finance"])
    p = await _create(client, "Notes", ["dev"])  # same title, another folder
    await client.patch(f"/posts/{p['id']}", json={"tags": ["finance"]}, headers=AUTH)
    done = await _refile(client, dry_run=False)
    assert done["moves"] == []
    assert [(m["id"], m["to_folder"]) for m in done["blocked"]] == [(p["id"], "Finance")]
    after = (await client.get(f"/posts/{p['id']}", headers=AUTH)).json()
    assert after["folder"] == "Dev" and after["title"] == "Notes"


@pytest.mark.asyncio
async def test_own_attachments_follow_and_still_resolve_shared_ones_stay(client):
    for name in ("own.png", "shared.png"):
        r = await client.post("/attachments", json={"filename": name, "data": PNG, "tags": ["dev"]}, headers=AUTH)
        assert r.status_code == 201, r.text
    p = await _create(client, "Diagram", ["dev"], content="![[own.png]] ![[shared.png]]")
    await _create(client, "Other", ["dev"], content="![[shared.png]]")
    await client.patch(f"/posts/{p['id']}", json={"tags": ["gaming"]}, headers=AUTH)  # no Gaming/ yet
    assert (await client.get("/attachments/own.png", headers=AUTH)).status_code == 200  # builds the dir cache

    await _refile(client, dry_run=False)
    root = vault.vault_dir()
    assert (root / "Gaming" / "assets" / "own.png").is_file()
    assert (root / "Dev" / "assets" / "shared.png").is_file()
    # A brand-new assets/ dir must be visible at once (the cached dir list once hid it).
    assert (await client.get("/attachments/own.png", headers=AUTH)).status_code == 200


@pytest.mark.asyncio
async def test_a_scoped_or_read_only_key_cannot_refile(client, monkeypatch):
    monkeypatch.setattr(settings, "api_keys", "news-agent:sk-news,ro:sk-ro")
    monkeypatch.setattr(settings, "api_key_scopes", "news-agent:write:news,ro:read")
    for key in ("sk-news", "sk-ro"):
        r = await client.post("/folders/refile", json={}, headers={"Authorization": f"Bearer {key}"})
        assert r.status_code == 403, key


@pytest.mark.asyncio
async def test_the_mcp_tool_dry_runs_by_default(client, mcp_auth_context):
    p = await _create(client, "Tool note", ["dev"])
    await client.patch(f"/posts/{p['id']}", json={"tags": ["music"]}, headers=AUTH)
    with mcp_auth_context():
        names = {t.name for t in await mcp_server.mcp.list_tools()}
        assert "refile_posts" in names
        dry = await mcp_server.refile_posts()
        assert dry["dry_run"] is True and [m["to_folder"] for m in dry["moves"]] == ["Music"]
        assert await _folder(client, p["id"]) == "Dev"
        done = await mcp_server.refile_posts(ids=[p["id"]], dry_run=False)
    assert done["moves"][0]["id"] == p["id"]
    assert await _folder(client, p["id"]) == "Music"


@pytest.mark.asyncio
async def test_the_watcher_sees_a_refile_as_relays_own_write(client, monkeypatch):
    """The move lands on disk while the watcher runs: its event for the new path
    and the old one must both read as relay's own — no re-stamped id, no
    delete, no extra commit."""
    from relay import watcher

    p = await _create(client, "Watched", ["dev"])
    await client.patch(f"/posts/{p['id']}", json={"tags": ["radio"]}, headers=AUTH)
    await _refile(client, dry_run=False)
    commits = len(_log())
    root = vault.vault_dir()
    await watcher._reconcile([str(root / "Radio" / "Watched.md"), str(root / "Dev" / "Watched.md")])
    after = (await client.get(f"/posts/{p['id']}", headers=AUTH)).json()
    assert after["folder"] == "Radio" and after["id"] == p["id"]
    assert len(_log()) == commits
