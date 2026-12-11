"""Byte-ingestion transports for attachments beyond inline base64.

Inline base64 (`add_attachment(data=…)`) is unusable from an MCP client for any
real file: tool-call arguments are model-generated tokens, so the agent would
have to *emit the whole base64 blob itself* — a ~550 KB image is ~750 K chars,
far past what's safely emittable. These two transports let real files reach the
vault without the bytes passing through the model context:

- ``fetch_url()`` — the server GETs a caller-supplied URL (SSRF-guarded on every
  hop including redirects, size-capped, streamed). Cheapest; works whenever the
  file already lives somewhere the server can reach.
- an upload-slot registry (``create_slot`` / ``stage_path`` / ``claim_slot``) —
  the caller POSTs for a short-lived slot, PUTs raw bytes out-of-band, then
  finalizes ``add_attachment(upload_id=…)``. Bytes never touch the tool call.

Both enforce the same ``attachment_max_bytes`` cap the inline path does.
"""
from __future__ import annotations

import ipaddress
import os
import secrets
import shutil
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

import anyio
import httpcore
import httpx

from .config import settings


class FetchError(Exception):
    """A source_url fetch failed (bad scheme, blocked host, network, or too large)."""


# ── source_url fetch ──────────────────────────────────────────────────────────


# "This network": Linux routes 0.x.x.x to the local host.
_THIS_NETWORK = ipaddress.ip_network("0.0.0.0/8")


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        # An IPv4 address tunnelled inside IPv6 (mapped, 6to4, Teredo) is judged as itself.
        embedded = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if embedded is not None and _is_blocked_ip(embedded):
            return True
    elif ip in _THIS_NETWORK:
        return True
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return True
    # Private, CGNAT/Tailscale (100.64/10), ULA, benchmarking and the docker
    # gateway are all non-global. Off by default: the docker gateway typically
    # fronts other services on the host (a proxy's admin UI, an identity
    # provider), and a fetched body is stored and readable back — a full-read
    # SSRF for any write key.
    return not settings.fetch_allow_private and not ip.is_global


def _resolve_guarded(host: str) -> str:
    """Resolve ``host``, reject it if any address is a non-routable / metadata
    address, and return the one address the connection will actually use.

    Callers are already authenticated (bearer / OAuth), so this isn't a full SSRF
    boundary — it's a guard against the classic pivots: the cloud metadata endpoint
    (169.254.169.254), loopback, and other reserved space — and, unless
    ``RELAY_FETCH_ALLOW_PRIVATE`` is on, every non-global address (LAN, docker,
    Tailscale), since what is fetched is stored and readable back.

    This used to be a separate "check the host, then let httpx connect" step (an
    ``event_hooks={"request": ...}`` hook) — but the actual TCP connect
    (httpx -> httpcore -> anyio) performs its *own*, independent DNS resolution
    moments later, so a DNS-rebinding attacker could answer the two lookups
    differently: a safe/public IP for this check, then 127.0.0.1 or
    169.254.169.254 for the real connection. Wiring this function in as
    ``_GuardedNetworkBackend.connect_tcp`` (below) makes the validated lookup and
    the connected-to address the *same* lookup — there's no second, independent
    resolution left to race.
    """
    if not host:
        raise FetchError("source_url has no host")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise FetchError(f"could not resolve source_url host: {host}") from exc
    resolved: list[str] = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _is_blocked_ip(ip):
            raise FetchError(f"source_url host {host} resolves to a blocked address ({ip})")
        resolved.append(str(ip))
    if not resolved:
        raise FetchError(f"could not resolve source_url host: {host}")
    return resolved[0]


