"""Vault history: a git commit after every write.

The vault is the source of truth, and until now every write to it was
destructive — ``update_post`` replaces the whole body, ``delete_post`` unlinks,
and there is no version field, so a bad reconstruction by one agent silently
overwrote a canonical post with no way back. This module makes each write leave
a recoverable trace, using git rather than a bespoke revisions table so that
``git log`` / ``diff`` / ``revert`` work with no new API surface, and so the
history covers *everything* in the vault — attachments included — not just the
rows relay models as posts.

**Layout.** The repository lives at ``<vault>/.relay/history.git`` with the vault
itself as the work-tree, and every command passes ``--git-dir``/``--work-tree``
explicitly. Deliberately there is **no ``.git`` entry in the vault root**: the
vault is typically a Syncthing folder, and syncing a live object store between
machines is a well-known way to corrupt a repository. ``.relay/`` is already
excluded from Syncthing and invisible to Obsidian, so the history rides along
with the vault's own backups while staying out of every sync path. The ignore
rule for ``.relay/`` lives in the repo's ``info/exclude`` rather than a
``.gitignore``, so no relay bookkeeping file appears in the vault either.

**Failure policy.** History is a safety net, never a gate: every operation here
swallows its errors and logs. A broken or missing git must never fail a write.
If the ``git`` binary is absent the module disables itself after one warning.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import frontmatter
from .config import settings

logger = logging.getLogger(__name__)

# Serialises commits: every commit stages the whole tree (`git add -A`), so two
# concurrent ones would race over the index file and could attribute one change
# to the other's message.
_lock = asyncio.Lock()

# None = not yet probed. Set False once we know git is unusable, so a vault on a
# host without git logs the reason once instead of on every write.
_available: bool | None = None

# Pinned identity so commits never depend on the host's global git config, which
# a container almost certainly lacks.
#
# `core.quotePath=false` is load-bearing, not cosmetic: with the default (true)
# git prints any path containing a non-ASCII byte quoted and octal-escaped —
# "Digests/Digest mattutino \342\200\224 15 agosto.md". `--name-only` output is
# how this module learns a post's path, so every note whose title carries an em
# dash, an arrow, an accent or «» parsed to a path that does not exist, its blob
# read failed, and the post reported *no history at all* — and could not be
# restored. Titles are filenames here, so that was most of a real vault.
#
# The rest is a lockdown, because the work-tree is the vault and the vault is
# written by others (Obsidian, Syncthing peers, agents through attachments). A
# folder carrying its own `.git` becomes a gitlink, and `git add`/`status` then
# run a child git *inside it* that honours that repo's config — a
# `core.fsmonitor=<program>` there ran the program on every relay write. `-c`
# outranks every config file and reaches child gits (GIT_CONFIG_PARAMETERS), so
# nothing a file can say turns any of these back on: no fsmonitor hook, no
# hooks, no submodule recursion, no attributes file from the host.
_IDENTITY_NAME = "relay"
_IDENTITY = (
    "-c", f"user.name={_IDENTITY_NAME}",
    "-c", "user.email=relay@localhost",
    "-c", "core.quotePath=false",
    "-c", "core.fsmonitor=false",
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.attributesFile=/dev/null",
    "-c", "diff.ignoreSubmodules=all",
    "-c", "status.submoduleSummary=false",
    "-c", "submodule.recurse=false",
    "-c", "protocol.allow=never",
)

_TIMEOUT_SECONDS = 30


def _git_dir() -> Path:
    return Path(settings.history_dir)


def is_hidden_relpath(path: str) -> bool:
    """Whether a vault-relative path sits in or is a dot-entry (``.obsidian/…``,
    ``.trash/Note.md``) — never vault content (``vault.is_hidden_path``), so
    never history either: Obsidian's trash keeps a deleted note's id, and a
    delete recorded as ``D Folder/Note.md`` + ``A .trash/Note.md`` read as a
    rename in the changelog."""
    return any(part.startswith(".") for part in PurePosixPath(path).parts)


def _run(*args: str, timeout: int = _TIMEOUT_SECONDS) -> subprocess.CompletedProcess:
    """Run a git command against the vault work-tree. Never raises on a non-zero
    exit — callers decide what a failure means (an empty commit is rc=1)."""
    cmd = [
        "git",
        f"--git-dir={_git_dir()}",
        f"--work-tree={settings.vault_path}",
        *_IDENTITY,
        *args,
    ]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


_POST_SUBJECT_RE = re.compile(r"^post (\d+) ")


def highest_post_id() -> int:
    """The highest id any ``post <id> …`` commit names, 0 without history.

    What ``.relay/last_id`` is recovered from when it is lost: a deleted post's
    id survives only here. A note created and deleted outside relay never had
    such a commit, so this is a floor, not the exact mark.
    """
    if not _probe() or not (_git_dir() / "HEAD").exists():
        return 0
    got = _run("log", "--format=%s")
    if got.returncode:
        return 0
    return max(
        (int(m.group(1)) for line in got.stdout.splitlines() if (m := _POST_SUBJECT_RE.match(line))),
        default=0,
    )


def enabled() -> bool:
    return bool(settings.history_enabled) and _available is not False


def _probe() -> bool:
    """Whether history can run at all: turned on, and a git binary on PATH."""
    global _available
    if not settings.history_enabled:
        return False
    if _available is None:
        _available = shutil.which("git") is not None
        if not _available:
            logger.warning(
                "RELAY_HISTORY_ENABLED is on but no `git` binary is available — "
                "vault history is disabled. Writes are unaffected."
            )
    return _available


async def git_version() -> str | None:
    """The git version string, or ``None`` when the binary is unavailable.

    Reported by ``/status`` so a deployment missing git — which silently disables
    vault history — is visible without reading container logs.
    """
    if shutil.which("git") is None:
        return None

    def _read() -> str | None:
        got = subprocess.run(
            ["git", "--version"], capture_output=True, text=True, timeout=_TIMEOUT_SECONDS
        )
        if got.returncode:
            return None
        # "git version 2.47.3" -> "2.47.3"
        return got.stdout.strip().removeprefix("git version ").strip() or None

    try:
        return await asyncio.to_thread(_read)
    except (OSError, subprocess.SubprocessError):
        return None


def _init_sync() -> bool:
    """Create the history repo if absent and stamp the ignore rule. Idempotent."""
    git_dir = _git_dir()
    if not (git_dir / "HEAD").exists():
        git_dir.parent.mkdir(parents=True, exist_ok=True)
        created = subprocess.run(
            ["git", "init", "--quiet", "--bare", str(git_dir)],
            capture_output=True, text=True, timeout=_TIMEOUT_SECONDS,
        )
        if created.returncode:
            logger.warning("Could not create the vault history repo: %s", created.stderr.strip())
            return False
        # A bare repo refuses a work-tree; this is the one setting that makes the
        # detached git-dir + explicit work-tree layout legal.
        subprocess.run(
            ["git", f"--git-dir={git_dir}", "config", "core.bare", "false"],
            capture_output=True, text=True, timeout=_TIMEOUT_SECONDS,
        )
    # In info/exclude, not a .gitignore: keeps relay's bookkeeping out of the
    # vault. Every dot-entry, not just .relay/ (see is_hidden_relpath).
    info = git_dir / "info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "exclude").write_text(".relay/\n.*\n", encoding="utf-8")
    # info/attributes outranks a `.gitattributes` in the vault (excluded from
    # tracking, but git still reads it): `* working-tree-encoding=UTF-16` there
    # made every `git add` fail and history silently stopped, and a filter or
    # diff driver must never be selectable by vault content.
    (info / "attributes").write_text(
        "* !working-tree-encoding !filter !diff !merge !text !eol !ident\n", encoding="utf-8"
    )
    return True


def _untrack_hidden_sync() -> int:
    """Drop dot-entries an older exclude rule let into the index (the files
    stay on disk). Returns how many were untracked."""
    hidden = [p for p in _run("ls-files", "-z").stdout.split("\0") if p and is_hidden_relpath(p)]
    for i in range(0, len(hidden), 200):
        _run("rm", "--cached", "--quiet", "--ignore-unmatch", "--", *hidden[i : i + 200])
    return len(hidden)


def _commit_sync(message: str, author: str | None = None) -> bool:
    """Stage the whole vault and commit. True if a commit was actually created.

    ``author`` (``"Name <email>"``, relay #198, B-7) sets git's own
    ``--author`` field — who the change is really from — while the committer
    stays the pinned ``relay <relay@localhost>`` identity (``_IDENTITY``)
    regardless: relay always did the actual commit, but a specific agent or
    human may be who it's from. ``None`` (the TTL sweep, external-edit
    batches — nothing a specific actor did) leaves both as ``relay``,
    unchanged from before this feature.
    """
    staged = _run("add", "-A")
    if staged.returncode:
        logger.warning("Vault history: staging failed — %s", staged.stderr.strip())
        return False
    message = _clean_line(message) or "relay"
    args = (
        ("commit", "-m", message) if author is None else ("commit", f"--author={_clean_line(author)}", "-m", message)
    )
    done = _run(*args)
    if done.returncode == 0:
        return True
    # rc=1 with a clean tree is the normal "nothing changed" case, not an error:
    # a no-op update, or a write the previous commit already captured.
    if "nothing to commit" in done.stdout or "nothing added to commit" in done.stdout:
        return False
    logger.warning("Vault history: commit failed — %s", (done.stderr or done.stdout).strip())
    return False


async def init() -> None:
    """Prepare the history repo and capture the vault's current state.

    Called once from the app lifespan. The first run on an existing vault makes a
    single ``vault: initial import`` commit — the baseline every later diff is
    taken against.
    """
    if not _probe():
        return
    async with _lock:
        try:
            if not await asyncio.to_thread(_init_sync):
                return
            if await asyncio.to_thread(_untrack_hidden_sync):
                await asyncio.to_thread(_commit_sync, "history: stop tracking hidden files")
            if await asyncio.to_thread(_commit_sync, "vault: initial import"):
                logger.info("Vault history initialised at %s", _git_dir())
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("Vault history unavailable: %s", exc)


async def commit(message: str, *, author: str | None = None) -> bool:
    """Commit the vault's current state. Returns whether anything was recorded.

    ``author`` (relay #198, B-7): see ``_commit_sync``'s docstring.

    Safe to call from any write path: it never raises and never blocks the event
    loop (git runs in a worker thread).
    """
    if not _probe():
        return False
    async with _lock:
        try:
            return await asyncio.to_thread(_commit_sync, message, author)
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("Vault history: commit skipped — %s", exc)
            return False


def reset_state_for_tests() -> None:
    """Forget the cached git probe (tests toggle the setting between cases)
    and the deletions scan."""
    global _available
    _available = None
    _deletions_cache.clear()


# ── reading history back out ─────────────────────────────────────────────────
#
# Git keys history by *path*; relay keys posts by *id*, and a post's path changes
# when its title does and disappears when it's deleted. Everything below exists to
# bridge that gap safely.

# Record/field separators: a subject line can contain anything printable, so the
# parser keys on control characters rather than a punctuation convention.
_RS, _FS = "\x1e", "\x1f"
_SHA_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
# Control characters never reach a commit: titles from vault filenames aren't
# sanitized the way API titles are, and a \x1e/\x1f in a subject shifted the
# parsed fields — hiding the commit from /changes and the deleted list, and
# once handing git an argument of the subject's choosing.
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _clean_line(text: str) -> str:
    return _CONTROL_RE.sub(" ", text).strip()


_C_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def _unquote_path(path: str) -> str:
    """A path as git printed it, back to the real name.

    `core.quotePath=false` only stops git escaping bytes above 0x7f. A name
    holding `"`, `\\` or a control character is still printed C-quoted
    (`"Said \\"hi\\".md"`), which matched no file: such a note had no revisions,
    no deleted-list entry, no restore and no /changes rows (security audit
    2026-12, P-10). Relay never names a file that way; a shell or another
    sync client can. Anything not wrapped in quotes is returned as is.
    """
    if len(path) < 2 or path[0] != '"' or path[-1] != '"':
        return path
    out = bytearray()
    body, i = path[1:-1], 0
    while i < len(body):
        ch = body[i]
        if ch != "\\" or i + 1 == len(body):
            out += ch.encode("utf-8")
            i += 1
            continue
        nxt = body[i + 1]
        if nxt in _C_ESCAPES:
            out.append(_C_ESCAPES[nxt])
            i += 2
        elif body[i + 1:i + 4].isdigit() and len(body[i + 1:i + 4]) == 3:
            out.append(int(body[i + 1:i + 4], 8) & 0xFF)
            i += 4
        else:  # not an escape git writes — keep it literally
            out += ch.encode("utf-8")
            i += 1
    return out.decode("utf-8", errors="surrogateescape")
# `%an`/`%ae` are the git *author* (see `_commit_sync`'s `--author`), not
# `%cn`/`%ce` (the pinned `relay` committer). A revision carries the name only;
# the changelog below also keeps the email.
_LOG_FORMAT = f"{_RS}%H{_FS}%aI{_FS}%an{_FS}%s"
_COMMITS_LOG_FORMAT = f"{_RS}%H{_FS}%aI{_FS}%an{_FS}%ae{_FS}%s"


@dataclass(frozen=True)
class Revision:
    """One commit that touched a post's file, with the path *as of that commit*."""

    sha: str
    when: str
    message: str
    path: str
    author: str | None = None   # see `actor_name`

    @property
    def short_sha(self) -> str:
        return self.sha[:7]


def actor_name(author_name: str) -> str | None:
    """Who made a write, or ``None`` for relay's own pinned identity — a commit
    with no explicit ``--author`` (TTL sweep, external-edit batch) had no
    specific actor (relay #198, B-7)."""
    return None if author_name == _IDENTITY_NAME else author_name


def _parse_log(out: str) -> list[Revision]:
    """Parse `git log --name-only` output into (commit, path) pairs."""
    revisions: list[Revision] = []
    sha = when = author = message = ""
    for line in out.split("\n"):
        if line.startswith(_RS):
            # A header that doesn't parse (a separator inside an author name)
            # drops that commit's paths rather than filing them under the last.
            parts = line[1:].split(_FS)
            sha, when, author, message = parts if len(parts) == 4 else ("", "", "", "")
            continue
        path = _unquote_path(line.strip())
        # --name-only prints one line per path touched; the pathspec filter means
        # only the post's own file appears, so the first is the one we want.
        if path and sha and not any(r.sha == sha for r in revisions):
            revisions.append(Revision(sha=sha, when=when, message=message, path=path, author=actor_name(author)))
    return revisions


def _historical_paths_sync(post_id: int) -> list[str]:
    """Paths a post's file has occupied, found by content rather than by name.

    The pickaxe reports the commits where that front-matter line appeared or
    vanished — i.e. where the file was created and where it was deleted — which
    gives a path for a post that no longer exists without depending on relay's
    commit-message convention holding.

    `-G` with an anchored regex, not `-S` with a literal: `-S"id: 2"` also matches
    `id: 21` (substring), which would drag an unrelated post's paths in. The id
    check in `_revisions_sync` would still filter them, but only after walking
    their history for nothing. Note the flag and its value must be **one** argv
    element — `["-G", regex]` and `"-G regex"` both silently match nothing.
    """
    got = _run("log", f"-G^id: {post_id}$", "--format=" + _LOG_FORMAT, "--name-only")
    if got.returncode:
        return []
    seen: list[str] = []
    for rev in _parse_log(got.stdout):
        if rev.path not in seen:
            seen.append(rev.path)
    return seen


def _blob_sync(sha: str, path: str) -> str | None:
    got = _run("show", f"{sha}:{path}")
    return got.stdout if got.returncode == 0 else None


def _post_id_of(sha: str, path: str) -> int | None:
    text = _blob_sync(sha, path)
    if text is None:
        return None
    try:
        meta, _ = frontmatter.parse(text)
    except Exception:  # a malformed or half-written revision is simply not a match
        return None
    pid = meta.get("id")
    return pid if isinstance(pid, int) else None


def _revisions_sync(post_id: int, current_path: str | None, limit: int) -> list[Revision]:
    if current_path:
        # The post still exists, so --follow walks the rename chain correctly.
        candidates = _parse_log(
            _run("log", "--follow", "--format=" + _LOG_FORMAT, "--name-only", "--", current_path).stdout
        )
    else:
        # Deleted. --follow must NOT be used here: with no path at HEAD, git's
        # rename detection latches onto an unrelated file and walks *its* history,
        # which would list another post's revisions under this id. Plain log over
        # every path this post is known to have occupied stays clean.
        paths = _historical_paths_sync(post_id)
        if not paths:
            return []
        candidates = _parse_log(
            _run("log", "--format=" + _LOG_FORMAT, "--name-only", "--", *paths).stdout
        )

    # Verify each revision really belongs to this post. Titles are filenames, so a
    # deleted note's path can later be reused by a different post; without this a
    # restore could write another post's body under this id.
    out: list[Revision] = []
    for rev in candidates:
        if len(out) >= limit:
            break
        if _post_id_of(rev.sha, rev.path) == post_id:
            out.append(rev)
    return _truncate_at_creation(out, post_id)


def _truncate_at_creation(revs: list[Revision], post_id: int) -> list[Revision]:
    """Cut the history at this post's own creation.

    Ids are no longer reused (``vault.allocate_id`` keeps a high-water mark in
    ``.relay/last_id``), but a vault that predates that counter can still hold two
    posts that took the same id and title in turn — and thus the same *path*, so
    a walk back through the delete lands in the previous occupant's revisions,
    which carry the same front-matter id. Restoring one would overwrite the live
    post with a stranger's body.

    A post's history starts at its `post <id> create:` commit; anything older
    belongs to a previous holder of that id. Posts that predate history, or that
    were created externally and indexed by the watcher, have no such commit — the
    list is then returned unchanged, which is the best that can be said about them.
    """
    marker = f"post {post_id} create:"
    for i, rev in enumerate(revs):
        if rev.message.startswith(marker):
            return revs[: i + 1]
    return revs


async def revisions(post_id: int, *, current_path: str | None, limit: int = 20) -> list[Revision]:
    """Commits that touched this post's file, newest first."""
    if not _probe():
        return []
    try:
        return await asyncio.to_thread(_revisions_sync, post_id, current_path, limit)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Vault history: could not read revisions — %s", exc)
        return []


@dataclass(frozen=True)
class Deletion:
    """A post's file disappearing in one commit, with the id it carried."""

    post_id: int
    title: str
    sha: str        # the last commit where the file still existed — restorable
    when: str       # when it was *deleted*, from the delete commit
    message: str
    path: str
    reason: str     # "deleted" | "expiry" | "external"


def _classify(message: str) -> str:
    """Why the file went away, read off the commit relay wrote for it.

    Three paths reach this, and a reader cares which: an explicit
    `delete_post` (`post <id> delete: …`), the TTL sweep (`ttl expiry: N
    post(s)` — note it carries **no ids**, which is why deletions are found by
    diff rather than by parsing messages), and a human deleting the note in
    Obsidian, which the watcher records as an external change. That last one is
    the case a recovery view most exists for.
    """
    if message.startswith("ttl expiry"):
        return "expiry"
    if re.match(r"^post \d+ delete:", message):
        return "deleted"
    return "external"


def _parse_log_paths(out: str) -> list[tuple[str, str, str, list[str]]]:
    """Like `_parse_log`, but keeps **every** path a commit touched.

    `_parse_log` deliberately keeps only the first — its callers filter by
    pathspec, so a commit has one interesting path. A TTL sweep removes several
    files in one commit, so here they all matter.
    """
    out_rows: list[tuple[str, str, str, list[str]]] = []
    sha = when = message = ""
    paths: list[str] = []
    for line in out.split("\n"):
        if line.startswith(_RS):
            if sha:
                out_rows.append((sha, when, message, paths))
            parts = line[1:].split(_FS)
            sha, when, _author, message = parts if len(parts) == 4 else ("", "", "", "")
            paths = []
            continue
        path = _unquote_path(line.strip())
        if path and sha:
            paths.append(path)
    if sha:
        out_rows.append((sha, when, message, paths))
    return out_rows


@dataclass(frozen=True)
class CommitPaths:
    """One commit, with every path it touched (any extension — callers
    filter) and how (`A`/`M`/`D`).

    Distinct from `Revision`/`_parse_log_paths`: those two track one known
    path (or every path with no status), which is enough for "this post's
    history" and "what got deleted". Building a changelog of *every* post
    across *every* commit (relay #198, N-4) needs to tell an add/edit from a
    removal without a second `--diff-filter` pass, hence `--name-status`.
    """

    sha: str
    when: str
    message: str
    changes: list[tuple[str, str]]   # (status, path)
    # Git's real `--author` (relay #198, B-7) — "relay" (`_IDENTITY`'s pinned
    # name) when the commit carried no explicit `--author`, i.e. no specific
    # actor made this write (TTL sweep, external-edit batch). `changes._ingest`
    # is what turns that "relay" sentinel into a `NULL` `changes.author`.
    author_name: str = _IDENTITY_NAME
    author_email: str = "relay@localhost"


def _parse_commits(out: str) -> list[CommitPaths]:
    """Parse `git log --name-status` output, oldest-first input expected
    (pass `--reverse` to git) — the changelog assigns sequence numbers in
    commit order, so callers should feed commits in that order."""
    out_rows: list[CommitPaths] = []
    sha = when = message = ""
    author_name = author_email = ""
    changes: list[tuple[str, str]] = []
    for line in out.split("\n"):
        if line.startswith(_RS):
            if sha:
                out_rows.append(CommitPaths(sha, when, message, changes, author_name, author_email))
            parts = line[1:].split(_FS)
            sha, when, author_name, author_email, message = parts if len(parts) == 5 else ("",) * 5
            changes = []
            continue
        row = line.strip()
        if not row or "\t" not in row:
            continue
        status, path = row.split("\t", 1)
        # A rename would arrive as e.g. "R100" — --no-renames below keeps
        # every change a plain add/modify/delete, so status is always a
        # single letter and callers never need to special-case it.
        if sha:
            changes.append((status, _unquote_path(path)))
    if sha:
        out_rows.append(CommitPaths(sha, when, message, changes, author_name, author_email))
    return out_rows


def _commits_sync(range_or_single: str) -> list[CommitPaths]:
    # Deliberately **no** `-- '*.md'` pathspec here, even though every caller
    # only wants `.md` paths: `changes._catch_up` always asks for a *range*
    # (`sha..HEAD`) or the full "HEAD" on a genuinely fresh table, never a
    # count-bounded plain ref (`-N`) — but it got there by way of a bug: an
    # earlier version of this function supported `-N` for "just the commit I
    # made", and `-1 -- '*.md'` on a commit that only touched an attachment
    # silently returned an *older* commit that did touch a `.md` file instead
    # of an empty result, because `-N` combined with a pathspec on a plain
    # ref makes git skip non-matching commits and keep walking further back.
    # `-N` is gone now that every caller uses a range, so pathspec-at-the-git-
    # level would be safe to reintroduce — left as Python-side filtering in
    # `changes._ingest` for now rather than churning this again to save a
    # `.endswith` call per path.
    got = _run(
        "log", "--reverse", "--no-renames", "--format=" + _COMMITS_LOG_FORMAT,
        "--name-status", range_or_single,
    )
    if got.returncode:
        return []
    return _parse_commits(got.stdout)


async def commits(range_or_single: str) -> list[CommitPaths]:
    """Commits in `range_or_single` (a git revision range like `abc123..HEAD`,
    or a plain ref like `HEAD` for the full history), oldest first, with
    every path each touched and its add/modify/delete status. Not filtered
    to `.md` here — see `_commits_sync`'s docstring for why; filter by
    extension in the caller (`changes._ingest`)."""
    if not _probe():
        return []
    try:
        return await asyncio.to_thread(_commits_sync, range_or_single)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Vault history: could not list commits for %s — %s", range_or_single, exc)
        return []


def _deletions_sync(limit: int) -> list[Deletion]:
    """Posts whose file was removed, newest first, one entry per post.

    Found by **diff**, not by commit message: the TTL sweep's message carries no
    ids at all, and a note deleted in Obsidian is recorded as an ordinary
    external change. `--diff-filter=D` catches all three.

    The id and title come from the blob in the commit's *parent* — the last
    state the file had before it vanished — which is also the only place a
    deleted post's title still exists.

    ⚠️ **The sha reported is not the delete commit**, which by design carries no
    blob for the file — reporting it makes every restore 404 with "no revision in
    the history of post #N", reading as a lookup bug rather than an off-by-one.

    ⚠️ **Nor is it simply the delete commit's parent.** That parent holds the
    right *content*, but `restore_post` resolves a sha against
    ``revisions()``, which lists only commits that **touched** the file. Unless
    the post happened to be deleted in the very next commit after its last edit,
    the parent is some unrelated write and the restore 404s anyway. A
    create-then-immediately-delete test cannot see this: it makes the parent *be*
    the create commit. What is reported is the last commit that actually touched
    the path before the delete — `log -1 <delete>^ -- <path>`.
    """
    head = _run("rev-parse", "--verify", "-q", "HEAD").stdout.strip()
    if not head:
        return []
    with _deletions_lock:
        key = str(_git_dir())
        cached_head, entries = _deletions_cache.get(key, ("", []))
        if cached_head != head:
            if cached_head and _run("merge-base", "--is-ancestor", cached_head, head).returncode == 0:
                entries = _deleted_entries(f"{cached_head}..{head}") + entries
            else:
                entries = _deleted_entries(head)
            _deletions_cache[key] = (head, entries)
    found: list[Deletion] = []
    seen: set[int] = set()
    for d in entries:
        if d.post_id in seen:
            continue
        seen.add(d.post_id)
        found.append(d)
        if len(found) >= limit:
            break
    return found


# `_deletions_sync`'s scan, per git-dir: (HEAD it covers, every deletion up to
# it, newest first, not yet deduped by id). History only grows, so a new HEAD
# scans just the commits since — before this, `lint` and `/posts/deleted` ran
# ~3 git processes per deleted post on every call (7.5s on bespin).
# A HEAD that isn't a descendant (history rewritten by hand) rescans from scratch.
_deletions_cache: dict[str, tuple[str, list[Deletion]]] = {}
_deletions_lock = threading.Lock()
_DELETIONS_LOG_FORMAT = f"{_RS}%H{_FS}%P{_FS}%aI{_FS}%s"


def _deleted_entries(revisions: str) -> list[Deletion]:
    """Every post-file deletion in ``revisions``, newest first: one ``log``
    for the deletes (parents included, no ``rev-parse`` each), one ``log -1``
    per deleted path for its restorable sha, one ``cat-file --batch`` for all
    their blobs."""
    got = _run("log", "--diff-filter=D", "--format=" + _DELETIONS_LOG_FORMAT, "--name-only", revisions, "--", "*.md")
    if got.returncode:
        return []
    pending: list[tuple[str, str, str, str, str]] = []   # restorable, path, when, message, reason
    for block in got.stdout.split(_RS)[1:]:
        header, _, names = block.partition("\n")
        parts = header.split(_FS)
        if len(parts) != 4:
            continue
        _sha, parents, when, message = parts
        parent = parents.split(" ")[0]
        if not _SHA_RE.fullmatch(parent):
            # Empty: a delete in the initial commit (cannot happen). Anything
            # else that isn't a sha came from a commit message holding our own
            # separators — never pass it to git as an argument (`--output=…`).
            continue
        for path in (_unquote_path(p.strip()) for p in names.split("\n")):
            if not path or is_hidden_relpath(path):
                continue
            # The last commit that *touched* this path before the delete. The
            # parent commit has the same content, but `revisions()` only lists
            # commits that touched the file, so a parent that did not is a sha
            # `restore_post` will refuse.
            restorable = _run("log", "-1", "--format=%H", parent, "--", path).stdout.strip() or parent
            pending.append((restorable, path, when, message, _classify(message)))
    texts = _blobs_sync([(restorable, path) for restorable, path, *_ in pending])
    entries: list[Deletion] = []
    for (restorable, path, when, message, reason), text in zip(pending, texts, strict=True):
        if text is None:
            continue
        try:
            meta, _ = frontmatter.parse(text)
        except Exception:   # a half-written revision is simply not a match
            continue
        pid = meta.get("id")
        if not isinstance(pid, int):
            continue
        # The title *is* the filename — front-matter deliberately has no
        # `title` key — so it comes off the path the file occupied.
        entries.append(Deletion(
            post_id=pid, title=PurePosixPath(path).stem,
            sha=restorable, when=when, message=message, path=path, reason=reason,
        ))
    return entries


def _blobs_sync(specs: list[tuple[str, str]]) -> list[str | None]:
    """``_blob_sync`` for many ``(sha, path)`` pairs in one ``git cat-file --batch``.

    The batch reads one spec per line, so a path holding a newline (only
    possible from outside relay — P-10) would split into two specs and shift
    every later answer onto the wrong post. Those few are read one at a time.
    """
    if not specs:
        return []
    if any("\n" in path for _, path in specs):
        batched = iter(_blobs_sync([spec for spec in specs if "\n" not in spec[1]]))
        return [_blob_sync(sha, path) if "\n" in path else next(batched) for sha, path in specs]
    cmd = ["git", f"--git-dir={_git_dir()}", f"--work-tree={settings.vault_path}", *_IDENTITY, "cat-file", "--batch"]
    stdin = "".join(f"{sha}:{path}\n" for sha, path in specs).encode()
    out = subprocess.run(cmd, input=stdin, capture_output=True, timeout=_TIMEOUT_SECONDS).stdout
    texts: list[str | None] = []
    pos = 0
    for _ in specs:
        eol = out.index(b"\n", pos)
        header = out[pos:eol].split(b" ")
        pos = eol + 1
        if len(header) != 3 or header[1] != b"blob":   # "<spec> missing" / "ambiguous"
            texts.append(None)
            continue
        size = int(header[2])
        texts.append(out[pos:pos + size].decode("utf-8", errors="replace"))
        pos += size + 1
    return texts


async def deletions(limit: int = 50) -> list[Deletion]:
    """Every post whose file was removed and not since restored, newest first."""
    if not _probe():
        return []
    try:
        return await asyncio.to_thread(_deletions_sync, limit)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Vault history: could not list deletions — %s", exc)
        return []


async def blob(sha: str, path: str) -> str | None:
    """The full file text at a revision, or None if it isn't there."""
    if not _probe():
        return None
    try:
        return await asyncio.to_thread(_blob_sync, sha, path)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Vault history: could not read %s:%s — %s", sha, path, exc)
        return None