class _GuardedNetworkBackend(httpcore.AsyncNetworkBackend):
    """The default anyio backend, except ``connect_tcp`` resolves+validates the
    host itself (via ``_resolve_guarded``) and connects to that exact address,
    instead of handing the hostname to anyio and letting it resolve again.
    """

    def __init__(self) -> None:
        self._inner: httpcore.AsyncNetworkBackend = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: object = None,
    ) -> httpcore.AsyncNetworkStream:
        ip = await anyio.to_thread.run_sync(_resolve_guarded, host)
        return await self._inner.connect_tcp(
            ip, port, timeout=timeout, local_address=local_address, socket_options=socket_options
        )

    async def connect_unix_socket(
        self, path: str, timeout: float | None = None, socket_options: object = None
    ) -> httpcore.AsyncNetworkStream:
        return await self._inner.connect_unix_socket(path, timeout=timeout, socket_options=socket_options)

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _SSRFSafeTransport(httpx.AsyncHTTPTransport):
    """An ``AsyncHTTPTransport`` pinned to ``_GuardedNetworkBackend`` so every
    connection it makes (including redirects, each of which opens a fresh
    connection to its own origin) is guarded at the point it actually connects.
    """

    def __init__(self) -> None:
        super().__init__()
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=httpx.create_ssl_context(),
            network_backend=_GuardedNetworkBackend(),
        )


def _make_client(timeout: float) -> httpx.AsyncClient:
    """httpx client that SSRF-guards every connection it makes, including redirects."""
    return httpx.AsyncClient(timeout=timeout, follow_redirects=True, transport=_SSRFSafeTransport())


def _filename_from_response(url: str, resp: httpx.Response) -> str | None:
    """Best-effort attachment name: Content-Disposition filename, else URL basename."""
    cd = resp.headers.get("content-disposition", "")
    for part in cd.split(";"):
        part = part.strip()
        if part.lower().startswith("filename="):
            name = part[len("filename="):].strip().strip('"')
            if name:
                return unquote(name)
    tail = urlparse(url).path.rsplit("/", 1)[-1]
    return unquote(tail) or None


async def fetch_url(
    url: str, *, max_bytes: int, timeout: float | None = None
) -> tuple[bytes, str | None]:
    """GET ``url`` and return ``(bytes, suggested_filename)``.

    Streams and enforces ``max_bytes`` (both the declared Content-Length and the
    actual byte count). Raises ``FetchError`` on a bad scheme, a blocked host, a
    network/HTTP error, or an over-cap body.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise FetchError("source_url must be an http(s) URL")
    to = settings.attachment_fetch_timeout_seconds if timeout is None else timeout
    try:
        # httpx's timeout is per read; this bounds the whole fetch, so a server
        # dripping a byte per read can't hold one open for max_bytes × timeout.
        with anyio.fail_after(to * 3):
            async with _make_client(to) as client:
                async with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    declared = resp.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise FetchError(
                            f"source_url body exceeds the {settings.attachment_max_mb} MB limit"
                        )
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            raise FetchError(
                                f"source_url body exceeds the {settings.attachment_max_mb} MB limit"
                            )
                        chunks.append(chunk)
                    name = _filename_from_response(url, resp)
    except FetchError:
        raise
    except httpx.HTTPStatusError as exc:
        raise FetchError(f"source_url returned {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise FetchError(f"could not fetch source_url: {exc}") from exc
    except TimeoutError as exc:
        raise FetchError("source_url took too long") from exc
    data = b"".join(chunks)
    if not data:
        raise FetchError("source_url returned an empty body")
    return data, name


# ── presigned upload slots ────────────────────────────────────────────────────


@dataclass
class UploadSlot:
    id: str
    path: Path
    expires_at: float
    ready: bool = False
    owner: str | None = None  # the actor that minted it; only it may fill or claim it


class TooManyUploadSlots(Exception):
    """A key (or everyone together) already holds the maximum of open slots."""


# Each open slot can hold attachment_max_bytes on disk until it expires, so the
# count is what bounds the staging dir: a key minting slots in a loop otherwise
# had no limit at all.
MAX_SLOTS_PER_OWNER = 16
MAX_SLOTS = 64


class UploadRegistry:
    """In-memory registry of presigned upload slots with disk-staged bytes.

    Single-process by design (relay runs one uvicorn worker); the staging dir is
    wiped at startup so an unclaimed slot never lingers. Slots and their files are
    single-use — ``claim_slot`` reads then deletes.
    """

    def __init__(self) -> None:
        self._slots: dict[str, UploadSlot] = {}

    def _dir(self) -> Path:
        d = Path(settings.uploads_dir)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def reset(self) -> None:
        """Drop all slots and wipe staged files (called at startup)."""
        self._slots.clear()
        shutil.rmtree(settings.uploads_dir, ignore_errors=True)

    def purge_expired(self) -> int:
        """Discard expired slots (and their staged files). Returns the count.

        Called opportunistically on ``create_slot`` and periodically from the
        cleanup loop, so an unclaimed slot's bytes don't linger until restart.
        """
        now = time.time()
        stale = [s for s, slot in self._slots.items() if slot.expires_at <= now]
        for sid in stale:
            self._discard(sid)
        return len(stale)

    def _discard(self, upload_id: str) -> None:
        slot = self._slots.pop(upload_id, None)
        if slot is not None:
            try:
                slot.path.unlink()
            except OSError:
                pass

    def create_slot(self, owner: str | None = None) -> UploadSlot:
        self.purge_expired()
        if len(self._slots) >= MAX_SLOTS or (
            sum(1 for s in self._slots.values() if s.owner == owner) >= MAX_SLOTS_PER_OWNER
        ):
            raise TooManyUploadSlots
        upload_id = secrets.token_urlsafe(24)
        slot = UploadSlot(
            id=upload_id,
            path=self._dir() / upload_id,
            expires_at=time.time() + settings.attachment_upload_ttl_seconds,
            owner=owner,
        )
        self._slots[upload_id] = slot
        return slot

    def _live_slot(self, upload_id: str) -> UploadSlot | None:
        slot = self._slots.get(upload_id)
        if slot is None:
            return None
        if slot.expires_at <= time.time():
            self._discard(upload_id)
            return None
        return slot

    def stage_path(self, upload_id: str, owner: str | None = None) -> UploadSlot | None:
        """The live slot for a PUT, or ``None`` if unknown/expired, another key's,
        or already filled (a slot takes one PUT: no swapping the bytes between
        the uploader's PUT and its claim)."""
        slot = self._live_slot(upload_id)
        if slot is None or slot.ready or slot.owner != owner:
            return None
        return slot

    def mark_received(self, upload_id: str) -> None:
        slot = self._slots.get(upload_id)
        if slot is not None:
            slot.ready = True

    def claim_slot(self, upload_id: str, owner: str | None = None) -> bytes | None:
        """Read a ready slot's staged bytes and consume it (single-use).

        Returns ``None`` when the id is unknown/expired, another key's, or
        nothing was PUT yet.
        """
        slot = self._live_slot(upload_id)
        if slot is None or not slot.ready or slot.owner != owner:
            return None
        try:
            data = slot.path.read_bytes()
        except OSError:
            self._discard(upload_id)
            return None
        self._discard(upload_id)
        return data


registry = UploadRegistry()


async def stage_upload(upload_id: str, stream, *, max_bytes: int, owner: str | None = None) -> int:
    """Stream a PUT body to the slot's staging file, enforcing ``max_bytes``.

    ``stream`` is an async byte iterator (Starlette ``request.stream()``). Returns
    the byte count. Raises ``FetchError`` on overflow (staging file cleaned up) or
    ``KeyError`` when the slot is unknown/expired.
    """
    slot = registry.stage_path(upload_id, owner)
    if slot is None:
        raise KeyError(upload_id)
    total = 0
    tmp = slot.path.with_suffix(".part")
    try:
        with open(tmp, "wb") as fh:
            async for chunk in stream:
                total += len(chunk)
                if total > max_bytes:
                    raise FetchError(
                        f"upload exceeds the {settings.attachment_max_mb} MB limit"
                    )
                fh.write(chunk)
        os.replace(tmp, slot.path)
    except BaseException:
        # Only drop the partial temp file. os.replace is atomic, so slot.path is
        # never left half-written; leaving it intact protects a prior good upload
        # from being destroyed by a failed re-PUT to the same slot.
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    registry.mark_received(upload_id)
    return total
